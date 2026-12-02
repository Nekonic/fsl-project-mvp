from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from domain.scoring.correlate import correlate
from domain.scoring.metrics import OriginActivity, folded_into_page_loads, free_actions
from domain.scoring.objectives import attempts, breaches, tally
from domain.types import ActionRecord, DetectionRecord, ObjectiveRecord, ResponseRecord
from scoring.baseline import LOOT_VERIFIED, declared, objective_model
from scoring.losses import losses
from scoring.models import ObjectiveLoss
from training.models import Round


@dataclass(frozen=True)
class LostObjective:
    key: str
    name: str
    difficulty: int
    detected: bool
    responded: bool
    response_seconds: float | None
    attributed_marker: str | None
    penalty: bool = False
    window_actions: int = 0
    detected_by: str | None = None


@dataclass(frozen=True)
class KeptObjective:
    key: str
    name: str
    difficulty: int


@dataclass(frozen=True)
class RoundScore:
    lost: tuple[LostObjective, ...]
    kept: tuple[KeptObjective, ...]
    weighted: float
    free_actions: tuple[OriginActivity, ...]

    def shown(self) -> dict[str, Any]:
        return {
            "objectives": {"lost": [vars(one) for one in self.lost], "kept": [vars(one) for one in self.kept],
                           "weighted": self.weighted},
            "free_actions": {"by_origin": [vars(origin) for origin in self.free_actions]},
        }


def record_of(tier: Mapping[str, Any], row: ObjectiveLoss | None, by_loot: bool) -> ObjectiveRecord:
    return ObjectiveRecord(key=tier["key"], name=tier["name"], category=tier.get("category") or "",
                           difficulty=int(tier["difficulty"]), achieved_at=row.achieved_at if row else None,
                           earliest=row.earliest if row else None, latest=row.latest if row else None,
                           by_loot=by_loot, penalty=bool(row and row.penalty))


def until(found: Round) -> datetime | None:
    return found.ended


def objective_records(found: Round) -> tuple[ObjectiveRecord, ...]:
    end = until(found)
    lost = {key: row for key, row in losses(found).items() if end is None or row.achieved_at <= end}
    by_loot = objective_model(found) == LOOT_VERIFIED
    return tuple(record_of(tier, lost.get(tier["key"]), by_loot) for tier in declared(found))


def up_to_the_end(found: Round, actions: Sequence[ActionRecord], detections: Sequence[DetectionRecord]
                  ) -> tuple[list[ActionRecord], list[DetectionRecord]]:
    end = until(found)
    return ([action for action in actions if end is None or action.started_at <= end],
            [detection for detection in detections if end is None or detection.timestamp <= end])


def first_signature(detection_ids: Sequence[str], detections: Sequence[DetectionRecord]) -> str | None:
    counted = set(detection_ids)
    first = min((one for one in detections if one.detection_id in counted), key=lambda one: one.timestamp, default=None)
    return first.signature if first else None


def score(found: Round, actions: Sequence[ActionRecord], detections: Sequence[DetectionRecord],
          correlation: str | None = None, responses: Sequence[ResponseRecord] = ()) -> RoundScore:
    actions, detections = up_to_the_end(found, actions, detections)
    cases = [action.as_case() for action in actions]
    result = correlate(cases, detections, correlation)
    records = objective_records(found)
    lost = breaches(records, attempts(cases, result, detections), responses)
    fallen = {breach.key for breach in lost}
    return RoundScore(
        lost=tuple(LostObjective(key=breach.key, name=breach.name, difficulty=breach.difficulty,
                                 detected=breach.detected,
                                 responded=breach.responded, response_seconds=breach.response_seconds,
                                 attributed_marker=breach.attributed_marker, penalty=breach.penalty,
                                 window_actions=breach.window_actions,
                                 detected_by=first_signature(breach.detection_ids, detections))
                  for breach in lost),
        kept=tuple(KeptObjective(key=record.key, name=record.name, difficulty=record.difficulty)
                   for record in records if record.key not in fallen),
        weighted=tally(lost).damage,
        free_actions=free_actions(result, cases, detections, folded_into_page_loads(actions)),
    )


def settle(found: Round, actions: Sequence[ActionRecord], detections: Sequence[DetectionRecord],
           responses: Sequence[ResponseRecord] = ()) -> int:
    settled = {one.key: one for one in score(found, actions, detections, responses=responses).lost}
    changed = 0
    for objective in ObjectiveLoss.objects.filter(round=found, key__in=settled, penalty=False):
        now = settled[objective.key]
        if (objective.seen, objective.attributed_marker) != (now.detected, now.attributed_marker):
            objective.seen, objective.attributed_marker = now.detected, now.attributed_marker
            objective.save(update_fields=["seen", "attributed_marker"])
            changed += 1
    return changed

