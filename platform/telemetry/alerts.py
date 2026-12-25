from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from django.db import models
from django.utils import timezone

from cr.config import ElasticConfig, configured
from domain.types import ENGINE_IDS, ENGINE_WAF, MODSECURITY_STATUSES, DetectionRecord
from telemetry import edge_log, elastic
from telemetry import events as log
from telemetry.models import AlertCursor, Detection
from training.models import Round

ENGINE_OF = {"suricata": ENGINE_IDS, "modsecurity": ENGINE_WAF, "nginx": ENGINE_WAF}
MOST_PAGES = 5
MOST_JOINS = 2000
ALERTS_PAGE = 200
DEFENCE = "defence"
NUL = "\x00"
SAME_REQUEST_WITHIN = timedelta(seconds=2)
LATE = timedelta(seconds=elastic.LATE_SECONDS)
MODSECURITY_KEY = "details"
MODSECURITY_RULES = tuple(map(str, sorted(MODSECURITY_STATUSES)))
SITE_REFUSALS = "site_refusals"
EDGE_REFUSALS = "edge_refusals"
ANSWERED = "answered_by_the_site"
MOST_EDGE_ANSWERS = 2000
reading_locks: dict[int, threading.Lock] = {}
choosing = threading.Lock()


def rule_of(detection: Mapping[str, Any]) -> str:
    raw = detection.get("raw") or {}
    if detection["source"] == "suricata":
        return str((raw.get("alert") or {}).get("signature_id") or "")
    if detection["source"] == "modsecurity":
        return str((raw.get("details") or {}).get("ruleId") or "")
    return str(detection.get("signature") or "").partition(" ")[0]


def uri_of(detection: Mapping[str, Any]) -> str:
    raw = detection.get("raw") or {}
    if detection["source"] == "suricata":
        return str((raw.get("http") or {}).get("url") or "")
    if detection["source"] == "modsecurity":
        return str((raw.get("request") or {}).get("uri") or "")
    line = edge_log.request_line(str(raw.get("request") or ""))
    return line[1] if line else ""


def blocked(detection: Mapping[str, Any]) -> bool:
    return bool(detection.get("blocked"))


def request_key(marker: str | None, src_ip: str | None, uri: str) -> tuple:
    return marker or None, src_ip or None, uri


def same_request(one: Mapping[str, Any], other: Mapping[str, Any]) -> bool:
    if request_key(one["marker"], one["src_ip"], one["uri"]) != request_key(other["marker"], other["src_ip"],
                                                                            other["uri"]):
        return False
    return abs(one["timestamp"] - other["timestamp"]) <= SAME_REQUEST_WITHIN


def stored_blocked_near(found, requests: list[Mapping[str, Any]], from_modsecurity: bool) -> list[dict]:
    if not requests:
        return []
    markers = sorted({one["marker"] for one in requests if one["marker"]})
    unmarked = [one for one in requests if not one["marker"]]
    near = models.Q(marker__in=markers) if markers else models.Q(pk__in=[])
    if unmarked:
        times = [one["timestamp"] for one in unmarked]
        near |= models.Q(marker__isnull=True, src_ip__in=sorted({one["src_ip"] for one in unmarked if one["src_ip"]}),
                         uri__in=sorted({one["uri"] for one in unmarked}),
                         timestamp__range=(min(times) - SAME_REQUEST_WITHIN, max(times) + SAME_REQUEST_WITHIN))
    rows = Detection.objects.filter(near, round=found, engine=ENGINE_WAF, blocked=True)
    rows = (rows.filter(raw__has_key=MODSECURITY_KEY) if from_modsecurity
            else rows.filter(rule__in=MODSECURITY_RULES).exclude(raw__has_key=MODSECURITY_KEY))
    return list(rows.values("pk", "marker", "src_ip", "uri", "timestamp"))


def matching_any(one: Mapping[str, Any], others: list[Mapping[str, Any]]) -> bool:
    return any(same_request(one, other) for other in others)


def by_request(requests: list[Mapping[str, Any]]) -> dict[tuple, list[datetime]]:
    index: dict[tuple, list[datetime]] = {}
    for one in requests:
        index.setdefault(request_key(one["marker"], one["src_ip"], one["uri"]), []).append(one["timestamp"])
    return index


def in_index(one: Mapping[str, Any], index: Mapping[tuple, list[datetime]]) -> bool:
    times = index.get(request_key(one["marker"], one["src_ip"], one["uri"])) or []
    return any(abs(one["timestamp"] - at) <= SAME_REQUEST_WITHIN for at in times)


def without_nul(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace(NUL, "")
    if isinstance(value, Mapping):
        return {without_nul(key): without_nul(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [without_nul(item) for item in value]
    return value


def as_request(detection: Mapping[str, Any]) -> dict[str, Any]:
    return {"marker": detection.get("marker") or None, "src_ip": detection.get("src_ip") or None,
            "uri": uri_of(detection), "timestamp": detection.get("timestamp") or timezone.now()}


def row_of(found, detection: Mapping[str, Any]) -> Detection:
    request = as_request(detection)
    return Detection(round=found, detection_id=str(detection["detection_id"]), engine=ENGINE_OF[detection["source"]],
                     rule=rule_of(detection), signature=str(detection.get("signature") or ""),
                     timestamp=request["timestamp"], src_ip=request["src_ip"],
                     marker=request["marker"], uri=request["uri"], blocked=blocked(detection),
                     raw=detection.get("raw") or {})


def not_yet_stored(found, detections: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    fresh = {str(one["detection_id"]): without_nul(one) for one in detections if one["source"] in ENGINE_OF}
    held = set(Detection.objects.filter(round=found, detection_id__in=list(fresh)).values_list("detection_id",
                                                                                              flat=True))
    return [one for detection_id, one in fresh.items() if detection_id not in held]


def refused_by_modsecurity(detection: Mapping[str, Any]) -> bool:
    return detection["source"] == "modsecurity" and blocked(detection)


def may_repeat_modsecurity(detection: Mapping[str, Any]) -> bool:
    return detection["source"] == "nginx" and rule_of(detection) in MODSECURITY_RULES


def site_request(record: Mapping[str, Any]) -> dict[str, Any]:
    line = edge_log.request_line(str(record.get("request") or ""))
    return {"marker": record.get("marker") or None, "src_ip": record.get("source_ip") or None,
            "uri": line[1] if line else "", "timestamp": record.get("at") or timezone.now()}


def request_read(kept: Mapping[str, Any]) -> dict[str, Any]:
    return {**kept, "timestamp": datetime.fromisoformat(kept["timestamp"])}


def request_kept(request: Mapping[str, Any]) -> dict[str, Any]:
    return {key: request[key] for key in ("marker", "src_ip", "uri")} | {"timestamp": request["timestamp"].isoformat()}


@dataclass
class EdgeAnswers:
    site: list[dict[str, Any]] = field(default_factory=list)
    refused: list[dict[str, Any]] = field(default_factory=list)
    answered: list[int] = field(default_factory=list)

    def kept(self) -> dict[str, Any]:
        return {SITE_REFUSALS: [request_kept(one) for one in self.site[-MOST_EDGE_ANSWERS:]],
                EDGE_REFUSALS: [request_kept(one) for one in self.refused[-MOST_EDGE_ANSWERS:]],
                ANSWERED: self.answered[-MOST_EDGE_ANSWERS:]}


def edge_answers_of(cursor: Mapping[str, Any]) -> EdgeAnswers:
    return EdgeAnswers(site=[request_read(one) for one in cursor.get(SITE_REFUSALS) or []],
                       refused=[request_read(one) for one in cursor.get(EDGE_REFUSALS) or []],
                       answered=list(cursor.get(ANSWERED) or []))


def refused_after_all(found, answers: EdgeAnswers, refused_now: list[Mapping[str, Any]]) -> None:
    if not refused_now or not answers.answered:
        return
    rows = Detection.objects.filter(round=found, pk__in=answers.answered).values("pk", "marker", "src_ip", "uri",
                                                                                 "timestamp")
    back = [row["pk"] for row in rows if matching_any(row, refused_now)]
    if back:
        Detection.objects.filter(pk__in=back).update(blocked=True)
        answers.answered = [pk for pk in answers.answered if pk not in back]


def answered_by_the_site(found, answers: EdgeAnswers, site: list[Mapping[str, Any]]) -> None:
    rows = [row["pk"] for row in stored_blocked_near(found, site, from_modsecurity=True) if matching_any(row, site)]
    if rows:
        Detection.objects.filter(pk__in=rows).update(blocked=False)
        answers.answered += rows


def stored_all(found, detections: list[Mapping[str, Any]], site_now: Sequence[Mapping[str, Any]] = (),
               answers: EdgeAnswers | None = None) -> list[Detection]:
    answers = EdgeAnswers() if answers is None else answers
    fresh = not_yet_stored(found, detections)
    refused_now = [as_request(one) for one in fresh if may_repeat_modsecurity(one)]
    answers.refused += refused_now
    answers.site += site_now
    refused_after_all(found, answers, refused_now)
    edge_refused = by_request(answers.refused)
    answered_by_the_site(found, answers, [one for one in site_now if not in_index(one, edge_refused)])
    site = [one for one in answers.site if not in_index(one, edge_refused)]
    fresh = [dict(one, blocked=False, **{ANSWERED: True})
             if refused_by_modsecurity(one) and matching_any(as_request(one), site) else one for one in fresh]
    refusals = [as_request(one) for one in fresh if refused_by_modsecurity(one)]
    access = [one for one in fresh if may_repeat_modsecurity(one)]
    refused = by_request(refusals + stored_blocked_near(found, [as_request(one) for one in access],
                                                        from_modsecurity=True))
    kept = [one for one in fresh if not may_repeat_modsecurity(one) or not in_index(as_request(one), refused)]
    rows = Detection.objects.bulk_create([row_of(found, one) for one in kept]) if kept else []
    answers.answered += [row.pk for row, one in zip(rows, kept, strict=True) if one.get(ANSWERED)]
    drop_access_refusals_of(found, refusals)
    log.append_all(found.pk, "alert.seen", [{"alert": row.pk, "engine": row.engine, "signature": row.signature}
                                            for row in rows], player_side=DEFENCE)
    return rows


def drop_access_refusals_of(found, refusals: list[Mapping[str, Any]]) -> None:
    doubles = [row["pk"] for row in stored_blocked_near(found, refusals, from_modsecurity=False)
               if matching_any(row, refusals)]
    if doubles:
        Detection.objects.filter(pk__in=doubles).delete()


def forget(round_ids: list[int]) -> int:
    deleted, _ = Detection.objects.filter(round_id__in=list(round_ids)).delete()
    return deleted


def window(found: Round) -> tuple[datetime, datetime | None] | None:
    if found.started is None:
        return None
    others = Round.objects.filter(allocation_id=found.allocation_id).exclude(pk=found.pk).exclude(started=None)
    before = (others.filter(started__lt=found.started).exclude(ended=None).order_by("-started")
              .values_list("ended", flat=True).first())
    after = others.filter(started__gt=found.started).order_by("started").values_list("started", flat=True).first()
    lower = found.started - LATE if before is None else max(found.started - LATE, min(before + LATE, found.started))
    upper = found.ended + LATE if found.ended else None
    if after is not None:
        upper = min(upper, after) if upper else after
    return lower, upper


def within(at: datetime | None, lower: datetime, upper: datetime | None) -> bool:
    if at is None:
        return True
    at = at if at.tzinfo else at.replace(tzinfo=UTC)
    return lower <= at and (upper is None or at < upper)


def alert_sources(config: ElasticConfig, slot: int) -> str:
    return elastic.searched_together(config.index_of(slot), config.edge_of(slot))


def cursor_of(found: Round, lower: datetime) -> AlertCursor:
    held, _ = AlertCursor.objects.get_or_create(round=found, defaults={"cursor": {"at": lower.isoformat()}})
    return held


def ingest(found, config: ElasticConfig, last: bool = False) -> list[Detection]:
    bounds = window(found)
    if bounds is None:
        return []
    lower, upper = bounds
    held = cursor_of(found, lower)
    index = alert_sources(config, found.allocation.slot or 0)
    joins = dict(held.cursor.get("joins") or {})
    answers = edge_answers_of(held.cursor)
    made: list[Detection] = []
    pages = 0
    while True:
        pages += 1
        documents, moved = elastic.fetch_after(config.url, index, held.cursor, modules=elastic.ALERT_MODULES,
                                               last=last)
        page = elastic.transaction_joins(documents)
        joins = elastic.joined_with(joins, page)
        site = [site_request(record) for record in elastic.refused_by_the_site(documents)
                if within(record["at"], lower, upper)]
        read = elastic.normalize_all(documents, joins) + elastic.refused_by_nginx_alone(documents)
        made += stored_all(found, [one for one in read if within(one.get("timestamp"), lower, upper)], site, answers)
        joined_later(found, page)
        held.cursor = {**moved, "joins": dict(list(joins.items())[-MOST_JOINS:]), **answers.kept()}
        held.save(update_fields=["cursor"])
        if len(documents) < elastic.PAGE or read_enough(found, pages, moved, upper):
            break
    return made


def read_enough(found: Round, pages: int, moved: Mapping[str, Any], upper: datetime | None) -> bool:
    if found.ended is None or upper is None:
        return pages >= MOST_PAGES
    read_to = elastic.cursor_time(moved)
    return read_to is not None and read_to >= upper


def joined_later(found, joins: Mapping[str, Mapping[str, Any]]) -> None:
    wanted = {(join["flow_id"], join["tx_id"]): join for join in joins.values()}
    if not wanted:
        return
    flows = sorted({flow for flow, _ in wanted}, key=str)
    rows = Detection.objects.filter(round=found, engine=ENGINE_IDS, raw__flow_id__in=flows)
    alike: dict[tuple, list[int]] = {}
    for pk, flow_id, tx_id, marker, src_ip in rows.values_list("pk", "raw__flow_id", "raw__tx_id", "marker", "src_ip"):
        join = wanted.get((flow_id, tx_id)) or {}
        known = (marker or join.get("marker"), join.get("xff") or src_ip)
        if known != (marker, src_ip):
            alike.setdefault(known, []).append(pk)
    for (marker, src_ip), pks in alike.items():
        Detection.objects.filter(pk__in=pks).update(marker=marker, src_ip=src_ip)


@dataclass(frozen=True)
class AlertPage:
    alerts: list[Detection]
    next: int
    more: bool
    total: int


def filtered(found: Round, engine: str = "", rule: str = "", src: str = ""):
    rows = Detection.objects.filter(round=found)
    if engine:
        rows = rows.filter(engine=engine)
    if rule:
        rows = rows.filter(rule=rule)
    if src:
        rows = rows.filter(src_ip=src)
    return rows


def alerts(found: Round, after: int = 0, engine: str = "", rule: str = "", src: str = "") -> tuple[list, int]:
    page = list(filtered(found, engine, rule, src).filter(id__gt=after).order_by("id")[:ALERTS_PAGE])
    return page, page[-1].pk if page else after


def alert_page(found: Round, after: int = 0, before: int | None = None, engine: str = "", rule: str = "",
               src: str = "") -> AlertPage:
    rows = filtered(found, engine, rule, src)
    if before is None:
        page, next_id = alerts(found, after, engine, rule, src)
        return AlertPage(alerts=page, next=next_id, more=rows.filter(id__gt=next_id).exists(), total=rows.count())
    older = rows.filter(id__lt=before) if before else rows
    page = list(older.order_by("-id")[:ALERTS_PAGE])
    next_id = page[-1].pk if page else before
    return AlertPage(alerts=page, next=next_id, more=bool(page) and rows.filter(id__lt=next_id).exists(),
                     total=rows.count())


RECORD_FIELDS = ("detection_id", "timestamp", "src_ip", "marker", "engine", "rule", "signature", "uri", "blocked")


def detections(found: Round) -> tuple[DetectionRecord, ...]:
    rows = Detection.objects.filter(round=found).order_by("timestamp", "id").values_list(*RECORD_FIELDS)
    return tuple(DetectionRecord(**dict(zip(RECORD_FIELDS, row))) for row in rows.iterator(chunk_size=5000))


def ingest_alerts(found: Round) -> list[Detection]:
    with choosing:
        reading = reading_locks.setdefault(found.pk, threading.Lock())
    with reading:
        return ingest(found, configured().elastic, last=last_read(found))


def last_read(found: Round) -> bool:
    return found.ended is not None and found.ending_since is None


class Marked:
    def __init__(self, slot: int, since, config: ElasticConfig | None = None):
        self.config = config or configured().elastic
        self.index = alert_sources(self.config, slot or 0)
        self.cursor: dict = {"at": since.isoformat()}
        self.joins: dict[str, dict[str, Any]] = {}
        self.found: dict[str, dict[str, Any]] = {}

    def read(self) -> None:
        for _ in range(MOST_PAGES):
            try:
                documents, self.cursor = elastic.fetch_after(self.config.url, self.index, self.cursor,
                                                             modules=elastic.ALERT_MODULES)
            except elastic.IndexMissing:
                return
            self.joins = elastic.joined_with(self.joins, elastic.transaction_joins(documents))
            for detection in elastic.normalize_all(documents, self.joins):
                self.found.setdefault(detection["detection_id"], detection)
            if len(documents) < elastic.PAGE:
                return

    def marker_of(self, detection: Mapping[str, Any]) -> str | None:
        if detection["marker"]:
            return detection["marker"]
        raw = detection.get("raw") or {}
        return (self.joins.get(f"{raw.get('flow_id')}/{raw.get('tx_id')}") or {}).get("marker")

    def of(self, marker: str) -> list[dict[str, str]]:
        return [{"engine": ENGINE_OF[detection["source"]], "signature": str(detection["signature"]),
                 "rule": rule_of(detection)}
                for detection in self.found.values() if self.marker_of(detection) == marker]
