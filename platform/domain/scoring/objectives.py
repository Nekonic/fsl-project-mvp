from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from domain.scoring.corroborate import indiscriminate_signatures, survives
from domain.scoring.metrics import denied_line, modsecurity_refused, refused_live
from domain.types import (
    RESPONSE_ORIGIN,
    RESPONSE_REFUSED,
    RESPONSE_VERSION,
    SPENT_BY_DENY,
    CaseRecord,
    CorrelationResult,
    DetectionRecord,
    ObjectiveRecord,
    ResponseRecord,
)

SHORTEST_RESPONSE_SECONDS = 1
CLOCK_SKEW = timedelta(milliseconds=100)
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
    refused_at: datetime | None = None


@dataclass(frozen=True)
class Breach:
    key: str
    name: str
    detected: bool
    responded: bool
    response_seconds: int | None
    attributed_marker: str | None
    detection_ids: tuple[str, ...]
    penalty: bool = False
    window_actions: int = 0
    window_origins: tuple[str, ...] = ()
    response: ResponseRecord | None = None
    first_action_at: datetime | None = None


def attempts(cases: Sequence[CaseRecord], result: CorrelationResult,
             detections: Sequence[DetectionRecord]) -> tuple[Attempt, ...]:
    alerts = {detection.detection_id: detection for detection in detections if not denied_line(detection)}
    noise = indiscriminate_signatures(result, {key: alert.signature for key, alert in alerts.items()})
    refusals = {detection.detection_id: detection for detection in detections if modsecurity_refused(detection)}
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
            refused_at=refused_live(case.sent, [refusals[one] for one in match.detection_ids if one in refusals]),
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
    return before_loss(objective.achieved_at, candidates)


def attribute(achieved_at: datetime, candidates: Sequence[Attempt]) -> Attempt | None:
    inside = before_loss(achieved_at, candidates, NO_SLACK)
    return inside[-1] if inside else None


def attributed_marker(objective: ObjectiveRecord, inside: Sequence[Attempt]) -> str | None:
    if objective.timed_marker and any(attempt.marker == objective.timed_marker for attempt in inside):
        return objective.timed_marker
    brought = [attempt for attempt in inside if not (objective.by_loot and attempt.refused)]
    return brought[-1].marker if brought else None


def a_deny(response: ResponseRecord) -> bool:
    return response.kind == RESPONSE_ORIGIN and response.by == SPENT_BY_DENY


def refusals_of(inside: Sequence[Attempt]) -> list[ResponseRecord]:
    return [ResponseRecord(at=attempt.refused_at, kind=RESPONSE_REFUSED, source_ip=attempt.source_ip)
            for attempt in inside if attempt.refused_at is not None]


def first_response(achieved_at: datetime, inside: Sequence[Attempt],
                   responses: Sequence[ResponseRecord]) -> ResponseRecord | None:
    origins = {attempt.source_ip for attempt in inside if attempt.source_ip}
    denied = [response for response in responses if a_deny(response) and response.source_ip in origins]
    return min((response for response in denied + refusals_of(inside) if response.at < achieved_at),
               key=lambda response: response.at, default=None)


def window_origins(inside: Sequence[Attempt]) -> tuple[str, ...]:
    return tuple(sorted({attempt.source_ip for attempt in inside if attempt.source_ip}))


def deny_of(spend: ResponseRecord, responses: Sequence[ResponseRecord]) -> ResponseRecord | None:
    setting = [response for response in responses if response.kind == RESPONSE_VERSION
               and spend.source_ip in response.denies and response.at <= spend.at + CLOCK_SKEW]
    return max(setting, key=lambda response: response.at, default=None)


def seconds_to_answer(inside: Sequence[Attempt], answered: ResponseRecord | None) -> int | None:
    if answered is None or not inside:
        return None
    return max(SHORTEST_RESPONSE_SECONDS, math.ceil((answered.at - inside[0].started_at).total_seconds()))


def breaches(objectives: Sequence[ObjectiveRecord], candidates: Sequence[Attempt],
             responses: Sequence[ResponseRecord] = ()) -> tuple[Breach, ...]:
    found = []
    for objective in objectives:
        if objective.achieved_at is None:
            continue
        if objective.penalty:
            found.append(Breach(key=objective.key, name=objective.name, detected=False, responded=False,
                                response_seconds=None, attributed_marker=None, detection_ids=(), penalty=True))
            continue
        inside = attack_actions(objective, candidates)
        answered = first_response(objective.achieved_at, inside, responses)
        found.append(
            Breach(
                key=objective.key,
                name=objective.name,
                detected=any(attempt.detected for attempt in inside),
                responded=answered is not None,
                response_seconds=seconds_to_answer(inside, answered),
                attributed_marker=attributed_marker(objective, inside),
                detection_ids=tuple(one for attempt in inside for one in attempt.detection_ids),
                window_actions=len(inside),
                window_origins=window_origins(inside),
                response=answered,
                first_action_at=inside[0].started_at if inside else None,
            )
        )
    return tuple(found)

