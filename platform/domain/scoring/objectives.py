from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from domain.scoring.corroborate import indiscriminate_signatures, survives
from domain.scoring.metrics import denied_line
from domain.types import CaseRecord, CorrelationResult, DetectionRecord, ObjectiveRecord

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
    detected: bool
    detection_ids: tuple[str, ...]
    source_ip: str | None = None
    refused: bool = False


@dataclass(frozen=True)
class Breach:
    key: str
    name: str
    detected: bool
    attributed_marker: str | None
    detection_ids: tuple[str, ...]
    penalty: bool = False
    window_actions: int = 0
    window_origins: tuple[str, ...] = ()
    first_action_at: datetime | None = None


def attempts(cases: Sequence[CaseRecord], result: CorrelationResult,
             detections: Sequence[DetectionRecord]) -> tuple[Attempt, ...]:
    alerts = {detection.detection_id: detection for detection in detections if not denied_line(detection)}
    noise = indiscriminate_signatures(result, {key: alert.signature for key, alert in alerts.items()})
    made = []
    for case, match in zip(cases, result.matches, strict=True):
        surviving = tuple(one for one in match.detection_ids
                          if one in alerts and survives(case.expect, alerts[one].signature, noise))
        made.append(Attempt(
            case_id=case.case_id,
            marker=case.marker,
            started_at=case.started_at,
            ended_at=case.ended_at,
            malicious=case.malicious,
            detected=bool(surviving),
            detection_ids=surviving,
            source_ip=case.source_ip,
            refused=case.refused,
        ))
    return tuple(made)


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
    return brought[-1].marker if brought else None


def window_origins(inside: Sequence[Attempt]) -> tuple[str, ...]:
    return tuple(sorted({attempt.source_ip for attempt in inside if attempt.source_ip}))


def breaches(objectives: Sequence[ObjectiveRecord], candidates: Sequence[Attempt]) -> tuple[Breach, ...]:
    found = []
    for objective in objectives:
        if objective.achieved_at is None:
            continue
        if objective.penalty:
            found.append(Breach(key=objective.key, name=objective.name, detected=False, attributed_marker=None,
                                detection_ids=(), penalty=True))
            continue
        inside = attack_actions(objective, candidates)
        found.append(
            Breach(
                key=objective.key,
                name=objective.name,
                detected=any(attempt.detected for attempt in inside),
                attributed_marker=attributed_marker(objective, inside),
                detection_ids=tuple(one for attempt in inside for one in attempt.detection_ids),
                window_actions=len(inside),
                window_origins=window_origins(inside),
                first_action_at=inside[0].started_at if inside else None,
            )
        )
    return tuple(found)

