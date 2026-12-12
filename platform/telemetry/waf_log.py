from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from cr import errors
from cr.config import configured
from telemetry import elastic
from telemetry.models import KeptRequests
from training.models import Action, Origin, Round

DENY = "deny"
LIMIT_REQ = "limit_req"
ORIGIN_MARKER = "log:"
WHOLE_LOG_PAGE = 5000
FORBIDDEN = 403
LIMITED_STATUSES = (429, 503)
DENIED = re.compile(r"\baccess forbidden by rule, client: ([0-9A-Fa-f.:]+),")
LIMITED = re.compile(r'\blimiting requests, excess: [0-9.]+ by zone "([^"]+)", client: ([0-9A-Fa-f.:]+),')
TAKEN_IN_OUT_OF_ORDER = timedelta(seconds=elastic.LATE_SECONDS)


@dataclass(frozen=True)
class OriginRequest:
    id: str
    at: datetime
    ip: str
    method: str
    host: str | None
    path: str
    took: float = 0.0
    status: int = 0
    logged: datetime | None = None
    upstream: bool = True

    @property
    def limited(self) -> bool:
        return self.status in LIMITED_STATUSES and not self.upstream

    @property
    def started(self) -> datetime:
        return self.at - timedelta(seconds=self.took)

    @property
    def logged_order(self) -> datetime:
        return self.logged or self.at

    @property
    def sent(self) -> datetime:
        return self.logged_order - timedelta(seconds=self.took)

    @property
    def marker(self) -> str:
        return f"{ORIGIN_MARKER}{self.id}"


@dataclass(frozen=True)
class Refusal:
    at: datetime
    ip: str
    by: str
    zone: str = ""


@dataclass(frozen=True)
class CustomerRefusal:
    at: datetime
    ip: str
    status: int
    marker: str | None = None


def refused_by_the_waf(event: Mapping[str, Any]) -> bool:
    if event["status"] == FORBIDDEN:
        return bool(event["refused"])
    return event["status"] in LIMITED_STATUSES and not event.get("upstream")


def customer_refusals(found: Round, addresses: Sequence[str], since: str) -> tuple[list[CustomerRefusal], str]:
    cfg = configured().elastic
    index, now, held = cfg.index_of(found.allocation.slot or 0), read_now(), set(addresses)
    found_refusals: list[CustomerRefusal] = []
    while True:
        events, moved = elastic.settled_access_events(cfg.url, index, since, now=now)
        found_refusals += [CustomerRefusal(at=at, ip=event["source_ip"], status=event["status"],
                                           marker=event["marker"])
                           for event in events
                           if (at := event.get("logged") or event["at"]) is not None
                           and event["source_ip"] in held and refused_by_the_waf(event)]
        if not events or moved == since:
            return found_refusals, moved
        since = moved


def refusal_in(line: str, at: datetime) -> Refusal | None:
    denied = DENIED.search(line)
    if denied:
        return Refusal(at=at, ip=denied.group(1), by=DENY)
    limited = LIMITED.search(line)
    if limited:
        return Refusal(at=at, ip=limited.group(2), by=LIMIT_REQ, zone=limited.group(1))
    return None


def refusals(found: Round, cursor: Mapping[str, Any] | None) -> tuple[list[Refusal], dict]:
    cfg = configured().elastic
    events, moved = elastic.error_events(cfg.url, cfg.index_of(found.allocation.slot or 0), dict(cursor or {}))
    found_refusals = [refusal for event in events if event["at"] is not None
                      and (refusal := refusal_in(event["line"], event["at"])) is not None]
    return found_refusals, moved


def encoded(cursor: Mapping[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(dict(cursor), sort_keys=True).encode()).decode()


def decoded(token: str) -> dict:
    try:
        cursor = json.loads(base64.urlsafe_b64decode(token.encode()))
    except (binascii.Error, ValueError) as broken:
        raise errors.Invalid(code="invalid", path="after") from broken
    if not isinstance(cursor, dict):
        raise errors.Invalid(code="invalid", path="after")
    return cursor


def read_now() -> datetime:
    return datetime.now(timezone.utc)


def spent_by_defence(found: Round) -> dict[str, str]:
    return dict(Origin.objects.filter(round=found, spent_by__in=(DENY, LIMIT_REQ)).values_list("ip", "spent_by"))


def cursor_since(after: str, start: datetime) -> str:
    asked = decoded(after).get("at") if after else None
    if not asked:
        return start.isoformat()
    try:
        moment = datetime.fromisoformat(str(asked))
    except ValueError as broken:
        raise errors.Invalid(code="invalid", path="after") from broken
    moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return str(asked) if moment >= start else start.isoformat()


def traffic(found: Round, after: str = "") -> dict:
    cfg = configured().elastic
    start = found.own_logs_from
    since = cursor_since(after, start)
    index, now = cfg.index_of(found.allocation.slot or 0), read_now()
    spent = spent_by_defence(found)
    by_origin: dict[str, dict] = {}
    while True:
        events, moved = elastic.settled_access_events(cfg.url, index, since, now=now)
        for event in events:
            if not event["source_ip"]:
                continue
            origin = by_origin.setdefault(event["source_ip"], {"ip": event["source_ip"], "requests": 0, "refused": 0,
                                                               "last_at": None,
                                                               "spent_by": spent.get(event["source_ip"], "")})
            origin["requests"] += 1
            origin["refused"] += int(event["refused"])
            if event["at"] and (origin["last_at"] is None or event["at"] > origin["last_at"]):
                origin["last_at"] = event["at"]
        if not events or moved == since:
            break
        since = moved
    for ip, by in ({} if after else spent).items():
        by_origin.setdefault(ip, {"ip": ip, "requests": 0, "refused": 0, "last_at": None, "spent_by": by})
    return {"by_origin": sorted(by_origin.values(), key=lambda origin: origin["ip"]), "next": encoded({"at": moved}),
            "settle_seconds": elastic.SETTLE_SECONDS}


def request_line(request: str) -> tuple[str, str] | None:
    parts = request.split(" ")
    if len(parts) < 2 or not parts[0] or not parts[1]:
        return None
    if parts[1].startswith("/"):
        return parts[0], parts[1]
    try:
        target = urlsplit(parts[1])
    except ValueError:
        return parts[0], parts[1]
    if not target.scheme or not target.netloc:
        return parts[0], parts[1]
    return parts[0], (target.path or "/") + (f"?{target.query}" if target.query else "")


def logged_rows(found: Round):
    cfg = configured().elastic
    index = cfg.index_of(found.allocation.slot or 0)
    cursor: dict = {"at": found.started.isoformat()}
    handed: set[str] = set()
    while True:
        events, cursor = elastic.access_events(cfg.url, index, cursor, WHOLE_LOG_PAGE)
        fresh = [event for event in events if event["id"] not in handed]
        if not fresh:
            return
        handed.update(event["id"] for event in fresh)
        yield from fresh


def kept(request: OriginRequest, marker: str | None = None) -> dict:
    return {"id": request.id, "at": request.at.isoformat(), "ip": request.ip, "method": request.method,
            "host": request.host, "path": request.path, "took": request.took, "status": request.status,
            "upstream": request.upstream,
            **({"logged": request.logged.isoformat()} if request.logged else {}),
            **({"marker": marker} if marker else {})}


def from_kept(row: Mapping[str, Any]) -> OriginRequest:
    return OriginRequest(id=row["id"], at=datetime.fromisoformat(row["at"]), ip=row["ip"], method=row["method"],
                         host=row.get("host"), path=row["path"], took=float(row.get("took") or 0),
                         status=int(row.get("status") or 0),
                         logged=datetime.fromisoformat(row["logged"]) if row.get("logged") else None,
                         upstream=bool(row.get("upstream", True)))


def keep_requests(found: Round) -> None:
    unmarked, marked = logged_requests(found)
    KeptRequests.objects.update_or_create(round=found, defaults={
        "requests": [kept(request) for request in unmarked]
        + [kept(request, marker) for marker, sent in marked.items() for request in sent]})


def origin_requests(found: Round) -> tuple[OriginRequest, ...]:
    held = KeptRequests.objects.filter(round=found).first()
    if held is not None:
        return tuple(from_kept(row) for row in held.requests if not row.get("marker"))
    return logged_origin_requests(found)


def marked_requests(found: Round) -> dict[str, tuple[OriginRequest, ...]]:
    held = KeptRequests.objects.filter(round=found).first()
    if held is not None and any(row.get("marker") for row in held.requests):
        grouped: dict[str, list[OriginRequest]] = {}
        for row in held.requests:
            if row.get("marker"):
                grouped.setdefault(row["marker"], []).append(from_kept(row))
        return {marker: tuple(sent) for marker, sent in grouped.items()}
    if not Action.objects.filter(round=found).exclude(marker=None).exists():
        return {}
    return logged_requests(found)[1]


def limited_markers(found: Round) -> frozenset[str]:
    return frozenset(marker for marker, sent in marked_requests(found).items()
                     if sent and all(request.limited for request in sent))


def sent_by_its_action(row: Mapping[str, Any], known: Mapping[str, str | None]) -> bool:
    marker = row["marker"]
    return bool(marker) and marker in known and known[marker] in (None, row["source_ip"])


def logged_origin_requests(found: Round) -> tuple[OriginRequest, ...]:
    return logged_requests(found)[0]


def logged_in_the_round(found: Round, at: datetime | None) -> bool:
    return at is not None and at >= found.started and (found.ended is None or at <= found.ended)


def logged_requests(found: Round) -> tuple[tuple[OriginRequest, ...], dict[str, tuple[OriginRequest, ...]]]:
    if found.started is None:
        return (), {}
    ips = set(Origin.objects.filter(round=found).values_list("ip", flat=True))
    if not ips:
        return (), {}
    known = dict(Action.objects.filter(round=found).values_list("marker", "source_ip"))
    made: list[OriginRequest] = []
    marked: dict[str, list[OriginRequest]] = {}
    for row in logged_rows(found):
        at = row["at"]
        if at is not None and found.ended is not None and at > found.ended + TAKEN_IN_OUT_OF_ORDER:
            break
        if not logged_in_the_round(found, at) or row["source_ip"] not in ips:
            continue
        line = request_line(row["request"])
        if line is None:
            continue
        request = OriginRequest(id=row["id"], at=at, ip=row["source_ip"], method=line[0], host=row.get("host"),
                                path=line[1], took=row.get("took") or 0.0, status=row.get("status") or 0,
                                logged=row.get("logged"), upstream=bool(row.get("upstream")))
        if sent_by_its_action(row, known):
            marked.setdefault(row["marker"], []).append(request)
        else:
            made.append(request)
    return tuple(made), {marker: tuple(sent) for marker, sent in marked.items()}
