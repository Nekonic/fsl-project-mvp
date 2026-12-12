from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from domain.scoring.correlate import correlate
from domain.scoring.fall import BY_ACTION, BY_ANSWER, BY_SUBMISSION, capped, fall_of
from domain.scoring.metrics import OriginActivity, folded_into_page_loads, free_actions
from domain.scoring.objectives import Missed, attempts, attribute, breaches, deny_of
from domain.types import RESPONSE_ORIGIN, ActionRecord, DetectionRecord, ObjectiveRecord, ResponseRecord
from scoring.baseline import by_loot, declared, values_of
from scoring.baseline import tiers as loot_tiers
from scoring.losses import answered, answers_of, losses, takes_with
from scoring.models import ObjectiveLoss
from training.models import Round

ORIGIN_SPENT = "origin_spent"
WAF_VERSION = "waf_version"
ORIGIN_GIVEN_UP = "player"
RESPONSE_KINDS = (ORIGIN_SPENT, WAF_VERSION)
REFUSING_SPENDS = frozenset({"deny", "limit_req"})


@dataclass(frozen=True)
class LostObjective:
    key: str
    name: str
    detected: bool
    responded: bool
    response_seconds: int | None
    attributed_marker: str | None
    penalty: bool = False
    window_actions: int = 0
    detected_by: str | None = None
    detected_by_rule: str | None = None
    window_origins: tuple[str, ...] = ()
    missed: tuple[dict[str, Any], ...] = ()
    responded_by: dict[str, Any] | None = None
    first_action_at: datetime | None = None
    fell_at: datetime | None = None
    submitted_at: datetime | None = None
    timed_by: str | None = None


@dataclass(frozen=True)
class KeptObjective:
    key: str
    name: str


@dataclass(frozen=True)
class RoundScore:
    lost: tuple[LostObjective, ...]
    kept: tuple[KeptObjective, ...]
    free_actions: tuple[OriginActivity, ...]

    def shown(self) -> dict[str, Any]:
        return {
            "objectives": {"lost": [{**vars(one), "window_origins": list(one.window_origins),
                                     "missed": list(one.missed), **{name: stamp(getattr(one, name)) for name in STAMPS}}
                                    for one in self.lost], "kept": [vars(one) for one in self.kept]},
            "free_actions": {"by_origin": [{**vars(origin), "spent_at": origin.spent_at.isoformat()
                                            if origin.spent_at else None} for origin in self.free_actions]},
        }


STAMPS = ("first_action_at", "fell_at", "submitted_at")


def stamp(at: datetime | None) -> str | None:
    return at.isoformat() if at else None


def fell_at(objective: ObjectiveLoss) -> datetime | None:
    return None if objective.penalty or not objective.timed_by else objective.achieved_at


def record_of(tier: Mapping[str, Any], row: ObjectiveLoss | None, by_loot: bool) -> ObjectiveRecord:
    return ObjectiveRecord(key=tier["key"], name=tier["name"], achieved_at=row.achieved_at if row else None,
                           earliest=row.earliest if row else None, latest=row.latest if row else None,
                           by_loot=by_loot, penalty=bool(row and row.penalty),
                           cases=tuple((tier.get("rule") or {}).get("cases") or ()),
                           timed_marker=row.timed_marker if row else None)


def until(found: Round) -> datetime | None:
    return found.ended


def objective_records(found: Round) -> tuple[ObjectiveRecord, ...]:
    end = until(found)
    lost = {key: row for key, row in losses(found).items() if end is None or row.achieved_at <= end}
    return tuple(record_of(tier, lost.get(tier["key"]), by_loot(found, tier)) for tier in declared(found))


def up_to_the_end(found: Round, actions: Sequence[ActionRecord], detections: Sequence[DetectionRecord]
                  ) -> tuple[list[ActionRecord], list[DetectionRecord]]:
    end = until(found)
    return ([action for action in actions if end is None or action.started_at <= end],
            [detection for detection in detections if end is None or detection.timestamp <= end])


def first_detection(detection_ids: Sequence[str], detections: Sequence[DetectionRecord]) -> DetectionRecord | None:
    counted = set(detection_ids)
    return min((one for one in detections if one.detection_id in counted), key=lambda one: one.timestamp, default=None)


def missed_shown(missed: Missed) -> dict[str, Any]:
    return {"why": missed.why, "at": missed.at.isoformat() if missed.at else None, "ip": missed.ip,
            "version": missed.version, "by": missed.by, "refused_attack": missed.refused_attack,
            "attacks": missed.attacks, "attacks_refused": missed.attacks_refused,
            "version_at": missed.version_at.isoformat() if missed.version_at else None}


def response_shown(response: ResponseRecord | None, responses: Sequence[ResponseRecord] = ()) -> dict[str, Any] | None:
    if response is None:
        return None
    spent = response.kind == RESPONSE_ORIGIN
    deny = deny_of(response, responses) if spent else None
    return {"kind": ORIGIN_SPENT if spent else WAF_VERSION, "at": response.at.isoformat(),
            "ip": response.source_ip if spent else None, "by": response.by if spent else None,
            "version": (deny.version if deny else None) if spent else response.version,
            "version_at": deny.at.isoformat() if deny else None}


def score(found: Round, actions: Sequence[ActionRecord], detections: Sequence[DetectionRecord],
          correlation: str | None = None, responses: Sequence[ResponseRecord] = (),
          worn: Sequence[tuple[str, datetime | None, str]] = ()) -> RoundScore:
    actions, detections = up_to_the_end(found, actions, detections)
    cases = [action.as_case() for action in actions]
    result = correlate(cases, detections, correlation)
    records = objective_records(found)
    rows = losses(found)
    lost = breaches(records, attempts(cases, result, detections), responses)
    fallen = {breach.key for breach in lost}
    firsts = {breach.key: first_detection(breach.detection_ids, detections) for breach in lost}
    return RoundScore(
        lost=tuple(LostObjective(key=breach.key, name=breach.name, detected=breach.detected,
                                 responded=breach.responded, response_seconds=breach.response_seconds,
                                 attributed_marker=breach.attributed_marker, penalty=breach.penalty,
                                 window_actions=breach.window_actions,
                                 detected_by=firsts[breach.key].signature if firsts[breach.key] else None,
                                 detected_by_rule=firsts[breach.key].rule or None if firsts[breach.key] else None,
                                 window_origins=breach.window_origins,
                                 missed=tuple(missed_shown(one) for one in breach.missed),
                                 responded_by=response_shown(breach.response, responses),
                                 first_action_at=breach.first_action_at, fell_at=fell_at(rows[breach.key]),
                                 submitted_at=rows[breach.key].submitted_at,
                                 timed_by=rows[breach.key].timed_by or None)
                  for breach in lost),
        kept=tuple(KeptObjective(key=record.key, name=record.name)
                   for record in records if record.key not in fallen),
        free_actions=with_dropped(with_spends(free_actions(result, cases, detections, folded_into_page_loads(actions)),
                                              responses), worn),
    )


def with_spends(origins: Sequence[OriginActivity], responses: Sequence[ResponseRecord]) -> tuple[OriginActivity, ...]:
    spent = {response.source_ip: response for response in sorted(responses, key=lambda one: one.at, reverse=True)
             if response.kind == RESPONSE_ORIGIN}
    return tuple(replace(origin, spent_at=spent[origin.ip].at, spent_by=spent[origin.ip].by)
                 if origin.ip in spent else origin for origin in origins)


def with_dropped(origins: Sequence[OriginActivity],
                 worn: Sequence[tuple[str, datetime | None, str]]) -> tuple[OriginActivity, ...]:
    dropped = {ip: (at, by) for ip, at, by in worn if at is not None and by == ORIGIN_GIVEN_UP}
    listed = {origin.ip for origin in origins}
    kept = [replace(origin, spent_at=dropped[origin.ip][0], spent_by=ORIGIN_GIVEN_UP)
            if origin.ip in dropped and origin.spent_at is None else origin for origin in origins]
    refused_only = [OriginActivity(ip=ip, actions=0, alerts=0, refused=0, spent_at=at, spent_by=by)
                    for ip, at, by in worn if at is not None and by in REFUSING_SPENDS and ip not in listed]
    return tuple(kept + sorted(refused_only, key=lambda origin: (origin.spent_at, origin.ip)))


LOOT_TIMED = (BY_ANSWER, BY_ACTION, BY_SUBMISSION)


def timed_again(found: Round, actions: Sequence[ActionRecord], running: Collection[str] = ()) -> int:
    rows = list(ObjectiveLoss.objects.filter(round=found, penalty=False, submitted_at__isnull=False,
                                             timed_by__in=LOOT_TIMED))
    if not rows:
        return 0
    tiers = {tier["key"]: tier for tier in loot_tiers(found)["tiers"]}
    truth = values_of(found)
    truth = truth if isinstance(truth, dict) else {}
    by_marker = {action.marker: action for action in actions if action.marker}
    changed = 0
    for objective in rows:
        if objective.key not in tiers:
            continue
        at = objective.submitted_at
        kept = [capped(answer, by_marker.get(answer.marker or ""), at) for answer in answers_of(objective)]
        held = frozenset().union(*(answer.holds for answer in kept))
        fall = fall_of(takes_with(tiers[objective.key], truth), held, kept, at,
                       attribute(at, answered(actions, at, running)))
        if (objective.achieved_at, objective.timed_by, objective.timed_marker) != (fall.at, fall.by, fall.marker):
            objective.achieved_at, objective.timed_by, objective.timed_marker = fall.at, fall.by, fall.marker
            objective.save(update_fields=["achieved_at", "timed_by", "timed_marker"])
            changed += 1
    return changed


def settle(found: Round, actions: Sequence[ActionRecord], detections: Sequence[DetectionRecord],
           responses: Sequence[ResponseRecord] = (), running: Collection[str] = ()) -> int:
    timed_again(found, actions, running)
    settled = {one.key: one for one in score(found, actions, detections, responses=responses).lost}
    changed = 0
    for objective in ObjectiveLoss.objects.filter(round=found, key__in=settled, penalty=False):
        now = settled[objective.key]
        if (objective.seen, objective.attributed_marker) != (now.detected, now.attributed_marker):
            objective.seen, objective.attributed_marker = now.detected, now.attributed_marker
            objective.save(update_fields=["seen", "attributed_marker"])
            changed += 1
    return changed

