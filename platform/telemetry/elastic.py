from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

from cr.config import ElasticConfig
from cr.errors import Unavailable
from domain.types import LIMITED_STATUSES, MODSECURITY_STATUSES

MARKER_HEADER = "X-Request-ID"
_MARKER_KEY = MARKER_HEADER.lower()
LOGGED_MARKER = re.compile(r"[A-Za-z0-9._:-]{1,128}")

FETCH_TIMEOUT = 10.0

EDGE_MODULE = "edge_record"
AUDIT_MODULE = "kali_audit"
ALERT_MODULES = ("suricata", "modsecurity", EDGE_MODULE)
NGINX_ALONE_STATUSES = LIMITED_STATUSES | {404}
PROXY_ADDRESSES = ("10.30.0.1",)
SECRULES_ENFORCING = "Enabled"
PAGE = 1000
LATE_SECONDS = 30.0
EVENT_TIME = "@timestamp"
INGESTED = "event.ingested"
SETTLE_SECONDS = 15.0
PIPELINE_TRIES = 150
PIPELINE_PAUSE = 2.0
SHARD_WAITS = (0.25, 0.5, 1.0)
SHARDS_NOT_STARTED = ("missing shards", "no_shard_available_action_exception")


class ElasticUnavailable(Unavailable):
    code = "elastic_unavailable"


class ShardsNotStarted(ElasticUnavailable):
    pass


class IndexMissing(ElasticUnavailable):
    pass


def searched_together(*indices: str) -> str:
    return ",".join(indices)


def _posted(url: str, index: str, call: str, body: dict[str, Any]) -> requests.Response:
    try:
        response = requests.post(f"{url.rstrip('/')}/{index}/{call}", json=body, timeout=FETCH_TIMEOUT)
    except requests.RequestException as exc:
        raise ElasticUnavailable(f"could not reach Elasticsearch: {exc}") from exc
    if response.status_code == 404:
        raise IndexMissing(f"index {index!r} does not exist. Filebeat may not have shipped anything yet.")
    if response.status_code == 503 and any(said in response.text for said in SHARDS_NOT_STARTED):
        raise ShardsNotStarted(f"a shard of {index!r} is not started yet: {response.text[:500]}")
    if not response.ok:
        raise ElasticUnavailable(f"Elasticsearch returned {response.status_code}: {response.text[:500]}")
    return response

def normalize_all(
    documents: Sequence[tuple[str, dict[str, Any]]],
    joined: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    joins = joined_with(joined or {}, transaction_joins(documents))

    detections: list[dict[str, Any]] = []
    for doc_id, doc in documents:
        join = joins.get(_transaction_key(doc) or "") or {}
        for detection in normalize(doc_id, doc):
            if detection["marker"] is None and join.get("marker"):
                detection["marker"] = join["marker"]
            if detection["source"] == "suricata" and join.get("xff"):
                detection["src_ip"] = join["xff"]
            detections.append(detection)
    return detections


def transaction_joins(documents: Sequence[tuple[str, dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    joins: dict[str, dict[str, Any]] = {}
    for _, doc in documents:
        key = _transaction_key(doc)
        if key is None:
            continue
        marker, forwarded = suricata_marker(doc.get("http") or {}), forwarded_by_the_proxy(doc)
        if not marker and not forwarded:
            continue
        held = joins.setdefault(key, {"flow_id": doc["flow_id"], "tx_id": doc.get("tx_id")})
        if marker and not held.get("marker"):
            held["marker"] = marker
        if forwarded:
            held["xff"] = forwarded
    return joins


def forwarded_by_the_proxy(doc: dict[str, Any]) -> str | None:
    sent_by = doc.get("proxy_ip") or doc.get("src_ip")
    return doc.get("xff") if sent_by in PROXY_ADDRESSES else None


def joined_with(earlier: Mapping[str, Mapping[str, Any]],
                later: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    joins = {key: dict(join) for key, join in earlier.items()}
    for key, join in later.items():
        held = joins.setdefault(key, {})
        held.update({name: value for name, value in join.items() if name != "marker" or not held.get("marker")})
    return joins


def _transaction_key(doc: dict[str, Any]) -> str | None:
    flow_id = doc.get("flow_id")
    if flow_id is None:
        return None
    return f"{flow_id}/{doc.get('tx_id')}"


def normalize(doc_id: str, doc: dict[str, Any]) -> list[dict[str, Any]]:
    source = (doc.get("event") or {}).get("module")
    if source == "suricata":
        return _normalize_suricata(doc_id, doc)
    if source == "modsecurity":
        return _normalize_modsecurity(doc_id, doc)
    if source == EDGE_MODULE:
        return _normalize_access(doc_id, doc)
    return []


def last_status(value: Any) -> str:
    return str(value or "").rpartition(",")[2].strip(" -")


def access_record(doc_id: str, doc: dict[str, Any]) -> dict[str, Any]:
    status = _as_int((doc.get("http") or {}).get("status") or doc.get("status")) or 0
    site = last_status(doc.get("site_status"))
    return {
        "id": doc_id,
        "at": _parse_time(doc.get("time")) or _parse_time(doc.get("@timestamp")),
        "source_ip": doc.get("client_ip"),
        "status": status,
        "refused": status in MODSECURITY_STATUSES and site != str(status),
        "marker": logged_marker(doc.get("request_id")),
        "request": doc.get("request", ""),
        "host": doc.get("vhost") or None,
        "took": _as_seconds(doc.get("request_time")),
        "logged": _epoch_time(doc.get("msec")),
    }


def refused_by_the_site(documents: Sequence[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    records = [access_record(doc_id, doc) for doc_id, doc in documents
               if (doc.get("event") or {}).get("module") == EDGE_MODULE]
    return [record for record in records if record["status"] in MODSECURITY_STATUSES and not record["refused"]]


def _normalize_access(doc_id: str, doc: dict[str, Any]) -> list[dict[str, Any]]:
    record = access_record(doc_id, doc)
    return [_access_refusal(record, doc)] if record["refused"] else []


def _access_refusal(record: Mapping[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
    return {"detection_id": record["id"], "source": "nginx", "signature": f"{record['status']} {record['request']}",
            "timestamp": record["at"], "src_ip": record["source_ip"],
            "marker": record["marker"], "blocked": True, "raw": doc}


def refused_by_nginx_alone(documents: Sequence[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    unasked = [(access_record(doc_id, doc), doc) for doc_id, doc in documents
               if (doc.get("event") or {}).get("module") == EDGE_MODULE and not last_status(doc.get("site_status"))]
    return [_access_refusal(record, doc) for record, doc in unasked if record["status"] in NGINX_ALONE_STATUSES]


def _normalize_suricata(doc_id: str, doc: dict[str, Any]) -> list[dict[str, Any]]:
    if doc.get("event_type") != "alert":
        return []

    alert = doc.get("alert") or {}
    return [
        {
            "detection_id": doc_id,
            "source": "suricata",
            "signature": alert.get("signature", ""),
            "timestamp": _parse_time(doc.get("timestamp")),
            "src_ip": doc.get("src_ip"),
            "marker": suricata_marker(doc.get("http") or {}),
            "blocked": str(alert.get("action") or "") == "blocked",
            "raw": doc,
        }
    ]

def _normalize_modsecurity(doc_id: str, doc: dict[str, Any]) -> list[dict[str, Any]]:
    transaction = doc.get("transaction") or {}
    messages = transaction.get("messages") or []
    if not messages:
        return []

    request = transaction.get("request") or {}
    marker = _header_lookup(request.get("headers") or {})
    timestamp = _parse_time(transaction.get("time_stamp")) or _parse_time(doc.get("@timestamp"))
    src_ip = transaction.get("client_ip")
    refused = (_as_int((transaction.get("response") or {}).get("http_code")) in MODSECURITY_STATUSES
               and (transaction.get("producer") or {}).get("secrules_engine") == SECRULES_ENFORCING)

    detections = []
    for position, message in enumerate(messages):
        details = message.get("details") or {}
        signature = message.get("message") or f"ruleId {details.get('ruleId')}"

        detections.append(
            {
                "detection_id": f"{doc_id}:{position}",
                "source": "modsecurity",
                "signature": signature,
                "timestamp": timestamp,
                "src_ip": src_ip,
                "marker": marker,
                "blocked": refused,
                "raw": dict(message, request=request),
            }
        )
    return detections


def logged_marker(value: Any) -> str | None:
    return value if isinstance(value, str) and LOGGED_MARKER.fullmatch(value) else None


def suricata_marker(http: dict[str, Any]) -> str | None:
    for header in http.get("request_headers") or []:
        if str(header.get("name", "")).lower() == _MARKER_KEY:
            return logged_marker(header.get("value"))
    return None

def _header_lookup(headers: dict[str, Any]) -> str | None:
    return next(
        (logged_marker(v) for k, v in headers.items() if str(k).lower() == _MARKER_KEY and v), None
    )

def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value)
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        pass
    try:
        return datetime.strptime(text, "%a %b %d %H:%M:%S %Y").replace(tzinfo=timezone.utc)
    except ValueError:
        return None

def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _epoch_time(value: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(float(value), timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _as_seconds(value: Any) -> float:
    try:
        return max(float(value), 0.0)
    except (TypeError, ValueError):
        return 0.0


def _stamp(value: Any) -> datetime | None:
    parsed = _parse_time(value)
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _seen_of(cursor: Mapping[str, Any]) -> dict[str, str]:
    seen = cursor.get("seen") or {}
    if isinstance(seen, Mapping):
        return {str(doc_id): str(at) for doc_id, at in seen.items()}
    return {str(doc_id): str(cursor.get("at") or "") for doc_id in seen}


def _lower_bound(at: Any) -> str | None:
    moment = _stamp(at)
    if moment is None:
        return str(at) if at else None
    return _iso(moment - timedelta(seconds=LATE_SECONDS))


def _range(field_name: str, bounds: dict[str, str]) -> dict[str, Any]:
    return {"range": {field_name: bounds}}


def _field_of(source: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        source = source.get(part) if isinstance(source, dict) else None
    return source


def _sorted_at(hit: dict, by: str = EVENT_TIME) -> Any:
    return (hit.get("sort") or [None])[0] or _field_of(hit.get("_source", {}), by)


EARLIEST = datetime.min.replace(tzinfo=timezone.utc)


def _later(one: Any, other: Any) -> Any:
    if not one:
        return other
    return one if (_stamp(one) or EARLIEST) > (_stamp(other) or EARLIEST) else other


def _kept_seen(seen: dict[str, str], last: Any) -> dict[str, str]:
    newest = _stamp(last)
    if newest is None:
        return seen
    oldest = newest - timedelta(seconds=LATE_SECONDS)
    return {doc_id: at for doc_id, at in seen.items() if (_stamp(at) or newest) >= oldest}


def _documents(hits: list[dict]) -> list[tuple[str, dict[str, Any]]]:
    return [(hit["_id"], hit.get("_source", {})) for hit in hits]


def _of_modules(modules: Sequence[str]) -> dict[str, Any]:
    if not modules:
        raise ValueError("a search names the modules it reads")
    return {"terms": {"event.module": list(modules)}}


def _search(url: str, index: str, filters: list[dict], size: int, must_not: list[dict] | None = None,
            by: str = EVENT_TIME) -> list[dict]:
    body = {
        "size": size,
        "track_total_hits": False,
        "_source": {"excludes": ["message"]},
        "sort": [{by: {"order": "asc", "format": "strict_date_optional_time_nanos", "unmapped_type": "date"}}],
        "query": {"bool": {"filter": filters, "must_not": must_not or []}},
    }
    for wait in (*SHARD_WAITS, None):
        try:
            return _posted(url, index, "_search?allow_partial_search_results=false&ignore_unavailable=true",
                           body).json().get(
                "hits", {}).get("hits", [])
        except ShardsNotStarted:
            if wait is None:
                raise
            time.sleep(wait)
    return []


def fetch_after(url: str, index: str, cursor: dict | None = None, size: int = PAGE, *,
                modules: Sequence[str], last: bool = False) -> tuple[list[tuple[str, dict[str, Any]]], dict]:
    previous = dict(cursor or {})
    lowest = _lower_bound(previous.get("at"))
    filters = [{"exists": {"field": INGESTED}}, *([_range(INGESTED, {"gte": lowest})] if lowest else []),
               _of_modules(modules)]
    try:
        hits = _search(url, index, filters, size, [{"ids": {"values": sorted(_seen_of(previous))}}], by=INGESTED)
    except ShardsNotStarted:
        if last:
            raise
        return [], previous
    if not hits:
        return [], previous
    latest = _later(previous.get("at"), _sorted_at(hits[-1], INGESTED))
    seen = {**_seen_of(previous), **{hit["_id"]: str(_sorted_at(hit, INGESTED)) for hit in hits}}
    return _documents(hits), {"at": latest, "seen": _kept_seen(seen, latest)}


def cursor_time(cursor: Mapping[str, Any]) -> datetime | None:
    return _stamp(cursor.get("at"))


def _rest_of_moment(url: str, index: str, at: Any, filters: list[dict], size: int,
                    hits: list[dict]) -> list[dict]:
    while True:
        page = _search(url, index, [_range(EVENT_TIME, {"gte": at, "lte": at}), *filters], size,
                       [{"ids": {"values": [hit["_id"] for hit in hits]}}])
        hits = hits + page
        if len(page) < size:
            return hits


def settled_after(url: str, index: str, since: str, until: datetime, size: int = PAGE, *,
                  modules: Sequence[str]) -> tuple[list[tuple[str, dict[str, Any]]], str]:
    of_module = [_of_modules(modules)]
    try:
        hits = _search(url, index, [_range(EVENT_TIME, {"gte": since, "lt": _iso(until)}), *of_module], size)
        if len(hits) < size:
            return _documents(hits), _later(since, _iso(until))
        last = _sorted_at(hits[-1])
        whole = [hit for hit in hits if _sorted_at(hit) != last]
        if whole:
            return _documents(whole), str(last)
        hits = _rest_of_moment(url, index, last, of_module, size, hits)
    except ShardsNotStarted:
        return [], since
    return _documents(hits), _iso((_stamp(last) or until) + timedelta(milliseconds=1))


def logged_since(url: str, index: str, since: datetime, *, modules: Sequence[str]) -> bool:
    try:
        return bool(_search(url, index, [_range(EVENT_TIME, {"gte": _iso(since)}), _of_modules(modules)], 1))
    except IndexMissing:
        return False


def access_events(url: str, index: str, cursor: dict | None = None,
                  size: int = PAGE) -> tuple[list[dict[str, Any]], dict]:
    documents, moved = fetch_after(url, index, cursor, size, modules=(EDGE_MODULE,))
    return [access_record(doc_id, doc) for doc_id, doc in documents
            if (doc.get("event") or {}).get("module") == EDGE_MODULE], moved


def settled_access_events(url: str, index: str, since: str, now: datetime | None = None,
                           size: int = PAGE) -> tuple[list[dict[str, Any]], str]:
    until = (now or datetime.now(timezone.utc)) - timedelta(seconds=SETTLE_SECONDS)
    documents, moved = settled_after(url, index, since, until, size, modules=(EDGE_MODULE,))
    return [access_record(doc_id, doc) for doc_id, doc in documents
            if (doc.get("event") or {}).get("module") == EDGE_MODULE], moved


def audit_records(url: str, index: str, since: datetime, until: datetime,
                  size: int = PAGE) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    moved = _iso(since)
    while True:
        try:
            documents, later = settled_after(url, index, moved, until, size, modules=(AUDIT_MODULE,))
        except IndexMissing:
            return found
        found += [{"id": doc_id, "at": _parse_time(doc.get("@timestamp")),
                   "record": str((doc.get("audit") or {}).get("record") or "")}
                  for doc_id, doc in documents if (doc.get("event") or {}).get("module") == AUDIT_MODULE]
        if not documents or later == moved:
            return found
        moved = later


def pipeline_endpoint(config: ElasticConfig) -> str:
    return f"{config.url.rstrip('/')}/_ingest/pipeline/{config.pipeline}"


def register_pipeline(config: ElasticConfig, tries: int = PIPELINE_TRIES,
                      pause: Callable[[float], None] = time.sleep) -> bool:
    return _put_until_taken(pipeline_endpoint(config), Path(config.pipeline_file).read_bytes(), tries, pause)


def retention_policy(config: ElasticConfig) -> dict[str, Any]:
    return {"policy": {"phases": {
        "hot": {"actions": {"rollover": {"max_age": config.rollover_after}}},
        "delete": {"min_age": f"{config.retention_days}d", "actions": {"delete": {}}},
    }}}


def command_template(config: ElasticConfig) -> dict[str, Any]:
    return {"index_patterns": [config.command_index.format(slot="*")], "data_stream": {}, "priority": 150,
            "template": {"settings": {"index.lifecycle.name": config.lifecycle}}}


def register_retention(config: ElasticConfig, tries: int = PIPELINE_TRIES,
                       pause: Callable[[float], None] = time.sleep) -> bool:
    base = config.url.rstrip("/")
    for url, body in ((f"{base}/_ilm/policy/{config.lifecycle}", retention_policy(config)),
                      (f"{base}/_index_template/{config.command_template}", command_template(config))):
        if not _put_until_taken(url, json.dumps(body).encode(), tries, pause):
            return False
    streams = _data_streams(base, config.retained)
    if streams is None:
        return False
    if not streams:
        return True
    return _put_until_taken(f"{base}/{','.join(streams)}/_settings",
                            json.dumps({"index.lifecycle.name": config.lifecycle}).encode(), tries, pause)


def _data_streams(base: str, patterns: Sequence[str]) -> list[str] | None:
    try:
        answer = requests.get(f"{base}/_data_stream/{','.join(patterns)}", timeout=FETCH_TIMEOUT)
    except requests.RequestException:
        return None
    if answer.status_code == 404:
        return []
    if answer.status_code >= 300:
        return None
    return sorted(stream["name"] for stream in answer.json().get("data_streams") or ())


def _put_until_taken(url: str, body: bytes, tries: int, pause: Callable[[float], None]) -> bool:
    for _ in range(tries):
        try:
            answer = requests.put(url, data=body, timeout=FETCH_TIMEOUT, headers={"Content-Type": "application/json"})
            if answer.status_code < 300:
                return True
        except requests.RequestException:
            pass
        pause(PIPELINE_PAUSE)
    return False
