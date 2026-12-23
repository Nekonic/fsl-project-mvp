from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import PurePosixPath

from domain.scoring.corroborate import corroborated, indiscriminate_signatures
from domain.types import (
    ENGINE_IDS,
    ENGINE_WAF,
    LIMITED_STATUSES,
    MODSECURITY_STATUSES,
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
        elif detection.blocked:
            (limited if limited_line(detection) else denied).add(key)
    denied -= by_rules
    return RequestCells(count=len(mine), alerted_requests=len(alerted), blocked=len(by_rules), denied=len(denied),
                        limited=len(limited - by_rules - denied))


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
