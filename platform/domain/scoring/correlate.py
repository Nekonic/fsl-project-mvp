from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import timedelta

from domain.types import (
    CORRELATION_MARKER,
    CORRELATION_STRATEGIES,
    CORRELATION_WINDOW,
    CaseMatch,
    CaseRecord,
    CorrelationResult,
    DetectionRecord,
)

WINDOW_SLACK = timedelta(seconds=2)


def correlate(
    cases: Sequence[CaseRecord],
    detections: Sequence[DetectionRecord],
    strategy: str | None = None,
) -> CorrelationResult:
    if strategy is not None:
        _require_known(strategy, "the forced strategy")
        cases = [replace(case, correlation=strategy) for case in cases]
    for case in cases:
        _require_known(case.correlation, f"case {case.case_id!r}")

    matches: list[CaseMatch] = []
    matched: set[str] = set()
    found = DetectionIndex.of(detections, cases)
    for case in cases:
        hits = tuple(d.detection_id for d in found.matching(case))
        matched.update(hits)
        matches.append(
            CaseMatch(
                case_id=case.case_id,
                name=case.name,
                malicious=case.malicious,
                detection_ids=hits,
                detected=bool(hits),
            )
        )

    return CorrelationResult(
        matches=tuple(matches),
        unmatched_detection_ids=tuple(d.detection_id for d in detections if d.detection_id not in matched),
        warnings=_warnings(cases, detections),
    )


Timed = tuple[list, list[tuple[int, DetectionRecord]]]


def _timed(held: list[tuple[int, DetectionRecord]]) -> Timed:
    held.sort(key=lambda pair: pair[1].timestamp)
    return [detection.timestamp for _, detection in held], held


def _within(timed: Timed | None, case: CaseRecord) -> list[tuple[int, DetectionRecord]]:
    if timed is None:
        return []
    times, held = timed
    return held[bisect_left(times, case.started_at - WINDOW_SLACK):bisect_right(times, case.ended_at + WINDOW_SLACK)]


@dataclass(frozen=True)
class DetectionIndex:
    by_marker: dict[str, list[tuple[int, DetectionRecord]]]
    by_source: dict[str, Timed]
    sent: dict[str, str | None] | None = None
    by_source_uri: dict[tuple[str, str], Timed] | None = None

    @classmethod
    def of(cls, detections: Sequence[DetectionRecord], cases: Sequence[CaseRecord] | None = None) -> DetectionIndex:
        by_marker: dict[str, list[tuple[int, DetectionRecord]]] = defaultdict(list)
        sourced: dict[str, list[tuple[int, DetectionRecord]]] = defaultdict(list)
        sourced_uri: dict[tuple[str, str], list[tuple[int, DetectionRecord]]] = defaultdict(list)
        for position, detection in enumerate(detections):
            if detection.marker is not None:
                by_marker[detection.marker].append((position, detection))
            if detection.src_ip is not None:
                sourced[detection.src_ip].append((position, detection))
                sourced_uri[(detection.src_ip, detection.uri or "")].append((position, detection))
        sent = None if cases is None else {case.marker: case.source_ip for case in cases
                                           if case.correlation == CORRELATION_MARKER and case.marker is not None}
        return cls(by_marker=dict(by_marker), by_source={source: _timed(held) for source, held in sourced.items()},
                   sent=sent, by_source_uri={key: _timed(held) for key, held in sourced_uri.items()})

    def claimed(self, detection: DetectionRecord) -> bool:
        if self.sent is None:
            return True
        if detection.marker not in self.sent:
            return False
        source = self.sent[detection.marker]
        return source is None or detection.src_ip is None or detection.src_ip == source

    def candidates(self, case: CaseRecord) -> list[tuple[int, DetectionRecord]]:
        if case.correlation == CORRELATION_MARKER:
            return self.by_marker.get(case.marker, []) if case.marker is not None else []
        if case.source_ip is None:
            return []
        if case.path and self.by_source_uri is not None:
            return (_within(self.by_source_uri.get((case.source_ip, case.path)), case)
                    + _within(self.by_source_uri.get((case.source_ip, "")), case))
        return _within(self.by_source.get(case.source_ip), case)

    def matching(self, case: CaseRecord) -> list[DetectionRecord]:
        return [detection for _, detection in sorted(
            (pair for pair in self.candidates(case) if matches_case(case, pair[1], self.claimed)),
            key=lambda pair: pair[0])]


def matches_case(case: CaseRecord, detection: DetectionRecord, claimed=lambda detection: True) -> bool:
    if case.correlation == CORRELATION_MARKER:
        return detection.marker is not None and detection.marker == case.marker and _sent_from(case, detection)
    if case.source_ip is None or detection.src_ip != case.source_ip:
        return False
    if detection.marker not in (None, case.marker) and claimed(detection):
        return False
    if case.path and detection.uri and detection.uri != case.path:
        return False
    return case.started_at - WINDOW_SLACK <= detection.timestamp <= case.ended_at + WINDOW_SLACK


def _sent_from(case: CaseRecord, detection: DetectionRecord) -> bool:
    return case.source_ip is None or detection.src_ip is None or detection.src_ip == case.source_ip


def _require_known(strategy: str, whose: str) -> None:
    if strategy not in CORRELATION_STRATEGIES:
        raise ValueError(
            f"unknown correlation strategy {strategy!r} for {whose}; expected one of {CORRELATION_STRATEGIES}"
        )


def _warnings(cases: Sequence[CaseRecord], detections: Sequence[DetectionRecord]) -> tuple[tuple[str, ...], ...]:
    warnings: list[tuple[str, ...]] = []
    if any(c.correlation == CORRELATION_MARKER for c in cases) and detections and not any(d.marker for d in detections):
        warnings.append(("no_marker",))
    missing_ip = [c.name for c in cases if c.correlation == CORRELATION_WINDOW and c.source_ip is None]
    if missing_ip:
        warnings.append(("no_source_ip", ", ".join(missing_ip)))
    return tuple(warnings)
