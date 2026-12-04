from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from domain.scoring.corroborate import corroborated, indiscriminate_signatures
from domain.types import (
    RESPONSE_ORIGIN,
    RESPONSE_VERSION,
    CaseRecord,
    CorrelationResult,
    DetectionRecord,
    ObjectiveRecord,
    ResponseRecord,
)

SHORTEST_RESPONSE_SECONDS = 1
NO_ACTIONS = "no_actions"
ORIGIN_SPENT_AFTER_LOSS = "origin_spent_after_loss"
OTHER_ORIGIN_SPENT = "other_origin_spent"
VERSION_BEFORE_ALERT = "version_before_alert"
VERSION_BEFORE_ATTACK = "version_before_attack"
VERSION_DID_NOT_REFUSE = "version_did_not_refuse"
VERSION_DENY_NOT_MET = "version_deny_not_met"
VERSION_NOT_REPLAYED = "version_not_replayed"
VERSION_AFTER_LOSS = "version_after_loss"
MISSED_REASONS = (NO_ACTIONS, ORIGIN_SPENT_AFTER_LOSS, OTHER_ORIGIN_SPENT, VERSION_BEFORE_ALERT, VERSION_BEFORE_ATTACK,
                  VERSION_DID_NOT_REFUSE, VERSION_DENY_NOT_MET, VERSION_NOT_REPLAYED, VERSION_AFTER_LOSS)
CLOCK_SKEW = timedelta(milliseconds=100)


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
    first_alert_at: datetime | None = None


@dataclass(frozen=True)
class Missed:
    why: str
    at: datetime | None = None
    ip: str | None = None
    version: int | None = None
    by: str | None = None
    refused_attack: bool | None = None
    attacks: int | None = None
    attacks_refused: int | None = None
    version_at: datetime | None = None


@dataclass(frozen=True)
class Breach:
    key: str
    name: str
    category: str
    difficulty: int
    detected: bool
    responded: bool
    response_seconds: int | None
    attributed_marker: str | None
    detection_ids: tuple[str, ...]
    penalty: bool = False
    window_actions: int = 0
    window_origins: tuple[str, ...] = ()
    missed: tuple[Missed, ...] = ()
    response: ResponseRecord | None = None
    first_action_at: datetime | None = None


@dataclass(frozen=True)
class Scoreboard:
    objectives: int
    difficulty_total: int
    detected: int
    responded: int
    coverage: float | None
    damage: int


def attempts(cases: Sequence[CaseRecord], result: CorrelationResult,
             detections: Sequence[DetectionRecord]) -> tuple[Attempt, ...]:
    signatures = {detection.detection_id: detection.signature for detection in detections}
    stamps = {detection.detection_id: detection.timestamp for detection in detections}
    noise = indiscriminate_signatures(result, signatures)
    made = []
    for case, match in zip(cases, result.matches, strict=True):
        shown = [signatures[one] for one in match.detection_ids if one in signatures]
        detected = match.detected and corroborated(case.expect, shown, noise) is not False
        surviving = tuple(one for one in match.detection_ids
                          if one in signatures and corroborated(case.expect, [signatures[one]], noise) is not False)
        made.append(Attempt(
            case_id=case.case_id,
            marker=case.marker,
            started_at=case.started_at,
            ended_at=case.ended_at,
            malicious=case.malicious,
            detected=detected,
            detection_ids=surviving if detected else (),
            source_ip=case.source_ip,
            first_alert_at=min((stamps[one] for one in match.detection_ids if one in stamps), default=None)
            if detected else None,
        ))
    return tuple(made)


def in_window(candidates: Sequence[Attempt], earliest: datetime, latest: datetime) -> tuple[Attempt, ...]:
    return tuple(sorted(
        (attempt for attempt in candidates
         if attempt.malicious is not False and attempt.started_at <= latest and earliest <= attempt.ended_at),
        key=lambda attempt: attempt.started_at))


def before_loss(achieved_at: datetime, candidates: Sequence[Attempt]) -> tuple[Attempt, ...]:
    return tuple(attempt for attempt in candidates
                 if attempt.malicious is not False and attempt.started_at <= achieved_at + CLOCK_SKEW)


def attacking_origins(before: Sequence[Attempt]) -> set[str | None]:
    attacked = {attempt.source_ip for attempt in before if attempt.detected or attempt.malicious}
    return attacked or {attempt.source_ip for attempt in before}


def by_origin(achieved_at: datetime, candidates: Sequence[Attempt]) -> tuple[Attempt, ...]:
    before = before_loss(achieved_at, candidates)
    origins = attacking_origins(before)
    return tuple(sorted((attempt for attempt in before if attempt.source_ip in origins),
                        key=lambda attempt: attempt.started_at))


def overlapping(at: datetime, candidates: Sequence[Attempt]) -> tuple[Attempt, ...]:
    return in_window(candidates, at - CLOCK_SKEW, at + CLOCK_SKEW)


def its_own(objective: ObjectiveRecord, objectives: Sequence[ObjectiveRecord],
            candidates: Sequence[Attempt]) -> tuple[Attempt, ...]:
    others = {case for other in objectives if other.key != objective.key for case in other.cases} - set(objective.cases)
    return tuple(attempt for attempt in candidates if attempt.case_id not in others)


def same_attack_before(objective: ObjectiveRecord, candidates: Sequence[Attempt]) -> tuple[Attempt, ...]:
    return tuple(attempt for attempt in before_loss(objective.achieved_at, candidates)
                 if attempt.case_id in objective.cases)


def attack_actions(objective: ObjectiveRecord, candidates: Sequence[Attempt]) -> tuple[Attempt, ...]:
    if objective.by_loot:
        return by_origin(objective.achieved_at, candidates)
    if objective.earliest is not None and objective.latest is not None:
        span = in_window(candidates, objective.earliest, objective.latest)
    else:
        span = overlapping(objective.achieved_at, candidates)
        if not span:
            return by_origin(objective.achieved_at, candidates)
    joined = dict.fromkeys(span + same_attack_before(objective, candidates))
    return tuple(sorted(joined, key=lambda attempt: attempt.started_at))


def attribute(
    achieved_at: datetime,
    candidates: Sequence[Attempt],
    earliest: datetime | None = None,
    latest: datetime | None = None,
) -> Attempt | None:
    inside = in_window(candidates, earliest, latest) if earliest and latest else by_origin(achieved_at, candidates)
    return inside[-1] if inside else None


def first_alert(inside: Sequence[Attempt]) -> datetime | None:
    return min((attempt.first_alert_at for attempt in inside if attempt.first_alert_at), default=None)


def attack_markers(inside: Sequence[Attempt], replayed: frozenset[str]) -> set[str]:
    alerted = {attempt.marker for attempt in inside if attempt.detected and attempt.marker in replayed}
    if alerted:
        return alerted
    return {attempt.marker for attempt in inside if attempt.malicious and attempt.marker in replayed}


def the_attack(inside: Sequence[Attempt]) -> set[str]:
    alerted = {attempt.marker for attempt in inside if attempt.detected and attempt.marker}
    return alerted or {attempt.marker for attempt in inside if attempt.malicious and attempt.marker}


def refused_the_attack(response: ResponseRecord, inside: Sequence[Attempt]) -> bool:
    needed = attack_markers(inside, response.replayed)
    if needed:
        return needed <= response.refused
    return any(attempt.marker in response.refused for attempt in inside if attempt.marker)


def first_response(achieved_at: datetime, inside: Sequence[Attempt],
                   responses: Sequence[ResponseRecord]) -> ResponseRecord | None:
    if not inside:
        return None
    origins = {attempt.source_ip for attempt in inside if attempt.source_ip}
    after = first_alert(inside) or inside[0].started_at
    taken = [response for response in responses if response.at < achieved_at and (
        (response.kind == RESPONSE_ORIGIN and response.source_ip in origins)
        or (response.kind == RESPONSE_VERSION and after <= response.at and refused_the_attack(response, inside)))]
    return min(taken, key=lambda response: response.at, default=None)


def window_origins(inside: Sequence[Attempt]) -> tuple[str, ...]:
    return tuple(sorted({attempt.source_ip for attempt in inside if attempt.source_ip}))


def missed_version(response: ResponseRecord, achieved_at: datetime, after: datetime,
                   inside: Sequence[Attempt]) -> str | None:
    if response.at >= achieved_at:
        return VERSION_AFTER_LOSS
    if response.at < inside[0].started_at:
        return VERSION_BEFORE_ATTACK
    refused = refused_the_attack(response, inside)
    if response.at < after and refused:
        return VERSION_BEFORE_ALERT
    if refused:
        return None
    if response.denies & {attempt.source_ip for attempt in inside}:
        return VERSION_DENY_NOT_MET
    attack = the_attack(inside)
    return VERSION_NOT_REPLAYED if attack and not attack & response.replayed else VERSION_DID_NOT_REFUSE


def missed_origin(response: ResponseRecord, achieved_at: datetime, origins: set[str | None]) -> str | None:
    if response.source_ip in origins:
        return ORIGIN_SPENT_AFTER_LOSS if response.at >= achieved_at else None
    return OTHER_ORIGIN_SPENT if response.at < achieved_at else None


def attacks_passed(response: ResponseRecord, inside: Sequence[Attempt]) -> dict[str, int]:
    needed = attack_markers(inside, response.replayed)
    return {"attacks": len(needed), "attacks_refused": len(needed & response.refused)}


def missed_responses(achieved_at: datetime, inside: Sequence[Attempt],
                     responses: Sequence[ResponseRecord], answered_at: datetime | None = None) -> tuple[Missed, ...]:
    if not inside:
        return (Missed(NO_ACTIONS),)
    origins = {attempt.source_ip for attempt in inside if attempt.source_ip}
    after = first_alert(inside) or inside[0].started_at
    found: list[Missed] = []
    for response in sorted(responses, key=lambda one: one.at):
        if answered_at is not None and response.at >= answered_at:
            break
        if response.kind == RESPONSE_ORIGIN:
            why = missed_origin(response, achieved_at, origins)
        elif response.kind == RESPONSE_VERSION:
            why = missed_version(response, achieved_at, after, inside)
        else:
            why = None
        if why is None or (why == ORIGIN_SPENT_AFTER_LOSS and any(one.why == why for one in found)):
            continue
        spent = response.kind == RESPONSE_ORIGIN
        deny = deny_of(response, responses) if spent else None
        found.append(Missed(why, response.at, response.source_ip if spent else None,
                            (deny.version if deny else None) if spent else response.version,
                            response.by if spent else None,
                            refused_the_attack(response, inside) if why == VERSION_BEFORE_ATTACK else None,
                            **({} if spent else attacks_passed(response, inside)),
                            version_at=deny.at if deny else None))
    return one_line_per_deny(found, responses)


def deny_of(spend: ResponseRecord, responses: Sequence[ResponseRecord]) -> ResponseRecord | None:
    setting = [response for response in responses if response.kind == RESPONSE_VERSION
               and spend.source_ip in response.denies and response.at <= spend.at + CLOCK_SKEW]
    return max(setting, key=lambda response: response.at, default=None)


def only_a_deny(response: ResponseRecord) -> bool:
    return response.kind == RESPONSE_VERSION and bool(response.denies) and not response.refused


def one_line_per_deny(found: list[Missed], responses: Sequence[ResponseRecord]) -> tuple[Missed, ...]:
    spent_by_version = {one.version for one in found if one.ip is not None and one.version is not None}
    folded = {response.version for response in responses if only_a_deny(response)} & spent_by_version
    return tuple(one for one in found if one.ip is not None or one.version not in folded)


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
            found.append(Breach(key=objective.key, name=objective.name, category=objective.category,
                                difficulty=objective.difficulty, detected=False, responded=False,
                                response_seconds=None, attributed_marker=None, detection_ids=(), penalty=True))
            continue
        inside = attack_actions(objective, its_own(objective, objectives, candidates))
        answered = first_response(objective.achieved_at, inside, responses)
        found.append(
            Breach(
                key=objective.key,
                name=objective.name,
                category=objective.category,
                difficulty=objective.difficulty,
                detected=any(attempt.detected for attempt in inside),
                responded=answered is not None,
                response_seconds=seconds_to_answer(inside, answered),
                attributed_marker=inside[-1].marker if inside else None,
                detection_ids=tuple(one for attempt in inside for one in attempt.detection_ids),
                window_actions=len(inside),
                window_origins=window_origins(inside),
                missed=missed_responses(objective.achieved_at, inside, responses,
                                        answered.at if answered is not None else None),
                response=answered,
                first_action_at=inside[0].started_at if inside else None,
            )
        )
    return tuple(found)


def tally(lost: Sequence[Breach]) -> Scoreboard:
    total = sum(breach.difficulty for breach in lost)
    detected_difficulty = sum(breach.difficulty for breach in lost if breach.detected)
    return Scoreboard(
        objectives=len(lost),
        difficulty_total=total,
        detected=sum(1 for breach in lost if breach.detected),
        responded=sum(1 for breach in lost if breach.responded),
        coverage=detected_difficulty / total if total else None,
        damage=total,
    )
