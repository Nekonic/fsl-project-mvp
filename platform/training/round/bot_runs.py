from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from cr import errors
from domain.round_rules import BOT, END_REASONS, Phase
from telemetry import events as log
from training.content import bot_catalog
from training.models import BotNote, BotRun, Player, Round
from training.round import player_tokens

QUEUED, RUNNING, FINISHED, FAILED = "queued", "running", "finished", "failed"
OVER = (FINISHED, FAILED)
ROUND_ENDED = "round_ended"
ROUND_END_EXITS = (ROUND_ENDED, *END_REASONS)
FAILED_EXITS = frozenset({"launcher_restarted", "crashed", "error", "timed_out"})
INTENT_LINES_MAX = 40
NOTE_TEXT_MAX = 2000
EARLY_END_GRACE_S = 60
CLOSING_WAIT = timedelta(seconds=660)
SIDE_PROMPTS = {"attack": "attacker", "defence": "defender"}
BOT_USERS = 8
DEFAULT_RUNS_AT_ONCE = 2


@dataclass(frozen=True)
class Claimed:
    run: int
    round: int
    side: str
    step: str
    token: str
    play: dict[str, Any]
    prompt: dict[str, Any]


def step_lines() -> list[dict[str, Any]]:
    return [{"id": step.id, "label": step.label, "attack": step.attack.shown(), "defence": step.defence.shown()}
            for step in bot_catalog.steps()]


def launched(player: Player) -> bool:
    return player.client == BOT and bool(player.step)


queued = threading.Condition()
queued_count = [0]


def queue_generation() -> int:
    with queued:
        return queued_count[0]


def told_queued() -> None:
    with queued:
        queued_count[0] += 1
        queued.notify_all()


def wait_for_queue(seen: int, seconds: float) -> bool:
    with queued:
        return queued.wait_for(lambda: queued_count[0] != seen, max(0.0, seconds))


def queue(found: Round) -> list[BotRun]:
    made = [BotRun.objects.create(player=player, model=bot_catalog.play(player.step, player.side).model)
            for player in Player.objects.filter(round=found, client=BOT).exclude(step="")]
    if made:
        transaction.on_commit(told_queued)
    return made


def runs_at_once() -> int:
    asked = settings.BOT_RUNS_MAX
    return DEFAULT_RUNS_AT_ONCE if asked < 1 else min(asked, BOT_USERS)


def seats_of(found: Round) -> int:
    return Player.objects.filter(round=found, client=BOT).exclude(step="").count()


def seats_held(apart_from: Round, now: datetime) -> int:
    playing = BotRun.objects.filter(Q(status=RUNNING) | Q(status=QUEUED, player__round__phase=Phase.RUNNING.value))
    closing = BotRun.objects.filter(status=FINISHED, exit__in=ROUND_END_EXITS, claimed__isnull=False,
                                     finished__gt=now - CLOSING_WAIT)
    starting = Player.objects.filter(round__phase=Phase.STARTING.value, client=BOT).exclude(step="")
    return (playing.count() + sum(1 for run in closing if writing(run, now))
            + starting.exclude(round=apart_from).count())


def refuse_when_full(found: Round) -> None:
    wanted = seats_of(found)
    if wanted and seats_held(found, timezone.now()) + wanted > runs_at_once():
        raise errors.Conflict(code="bot_runs_full")


def told_status(run: BotRun, status: str) -> None:
    log.append(run.player.round_id, "player.bot_run", {"side": run.player.side, "status": status})


def run_of(run_id: int) -> BotRun:
    found = BotRun.objects.select_related("player", "player__round").filter(pk=run_id).first()
    if found is None:
        raise errors.NotFound(code="unknown_bot_run")
    return found


def runs_of(found: Round) -> list[BotRun]:
    return list(BotRun.objects.filter(player__round=found).select_related("player").order_by("id"))


def left_of_round(run: BotRun, found: Round) -> int | None:
    end = found.ended or found.ends_at
    if run.finished is None or end is None:
        return None
    left = (end - run.finished).total_seconds()
    return int(left) if left > EARLY_END_GRACE_S else None


def closing_due(finished: datetime | None, now: datetime) -> bool:
    return finished is not None and now - finished < CLOSING_WAIT


def awaiting_closing(run: BotRun) -> bool:
    return (run.status == FINISHED and run.exit in ROUND_END_EXITS and run.cost_usd is None and run.turns is None
            and not run.closing)


def writing(run: BotRun, now: datetime) -> bool:
    return awaiting_closing(run) and closing_due(run.finished, now)


def closing_missed(run: BotRun, now: datetime) -> bool:
    return awaiting_closing(run) and run.finished is not None and not closing_due(run.finished, now)


def runs_over(found: Round) -> bool:
    return all(run.status in OVER for run in runs_of(found))


def settled(found: Round) -> bool:
    now = timezone.now()
    return all(run.status in OVER and not writing(run, now) for run in runs_of(found))


def latest_run(player: Player) -> BotRun | None:
    return BotRun.objects.filter(player=player).order_by("-id").first()


def stop(runs: Iterable[BotRun], exit_reason: str, at: datetime, status: str = FAILED, revoke: bool = True) -> None:
    for run in runs:
        if BotRun.objects.filter(pk=run.pk).exclude(status__in=OVER).update(status=status, exit=exit_reason,
                                                                          finished=at):
            told_status(run, status)
        if revoke:
            player_tokens.revoke_token(run.player, at)


def end_with_round(found: Round, at: datetime) -> None:
    stop(BotRun.objects.filter(player__round=found).exclude(status__in=OVER).select_related("player"),
         found.end_reason or ROUND_ENDED, at, FINISHED, revoke=False)


def claim(restarted: bool = False, launcher: Mapping | None = None) -> Claimed | None:
    at = timezone.now()
    if restarted:
        stop(BotRun.objects.filter(status=RUNNING).select_related("player"), "launcher_restarted", at)
    stop(BotRun.objects.filter(status=QUEUED, player__round__phase=Phase.ENDED.value).select_related("player"),
         ROUND_ENDED, at, FINISHED)
    for run in BotRun.objects.filter(status=QUEUED, player__round__phase=Phase.RUNNING.value).order_by("queued", "id"):
        with transaction.atomic():
            if not BotRun.objects.filter(pk=run.pk, status=QUEUED).update(status=RUNNING, claimed=at,
                                                                         launcher=dict(launcher or {})):
                continue
            player = Player.objects.select_related("round").get(pk=run.player_id)
            token = player_tokens.issue_token(player)
            log.append(player.round_id, "player.bot_run", {"side": player.side, "status": RUNNING})
        return Claimed(run=run.pk, round=player.round_id, side=player.side, step=player.step, token=token,
                       play=bot_catalog.play(player.step, player.side).shown(),
                       prompt={"side": SIDE_PROMPTS[player.side]})
    return None


def claim_within(seconds: float, restarted: bool = False, launcher: Mapping | None = None,
                 clock: Callable[[], float] = time.monotonic) -> Claimed | None:
    deadline = clock() + seconds
    while True:
        seen = queue_generation()
        claimed = claim(restarted, launcher)
        restarted = False
        left = deadline - clock()
        if claimed is not None or left <= 0:
            return claimed
        if not wait_for_queue(seen, left):
            return None


def report(run: BotRun, notes: Iterable[Mapping]) -> int:
    made = [BotNote(run=run, at=note["at"], kind=note["kind"], text=str(note["text"])[:NOTE_TEXT_MAX])
            for note in notes]
    BotNote.objects.bulk_create(made)
    return len(made)


def finish(run: BotRun, exit_reason: str, cost_usd: float | None, turns: int | None, refusals: int,
           closing: str, intents: Sequence[Mapping] = ()) -> BotRun:
    at = timezone.now()
    status = FAILED if exit_reason in FAILED_EXITS else FINISHED
    tally = {"cost_usd": cost_usd, "turns": turns, "refusals": refusals, "closing": closing[:NOTE_TEXT_MAX * 5],
             "intents": [{"row": str(line["row"]), "text": str(line["text"])[:NOTE_TEXT_MAX]}
                         for line in intents[:INTENT_LINES_MAX]]}
    if not BotRun.objects.filter(pk=run.pk).exclude(status__in=OVER).update(status=status, exit=exit_reason,
                                                                            finished=at, **tally):
        BotRun.objects.filter(pk=run.pk, exit__in=ROUND_END_EXITS, cost_usd=None, turns=None).update(**tally)
    player_tokens.revoke_token(run.player, at)
    run.refresh_from_db()
    told_status(run, run.status)
    return run


def notes_of(found: Round) -> list[BotNote]:
    return list(BotNote.objects.filter(run__player__round=found).select_related("run__player").order_by("at", "id"))
