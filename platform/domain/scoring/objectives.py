from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from domain.types import CaseRecord, ObjectiveRecord

CLOCK_SKEW = timedelta(milliseconds=100)
CHECK_SLACK = 2 * CLOCK_SKEW
NO_SLACK = timedelta(0)


@dataclass(frozen=True)
class Attempt:
    case_id: str
    marker: str | None
    started_at: datetime
    ended_at: datetime
    malicious: bool | None
    refused: bool = False


@dataclass(frozen=True)
class Breach:
    key: str
    name: str
    attributed_marker: str | None
    penalty: bool = False
    first_action_at: datetime | None = None


def attempts(cases: Sequence[CaseRecord]) -> tuple[Attempt, ...]:
    return tuple(Attempt(case_id=case.case_id, marker=case.marker, started_at=case.started_at, ended_at=case.ended_at,
                         malicious=case.malicious, refused=case.refused) for case in cases)


def before_loss(achieved_at: datetime, candidates: Sequence[Attempt], slack: timedelta = CLOCK_SKEW,
                taken_by: str | None = None) -> tuple[Attempt, ...]:
    return tuple(sorted((attempt for attempt in candidates if attempt.malicious is not False and (
        attempt.started_at <= achieved_at + slack or (taken_by is not None and attempt.marker == taken_by))),
        key=lambda attempt: attempt.started_at))


def attack_actions(objective: ObjectiveRecord, candidates: Sequence[Attempt]) -> tuple[Attempt, ...]:
    if objective.by_loot:
        return before_loss(objective.achieved_at, candidates, NO_SLACK, objective.timed_marker)
    return before_loss(objective.achieved_at, candidates, CHECK_SLACK)


def attribute(achieved_at: datetime, candidates: Sequence[Attempt], aimed: Collection[str] = ()) -> Attempt | None:
    inside = before_loss(achieved_at, candidates, NO_SLACK)
    own = [attempt for attempt in inside if attempt.malicious and attempt.case_id in aimed]
    chosen = own or inside
    return chosen[-1] if chosen else None


def attributed_marker(objective: ObjectiveRecord, inside: Sequence[Attempt]) -> str | None:
    if objective.timed_marker and any(attempt.marker == objective.timed_marker for attempt in inside):
        return objective.timed_marker
    brought = [attempt for attempt in inside if not (objective.by_loot and attempt.refused)]
    under_way = [] if objective.by_loot else [
        attempt for attempt in brought if attempt.started_at <= objective.achieved_at <= attempt.ended_at + CHECK_SLACK]
    named = under_way or brought
    return named[-1].marker if named else None


def breaches(objectives: Sequence[ObjectiveRecord], candidates: Sequence[Attempt]) -> tuple[Breach, ...]:
    found = []
    for objective in objectives:
        if objective.achieved_at is None:
            continue
        if objective.penalty:
            found.append(Breach(key=objective.key, name=objective.name, attributed_marker=None, penalty=True))
            continue
        inside = attack_actions(objective, candidates)
        found.append(
            Breach(
                key=objective.key,
                name=objective.name,
                attributed_marker=attributed_marker(objective, inside),
                first_action_at=inside[0].started_at if inside else None,
            )
        )
    return tuple(found)

