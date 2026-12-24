from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from cr import errors
from cr.changes import Changes
from cr.config import configured, site_name
from domain import round_rules
from domain.round_rules import BOT, HUMAN, AllocationState, Matchup, Phase, RoundState
from sandbox import service as sandbox
from sandbox import terminals
from sandbox import topology
from sandbox.declaration import read as read_declaration
from sandbox.substrate import range_of, slot_range
from scoring import baseline as baselines
from scoring import losses
from scoring import score as referee
from telemetry import alerts as alert_feed
from telemetry import command_log
from telemetry import events as log
from telemetry import edge_log
from training.attack import actions as attack
from training.attack import origins
from training.content import bot_catalog
from training.content import problems as content
from training.defence import kibana_gate
from training.defence import rules as defence
from training.defence import terminal as defence_terminal
from training.models import Allocation, Mistake, Problem, Round, Player
from training.round import auth
from training.round import bot_runs
from training.round import deadlines
from training.round import site
from training.traffic import customers
from training.round import player_tokens
from users import vpn as tunnels

ENDED = Phase.ENDED.value
RUNNING = Phase.RUNNING.value
CREATED = Phase.CREATED.value
STARTING = Phase.STARTING.value

READ_ABANDONED = timedelta(minutes=5)
END_ABANDONED = timedelta(minutes=5)
END_AWAITED = timedelta(seconds=30)
START_ABANDONED = timedelta(minutes=15)
LOGS_POLL = timedelta(seconds=5)

logger = logging.getLogger(__name__)
SERVER_STATES = sandbox.SERVER_STATES


@dataclass(frozen=True)
class Created:
    round: Round
    bot_tokens: dict[str, str]


def objective_fallen(held: Allocation) -> bool:
    return not round_rules.may_start_scored(AllocationState(
        objective_fallen=losses.fallen_on(held.pk), secret_rotates=content.secret_rotates(held.wargame_id)))


def refuse_fallen(held: Allocation) -> None:
    if objective_fallen(held):
        raise errors.Conflict(code="objective_fallen")


def playing_user(given: Any, path: str):
    found = get_user_model().objects.filter(username=given, is_active=True).first() if isinstance(given, str) else None
    if found is None:
        raise errors.Invalid(code="unknown_account", path=f"{path}.username")
    return found


def seat_of(found: Round, side: str, asked: dict, setup: dict, by) -> Player:
    path = f"players.{side}"
    bot = asked.get("bot") if isinstance(asked.get("bot"), dict) else {}
    step, name = bot.get("step"), bot.get("name")
    if isinstance(step, str) and step:
        if step not in (setup.get("bot_steps") or []):
            raise errors.Invalid(code="step_not_allowed", path=f"{path}.bot.step")
        return Player.objects.create(round=found, side=side, client=BOT, step=step,
                                     bot_name=bot_catalog.step(step).label)
    if not isinstance(name, str) or not name.strip():
        raise errors.Invalid(code="invalid_choice", path=path)
    if by is not None and not by.is_staff:
        raise errors.NotAPlayer(code="not_staff", path=f"{path}.bot.name")
    return Player.objects.create(round=found, side=side, client=BOT, bot_name=name.strip())


def player_of(found: Round, side: str, client: str, asked: dict, setup: dict, by=None) -> Player:
    path = f"players.{side}"
    if client == BOT:
        return seat_of(found, side, asked, setup, by)
    if "username" in asked:
        seated = playing_user(asked["username"], path)
        refuse_playing_elsewhere(seated, found, f"{path}.username")
        return Player.objects.create(round=found, side=side, client=HUMAN, user=seated, username=seated.username)
    if asked.get("open") is True:
        return Player.objects.create(round=found, side=side, client=HUMAN)
    raise errors.Invalid(code="invalid_choice", path=path)


PLAYING = (STARTING, RUNNING)


def playing_elsewhere(user, found: Round) -> bool:
    if user.is_staff:
        return False
    return Player.objects.filter(user=user, client=HUMAN, round__phase__in=PLAYING).exclude(round=found).exists()


def refuse_playing_elsewhere(user, found: Round, path: str = "") -> None:
    if playing_elsewhere(user, found):
        raise errors.Conflict(code="playing_elsewhere", path=path, params={"username": user.username})


def refuse_seats_playing_elsewhere(found: Round) -> None:
    for seat in Player.objects.filter(round=found, client=HUMAN).exclude(user=None).select_related("user").order_by("side"):
        refuse_playing_elsewhere(seat.user, found, f"players.{seat.side}.username")


def drafts_shown_to(by) -> bool:
    return by is None or by.is_staff


def problem_of(held: Allocation, problem_id: int | None, matchup: str, by=None) -> Problem | None:
    if not round_rules.plays_a_problem(matchup):
        if problem_id is not None:
            raise errors.Invalid(code="problem_not_allowed", path="problem")
        return None
    if problem_id is None:
        raise errors.Invalid(code="required", path="problem")
    problem = content.problem(problem_id) if drafts_shown_to(by) else content.published_problem(problem_id)
    if problem.wargame_id != held.wargame_id:
        raise errors.Invalid(code="invalid_choice", path="problem")
    return problem


def users_of(players: dict[str, dict]) -> list[str]:
    return [asked.get("username") for asked in players.values() if isinstance(asked, dict) and asked.get("username")]


def open_human_sides(players: dict[str, dict], matchup: str) -> list[str]:
    return [side.value for side, client in round_rules.PLAYERS[Matchup(matchup)].items()
            if client == HUMAN and (players.get(side.value) or {}).get("open") is True]


def refuse_another_against_a_bot(players: dict[str, dict], matchup: str, by) -> None:
    seats = round_rules.PLAYERS[Matchup(matchup)]
    if BOT not in seats.values():
        return
    for side, client in seats.items():
        asked = players.get(side.value)
        named = asked.get("username") if isinstance(asked, dict) else None
        if client == HUMAN and named is not None and named != by.username:
            raise errors.Invalid(code="creator_unseated", path="players")


def seated_creator(players: dict[str, dict], matchup: str, users: list[str], by=None) -> dict[str, dict]:
    if by is None or by.is_staff:
        return players
    refuse_another_against_a_bot(players, matchup, by)
    if by.username in users:
        return players
    open_sides = open_human_sides(players, matchup)
    if len(open_sides) > 1:
        raise errors.Invalid(code="creator_unseated", path="players")
    if not open_sides:
        return players
    return {**players, open_sides[0]: {"username": by.username}}


def refuse_one_account_twice(players: dict[str, dict]) -> None:
    named: set[str] = set()
    for side in (round_rules.Side.ATTACK.value, round_rules.Side.DEFENCE.value):
        asked = players.get(side)
        username = asked.get("username") if isinstance(asked, dict) else None
        if username and username in named:
            raise errors.Invalid(code="same_account", path=f"players.{side}.username")
        if username:
            named.add(username)


def seated_alone(players: dict[str, dict], by=None) -> dict[str, dict]:
    named = list(dict.fromkeys(users_of(players)))
    if len(named) > 1:
        raise errors.Invalid(code="invalid_choice", path=f"players.{round_rules.Side.DEFENCE.value}.username")
    if by is not None and not by.is_staff and named and named[0] != by.username:
        raise errors.Invalid(code="creator_unseated", path="players")
    username = named[0] if named else getattr(by, "username", None)
    if not username:
        raise errors.Invalid(code="creator_unseated", path="players")
    return {side.value: {"username": username} for side in (round_rules.Side.ATTACK, round_rules.Side.DEFENCE)}


def seated(players: dict[str, dict], matchup: str, by=None) -> dict[str, dict]:
    if round_rules.one_player_holds_both_seats(matchup):
        return seated_alone(players, by)
    refuse_one_account_twice(players)
    return seated_creator(players, matchup, users_of(players), by)


def refuse_closed_or_open(held: Allocation) -> None:
    if held.closed is not None:
        raise errors.Conflict(code="allocation_closed")
    if Round.objects.filter(allocation=held).exclude(phase=ENDED).exists():
        raise errors.Conflict(code="round_open")


def followers_of(found: Round) -> set[int | None]:
    seats = Player.objects.filter(round=found, client=HUMAN).values_list("user_id", flat=True)
    return {found.allocation.opened_by_id, *seats}


def told(found: Round, kind: str, body: dict[str, Any]) -> None:
    log.append(found.pk, kind, body)
    deadlines.rounds_changed(followers_of(found))


def create_round(held: Allocation, problem_id: int | None, matchup: str, players: dict[str, dict], by=None) -> Created:
    if held.closed is not None:
        raise errors.Conflict(code="allocation_closed")
    problem = problem_of(held, problem_id, matchup, by)
    frozen = content.round_snapshot(problem, held.wargame_id)
    setup = frozen.get("round") or {}
    if matchup not in (setup.get("matchups") or []):
        raise errors.Invalid(code="matchup_not_allowed", path="matchup")
    refuse_closed_or_open(held)
    refuse_fallen(held)
    players = seated(players, matchup, by)
    tokens: dict[str, str] = {}
    with transaction.atomic():
        refuse_closed_or_open(Allocation.objects.select_for_update().get(pk=held.pk))
        found = Round.objects.create(allocation=held, problem=problem, matchup=matchup, snapshot=frozen)
        made = [player_of(found, side.value, client, dict(players.get(side.value) or {}), setup, by)
                for side, client in round_rules.PLAYERS[Matchup(matchup)].items()]
        for player in made:
            if player.client == BOT and not bot_runs.launched(player):
                tokens[player.side] = player_tokens.issue_token(player)
    for player in made:
        if player.client == BOT or player.user_id is not None:
            log.append(found.pk, "player.joined", {"side": player.side, "client": player.client})
    deadlines.rounds_changed(followers_of(found))
    return Created(round=found, bot_tokens=tokens)


def round_of(round_id: int) -> Round:
    found = Round.objects.select_related("allocation").filter(pk=round_id).first()
    if found is None:
        raise errors.NotFound(code="unknown_round")
    return found


def rounds_for(user, mine: bool = False, state: str = "") -> list[Round]:
    found = Round.objects.select_related("allocation__wargame").order_by("-id")
    if state == "joinable" or not user.is_staff:
        found = found.filter(Q(problem=None) | Q(problem__published=True))
    if mine or (state != "joinable" and not user.is_staff):
        found = found.filter(Q(players__user=user) | Q(allocation__opened_by=user)).distinct()
    if state == "open":
        found = found.exclude(phase=ENDED)
    elif state == "joinable":
        found = found.filter(phase=CREATED, players__client=HUMAN, players__user=None).distinct()
    return list(found[:100])


def join(found: Round, side: str, user) -> Player:
    if found.problem is not None and not found.problem.published and not drafts_shown_to(user):
        raise errors.NotFound(code="unknown_round")
    if found.phase == ENDED:
        raise errors.Conflict(code="round_closed")
    player = Player.objects.filter(round=found, side=side).first()
    if player is None:
        raise errors.NotFound()
    if player.user_id == user.pk:
        return player
    if Player.objects.filter(round=found, user=user).exclude(side=side).exists():
        raise errors.Conflict(code="already_playing")
    refuse_playing_elsewhere(user, found)
    if not Player.objects.filter(pk=player.pk, user=None, client=HUMAN).update(user=user, username=user.username):
        raise errors.Conflict(code="player_taken")
    log.append(found.pk, "player.joined", {"side": side, "client": HUMAN})
    deadlines.rounds_changed({*followers_of(found), deadlines.OPEN_SEAT})
    player.refresh_from_db()
    return player


def discard_round(found: Round) -> None:
    with transaction.atomic():
        held = Round.objects.select_for_update().filter(pk=found.pk).first()
        if held is None:
            raise errors.NotFound(code="unknown_round")
        if held.phase != CREATED:
            raise errors.Conflict(code="round_started")
        followers = followers_of(held)
        log.forget([held.pk])
        held.delete()
    deadlines.rounds_changed(followers)
    site.forget(found.pk)


def reach(found: Round):
    one = range_of(found)
    return lambda role: one.runner(role)


def prepare_kibana(found: Round) -> None:
    try:
        kibana_gate.prepare_kibana(found)
    except (errors.DomainError, OSError) as failed:
        logger.warning("round %s: the Kibana space was not prepared: %s", found.pk, failed)
    finally:
        if settings.READ_IN_BACKGROUND:
            connection.close()


def prepare_kibana_apart(found: Round) -> None:
    if not settings.READ_IN_BACKGROUND:
        prepare_kibana(found)
        return
    threading.Thread(target=prepare_kibana, args=(found,), name=f"kibana-{found.pk}", daemon=True).start()


def start_round(found: Round) -> Round:
    if found.phase == ENDED:
        raise errors.Conflict(code="round_closed")
    if found.phase != CREATED:
        raise errors.Conflict(code="round_started")
    if found.allocation.closed is not None:
        raise errors.Conflict(code="allocation_closed")
    if Player.objects.filter(round=found, client=HUMAN, user=None).exists():
        raise errors.Conflict(code="players_open")
    refuse_fallen(found.allocation)
    if not sandbox.slot_ready(found.allocation.slot):
        raise sandbox.unavailable()
    pressed = timezone.now()
    if not Round.objects.filter(pk=found.pk, phase=CREATED).update(phase=STARTING):
        raise errors.Conflict(code="round_started")
    try:
        refuse_seats_playing_elsewhere(found)
        bot_runs.refuse_when_full(found)
    except errors.Conflict:
        Round.objects.filter(pk=found.pk, phase=STARTING).update(phase=CREATED)
        raise
    told(found, "round.starting", {"started": pressed.isoformat()})
    deadlines.arm_start_abandoned(found, pressed + START_ABANDONED)
    sandbox.connect_ahead(found.allocation)
    try:
        frozen = content.round_snapshot(found.problem, found.allocation.wargame_id)
        begun = timezone.now()
        limit = (frozen.get("round") or {}).get("time_limit_s")
        found.snapshot, found.phase, found.started = frozen, STARTING, begun
        found.ends_at = begun + timedelta(seconds=int(limit)) if limit else None
        found.save(update_fields=["snapshot", "started", "ends_at"])
        defence.apply_posture(found)
        baselines.take_baseline(found, reach(found))
        origins.draw_addresses(found)
        origins.fill_pool(found)
    except Exception as failed:
        logger.warning("round %s on slot %s did not start: %s", found.pk, found.allocation.slot, failed)
        if back_to_created(found):
            told(found, "round.start_refused", {})
        found.refresh_from_db()
        raise
    running_from(found, timezone.now())
    customers.begin(found)
    if not Round.objects.filter(pk=found.pk, phase=STARTING).update(phase=RUNNING):
        found.refresh_from_db()
        customers.stop(found)
        return found
    found.phase = RUNNING
    guarded(found, "attaching the attacker's tunnel", attach_tunnel)
    told(found, "round.started", {"ends_at": found.ends_at.isoformat() if found.ends_at else None})
    deadlines.round_running(found)
    bot_runs.queue(found)
    prepare_kibana_apart(found)
    return found


def starting_since(found: Round) -> datetime | None:
    if found.phase != STARTING:
        return None
    said = log.last_body(found.pk, "round.starting") or {}
    try:
        return datetime.fromisoformat(said["started"])
    except (KeyError, TypeError, ValueError):
        return None


def back_to_created(found: Round) -> int:
    return Round.objects.filter(pk=found.pk, phase=STARTING).update(phase=CREATED, started=None, ends_at=None)


def give_back_abandoned_starts(at: datetime | None = None) -> list[int]:
    now, given_back = at or timezone.now(), []
    for found in Round.objects.filter(phase=STARTING):
        since = starting_since(found)
        if since is None or now - since < START_ABANDONED:
            continue
        if back_to_created(found):
            told(found, "round.start_refused", {})
            logger.warning("round %s was still starting %s after its press; it is back to created", found.pk,
                           now - since)
            given_back.append(found.pk)
    return given_back


def running_from(found: Round, begun: datetime) -> None:
    limit = (found.snapshot.get("round") or {}).get("time_limit_s")
    found.started = begun
    found.ends_at = begun + timedelta(seconds=int(limit)) if limit else None
    Round.objects.filter(pk=found.pk, phase=STARTING).update(started=found.started, ends_at=found.ends_at)


def attach_tunnel(found: Round) -> None:
    seat = Player.objects.filter(round=found, side="attack", client=HUMAN).exclude(user=None).first()
    if seat is not None and found.allocation.slot:
        tunnels.attach(seat.user, found.pk, found.allocation, round_not_ended)
        if not Round.objects.filter(pk=found.pk, phase=RUNNING).exists():
            tunnels.detach(found.pk)


def attach_issued_tunnel(user) -> None:
    seat = Player.objects.filter(user=user, side="attack", client=HUMAN, round__phase=RUNNING).select_related(
        "round__allocation").order_by("-round__started").first()
    if seat is not None:
        attach_tunnel(seat.round)


def round_not_ended(round_id: int) -> bool:
    return Round.objects.filter(pk=round_id).exclude(phase=ENDED).exists()


def detach_tunnel(found: Round) -> None:
    tunnels.detach(found.pk)


def guarded(found: Round, what: str, work) -> None:
    try:
        work(found)
    except (errors.DomainError, OSError) as failed:
        logger.warning("round %s: %s failed: %s", found.pk, what, failed)


def stepped(found: Round, what: str, work) -> Exception | None:
    try:
        work(found)
    except Exception as failed:
        logger.exception("round %s: %s failed", found.pk, what)
        return failed
    return None


def spends(found: Round):
    return origins.spends(found)


def settle(found: Round) -> None:
    referee.settle(found, actions(found), running=attack.running(found))


def logs_waited() -> timedelta:
    return timedelta(seconds=settings.LOGS_WAIT_SECONDS)


def logs_wait_over(found: Round, at: datetime) -> bool:
    return at >= found.ended + deadlines.judge_after() + logs_waited()


logs_unseen_at: datetime | None = None


def logs_unseen() -> None:
    global logs_unseen_at
    logs_unseen_at = deadlines.now()


def judge_wait_over(found: Round, at: datetime) -> bool:
    return logs_wait_over(found, at) and (logs_unseen_at is None or at >= logs_unseen_at + logs_waited())


def logs_caught_up(found: Round) -> bool:
    try:
        return command_log.relayed_since(found.allocation.slot or 0, found.ended)
    except (errors.DomainError, OSError) as failed:
        logger.warning("round %s: asking whether its range's logs reached the end failed: %s", found.pk, failed)
        logs_unseen()
        return False


def close_wait_over(found: Round, at: datetime) -> bool:
    return judge_wait_over(found, at) or at >= found.ended + deadlines.retained_for()


def wait_for_logs(found: Round, still: Callable[[], None] = lambda: None) -> bool:
    while not logs_caught_up(found):
        if close_wait_over(found, timezone.now()):
            return False
        still()
        pause_for_logs()
    return True


def pause_for_logs() -> None:
    time.sleep(LOGS_POLL.total_seconds())


def judge_at(found: Round) -> datetime | None:
    if found.ended:
        return found.ended + deadlines.judge_after()
    if found.phase == RUNNING and (is_ending(found) or (found.ends_at and found.ends_at <= timezone.now())):
        return end_time(found) + deadlines.judge_after()
    return None


def end_time(found: Round) -> datetime:
    asked = found.ending_since if is_ending(found) else timezone.now()
    return min(asked, found.ends_at) if found.ends_at else asked


def end_so_far(found: Round) -> datetime | None:
    stored = Round.objects.only("phase", "ended", "ending_since", "ends_at", "judged_at").get(pk=found.pk)
    return stored.ended or (end_time(stored) if is_ending(stored) else stored.ends_at)


def end_round(found: Round, reason: str, by=None, marked: bool = False) -> Round:
    ended = close_round(found, reason, by, marked)
    apart(ended, "reading the round after its end", lambda one: end_reads(one, wait=True))
    ended.refresh_from_db()
    return ended


def bot_failed(found: Round) -> bool:
    return any(run.status == bot_runs.FAILED and run.exit in bot_runs.ROUND_FAILING_EXITS
               for run in bot_runs.runs_of(found))


def end_if_bot_failed(found: Round) -> Round:
    found.refresh_from_db()
    if found.phase != RUNNING or is_ending(found) or not bot_failed(found):
        return found
    if settings.READ_IN_BACKGROUND:
        if mark_ending(found):
            apart(found, "ending it after its bot failed",
                  lambda one: closed_and_read(one, round_rules.BOT_FAILED, marked=True))
        found.refresh_from_db()
        return found
    try:
        return closed_and_read(found, round_rules.BOT_FAILED)
    except errors.Conflict as refused:
        if refused.code != "round_closed":
            raise
        found.refresh_from_db()
        return found


def end_rounds_whose_bot_failed() -> list[int]:
    failed = Round.objects.filter(phase=RUNNING, players__bot_runs__status=bot_runs.FAILED,
                                  players__bot_runs__exit__in=bot_runs.ROUND_FAILING_EXITS).distinct()
    return [end_if_bot_failed(found).pk for found in failed.select_related("allocation")]


def closed_and_read(found: Round, reason: str, by=None, marked: bool = False) -> Round:
    ended = close_round(found, reason, by, marked)
    end_reads(ended, wait=True)
    return ended


def apart(found: Round, what: str, work) -> None:
    if not settings.READ_IN_BACKGROUND:
        work(found)
        return
    round_id = found.pk

    def run() -> None:
        try:
            work(Round.objects.select_related("allocation").get(pk=round_id))
        except Exception:
            logger.exception("round %s: %s failed", round_id, what)
        finally:
            connection.close()

    threading.Thread(target=run, name=f"round-{round_id}", daemon=True).start()


def end_if_due(found: Round, at: datetime | None = None) -> Round:
    found.refresh_from_db()
    if found.phase != RUNNING or is_ending(found):
        return found
    reason = round_rules.ended(state_of(found, at or timezone.now()))
    if reason is None or not mark_ending(found):
        return found
    apart(found, f"ending it ({reason})", lambda one: closed_and_read(one, reason, marked=True))
    found.refresh_from_db()
    return found


def take_over_end(found: Round) -> Round:
    found.refresh_from_db()
    if found.phase != RUNNING or found.ending_since is None or is_ending(found):
        return found
    said = log.last_body(found.pk, "round.ending") or {}
    reason = said.get("reason") if said.get("reason") in round_rules.END_REASONS else None
    reason = reason or round_rules.ended(state_of(found, timezone.now()))
    if reason is None or not mark_ending(found):
        return found
    apart(found, f"taking over its end ({reason})", lambda one: closed_and_read(one, reason, marked=True))
    found.refresh_from_db()
    return found


def close_round(found: Round, reason: str, by=None, marked: bool = False) -> Round:
    if reason not in round_rules.END_REASONS:
        raise ValueError(f"no end reason {reason!r}")
    if found.phase != RUNNING:
        return finish(found, reason, by=by)
    if not marked and not mark_ending(found):
        found.refresh_from_db()
        if found.phase != RUNNING:
            return found
        raise errors.Conflict(code="round_closed")
    log.append(found.pk, "round.ending", {"reason": reason})
    timed(found, "cutting the attacker off", cut_attacker)
    return timed(found, "setting the round ended", lambda one: finish(one, reason, ending=True, by=by))


def close_once_ended(found: Round, reason: str, by=None) -> Round:
    while True:
        since = changes.seen(found.pk)
        try:
            return close_round(found, reason, by)
        except errors.Conflict as refused:
            if refused.code != "round_closed":
                raise
        found.refresh_from_db()
        if found.phase == ENDED:
            return found
        if end_left(found):
            return close_round(found, reason, by, marked=True)
        wait_for_change(found, since, found.ending_since + END_AWAITED)


def end_left(found: Round) -> bool:
    return found.ending_since is not None and found.ending_since < timezone.now() - END_AWAITED


def ended_by(found: Round, by) -> dict[str, str]:
    if by is None or getattr(by, "pk", None) is None:
        return {}
    role = "opener" if by.pk == found.allocation.opened_by_id else "staff" if by.is_staff else ""
    return {"ended_by": by.username, "ended_by_role": role}


def timed(found: Round, what: str, work):
    began = time.monotonic()
    try:
        return work(found)
    finally:
        logger.info("round %s: %s took %.2f s", found.pk, what, time.monotonic() - began)


def cut_attacker(found: Round) -> None:
    guarded(found, "closing the edge", origins.close_edge)
    guarded(found, "stopping the tool runs", lambda one: attack.stop_runs(one, "round_end"))


def revoke_access(found: Round) -> None:
    guarded(found, "revoking the attack terminal", attack.revoke_terminal)
    guarded(found, "detaching the attacker's tunnel", detach_tunnel)
    guarded(found, "closing the defence side", defence.close)
    guarded(found, "closing the web terminals", close_terminals)


def close_terminals(found: Round) -> None:
    terminals.close(found.pk)


def not_being_ended(at: datetime) -> Q:
    return Q(ending_since=None) | Q(ending_since__lt=at - END_ABANDONED)


def mark_ending(found: Round) -> bool:
    at = timezone.now()
    marked = bool(Round.objects.filter(not_being_ended(at), pk=found.pk, phase=RUNNING).update(ending_since=at))
    found.refresh_from_db(fields=["ending_since"])
    return marked


def is_ending(found: Round) -> bool:
    reads_left = found.phase == RUNNING or (found.phase == ENDED and found.judged_at is None)
    return reads_left and found.ending_since is not None and found.ending_since >= timezone.now() - END_ABANDONED


def close_sides(found: Round) -> None:
    guarded(found, "closing the attack side", attack.close)
    guarded(found, "detaching the attacker's tunnel", detach_tunnel)
    guarded(found, "closing the defence side", defence.close)
    guarded(found, "closing the web terminals", close_terminals)


def finish(found: Round, reason: str, ending: bool = False, by=None) -> Round:
    was = found.phase
    if not Round.objects.filter(pk=found.pk).exclude(phase=ENDED).update(phase=ENDED, ended=end_time(found),
                                                                          end_reason=reason, **ended_by(found, by)):
        found.refresh_from_db()
        return found
    found.refresh_from_db()
    if not ending:
        penalise_if_failed(found)
    bot_runs.end_with_round(found, found.ended or timezone.now())
    if not ending:
        close_sides(found)
    if was == CREATED:
        Round.objects.filter(pk=found.pk).update(judged_at=timezone.now())
    elif not ending:
        customers.stop(found)
    told(found, "round.ended", {"reason": reason})
    found.refresh_from_db()
    changes.tell(found.pk)
    deadlines.round_ended(found)
    return found


def penalise_if_failed(found: Round) -> None:
    if found.end_reason == round_rules.DEFENDER_FAILED:
        losses.penalise_kept(found, found.ended or timezone.now())


def fail_if_failed_first(found: Round) -> None:
    reason = round_rules.final_reason(found.end_reason, state_of(found, found.ended or timezone.now()))
    if reason != found.end_reason:
        Round.objects.filter(pk=found.pk, end_reason=found.end_reason).update(end_reason=reason)
        found.refresh_from_db()


def reads_owed() -> Q:
    return Q(phase=ENDED, judged_at=None, ending_since__isnull=False)


def end_reads(found: Round, wait: bool = False) -> bool:
    while True:
        since = changes.seen(found.pk)
        at = timezone.now()
        if Round.objects.filter(reads_owed(), not_being_read(at), pk=found.pk).update(reading_since=at):
            break
        if not wait or not Round.objects.filter(reads_owed(), pk=found.pk).exists():
            return False
        held = Round.objects.filter(pk=found.pk).values_list("reading_since", flat=True).first()
        wait_for_change(found, since, (held or at) + READ_ABANDONED)
    try:
        found.refresh_from_db()
        stepped(found, "marking kali's command record after the end",
                lambda one: timed(one, "marking kali's command record", attack.mark_command_record))
        timed(found, "stopping the customers", customers.stop)
        read_logs(found, tuple((what, lambda one, what=what, step=step: timed(one, what, step))
                               for what, step in FINAL_READS), going_on=lambda _: True)
        guarded(found, "ending as a defender failure a round whose third mistake came first", fail_if_failed_first)
        guarded(found, "penalising the objectives kept", penalise_if_failed)
    finally:
        Round.objects.filter(pk=found.pk, reading_since=at).update(reading_since=None, ending_since=None,
                                                                   read_at=timezone.now())
        changes.tell(found.pk)
        found.refresh_from_db()
        timed(found, "revoking the terminals and the tunnel", revoke_access)
    found.refresh_from_db()
    deadlines.arm_judge(found)
    return True


def judge_late(found: Round, at: datetime | None = None, logs_caught_up: bool = True) -> bool:
    at = at or timezone.now()
    if (found.ended is None or found.judged_at is not None or found.ending_since is not None
            or at < found.ended + deadlines.judge_after()):
        return False
    replayed = defence.versions_replayed(found)
    if not replayed and defence.range_held(found) and not logs_wait_over(found, at):
        return False
    claimed_at = timezone.now()
    if not Round.objects.filter(not_being_read(claimed_at), pk=found.pk, phase=ENDED, judged_at=None,
                                ending_since=None).update(reading_since=claimed_at):
        return False
    unread = None
    try:
        found.refresh_from_db()
        unread = last_alerts_unread(found)
        if unread is not None:
            return False
        guarded(found, "ending as a defender failure a round whose third mistake came first", fail_if_failed_first)
        guarded(found, "penalising the objectives kept", penalise_if_failed)
        guarded(found, "settling the objectives", lambda one: timed(one, "judging: settling the objectives", settle))
        guarded(found, "keeping the origins' requests",
                lambda one: timed(one, "judging: keeping the origins' requests", edge_log.keep_requests))
        guarded(found, COMMANDS_READ, lambda one: timed(one, f"judging: {COMMANDS_READ}", attack.read_commands))
        guarded(found, MISSIONS_NOTED, lambda one: timed(one, f"judging: {MISSIONS_NOTED}", attack.note_missions))
    finally:
        judged = {} if unread is not None else {"judged_at": timezone.now(), "judged_without_logs": not logs_caught_up}
        Round.objects.filter(pk=found.pk, reading_since=claimed_at).update(reading_since=None, **judged)
        changes.tell(found.pk)
    log.append(found.pk, "round.judged", {"logs_caught_up": logs_caught_up, "versions_replayed": replayed})
    found.refresh_from_db()
    return True


def last_alerts_unread(found: Round) -> errors.Unavailable | None:
    try:
        timed(found, f"judging: {ALERTS_READ}", alert_feed.ingest_alerts)
    except errors.Unavailable as unread:
        logger.warning("round %s: the judge read no alerts and asks again in %.0f s: %s", found.pk,
                       LOGS_POLL.total_seconds(), unread)
        return unread
    except Exception:
        logger.exception("round %s: %s failed", found.pk, ALERTS_READ)
    return None


def pending(found: Round) -> bool:
    return found.judged_at is None


def forfeit(found: Round, player: Player) -> Round:
    auth.refuse_write(found)
    reason = f"forfeit_{player.side}"
    if not settings.READ_IN_BACKGROUND:
        return closed_and_read(found, reason)
    if is_ending(found) or not mark_ending(found):
        raise errors.Conflict(code="round_closed")
    apart(found, "closing it after the forfeit", lambda one: closed_and_read(one, reason, marked=True))
    return found


def observe(found: Round, wait: bool = False) -> None:
    with read_locks_held:
        lock = observe_locks.setdefault(found.pk, threading.Lock())
        taken = lock.acquire(blocking=False)
        if not taken and not wait:
            observe_again.add(found.pk)
            return
    if not taken:
        lock.acquire()
    try:
        while True:
            losses.observe_effects(found, reach(found), attack.logged_actions(found), ends=end_so_far)
            with read_locks_held:
                if found.pk not in observe_again:
                    lock.release()
                    return
                observe_again.discard(found.pk)
    except BaseException:
        lock.release()
        raise


ALERTS_READ = "ingesting alerts"
COMMANDS_READ = "reading commands"
MISSIONS_NOTED = "noting mission steps"
TERMINAL_RELOAD = "recording a reload done in a defence terminal"
EDGE_KEPT = "keeping the edge's address sets"
OBSERVING = "observing effects"
observe_locks: dict[int, threading.Lock] = {}
observe_again: set[int] = set()
read_locks_held = threading.Lock()


def spent_by_versions(found: Round) -> int:
    return sum(attack.spend_by_deny(found, version.files, version.took_effect)
               for version in defence.terminal_versions(found))


def terminal_reloads(found: Round) -> bool:
    recorded = defence.record_terminal_reload(found)
    defence.versions_checked(found)
    spent_by_versions(found)
    return recorded


READS = (
    (ALERTS_READ, lambda found: alert_feed.ingest_alerts(found)),
    (OBSERVING, observe),
    (COMMANDS_READ, lambda found: attack.read_commands(found)),
    (MISSIONS_NOTED, lambda found: attack.note_missions(found)),
    ("ending the tool runs that finished", lambda found: attack.finished_runs(found)),
    (TERMINAL_RELOAD, lambda found: terminal_reloads(found)),
    (EDGE_KEPT, lambda found: origins.keep_edge(found)),
    ("settling the objectives", settle),
)
WAITING_READS = {OBSERVING: lambda found: observe(found, wait=True)}
FINAL_READS = tuple((what, WAITING_READS.get(what, step)) for what, step in READS if what != EDGE_KEPT)
STARTUP_READS = tuple((what, step) for what, step in READS
                      if what in (TERMINAL_RELOAD, "ending the tool runs that finished", EDGE_KEPT))


def read_at_startup(found: Round) -> None:
    read_logs(found, STARTUP_READS)
    end_if_due(found)


def observed_and_ended(found: Round) -> None:
    if found.phase == RUNNING and not is_ending(found):
        stepped(found, OBSERVING, observe)
        end_if_due(found)


def after_attack(found: Round) -> None:
    if baselines.observes(found):
        apart(found, "observing the target after an attack", observed_and_ended)


def observed_if_checked(found: Round) -> None:
    if baselines.observes(found):
        observed_and_ended(found)


ON_DEMAND = {ALERTS_READ: lambda found: alert_feed.ingest_alerts(found),
             COMMANDS_READ: lambda found: attack.read_commands(found),
             MISSIONS_NOTED: lambda found: attack.note_missions(found)}
ATTACK_READS = (COMMANDS_READ, MISSIONS_NOTED)
on_demand_locks: dict[tuple[int, str], threading.Lock] = {}


def read_on_demand(found: Round, what: str, wait: bool = False) -> None:
    if found.phase != RUNNING:
        return
    with read_locks_held:
        lock = on_demand_locks.setdefault((found.pk, what), threading.Lock())
    if not lock.acquire(blocking=wait):
        return
    try:
        failed = stepped(found, what, ON_DEMAND[what])
    finally:
        lock.release()
    unavailable = {key: code for key, code in (found.unavailable_reads or {}).items() if key != what}
    if isinstance(failed, errors.Unavailable):
        unavailable[what] = failed.code
    found.unavailable_reads = unavailable
    Round.objects.filter(pk=found.pk).update(unavailable_reads=unavailable)


def start_reading(found: Round, what: str) -> None:
    if found.phase == RUNNING:
        apart(found, what, lambda one: read_on_demand(one, what))


def state_of(found: Round, at: datetime) -> RoundState:
    shown = losses.objectives(found)
    left = origins.remaining(found)
    return RoundState(
        phase=Phase(found.phase), now=at, started_at=found.started,
        time_limit_s=(found.snapshot.get("round") or {}).get("time_limit_s"),
        objectives_total=len(shown), objectives_lost=sum(1 for one in shown if one.state == losses.LOST),
        origins_total=left.total, origins_left=left.left,
        benign_passes=customers.passes(found), benign_listed=bool(customers.benign_cases(found)),
        defender_mistakes=Mistake.objects.filter(round=found, side="defence").count(),
        defender_counted=bool(found.matchup) and round_rules.mistakes_counted(found.matchup),
        third_mistake_at=third_mistake_at(found), origins_spent_at=origins.all_spent_at(found))


def third_mistake_at(found: Round) -> datetime | None:
    made = Mistake.objects.filter(round=found, side="defence").order_by("at", "id").values_list("at", flat=True)
    return next(iter(made[round_rules.MISTAKES_ALLOWED - 1:round_rules.MISTAKES_ALLOWED]), None)


def not_being_read(at: datetime) -> Q:
    return Q(reading_since=None) | Q(reading_since__lt=at - READ_ABANDONED)


def still_running(found: Round) -> bool:
    return Round.objects.filter(pk=found.pk, phase=RUNNING).exists()


def read_logs(found: Round, reads=READS, going_on=still_running) -> None:
    unavailable = {}
    for what, step in reads:
        if not going_on(found):
            found.refresh_from_db()
            return
        failed = stepped(found, what, step)
        if isinstance(failed, errors.Unavailable):
            unavailable[what] = failed.code
    found.unavailable_reads = unavailable
    Round.objects.filter(pk=found.pk).update(unavailable_reads=unavailable)


def refuse_if_unread(found: Round, what: str) -> None:
    code = found.unavailable_reads.get(what)
    if code and found.phase == RUNNING:
        raise errors.Unavailable(code=code)


changes = Changes()


def wait_for_change(found: Round, since: int, until: datetime) -> None:
    changes.wait(found.pk, since, max(0.0, (until - timezone.now()).total_seconds()))


def actions(found: Round):
    return attack.actions(found) + customers.benign_records(found)


def score(found: Round) -> referee.RoundScore:
    return kept_while_settled(found, "score", lambda: score_over(found, *settled_reads(found)))


def settled_reads(found: Round) -> tuple[tuple, list]:
    return kept_while_settled(found, "reads", lambda: (tuple(actions(found)), alert_feed.detections(found)))


settled: dict[tuple, Any] = {}
making: dict[tuple, "Flight"] = {}
settling = threading.Lock()
SETTLED_KEPT = 32


def settled_key(found: Round, what: str) -> tuple | None:
    if found.phase != ENDED or found.ending_since is not None:
        return None
    return found.pk, what, found.ended, found.read_at, found.judged_at


def kept_while_settled(found: Round, what: str, make):
    key = settled_key(found, what)
    if key is None:
        return made_once(in_flight_key(found, what), make, keep=False)
    return made_once(key, make, keep=True)


def in_flight_key(found: Round, what: str) -> tuple:
    return found.pk, what, "in flight", found.phase, found.ending_since, found.read_at, found.judged_at


@dataclass
class Flight:
    done: threading.Event = field(default_factory=threading.Event)
    made: Any = None
    ok: bool = False


def made_once(key: tuple, make, keep: bool):
    while True:
        with settling:
            if key in settled:
                return settled[key]
            flight = making.get(key)
            if flight is None:
                flight = making[key] = Flight()
                break
        flight.done.wait()
        if flight.ok:
            return flight.made
    try:
        flight.made = make()
        flight.ok = True
        if keep:
            with settling:
                if len(settled) >= SETTLED_KEPT:
                    settled.pop(next(iter(settled)))
                settled[key] = flight.made
        return flight.made
    finally:
        with settling:
            making.pop(key, None)
        flight.done.set()


def score_over(found: Round, acted, seen) -> referee.RoundScore:
    held = origins.rows(found)
    return referee.score(found, acted, seen, spends(found),
                         [(line.ip, line.spent_at, line.spent_by) for line in origins.lines(held)])


def wargame_objectives(held: Allocation) -> list[dict[str, str]]:
    return content.wargame_objectives(held.wargame_id)


def wargame_shown(held: Allocation):
    return content.wargame_shown(held.wargame_id)


def shown_score(found: Round, scored: referee.RoundScore) -> dict:
    return {**scored.shown(), "mistakes": defence_mistakes(found), "mistakes_allowed": round_rules.MISTAKES_ALLOWED,
            "judged_without_logs": found.judged_without_logs}


def defence_mistakes(found: Round) -> list[dict]:
    return [{"kinds": one["kinds"], "engine": one["engine"], "at": one["at"].isoformat(),
             "addresses": one["addresses"], "requests": one["requests"]} for one in defence.mistakes_made(found)]


def score_for(found: Round, watching: bool) -> referee.RoundScore:
    if not watching and not over_for_players(found):
        raise errors.Conflict(code="round_running")
    return score(found)


def over_for_players(found: Round) -> bool:
    return (found.phase == ENDED or is_ending(found)
            or (found.phase == RUNNING and found.ends_at is not None and found.ends_at <= timezone.now()))


def terminal_open(found: Round) -> None:
    auth.refuse_write(found)


@dataclass(frozen=True)
class Shell:
    address: str
    alias: str
    account: str


TERMINALS = {"attack": ("attack", attack.terminal_shell), "defence": ("defence", defence_terminal.terminal_shell),
             "ids": ("defence", defence_terminal.ids_terminal_shell)}


def terminal_shell(round_id: int, terminal: str) -> Shell:
    found = Round.objects.select_related("allocation").filter(pk=round_id).first()
    if found is None:
        raise errors.NotFound()
    auth.refuse_write(found)
    if terminal not in TERMINALS:
        raise errors.NotAPlayer()
    side, shell_of = TERMINALS[terminal]
    player = Player.objects.filter(round=found, side=side).first()
    if player is None:
        raise errors.NotAPlayer()
    address, account = shell_of(player)
    reached = range_of(found)
    alias = reached.host_key_alias(address) if hasattr(reached, "host_key_alias") else ""
    return Shell(address=address, alias=alias or address, account=account)


def map_of(found: Round, side: str) -> dict:
    cfg = configured().range
    declared = read_declaration(Path(cfg.declaration), Path(cfg.source))
    wargame = found.allocation.wargame_id
    learner = topology.learner(declared, wargame, "", site_name(wargame))
    drawn = topology.graph(learner, slot_range(found.allocation.slot).wiring(), attacker_label(found, side))
    return topology.for_side(drawn, side)


def attacker_label(found: Round, side: str) -> tuple[str, int]:
    held = origins.remaining(found)
    if side != "attack" or held.origin is None:
        return "", 0
    return held.origin.ip, held.left - (0 if held.origin_spent else 1)


def shown_side(playing: list[Player], operator: bool) -> str:
    seats = {player.side for player in playing}
    if "defence" in seats:
        return "defence"
    if "attack" in seats:
        return "attack"
    return "defence" if operator else "attack"


def browse(found: Round, playing: list[Player], method: str, host: str, path: str, headers: dict,
           body: str | None) -> site.Fetched:
    if not playing:
        raise errors.NotAPlayer()
    return site.browse(found, playing, method, host, path, headers, body)


def site_requests(found: Round, playing: list[Player], after: int = 0) -> list[dict]:
    if not playing:
        raise errors.NotAPlayer()
    return site.requests_of(found, playing, after)
