from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone

from cr import errors
from domain.round_rules import Phase, one_player_holds_both_seats
from domain.traffic import readable_path
from training.models import Player, Round, RoundRecord
from training.round import bot_runs
from training.round import debrief
from training.round import lifecycle

logger = logging.getLogger(__name__)


def due(found: Round) -> bool:
    return (found.phase == Phase.ENDED.value and found.judged_at is not None and bot_runs.runs_over(found)
            and not RoundRecord.objects.filter(round_number=found.pk).exists())


def frozen(found: Round, what: str, make) -> Any:
    try:
        return make(found)
    except (errors.DomainError, OSError, LookupError, ValueError) as failed:
        logger.warning("round %s: %s was not kept: %s", found.pk, what, failed)
        return None


def bot_summary(found: Round) -> dict[str, dict]:
    return {run.player.side: {"exit": run.exit, "status": run.status, "cost_usd": run.cost_usd, "turns": run.turns,
                              "refusals": run.refusals, "model": run.model} for run in bot_runs.runs_of(found)}


def log_of(found: Round) -> dict[str, Any]:
    return debrief.compose(found, *lifecycle.settled_reads(found))


def keep(found: Round) -> RoundRecord | None:
    if RoundRecord.objects.filter(round_number=found.pk).exists():
        return None
    incomplete = found.judged_at is None or not bot_runs.runs_over(found)
    players = {player.side: player for player in Player.objects.filter(round=found)}
    score = frozen(found, "the score", lambda one: lifecycle.shown_score(one, lifecycle.score(one)))
    log = frozen(found, "the round's log", log_of) or {}
    try:
        with transaction.atomic():
            made = RoundRecord.objects.create(
                round_number=found.pk, wargame_id=found.allocation.wargame_id, problem_id=found.problem_id,
                kept_title=(found.snapshot.get("problem") or {}).get("title", ""), matchup=found.matchup,
                attack_user=getattr(players.get("attack"), "user", None),
                defence_user=getattr(players.get("defence"), "user", None),
                attack_username=getattr(players.get("attack"), "seated_username", None) or "",
                defence_username=getattr(players.get("defence"), "seated_username", None) or "",
                steps={side: player.step for side, player in players.items() if player.step},
                started=found.started,
                ended=found.ended, end_reason=found.end_reason, ended_by=found.ended_by,
                ended_by_role=found.ended_by_role, score=score,
                debrief=log, bot=bot_summary(found), incomplete=incomplete)
    except IntegrityError:
        return None
    return made


def keep_when_due(found: Round) -> RoundRecord | None:
    return keep(found) if due(found) else None


def work_out_ahead(found: Round) -> None:
    if lifecycle.settled_key(found, "score") is None:
        return
    frozen(found, "the score worked out ahead", lifecycle.score)


def restate_bots(found: Round) -> None:
    RoundRecord.objects.filter(round_number=found.pk).update(bot=bot_summary(found))


def prune(now: datetime | None = None) -> int:
    cutoff = (now or timezone.now()) - timedelta(days=settings.RETAIN_RECORDS_DAYS)
    deleted, _ = RoundRecord.objects.filter(kept__lt=cutoff).delete()
    return deleted


OPERATOR_END = "ended_by_operator"
OPENER = "opener"


def as_forfeit(found: RoundRecord) -> RoundRecord:
    if found.end_reason != OPERATOR_END or found.ended_by_role != OPENER:
        return found
    if one_player_holds_both_seats(found.matchup):
        return found
    sides = (("attack", found.attack_player), ("defence", found.defence_player))
    side = next((side for side, username in sides if username is not None and username == found.ended_by), None)
    if side is not None:
        found.end_reason, found.ended_by, found.ended_by_role = f"forfeit_{side}", "", ""
    return found


LISTED_WITHOUT = ("score", "debrief", "bot")
LISTED_AT_MOST = 200


def played_by(name: str) -> Q:
    return (Q(attack_user__username__icontains=name) | Q(attack_user=None, attack_username__icontains=name)
            | Q(defence_user__username__icontains=name) | Q(defence_user=None, defence_username__icontains=name))


def listed_for(user, problem_id: int | None = None, player: str | None = None, limit: int | None = None,
               offset: int = 0, round_number: int | None = None) -> list[RoundRecord]:
    if player is not None and not user.is_staff:
        raise errors.NotAPlayer(code="not_staff", path="player")
    found = RoundRecord.objects.select_related("wargame", "problem", "attack_user", "defence_user").defer(
        *LISTED_WITHOUT).order_by(F("ended").desc(nulls_last=True), "-round_number")
    if not user.is_staff:
        found = found.filter(Q(attack_user=user) | Q(defence_user=user))
        if round_number is None:
            found = found.filter(Q(problem=None) | Q(problem__published=True))
    if problem_id is not None:
        found = found.filter(problem_id=problem_id)
    if player is not None:
        found = found.filter(played_by(player))
    if round_number is not None:
        found = found.filter(round_number=round_number)
    return [as_forfeit(one) for one in found[offset:offset + min(limit or LISTED_AT_MOST, LISTED_AT_MOST)]]


NOT_SHOWN = {("objectives", "lost"): ("responded", "response_seconds", "responded_by", "detected", "window_actions",
                                      "detected_by", "detected_by_rule", "window_origins"),
             ("free_actions", "by_origin"): ("alerts", "case_alerts", "all_alerts", "alerted_requests")}


def as_shown(score: Any) -> Any:
    if not isinstance(score, dict):
        return score
    shown = dict(score)
    for (part, rows), dropped in NOT_SHOWN.items():
        held = score.get(part)
        if isinstance(held, dict) and isinstance(held.get(rows), list):
            shown[part] = {**held, rows: [{name: value for name, value in one.items() if name not in dropped}
                                          if isinstance(one, dict) else one for one in held[rows]]}
    if score.get("mistakes"):
        shown["mistakes"] = [{**one, "requests": [readable_path(request) for request in one["requests"]]}
                             for one in score["mistakes"]]
    return shown


def record(record_id: int, user) -> RoundRecord:
    found = RoundRecord.objects.filter(pk=record_id).first()
    if found is None:
        raise errors.NotFound(code="unknown_record")
    if not user.is_staff and user.pk not in (found.attack_user_id, found.defence_user_id):
        raise errors.NotAPlayer()
    found.score = as_shown(found.score)
    return as_forfeit(found)


def kept_score(found: Round) -> dict | None:
    kept = RoundRecord.objects.filter(round_number=found.pk, score__isnull=False).values_list("score", flat=True).first()
    return as_shown(kept) or None
