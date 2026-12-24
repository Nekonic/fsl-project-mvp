from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from django.db import transaction
from django.utils import timezone

from cr import errors
from domain.scoring.fall import BY_CHECK, Answer, answered_until, fall_of
from domain.scoring.objectives import CLOCK_SKEW, Attempt, attribute
from domain.types import ActionRecord
from scoring import effect, loot
from sandbox.stack_plan import JUDGED_ROLE
from scoring import baseline as baselines
from scoring.baseline import Reach, declared, tiers
from scoring.models import ObjectiveLoss
from telemetry import events as log
from training.models import Round

LOOT_FORMAT = "format"
LOOT_NOT_ACCOUNTS = "not_accounts"

KEPT, LOST = "kept", "lost"
LOST_KIND = "objective.lost"


@dataclass(frozen=True)
class ObjectiveState:
    key: str
    name: str
    state: str
    penalty: bool = False


@dataclass(frozen=True)
class Fallen:
    key: str
    name: str


@dataclass(frozen=True)
class LootVerdict:
    fell: tuple[Fallen, ...]
    matched: int = 0
    refused: str | None = None
    blank: int = 0
    blank_usernames: int = 0
    rows: tuple[loot.CheckedRow, ...] = ()

    @property
    def lost(self) -> bool:
        return bool(self.fell)

    @property
    def objective(self) -> Fallen | None:
        return self.fell[0] if self.fell else None


def attempt_of(action: ActionRecord) -> Attempt:
    return Attempt(case_id=action.case_id or action.action_id, marker=action.marker, started_at=action.started_at,
                   ended_at=action.ended_at, malicious=action.malicious)


def answered(actions: Iterable[ActionRecord], at: datetime, running: Collection[str] = ()) -> list[Attempt]:
    kept = []
    for action in actions:
        until = answered_until(action, at, action.action_id in running)
        if until is not None:
            kept.append(replace(attempt_of(action), ended_at=until))
    return kept


EVIDENCE_KEPT = 4000


def lose(found: Round, fired: Iterable[Mapping[str, Any]], at: datetime, earliest: datetime | None,
         latest: datetime | None, marker: str | None, evidence: str = "", timed_by: str = BY_CHECK,
         timed_marker: str | None = None, submitted_at: datetime | None = None,
         answers: Sequence[Answer] = ()) -> tuple[Fallen, ...]:
    fell = []
    with transaction.atomic():
        for tier in fired:
            _, created = ObjectiveLoss.objects.get_or_create(round=found, key=tier["key"], defaults={
                "name": tier["name"], "achieved_at": at, "earliest": earliest, "latest": latest,
                "attributed_marker": marker, "evidence": evidence[:EVIDENCE_KEPT], "timed_by": timed_by,
                "timed_marker": timed_marker, "submitted_at": submitted_at,
                "answers": [answer_kept(answer) for answer in answers]})
            if created:
                log.append(found.pk, LOST_KIND,
                           {"key": tier["key"], "name": tier["name"], "attributed_marker": marker, "penalty": False})
                fell.append(Fallen(key=tier["key"], name=tier["name"]))
    return tuple(fell)


def penalise_kept(found: Round, at: datetime) -> tuple[Fallen, ...]:
    fell = []
    with transaction.atomic():
        for tier in declared(found):
            _, created = ObjectiveLoss.objects.get_or_create(round=found, key=tier["key"], defaults={
                "name": tier["name"], "achieved_at": at, "penalty": True})
            if created:
                log.append(found.pk, LOST_KIND, {"key": tier["key"], "name": tier["name"],
                                                        "attributed_marker": None, "penalty": True})
                fell.append(Fallen(key=tier["key"], name=tier["name"]))
    return tuple(fell)


def held_in(found: Round, text: str) -> list[str]:
    return baselines.held_in(found, text)


def takes_loot(found: Round) -> bool:
    return baselines.takes_loot(found)


def loot_keys(found: Round) -> frozenset[str]:
    return frozenset(tier["key"] for tier in declared(found) if baselines.by_loot(found, tier))


def aimed_at(tier: Mapping[str, Any]) -> frozenset[str]:
    return frozenset(str(case) for case in tier.get("cases") or ())


def takes_with(tier: Mapping[str, Any], truth: Mapping[str, str]):
    def takes(held: frozenset[str]) -> bool:
        return bool(loot.tiers_fired({"tiers": [dict(tier)]}, set(held), dict(truth))[0])
    return takes


def answer_kept(answer: Answer) -> dict[str, Any]:
    return {"marker": answer.marker, "ended_at": answer.ended_at.isoformat(), "holds": sorted(answer.holds),
            "going": answer.going}


def answers_of(objective: ObjectiveLoss) -> list[Answer]:
    return [Answer(one.get("marker"), datetime.fromisoformat(one["ended_at"]), frozenset(one.get("holds") or ()),
                   bool(one.get("going"))) for one in objective.answers or ()]


def bearing(answers: Sequence[Answer], matched: frozenset[str], at: datetime) -> list[Answer]:
    return [replace(answer, holds=answer.holds & matched) for answer in answers
            if answer.ended_at <= at and answer.holds & matched]


def lose_by_loot(found: Round, fired: Sequence[Mapping[str, Any]], matched: frozenset[str], truth: Mapping[str, str],
                 answers: Callable[[], Sequence[Answer]], at: datetime, candidates: Sequence[Attempt],
                 submitted_at: datetime | None) -> tuple[Fallen, ...]:
    fresh = [tier for tier in fired if not ObjectiveLoss.objects.filter(round=found, key=tier["key"]).exists()]
    kept = bearing(answers(), matched, at) if fresh else []
    fell: list[Fallen] = []
    with transaction.atomic():
        for tier in fresh:
            credited = attribute(at, candidates, aimed_at(tier))
            fall = fall_of(takes_with(tier, truth), matched, kept, at, credited)
            fell += lose(found, [tier], fall.at, None, None, credited.marker if credited else None,
                         timed_by=fall.by, timed_marker=fall.marker, submitted_at=submitted_at,
                         answers=kept)
    return tuple(fell)


def submit_loot(found: Round, value: Any, actions: Sequence[ActionRecord] = (),
                at: datetime | None = None, answers: Callable[[], Sequence[Answer]] = tuple) -> LootVerdict:
    if not takes_loot(found):
        raise errors.Conflict(code="loot_not_taken")
    loot.refuse_oversized(value)
    truth = baselines.values_of(found)
    if not isinstance(truth, dict) or not truth:
        raise errors.Conflict(code="round_not_started")
    value = loot.flag_read(value, truth)
    if not loot.canonicalize(value):
        reason = LOOT_NOT_ACCOUNTS if loot.names_no_accounts(value) else LOOT_FORMAT
        log.append(found.pk, "loot.refused", {"reason": reason, "matched": 0}, player_side="attack")
        raise errors.Invalid(code=f"loot_{reason}", path="value")
    at = at or timezone.now()
    rows = loot.checked_rows(value, truth)
    blank, nameless = loot.blanks(rows)
    if blank or nameless:
        reason = "blank_hashes" if blank else "blank_usernames"
        log.append(found.pk, "loot.refused", {"reason": reason, "matched": 0}, player_side="attack")
        return LootVerdict(fell=(), refused=reason, blank=blank, blank_usernames=nameless,
                           rows=tuple(loot.unjudged(rows)))
    matched = {row.username for row in rows if row.verdict == loot.ROW_MATCHED}
    fired, _ = loot.tiers_fired(tiers(found), matched, truth)
    fell = lose_by_loot(found, fired, frozenset(matched), truth, answers, at, answered(actions, at), at)
    if fell:
        return LootVerdict(fell=fell, matched=len(matched), rows=tuple(rows))
    reason = "already_lost" if matched else "no_match"
    wrong = [row.username for row in rows if row.verdict == loot.ROW_WRONG] if reason == "no_match" else []
    log.append(found.pk, "loot.refused", {"reason": reason, "matched": len(matched), **({"wrong": wrong} if wrong else {})},
               player_side="attack")
    return LootVerdict(fell=fell, matched=len(matched), refused=reason, rows=tuple(rows))


def lose_by_answers(found: Round, at: datetime, actions: Callable[[], Sequence[ActionRecord]],
                    answers: Callable[[], Sequence[Answer]]) -> tuple[Fallen, ...]:
    truth = baselines.values_of(found)
    if not isinstance(truth, dict) or not truth or not loot_keys(found) - set(losses(found)):
        return ()
    kept = answers()
    held = frozenset().union(*(answer.holds for answer in kept))
    if not held:
        return ()
    fired, _ = loot.tiers_fired(tiers(found), set(held), truth)
    return lose_by_loot(found, fired, held, truth, lambda: kept, at, answered(actions(), at), None)


def window_of(at: datetime, actions: Sequence[ActionRecord]) -> tuple[ActionRecord, ...]:
    return tuple(sorted((action for action in actions if action.malicious is not False
                         and action.started_at - CLOCK_SKEW <= at <= action.ended_at + CLOCK_SKEW),
                        key=lambda action: action.started_at))


def lose_in_window(found: Round, tier: Mapping[str, Any], at: datetime, actions: Sequence[ActionRecord],
                   evidence: str = "") -> tuple[Fallen, ...]:
    window = window_of(at, actions)
    if not window:
        return lose(found, [tier], at, None, None, None, evidence)
    return lose(found, [tier], at, window[0].started_at - CLOCK_SKEW,
                max(action.ended_at for action in window) + CLOCK_SKEW, window[-1].marker, evidence)


def end_as_stored(found: Round) -> datetime | None:
    stored = Round.objects.only("ended", "ends_at").get(pk=found.pk)
    return stored.ended or stored.ends_at


def in_the_round(found: Round, at: datetime, now: datetime, end: datetime | None) -> datetime | None:
    if found.ends_at and at > found.ends_at + CLOCK_SKEW:
        return None
    last = min(end, now) if end else now
    return max(found.started, min(at, last))


def observe_checks(found: Round, reach: Reach, actions: Sequence[ActionRecord],
                   ends: Callable[[Round], datetime | None] = end_as_stored) -> tuple[Fallen, ...]:
    if not baselines.observes(found):
        return ()
    named = baselines.checked_names(declared(found))
    before = baselines.fallen_at_start(found)
    now = timezone.now()
    changed = effect.lost(reach(JUDGED_ROLE), named)
    end = ends(found)
    fell: list[Fallen] = []
    for one in changed:
        at = in_the_round(found, one.at, now, end)
        if one.objective in before or at is None:
            continue
        fell += lose_in_window(found, named[one.objective], at, actions, one.evidence)
    return tuple(fell)


def observe_effects(found: Round, reach: Reach, actions: Sequence[ActionRecord] = (),
                    ends: Callable[[Round], datetime | None] = end_as_stored) -> tuple[Fallen, ...]:
    if not found.baseline or found.started is None:
        return ()
    return observe_checks(found, reach, actions, ends)


def fallen_on(allocation_id: int) -> bool:
    return ObjectiveLoss.objects.filter(round__allocation_id=allocation_id).exists()


def losses(found: Round) -> dict[str, ObjectiveLoss]:
    return {objective.key: objective for objective in ObjectiveLoss.objects.filter(round=found)}


def objectives(found: Round) -> tuple[ObjectiveState, ...]:
    lost = losses(found)
    return tuple(ObjectiveState(key=tier["key"], name=tier["name"], state=LOST if tier["key"] in lost else KEPT,
                                penalty=tier["key"] in lost and lost[tier["key"]].penalty)
                 for tier in declared(found))
