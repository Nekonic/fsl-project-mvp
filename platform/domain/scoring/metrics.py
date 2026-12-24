from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import PurePosixPath

from domain.scoring.corroborate import corroborated, indiscriminate_signatures
from domain.types import (
    ENGINE_WAF,
    LIMITED_STATUSES,
    MODSECURITY_STATUSES,
    ActionRecord,
    CaseRecord,
    CorrelationResult,
    DetectionRecord,
)

SITE_PANE = "site"
PAGE_ASSETS = frozenset({".css", ".js", ".mjs", ".map", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp",
                         ".avif", ".bmp", ".woff", ".woff2", ".ttf", ".otf", ".eot"})
PAGE_LOAD_SPAN = timedelta(seconds=10)


@dataclass(frozen=True)
class CaseOutcome:
    case_id: str
    name: str
    malicious: bool
    detected: bool
    detection_ids: tuple[str, ...]
    corroborated: bool | None


@dataclass(frozen=True)
class OriginActivity:
    ip: str
    actions: int
    refused: int
    cases: int = 0
    case_refused: int = 0
    requests: int = 0
    rule_refused: int = 0
    denied: int = 0
    limited: int = 0
    spent_at: datetime | None = None
    spent_by: str | None = None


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


def access_refusal(detection: DetectionRecord) -> bool:
    return (detection.engine == ENGINE_WAF and len(detection.rule) == 3 and detection.rule.isdigit()
            and detection.signature.startswith(f"{detection.rule} "))


def limited_line(detection: DetectionRecord) -> bool:
    return access_refusal(detection) and int(detection.rule) in LIMITED_STATUSES


def may_repeat_modsecurity(detection: DetectionRecord) -> bool:
    return access_refusal(detection) and int(detection.rule) in MODSECURITY_STATUSES


def waf_entry(detection: DetectionRecord) -> tuple:
    entry, position = detection.detection_id.rpartition(":")[::2]
    return (detection.src_ip, detection.marker, detection.timestamp, detection.uri,
            entry if entry and position.isdigit() else None)


def logged_second(detection: DetectionRecord) -> tuple:
    return detection.src_ip, detection.marker, detection.timestamp.replace(microsecond=0), detection.uri


def page_asset(path: str | None) -> bool:
    return PurePosixPath((path or "").split("?", 1)[0]).suffix.lower() in PAGE_ASSETS


def page_load_parts(loads: Sequence[tuple[str, str | None, datetime, str | None]]) -> frozenset[str]:
    pages: dict[str | None, datetime] = {}
    folded = set()
    for key, source, at, path in sorted(loads, key=lambda one: one[2]):
        page = pages.get(source)
        if not page_asset(path):
            pages[source] = at
        elif page is not None and at - page <= PAGE_LOAD_SPAN:
            folded.add(key)
    return frozenset(folded)


def folded_into_page_loads(actions: Sequence[ActionRecord]) -> frozenset[str]:
    return page_load_parts([(one.action_id, one.source_ip, one.started_at, one.path)
                            for one in actions if one.kind == SITE_PANE])


def free_actions(
    result: CorrelationResult,
    cases: Sequence[CaseRecord],
    detections: Sequence[DetectionRecord],
    folded: frozenset[str] = frozenset(),
) -> tuple[OriginActivity, ...]:
    refusing = {one.detection_id: one for one in detections if one.blocked}
    actions: dict[str, int] = {}
    matched: dict[str, set[str]] = defaultdict(set)
    runs: dict[str, int] = {}
    run_matched: dict[str, set[str]] = defaultdict(set)
    sent: dict[str, int] = {}
    first_used: dict[str, datetime] = {}
    for case, match in zip(cases, result.matches, strict=True):
        ip = case.source_ip or ""
        if match.declared and (case.malicious is False or not case.source_ip):
            continue
        first_used[ip] = min(first_used.get(ip, case.started_at), case.started_at)
        sent[ip] = sent.get(ip, 0) + case.requests
        if match.declared:
            runs[ip] = runs.get(ip, 0) + 1
            run_matched[ip].update(match.detection_ids)
            continue
        actions[ip] = actions.get(ip, 0) + (0 if case.case_id in folded else 1)
        matched[ip].update(match.detection_ids)

    def refused(*held: set[str]) -> Refusals:
        return refusals_among(refusing[one] for one in set().union(*held) if one in refusing)

    return tuple(
        OriginActivity(ip=ip, actions=actions.get(ip, 0), refused=refused(matched[ip]).total, cases=runs.get(ip, 0),
                       case_refused=refused(run_matched[ip]).total, requests=sent.get(ip, 0),
                       **vars(refused(matched[ip], run_matched[ip])))
        for ip in sorted(actions.keys() | runs.keys(), key=lambda ip: (first_used[ip], ip))
    )


@dataclass(frozen=True)
class Refusals:
    rule_refused: int
    denied: int
    limited: int

    @property
    def total(self) -> int:
        return self.rule_refused + self.denied + self.limited


def refusals_among(refusing: Iterable[DetectionRecord]) -> Refusals:
    held = list(refusing)
    audited = [one for one in held if not access_refusal(one)]
    logged_twice = {logged_second(one) for one in audited}
    lines = [one for one in held if access_refusal(one)
             and not (may_repeat_modsecurity(one) and logged_second(one) in logged_twice)]
    limited = sum(limited_line(one) for one in lines)
    return Refusals(rule_refused=len({waf_entry(one) for one in audited}), denied=len(lines) - limited, limited=limited)
