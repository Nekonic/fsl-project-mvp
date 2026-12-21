from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import PurePosixPath

from domain.scoring.corroborate import corroborated, indiscriminate_signatures
from domain.types import (
    CORRELATION_MARKER,
    ENGINE_IDS,
    ENGINE_WAF,
    ActionRecord,
    CaseRecord,
    CorrelationResult,
    DetectionRecord,
    SentRequest,
)

SITE_PANE = "site"
PAGE_ASSETS = frozenset({".css", ".js", ".mjs", ".map", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp",
                         ".avif", ".bmp", ".woff", ".woff2", ".ttf", ".otf", ".eot"})
PAGE_LOAD_SPAN = timedelta(seconds=10)
WAF_LOG_SECOND_OFFSETS = (0, -1, 1)
DENIED_STATUS = "403"
NGINX_OR_MODSECURITY_STATUS = 400
AUDIT_SECOND = timedelta(seconds=1)
REQUEST_SLACK = timedelta(seconds=2)
AUDITED_AT_START = "audit"
SEEN_AT_END = "seen"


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
    cases: int = 0
    case_alerts: int = 0
    case_refused: int = 0
    requests: int = 0
    all_alerts: int = 0
    alerted_requests: int = 0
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


def denied_line(detection: DetectionRecord) -> bool:
    return access_refusal(detection) and detection.rule == DENIED_STATUS


def modsecurity_refused(detection: DetectionRecord) -> bool:
    return detection.engine == ENGINE_WAF and detection.blocked and not access_refusal(detection)


def audited_in(request: SentRequest, refusals: Sequence[DetectionRecord]) -> bool:
    return any(request.started - AUDIT_SECOND <= one.timestamp <= request.ended for one in refusals)


def refused_live(sent: Sequence[SentRequest], refusals: Sequence[DetectionRecord]) -> datetime | None:
    return min((one.ended for one in sent if one.waf_refusal
                and (one.status != NGINX_OR_MODSECURITY_STATUS or audited_in(one, refusals))), default=None)


def request_of(detection: DetectionRecord) -> tuple:
    return detection.src_ip, detection.marker, detection.timestamp, detection.uri


def waf_entry(detection: DetectionRecord) -> tuple:
    entry, position = detection.detection_id.rpartition(":")[::2]
    return (*request_of(detection), entry if entry and position.isdigit() else None)


def logged_second(detection: DetectionRecord, offset: int = 0) -> tuple:
    second = detection.timestamp.replace(microsecond=0) + timedelta(seconds=offset)
    return detection.src_ip, detection.marker, second, detection.uri


def alerted_request_keys(detections: Iterable[DetectionRecord]) -> set[tuple]:
    alerting = [one for one in detections if not access_refusal(one)]
    logged = {logged_second(one): waf_entry(one) for one in alerting if one.engine != ENGINE_IDS}
    keys = {waf_entry(one) for one in alerting if one.engine != ENGINE_IDS}
    for one in alerting:
        if one.engine == ENGINE_IDS:
            seen = next((logged[key] for offset in WAF_LOG_SECOND_OFFSETS
                         if (key := logged_second(one, offset)) in logged), None)
            keys.add(seen or logged_second(one))
    return keys


def alerted_requests(detections: Iterable[DetectionRecord]) -> int:
    return len(alerted_request_keys(detections))


def request_event(detection: DetectionRecord) -> tuple:
    if access_refusal(detection):
        return SEEN_AT_END, "access", detection.detection_id
    if detection.engine == ENGINE_WAF:
        return AUDITED_AT_START, *waf_entry(detection)
    return SEEN_AT_END, *request_of(detection)


SentKey = tuple[str | None, str | None]


@dataclass
class SentIndex:
    by_key: dict[SentKey, list[SentRequest]]
    starts: dict[SentKey, list[datetime]]
    longest: dict[SentKey, timedelta]
    paths: dict[str | None, list[SentKey]]
    markers: frozenset[str]

    @classmethod
    def of(cls, sent: Iterable[SentRequest]) -> SentIndex:
        by_key: dict[SentKey, list[SentRequest]] = defaultdict(list)
        for one in sent:
            by_key[(one.ip, one.path or None)].append(one)
        paths: dict[str | None, list[SentKey]] = defaultdict(list)
        for key, held in by_key.items():
            held.sort(key=lambda one: one.started)
            paths[key[0]].append(key)
        return cls(by_key=dict(by_key), starts={key: [one.started for one in held] for key, held in by_key.items()},
                   longest={key: max(one.ended - one.started for one in held) for key, held in by_key.items()},
                   paths=dict(paths),
                   markers=frozenset(one.marker for held in by_key.values() for one in held if one.marker))

    def fits(self, request: SentRequest, detection: DetectionRecord) -> bool:
        if request.marker is not None:
            return detection.marker == request.marker
        return detection.marker not in self.markers

    def lists_for(self, detection: DetectionRecord) -> list[SentKey]:
        ips = [detection.src_ip] if detection.src_ip is not None else list(self.paths)
        if detection.uri:
            return [key for ip in ips for key in ((ip, detection.uri), (ip, None)) if key in self.by_key]
        return [key for ip in ips for key in self.paths.get(ip, ())]

    def owner(self, detection: DetectionRecord, anchor: str, taken: set[str],
              owned: set[str]) -> SentRequest | None:
        ranked = [found for key in self.lists_for(detection)
                  if (found := self.ranked_in(key, detection, anchor, taken, owned)) is not None]
        return min(ranked)[-1] if ranked else None

    def ranked_in(self, key: SentKey, detection: DetectionRecord, anchor: str, taken: set[str],
                  owned: set[str]) -> tuple | None:
        held = self.by_key[key]
        at = detection.timestamp
        oldest = at - REQUEST_SLACK - self.longest[key]
        near: tuple | None = None
        before: tuple | None = None
        for request in reversed(held[:bisect_right(self.starts[key], at + REQUEST_SLACK)]):
            if request.started < oldest and (near is not None or before is not None):
                break
            if not self.fits(request, detection):
                continue
            if request.started - REQUEST_SLACK <= at <= request.ended + REQUEST_SLACK:
                rank = (0, request.key in taken, request.key not in owned, distance(request, at, anchor),
                        request.key, request)
                near = rank if near is None else min(near, rank)
            elif before is None and request.started <= at and (request.marker or (request.path and detection.uri)):
                before = (1, False, False, (at - request.started).total_seconds(), request.key, request)
        return near or before


def distance(request: SentRequest, at: datetime, anchor: str) -> float:
    if anchor == AUDITED_AT_START:
        return abs((at + timedelta(milliseconds=500) - request.started).total_seconds())
    return abs((at - request.ended).total_seconds())


def sent_to(sent: Iterable[SentRequest], detections: Iterable[DetectionRecord]) -> dict[str, str]:
    index = SentIndex.of(sent)
    events: dict[tuple, list[DetectionRecord]] = defaultdict(list)
    for detection in detections:
        events[request_event(detection)].append(detection)
    taken: dict[str, set[str]] = defaultdict(set)
    owned: set[str] = set()
    owners: dict[str, str] = {}
    for event, held in sorted(events.items(), key=lambda pair: min(one.timestamp for one in pair[1])):
        engine = event[0] if event[1] != "access" else "access"
        first = min(held, key=lambda one: one.timestamp)
        chosen = index.owner(first, event[0], taken[engine], owned)
        if chosen is None:
            continue
        taken[engine].add(chosen.key)
        owned.add(chosen.key)
        owners.update((one.detection_id, chosen.key) for one in held)
    return owners


@dataclass(frozen=True)
class RequestCells:
    count: int
    alerted_requests: int
    blocked: int
    denied: int
    limited: int

    def shown(self) -> dict[str, int]:
        return {"count": self.count, "alerted_requests": self.alerted_requests, "blocked": self.blocked,
                "denied": self.denied, "limited": self.limited}


def request_cells(keys: Iterable[str], owners: Mapping[str, str],
                  detections: Iterable[DetectionRecord]) -> RequestCells:
    mine = set(keys)
    alerted, by_rules, denied, limited = set(), set(), set(), set()
    for detection in detections:
        key = owners.get(detection.detection_id)
        if key not in mine:
            continue
        if not access_refusal(detection):
            alerted.add(key)
            if detection.blocked:
                by_rules.add(key)
        elif detection.blocked and detection.rule == DENIED_STATUS:
            denied.add(key)
        elif detection.blocked:
            limited.add(key)
    denied -= by_rules
    return RequestCells(count=len(mine), alerted_requests=len(alerted), blocked=len(by_rules), denied=len(denied),
                        limited=len(limited - by_rules - denied))


def sent_by(case: CaseRecord) -> tuple[SentRequest, ...]:
    if case.sent:
        return case.sent
    marker = case.marker if case.correlation == CORRELATION_MARKER else None
    return tuple(SentRequest(key=f"{case.case_id}#{n}", ip=case.source_ip, started=case.started_at,
                             ended=case.ended_at, path=case.path, marker=marker) for n in range(case.requests))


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
    refusals = {d.detection_id: request_of(d) for d in detections if d.blocked}
    by_id = {d.detection_id: d for d in detections}
    refusing_access = {d.detection_id for d in detections if access_refusal(d)}
    denying = {d.detection_id for d in detections if denied_line(d)}
    actions: dict[str, int] = {}
    alerts: dict[str, set[str]] = {}
    runs: dict[str, int] = {}
    run_alerts: dict[str, set[str]] = {}
    sent: dict[str, int] = {}
    requests: dict[str, list[SentRequest]] = defaultdict(list)
    first_used: dict[str, datetime] = {}
    for case, match in zip(cases, result.matches, strict=True):
        ip = case.source_ip or ""
        if match.declared and (case.malicious is False or not case.source_ip):
            continue
        first_used[ip] = min(first_used.get(ip, case.started_at), case.started_at)
        sent[ip] = sent.get(ip, 0) + case.requests
        requests[ip].extend(sent_by(case))
        if match.declared:
            runs[ip] = runs.get(ip, 0) + 1
            run_alerts.setdefault(ip, set()).update(match.detection_ids)
            continue
        actions[ip] = actions.get(ip, 0) + (0 if case.case_id in folded else 1)
        alerts.setdefault(ip, set()).update(match.detection_ids)
    return tuple(
        with_refusals(OriginActivity(
            ip=ip, actions=actions.get(ip, 0), alerts=len(alerts.get(ip, set()) - refusing_access),
            refused=refused_requests(alerts.get(ip, set()), refusals), cases=runs.get(ip, 0),
            case_alerts=len(run_alerts.get(ip, set()) - refusing_access),
            case_refused=refused_requests(run_alerts.get(ip, set()), refusals), requests=sent.get(ip, 0)),
            alerts.get(ip, set()) | run_alerts.get(ip, set()), refusals, refusing_access, denying, by_id,
            requests[ip])
        for ip in sorted(actions.keys() | runs.keys(), key=lambda ip: (first_used[ip], ip))
    )


def with_refusals(origin: OriginActivity, matched: set[str], refusals: dict[str, tuple],
                  refusing_access: set[str], denying: set[str],
                  by_id: dict[str, DetectionRecord], sent: Sequence[SentRequest] = ()) -> OriginActivity:
    by_rules = {refusals[one] for one in matched - refusing_access if one in refusals}
    by_deny = {refusals[one] for one in matched & denying if one in refusals} - by_rules
    by_limit = {refusals[one] for one in matched & (refusing_access - denying) if one in refusals} - by_rules - by_deny
    alerting = matched - refusing_access
    held = [by_id[one] for one in alerting if one in by_id]
    alerted = request_cells((one.key for one in sent), sent_to(sent, held), held).alerted_requests
    return replace(origin, all_alerts=len(alerting), alerted_requests=alerted, rule_refused=len(by_rules),
                   denied=len(by_deny), limited=len(by_limit))


def refused_requests(detection_ids: set[str], refusals: dict[str, tuple]) -> int:
    return len({refusals[one] for one in detection_ids if one in refusals})
