from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from domain.scoring.corroborate import corroborated, indiscriminate_signatures
from domain.types import CaseRecord, CorrelationResult, DetectionRecord


@dataclass(frozen=True)
class CaseOutcome:
    case_id: str
    name: str
    malicious: bool
    detected: bool
    detection_ids: tuple[str, ...]
    corroborated: bool | None

    @property
    def alerts(self) -> int:
        return len(self.detection_ids)


@dataclass(frozen=True)
class OriginActivity:
    ip: str
    actions: int
    alerts: int
    refused: int


def per_case(
    result: CorrelationResult,
    cases: Sequence[CaseRecord],
    detections: Sequence[DetectionRecord],
) -> tuple[CaseOutcome, ...]:
    expect = {case.case_id: case.expect for case in cases}
    signatures = {d.detection_id: d.signature for d in detections}
    noise = indiscriminate_signatures(result, signatures)
    return tuple(
        CaseOutcome(
            case_id=m.case_id,
            name=m.name,
            malicious=bool(m.malicious),
            detected=m.detected,
            detection_ids=m.detection_ids,
            corroborated=corroborated(
                expect.get(m.case_id),
                [signatures[d] for d in m.detection_ids if d in signatures],
                noise,
            ),
        )
        for m in result.matches
        if m.declared
    )


def free_actions(
    result: CorrelationResult,
    cases: Sequence[CaseRecord],
    detections: Sequence[DetectionRecord],
) -> tuple[OriginActivity, ...]:
    blocked = {d.detection_id for d in detections if d.blocked}
    actions: dict[str, int] = {}
    alerts: dict[str, set[str]] = {}
    for case, match in zip(cases, result.matches, strict=True):
        if match.declared:
            continue
        ip = case.source_ip or ""
        actions[ip] = actions.get(ip, 0) + 1
        alerts.setdefault(ip, set()).update(match.detection_ids)
    return tuple(
        OriginActivity(ip=ip, actions=actions[ip], alerts=len(alerts[ip]), refused=len(alerts[ip] & blocked))
        for ip in sorted(actions)
    )

