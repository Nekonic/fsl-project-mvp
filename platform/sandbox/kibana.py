import fnmatch
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from cr import strings
from cr.config import KibanaConfig, build

BASE_PATH = "/kibana"
DATA_VIEW = "logs"
ALERT_SEARCH = "alerts"
SESSION_COLUMNS = ("rule_id", "rule", "source_ip", "log_source", "event_type", "url", "status")
SESSION_SEARCH = "events"
SESSION_SEARCH_TITLE = "Events"
SESSION_MAP = "source-map"
SOURCE_PLACE = "source_location"
EVERY_REQUEST = 'log_source : "nginx_access"'
WHOLE_WORLD = {"zoom": 1.15, "center": {"lon": 15, "lat": 22}}
MAP_VIEW_REFERENCE = "layer_1_source_index_pattern"
SOURCE_DOT = "#0969DA"
DOT_EDGE = "#FFFFFF"
SETTINGS = {
    "defaultRoute": f"/app/discover#/view/{ALERT_SEARCH}", "metaFields": ["_source"], "dateFormat:tz": "Asia/Seoul",
    "doc_table:highlight": False,
}
SINGLE_LINE_ROWS = 0
SINGLE_LINE_HEADERS = 1
DISCOVER_VIEW = "/app/discover#/view/{search}"
REFRESH_EVERY_MS = 10_000
REFRESH_PAUSED = f"?_g=(refreshInterval:(pause:!t,value:{REFRESH_EVERY_MS}))"
SPACE_SETTINGS = {
    "metaFields": ["_source"], "dateFormat:tz": "Asia/Seoul",
    "enableESQL": False, "defaultColumns": list(SESSION_COLUMNS), "bfetch:disable": True,
    "dateFormat": "MM-DD HH:mm:ss.SSS", "discover:rowHeightOption": SINGLE_LINE_ROWS, "doc_table:highlight": False,
    "timepicker:timeDefaults": json.dumps({"from": "now-1h", "to": "now"}),
    "timepicker:refreshIntervalDefaults": json.dumps({"pause": False, "value": REFRESH_EVERY_MS}),
}
SPACE_FEATURES_OFF = (
    "enterpriseSearch", "enterpriseSearchApplications", "enterpriseSearchAnalytics", "searchSynonyms",
    "searchQueryRules", "dashboard", "canvas", "ml", "logs", "visualize", "infrastructure", "apm", "uptime",
    "siemV2", "securitySolutionCasesV3", "securitySolutionTimeline", "securitySolutionNotes", "observabilityCasesV3",
    "slo", "dev_tools", "advancedSettings", "indexPatterns", "filesManagement", "savedObjectsManagement",
    "savedObjectsTagging", "osquery", "actions", "generalCasesV3", "guidedOnboardingFeature", "rulesSettings",
    "maintenanceWindow", "stackAlerts", "fleetv2", "fleet", "monitoring", "streams", "manageReporting", "dataQuality",
)
SESSION_VIEW_NAME = "logs-*"
SPACE_NAME = "SOC"
SPACE_PREFIX = "soc-"
COLUMN_WIDTHS = {
    "@timestamp": 150, "rule_id": 100, "rule": 200, "source_ip": 115, "log_source": 110, "event_type": 120, "status": 90,
}
HIDDEN_FIELDS = (
    "_index", "event.*", "log.*", "message", "agent.*", "ecs.*", "host", "host.*",
    "input.*", "error.*", "http.request_headers*", "transaction.*", "flow_id", "tx_id", "pcap_cnt", "in_iface",
    "pkt_src", "community_id", "metadata.*", "src_ip", "dest_ip", "alert.signature", "alert.signature_id",
    "http.*", "data_stream.*",
)
SHOWN_AS_TEXT = ("src_port", "dest_port", "alert.gid", "alert.rev")
REQUEST_HEADERS_SHOWN = (
    "Host", "User-Agent", "Accept", "Accept-Language", "Accept-Encoding", "Referer", "Cookie", "Content-Type",
    "Content-Length", "Origin", "X-Forwarded-For", "X-Forwarded-Proto", "X-Real-IP",
)
NO_RULE = "-"
MARKER_HEADER = "x-request-id"
ATTEMPTS = 60
NOT_READY = (502, 503, 504)
PAUSE = 5
VIEW_RETRY = 10
VIEWS = {}
GATED = re.compile(r"/kibana/s/(?P<space>[a-z0-9-]+)/(?P<route>(?:api|internal)(?:/(?:[A-Za-z0-9_=*-]|%3[Dd])+)+)")
DISCOVER_READS = {
    "GET": frozenset({
        "api/banners/info", "api/licensing/info", "api/saved_objects_tagging/tags",
        "api/index_patterns/has_user_index_pattern", "internal/data_views/has_data_views",
        "internal/spaces/_active_space", "internal/telemetry/config",
        "internal/kibana/settings", "internal/security/me", "internal/security/session",
        "internal/security/security_checkup/state", "internal/core/pricing",
    }),
    "POST": frozenset({
        "api/core/capabilities", "api/ui_counters/_report", "internal/licensing/feature_usage/register",
        "api/content_management/rpc/get", "api/content_management/rpc/search", "api/content_management/rpc/mSearch",
    }),
}
EMPTY_READS = {
    "internal/saved_query/_count": b"0",
    "internal/security/user_profile": json.dumps({"uid": "", "enabled": False, "user": {"username": ""}, "data": {},
                                                  "labels": {}}).encode(),
    "api/alerting/rule_types": b"[]",
}
INDEX_RESOLVED = re.compile(r"internal/index-pattern-management/resolve_index/[A-Za-z0-9_*-]+")
NO_INDEX_RESOLVED = json.dumps({"indices": [], "aliases": [], "data_streams": []}).encode()
INDEX_PROBE_KEYS = frozenset({"index", "body", "ignore_unavailable", "expand_wildcards"})
PATTERN_IN_QUERY = frozenset({("GET", "internal/data_views/fields"), ("POST", "internal/data_views/_fields_for_wildcard")})
SUGGESTIONS = re.compile(r"internal/kibana/suggestions/values/(?P<index>[a-z0-9*-]+)")
SEARCH = re.compile(r"internal/search/ese(?:/(?P<id>(?:[A-Za-z0-9_=-]|%3[Dd])+))?")
QUERY_PAIR = re.compile(r"(?P<name>[A-Za-z_]+)=(?P<value>[^&]*)")
REACHES_PAST_THE_INDEX = frozenset({"index", "_index", "indices", "namespace", "namespaces", "target_index"})
QUERIES_READING_WHAT_THE_GATE_CANNOT_SEE = frozenset({"wrapper", "more_like_this", "percolate", "pinned",
                                                      "indexed_shape", "rule_query", "ruleset_id", "ruleset_ids"})
PARAMS_DISCOVER_SENDS = frozenset({"index", "body", "size", "track_total_hits", "preference"})
BODY_DISCOVER_SENDS = frozenset({"query", "aggs", "size", "sort", "search_after", "fields", "_source", "stored_fields",
                                 "script_fields", "runtime_mappings", "version", "timeout"})
TIME_FIELD = "@timestamp"
AGGREGATION_KEYS = ("aggs", "aggregations")
AGGREGATIONS_DISCOVER_SENDS = {
    "date_histogram": frozenset({"field", "fixed_interval", "calendar_interval", "time_zone", "min_doc_count",
                                 "extended_bounds", "format"}),
    "histogram": frozenset({"field", "interval", "min_doc_count", "extended_bounds"}),
    "terms": frozenset({"field", "size", "shard_size", "order", "min_doc_count", "missing"}),
    "filters": frozenset({"filters", "other_bucket", "other_bucket_key"}),
    "sampler": frozenset({"shard_size"}),
    "min": frozenset({"field", "format"}),
    "max": frozenset({"field", "format"}),
    "value_count": frozenset({"field"}),
    "random_sampler": frozenset({"probability", "seed"}),
    "cardinality": frozenset({"field"}),
    "stats": frozenset({"field"}),
    "percentiles": frozenset({"field", "percents", "keyed"}),
}
GRID_CELL = "geotile_grid"
GRID_CELL_SETTINGS = frozenset({"bounds", "field", "precision"})
AGGREGATIONS_MAPS_SENDS = {
    GRID_CELL: GRID_CELL_SETTINGS | {"size", "shard_size"},
    "geo_centroid": frozenset({"field"}),
    "geo_bounds": frozenset({"field"}),
}
AGGREGATIONS_SENT = AGGREGATIONS_DISCOVER_SENDS | AGGREGATIONS_MAPS_SENDS
GRID_AGGREGATION = "composite"
GRID_SETTINGS = frozenset({"size", "sources", "after"})
FILTER_AGGREGATION = "filter"
EMPTY_BUCKETS_FROM_BOUNDS = frozenset({"date_histogram", "histogram"})
SUGGESTED_BY_AGGREGATION = "terms_agg"
BACKING_INDEX = ".ds-{}"
FORWARDED_HEADERS = frozenset({"content-type", "accept", "elastic-api-version"})
FORWARDED_PREFIXES = ("kbn-", "x-elastic-", "x-kbn-")
ANSWER_HEADERS = ("Content-Type", "elastic-api-version", "kbn-license-sig", "kbn-name", "Cache-Control")
GATE_TIMEOUT = 120


class Refused(Exception):
    pass


def import_request(base, ndjson):
    boundary = uuid.uuid4().hex
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="objects.ndjson"\r\n'
        "Content-Type: application/ndjson\r\n\r\n"
    ).encode() + ndjson + f"\r\n--{boundary}--\r\n".encode()
    return urllib.request.Request(
        f"{base.rstrip('/')}/api/saved_objects/_import?overwrite=true",
        data=body, method="POST",
        headers={"kbn-xsrf": "cr", "Content-Type": f"multipart/form-data; boundary={boundary}"},
    )


def status_request(base):
    return urllib.request.Request(f"{base.rstrip('/')}/api/status")


def settings_request(base, changes=None):
    return urllib.request.Request(
        f"{base.rstrip('/')}/api/kibana/settings",
        data=json.dumps({"changes": changes or SETTINGS}).encode(), method="POST",
        headers={"kbn-xsrf": "cr", "Content-Type": "application/json"},
    )


def space_request(base, space, create):
    path = "/api/spaces/space" if create else f"/api/spaces/space/{space}"
    body = {"id": space, "name": SPACE_NAME, "disabledFeatures": list(SPACE_FEATURES_OFF)}
    return urllib.request.Request(
        f"{base.rstrip('/')}{path}", data=json.dumps(body).encode(), method="POST" if create else "PUT",
        headers={"kbn-xsrf": "cr", "Content-Type": "application/json"},
    )


def space_base(base, space):
    return f"{base.rstrip('/')}/s/{space}"


def ensure_space(base, space, send):
    try:
        send(space_request(base, space, create=True))
    except urllib.error.HTTPError as exc:
        with exc:
            if exc.code != 409:
                raise
        send(space_request(base, space, create=False))


def settle(base, ndjson, send):
    send(status_request(base))
    imported = send(import_request(base, ndjson))
    if not imported.get("success"):
        raise Refused(f"saved objects import failed: {imported.get('errors')}")
    send(settings_request(base))
    return imported.get("successCount", 0)


def send_json(request):
    with urllib.request.urlopen(request, timeout=10) as answer:
        return json.loads(answer.read() or b"{}")


def session_view_id(pattern):
    return SPACE_PREFIX + re.sub(r"[^a-z0-9]+", "-", pattern.lower()).strip("-")


def _value(field):
    return f"(doc.containsKey('{field}') && doc['{field}'].size() > 0 ? String.valueOf(doc['{field}'].value) : '')"


def _literal(text):
    return json.dumps(text)


def log_source_script():
    return f"String module = {_value('event.module')}; if (module != '') {{ emit(module); }}"


def sensor_script(waf):
    return (
        f"String module = {_value('event.module')}; "
        f"if (module == 'modsecurity' || module == 'nginx_access') {{ emit({_literal(waf)}); }} "
        f"else if (module == 'suricata') {{ String leg = {_value('in_iface')}; if (leg != '') {{ emit(leg); }} }}"
    )


def request_headers_script():
    return (
        "def http = params['_source']['http']; "
        "if (http instanceof Map && http['request_headers'] instanceof List) { "
        "for (def header : http['request_headers']) { "
        "if (header instanceof Map && header['name'] != null "
        f"&& !String.valueOf(header['name']).equalsIgnoreCase({_literal(MARKER_HEADER)})) {{ "
        "emit(String.valueOf(header['name']) + ': ' + String.valueOf(header['value'])); } } }"
    )


def header_field(name):
    return name.lower().replace("-", "_")


def request_header_script():
    shown = ", ".join(f"{_literal(name.lower())}: {_literal(header_field(name))}" for name in REQUEST_HEADERS_SHOWN)
    return (
        f"Map shown = [{shown}]; "
        "def http = params['_source']['http']; "
        "if (http instanceof Map && http['request_headers'] instanceof List) { "
        "for (def header : http['request_headers']) { "
        "if (header instanceof Map && header['name'] != null) { "
        "String key = String.valueOf(header['name']).toLowerCase(); "
        "if (shown.containsKey(key)) { emit((String) shown.get(key), String.valueOf(header['value'])); } } } } "
        "else if (params['_source']['xff'] != null && shown.containsKey('x-forwarded-for')) { "
        "emit((String) shown.get('x-forwarded-for'), String.valueOf(params['_source']['xff'])); } "
        "def transaction = params['_source']['transaction']; "
        "def sent = transaction instanceof Map && transaction['request'] instanceof Map "
        "? transaction['request']['headers'] : null; "
        "if (sent instanceof Map) { for (def entry : sent.entrySet()) { "
        "String key = String.valueOf(entry.getKey()).toLowerCase(); "
        "if (shown.containsKey(key)) { emit((String) shown.get(key), String.valueOf(entry.getValue())); } } }"
    )


def request_body_script():
    return (
        "def transaction = params['_source']['transaction']; "
        "def request = transaction instanceof Map ? transaction['request'] : null; "
        "if (request instanceof Map && request['body'] != null && String.valueOf(request['body']) != '') { "
        "emit(String.valueOf(request['body'])); }"
    )


def _each_waf_message(emitted):
    return (
        "def transaction = params['_source']['transaction']; "
        "def messages = transaction instanceof Map ? transaction['messages'] : null; "
        "int found = 0; "
        "if (messages instanceof List) { for (def message : messages) { if (message instanceof Map) { "
        "String id = message['details'] instanceof Map && message['details']['ruleId'] != null "
        "? String.valueOf(message['details']['ruleId']) : ''; "
        "String said = message['message'] != null ? String.valueOf(message['message']) : ''; "
        f"emit({emitted}); found++; }} }} }} "
        f"if (found == 0) {{ emit({_literal(NO_RULE)}); }}"
    )


ERROR_MODULE = "nginx_error"
ERROR_RULE_ID = ('[id "', '"]')
ERROR_RULE_MESSAGE = ('[msg "', '"]')
ERROR_CLIENT = ("client: ", ",")


def _error_line():
    return (
        "def error = params['_source']['error']; "
        "String line = error instanceof Map && error['message'] != null ? String.valueOf(error['message']) : ''; "
    )


def _between(name, marks):
    opening, closing = marks
    return (
        f"String {name} = ''; int {name}At = line.indexOf({_literal(opening)}); "
        f"if ({name}At >= 0) {{ int {name}From = {name}At + {len(opening)}; "
        f"int {name}To = line.indexOf({_literal(closing)}, {name}From); "
        f"if ({name}To > {name}From) {{ {name} = line.substring({name}From, {name}To); }} }} "
    )


def _error_rule_id():
    return _error_line() + _between("id", ERROR_RULE_ID) + "if (id != '') { emit(id); }"


def _error_rule():
    return (
        _error_line() + _between("id", ERROR_RULE_ID) + _between("said", ERROR_RULE_MESSAGE)
        + "int body = line.indexOf(': *'); int text = body >= 0 ? line.indexOf(' ', body + 3) : -1; "
        + "String told = (text > 0 ? line.substring(text + 1) : line).trim(); "
        + "if (said != '') { emit((id + ' ' + said).trim()); } else if (told != '') { emit(told); }"
    )


def error_source_ip_script(shared):
    return (
        f"String module = {_value('event.module')}; "
        f"if (module == {_literal(ERROR_MODULE)}) {{ {_error_line()}{_between('client', ERROR_CLIENT)}"
        f"if (client != '') {{ emit(client); }} }} else {{ {shared} }}"
    )


WAF_RULE_IDS = "transaction.messages.details.ruleId"


def _each_waf_rule_id():
    return (
        f"if (doc.containsKey({_literal(WAF_RULE_IDS)}) && doc[{_literal(WAF_RULE_IDS)}].size() > 0) {{ "
        f"for (def id : doc[{_literal(WAF_RULE_IDS)}]) {{ emit(String.valueOf(id)); }} }} "
        f"else {{ emit({_literal(NO_RULE)}); }}"
    )


def rule_id_script():
    return (
        f"String module = {_value('event.module')}; "
        f"if (module == {_literal(ERROR_MODULE)}) {{ {_error_rule_id()} }} "
        f"else if (module == 'modsecurity') {{ {_each_waf_rule_id()} }} "
        f"else if (doc.containsKey('alert.signature_id') && doc['alert.signature_id'].size() > 0) {{ "
        "emit(String.valueOf(doc['alert.signature_id'].value)); }"
    )


def rule_script():
    paired = "(id + ' ' + said).trim()"
    return (
        f"String module = {_value('event.module')}; "
        f"if (module == {_literal(ERROR_MODULE)}) {{ {_error_rule()} }} "
        f"else if (module == 'modsecurity') {{ {_each_waf_message(paired)} }} "
        f"else if (doc.containsKey('alert.signature') && doc['alert.signature'].size() > 0) {{ "
        f"emit(({_value('alert.signature_id')} + ' ' + String.valueOf(doc['alert.signature'].value)).trim()); }}"
    )


def shared_runtime(ndjson):
    for line in ndjson.splitlines():
        found = json.loads(line) if line.strip() else {}
        if found.get("id") == DATA_VIEW:
            return json.loads(found["attributes"]["runtimeFieldMap"])
    raise Refused(f"the saved objects hold no {DATA_VIEW} data view to take the runtime fields from")


def source_place_script():
    lat, lon = "doc['src_geo.location.lat']", "doc['src_geo.location.lon']"
    return (
        "if (doc.containsKey('src_geo.location.lat') && doc.containsKey('src_geo.location.lon') "
        f"&& {lat}.size() > 0 && {lon}.size() > 0) {{ emit({lat}.value, {lon}.value); }}"
    )


def session_view(pattern, waf, runtime):
    fields = dict(runtime) | {
        "rule": {"type": "keyword", "script": {"source": rule_script()}},
        "rule_id": {"type": "keyword", "script": {"source": rule_id_script()}},
        "log_source": {"type": "keyword", "script": {"source": log_source_script()}},
        "source_ip": {"type": "keyword",
                      "script": {"source": error_source_ip_script(runtime["source_ip"]["script"]["source"])}},
        SOURCE_PLACE: {"type": "geo_point", "script": {"source": source_place_script()}},
        "sensor": {"type": "keyword", "script": {"source": sensor_script(waf)}},
        "request_headers": {"type": "keyword", "script": {"source": request_headers_script()}},
        "request_body": {"type": "keyword", "script": {"source": request_body_script()}},
        "request_header": {
            "type": "composite", "script": {"source": request_header_script()},
            "fields": {header_field(name): {"type": "keyword"} for name in REQUEST_HEADERS_SHOWN},
        },
    }
    return {
        "type": "index-pattern",
        "id": session_view_id(pattern),
        "attributes": {
            "title": pattern,
            "name": SESSION_VIEW_NAME,
            "timeFieldName": "@timestamp",
            "allowNoIndex": True,
            "sourceFilters": json.dumps([{"value": hidden} for hidden in HIDDEN_FIELDS]),
            "fieldFormatMap": json.dumps({name: {"id": "string"} for name in SHOWN_AS_TEXT}),
            "runtimeFieldMap": json.dumps(fields),
        },
        "references": [],
        "managed": False,
        "coreMigrationVersion": "8.8.0",
        "typeMigrationVersion": "7.11.0",
    }


def session_search_id(view_id):
    return f"{SESSION_SEARCH}-{view_id}"


def space_settings(view_id):
    return SPACE_SETTINGS | {"defaultIndex": view_id,
                             "defaultRoute": DISCOVER_VIEW.format(search=session_search_id(view_id))}


def session_search(view):
    return {
        "type": "search",
        "id": session_search_id(view["id"]),
        "attributes": {
            "title": SESSION_SEARCH_TITLE,
            "columns": list(SESSION_COLUMNS),
            "grid": {"columns": {name: {"width": width} for name, width in COLUMN_WIDTHS.items()}},
            "sort": [["@timestamp", "desc"]],
            "hideChart": True,
            "rowHeight": SINGLE_LINE_ROWS,
            "headerRowHeight": SINGLE_LINE_HEADERS,
            "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps({
                "query": {"query": "", "language": "kuery"}, "filter": [],
                "indexRefName": "kibanaSavedObjectMeta.searchSourceJSON.index",
            })},
        },
        "references": [{"id": view["id"], "name": "kibanaSavedObjectMeta.searchSourceJSON.index",
                        "type": "index-pattern"}],
        "managed": False,
        "coreMigrationVersion": "8.8.0",
        "typeMigrationVersion": "10.4.0",
    }


def session_map_id(view_id):
    return f"{SESSION_MAP}-{view_id}"


def _fixed(**options):
    return {"type": "STATIC", "options": options}


def _world_layer():
    return {
        "id": "world", "label": None, "type": "EMS_VECTOR_TILE", "alpha": 1, "visible": True, "minZoom": 0, "maxZoom": 24,
        "includeInFitToBounds": True, "locale": "autoselect",
        "sourceDescriptor": {"type": "EMS_TMS", "isAutoSelect": True},
        "style": {"type": "EMS_VECTOR_TILE", "color": ""},
    }


def _source_layer():
    return {
        "id": "sources", "label": strings.line("kibana.map.source_ip"), "type": "GEOJSON_VECTOR", "joins": [], "alpha": 0.7, "visible": True,
        "minZoom": 0, "maxZoom": 24, "includeInFitToBounds": True,
        "sourceDescriptor": {
            "type": "ES_GEO_GRID", "id": "requests-by-place", "geoField": SOURCE_PLACE, "requestType": "point",
            "resolution": "MOST_FINE", "applyGlobalQuery": True, "applyGlobalTime": True, "applyForceRefresh": True,
            "indexPatternRefName": MAP_VIEW_REFERENCE,
            "metrics": [
                {"type": "count", "label": strings.line("kibana.map.requests")},
                {"type": "terms", "field": "source_ip", "label": strings.line("kibana.map.source_ip")},
                {"type": "terms", "field": "src_geo.country_name", "label": strings.line("kibana.map.country")},
            ],
        },
        "style": {"type": "VECTOR", "isTimeAware": True, "properties": {
            "fillColor": _fixed(color=SOURCE_DOT), "lineColor": _fixed(color=DOT_EDGE), "lineWidth": _fixed(size=1),
            "icon": _fixed(value="marker"), "iconOrientation": _fixed(orientation=0),
            "iconSize": {"type": "DYNAMIC", "options": {
                "minSize": 4, "maxSize": 24, "field": {"name": "doc_count", "origin": "source"},
                "fieldMetaOptions": {"isEnabled": False, "sigma": 3},
            }},
            "labelText": _fixed(value=""), "labelColor": _fixed(color="#000000"), "labelSize": _fixed(size=14),
            "labelBorderColor": _fixed(color=DOT_EDGE), "symbolizeAs": {"options": {"value": "circle"}},
            "labelBorderSize": {"options": {"size": "SMALL"}},
        }},
    }


def session_map(view):
    return {
        "type": "map",
        "id": session_map_id(view["id"]),
        "attributes": {
            "title": strings.line("kibana.map.title"),
            "description": "",
            "layerListJSON": json.dumps([_world_layer(), _source_layer()]),
            "mapStateJSON": json.dumps({**WHOLE_WORLD, "query": {"language": "kuery", "query": EVERY_REQUEST}, "filters": [],
                                        "settings": {"projection": "mercator"}}),
            "uiStateJSON": json.dumps({"isLayerTOCOpen": False, "openTOCDetails": []}),
        },
        "references": [{"id": view["id"], "name": MAP_VIEW_REFERENCE, "type": "index-pattern"}],
        "managed": False,
        "coreMigrationVersion": "8.8.0",
        "typeMigrationVersion": "8.4.0",
    }


def ensure_session_view(pattern, waf, config: KibanaConfig, send=None):
    try:
        with open(config.objects, "rb") as objects:
            view = session_view(pattern, waf, shared_runtime(objects.read()))
        send = send or send_json
        ensure_space(config.url, view["id"], send)
        lines = "\n".join(json.dumps(found) for found in (view, session_search(view), session_map(view))).encode()
        imported = send(import_request(space_base(config.url, view["id"]), lines))
        if not imported.get("success"):
            raise Refused(f"Kibana refused the data view for {pattern}: {imported.get('errors')}")
        send(settings_request(space_base(config.url, view["id"]), space_settings(view["id"])))
        return view["id"]
    except (Refused, OSError, ValueError, KeyError) as exc:
        print(f"kibana: no session data view for {pattern}: {exc}", flush=True)
        return None


def session_view_ready(pattern, waf, config: KibanaConfig, send=None, now=time.monotonic, again=False):
    made, at = VIEWS.get(pattern, (False, None))
    if again or not made and (at is None or now() - at >= VIEW_RETRY):
        made = ensure_session_view(pattern, waf, config, send) is not None
        VIEWS[pattern] = (made, now())
    return made


def _reaches_past_the_index(given):
    if isinstance(given, dict):
        named = REACHES_PAST_THE_INDEX & set(given)
        if named:
            return f"the request names {sorted(named)[0]!r}, which reads outside the session's indices"
        unseen = QUERIES_READING_WHAT_THE_GATE_CANNOT_SEE & set(given)
        if unseen:
            return f"the request names {sorted(unseen)[0]!r}, a query whose source the gate cannot check"
        given = list(given.values())
    if isinstance(given, list):
        return next((found for found in map(_reaches_past_the_index, given) if found), None)
    return None


def _ours(index, pattern):
    return isinstance(index, str) and (pattern is None or index == pattern)


def _query_pairs(query):
    pairs = [QUERY_PAIR.fullmatch(part) for part in query.split("&") if part]
    return None if not all(pairs) else [(pair["name"], pair["value"]) for pair in pairs]


def _backing_index_of(named, pattern):
    return isinstance(named, str) and (
        pattern is None or any(fnmatch.fnmatchcase(named, own) for own in (pattern, BACKING_INDEX.format(pattern))))


def _own_index_term(clause, pattern):
    term = clause.get("term") if isinstance(clause, dict) and len(clause) == 1 else None
    return isinstance(term, dict) and list(term) == ["_index"] and _backing_index_of(term["_index"], pattern)


def _without_own_index_terms(given, pattern):
    if isinstance(given, dict):
        return {key: _without_own_index_terms(value, pattern) for key, value in given.items()}
    if isinstance(given, list):
        return [_without_own_index_terms(one, pattern) for one in given if not _own_index_term(one, pattern)]
    return given


def _search_refusal(method, found, given, body, pattern):
    if method == "DELETE":
        return None if found["id"] and not body else "a search is cancelled by its id alone"
    params = given.get("params") if isinstance(given, dict) else None
    if not isinstance(params, dict) or not _ours(params.get("index"), pattern):
        return f"a search here reads {pattern or 'one index pattern'} alone"
    unsent = _not_as_discover_sends(params)
    if unsent:
        return unsent
    return _reaches_past_the_index([{key: value for key, value in given.items() if key != "params"},
                                    _without_own_index_terms(
                                        {key: value for key, value in params.items() if key != "index"}, pattern)])


def _not_as_discover_sends(params):
    search = params.get("body", {})
    if not isinstance(search, dict):
        return "a search body here is a JSON object"
    unsent = (set(params) - PARAMS_DISCOVER_SENDS) | (set(search) - BODY_DISCOVER_SENDS)
    if unsent:
        return f"the search names {sorted(unsent)[0]!r}, which Discover does not send"
    runtime = search.get("runtime_mappings", {})
    if not isinstance(runtime, dict) or TIME_FIELD in runtime:
        return f"the search defines {TIME_FIELD} anew, the field that holds it to the round's start"
    return _aggregation_tree_refusal(search["aggs"]) if "aggs" in search else None


def _aggregation_tree_refusal(named):
    if not isinstance(named, dict):
        return "aggregations here are an object of named aggregations"
    return next((found for found in map(_aggregation_refusal, named.values()) if found), None)


def _aggregation_refusal(aggregation):
    if not isinstance(aggregation, dict):
        return "an aggregation here is a JSON object"
    kinds = set(aggregation) - set(AGGREGATION_KEYS)
    if len(kinds) != 1:
        return "an aggregation here names exactly one aggregation type"
    kind = kinds.pop()
    refused = _settings_refusal(kind, aggregation[kind])
    nested = (_aggregation_tree_refusal(aggregation[listed]) for listed in AGGREGATION_KEYS if listed in aggregation)
    return refused or next((found for found in nested if found), None)


def _grid_refusal(settings):
    if not isinstance(settings, dict) or set(settings) - GRID_SETTINGS:
        return "a composite aggregation here is the grid of a map alone"
    sources = settings.get("sources")
    if not isinstance(sources, list) or len(sources) != 1 or not _grid_cell(sources[0]):
        return "a composite aggregation here splits by one map grid alone"
    return None


def _grid_cell(source):
    named = list(source.values()) if isinstance(source, dict) else []
    cell = named[0].get(GRID_CELL) if len(named) == 1 and isinstance(named[0], dict) and len(named[0]) == 1 else None
    return isinstance(cell, dict) and set(cell) <= GRID_CELL_SETTINGS


def _settings_refusal(kind, settings):
    if kind == FILTER_AGGREGATION:
        return None if isinstance(settings, dict) else "a filter aggregation takes one query"
    if kind == GRID_AGGREGATION:
        return _grid_refusal(settings)
    if kind not in AGGREGATIONS_SENT:
        return f"a {kind} aggregation is not one Discover or Maps sends"
    if not isinstance(settings, dict):
        return f"a {kind} aggregation takes an object of settings"
    unknown = set(settings) - AGGREGATIONS_SENT[kind]
    if unknown:
        return f"a {kind} aggregation here takes no {sorted(unknown)[0]!r}"
    if kind not in EMPTY_BUCKETS_FROM_BOUNDS and "min_doc_count" in settings and not _at_least_one(
            settings["min_doc_count"]):
        return f"a {kind} aggregation with min_doc_count below 1 lists terms the query does not match"
    return None


def _at_least_one(count):
    try:
        return float(count) >= 1
    except (TypeError, ValueError):
        return False


def _index_probe(given):
    params = given.get("params") if isinstance(given, dict) else None
    if not isinstance(params, dict) or not set(params) <= INDEX_PROBE_KEYS or not isinstance(params.get("index"), str):
        return False
    search = params.get("body")
    if not isinstance(search, dict) or set(search) != {"size", "aggs"} or search["size"] != 0:
        return False
    aggs = search["aggs"]
    indices = aggs.get("indices") if isinstance(aggs, dict) and list(aggs) == ["indices"] else None
    terms = indices.get("terms") if isinstance(indices, dict) and list(indices) == ["terms"] else None
    return isinstance(terms, dict) and terms.get("field") == "_index" and set(terms) <= {"field", "size"}


def empty_answer(method, uri, body):
    asked = GATED.fullmatch(uri.partition("?")[0])
    if not asked:
        return None
    if method == "GET" and asked["route"] in EMPTY_READS and not body:
        return EMPTY_READS[asked["route"]]
    if method == "GET" and INDEX_RESOLVED.fullmatch(asked["route"]) and not body:
        return NO_INDEX_RESOLVED
    search = SEARCH.fullmatch(asked["route"])
    if method != "POST" or not search or search["id"]:
        return None
    try:
        given = json.loads(body)
    except ValueError:
        return None
    if not _index_probe(given):
        return None
    return json.dumps({"isPartial": False, "isRunning": False, "total": 1, "loaded": 1, "rawResponse": {
        "took": 0, "timed_out": False, "_shards": {"total": 0, "successful": 0, "skipped": 0, "failed": 0},
        "hits": {"total": 0, "max_score": None, "hits": []},
        "aggregations": {"indices": {"buckets": [], "doc_count_error_upper_bound": 0, "sum_other_doc_count": 0}}}}).encode()


def space_of(uri):
    asked = GATED.fullmatch(uri.partition("?")[0])
    return asked["space"] if asked else None


def refusal(method, uri, body, patterns):
    path, _, query = uri.partition("?")
    asked = GATED.fullmatch(path)
    if not asked:
        return f"{path} is not a call Discover makes"
    space, route = asked["space"], asked["route"]
    if patterns is not None and space not in patterns:
        return f"the space {space} is not the space of a session you have open"
    pattern = None if patterns is None else patterns[space]
    pairs = _query_pairs(query)
    if pairs is None or REACHES_PAST_THE_INDEX & {name for name, _ in pairs}:
        return "the query string names something outside the session's indices"
    try:
        given = json.loads(body) if body else None
    except ValueError:
        return "the body is not JSON"
    if (method, route) in PATTERN_IN_QUERY:
        named = [urllib.parse.unquote(value) for name, value in pairs if name == "pattern"]
        if len(named) != 1 or not _ours(named[0], pattern):
            return f"fields are listed for {pattern or 'one index pattern'} alone"
        return _reaches_past_the_index(given)
    found = SUGGESTIONS.fullmatch(route)
    if method == "POST" and found:
        if not _ours(found["index"], pattern):
            return f"values are suggested from {pattern} alone"
        if not isinstance(given, dict) or not isinstance(given.get("filters", []), (list, type(None))):
            return "values are suggested with a list of filters"
        return _reaches_past_the_index(given)
    found = SEARCH.fullmatch(route)
    if method in ("POST", "DELETE") and found:
        return _search_refusal(method, found, given, body, pattern)
    if route in DISCOVER_READS.get(method, ()):
        return _reaches_past_the_index(given)
    return f"{method} {route} is not a call Discover makes"


def _names_an_index(given):
    if isinstance(given, dict):
        term = given.get("term")
        return isinstance(term, dict) and "_index" in term or any(map(_names_an_index, given.values()))
    return isinstance(given, list) and any(map(_names_an_index, given))


def shown_as_the_view_shows(method, uri, body):
    asked = GATED.fullmatch(uri.partition("?")[0])
    if method != "POST" or not asked or not SEARCH.fullmatch(asked["route"]):
        return body
    try:
        given = json.loads(body)
    except ValueError:
        return body
    params = given.get("params") if isinstance(given, dict) else None
    search = params.get("body") if isinstance(params, dict) else None
    if not isinstance(search, dict) or not _names_an_index(search.get("query")):
        return body
    for listed in ("docvalue_fields", "stored_fields", "script_fields"):
        search.pop(listed, None)
    runtime = search.get("runtime_mappings") if isinstance(search.get("runtime_mappings"), dict) else {}
    search["fields"] = [{"field": shown} for name in runtime for shown in (name, f"{name}.*")]
    search["_source"] = {"excludes": [hidden.removesuffix(".*") for hidden in HIDDEN_FIELDS]}
    return json.dumps(given).encode()


def from_time(method, uri, body, since):
    asked = GATED.fullmatch(uri.partition("?")[0])
    if since is None or method != "POST" or not asked:
        return body
    suggesting, searching = SUGGESTIONS.fullmatch(asked["route"]), SEARCH.fullmatch(asked["route"])
    if not suggesting and not searching:
        return body
    try:
        given = json.loads(body)
    except ValueError:
        return body
    held = _suggested_since(given, since) if suggesting else _searched_since(given, since)
    return body if held is None else json.dumps(held).encode()


def _since_filter(since):
    return {"range": {TIME_FIELD: {"gte": since}}}


def _searched_since(given, since):
    params = given.get("params") if isinstance(given, dict) else None
    search = params.setdefault("body", {}) if isinstance(params, dict) else None
    if not isinstance(search, dict):
        return None
    asked_query = search.get("query")
    search["query"] = {"bool": {"must": [asked_query] if isinstance(asked_query, dict) else [],
                                "filter": [_since_filter(since)]}}
    return given


def _suggested_since(given, since):
    if not isinstance(given, dict):
        return None
    filters = given.get("filters")
    given["filters"] = [*(filters if isinstance(filters, list) else []), _since_filter(since)]
    given["method"] = SUGGESTED_BY_AGGREGATION
    return given


def forward(method, uri, headers, body, config: KibanaConfig, since=None, send=urllib.request.urlopen):
    body = from_time(method, uri, shown_as_the_view_shows(method, uri, body), since)
    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(config.url))
    sent = {name: value for name, value in headers.items()
            if name.lower() in FORWARDED_HEADERS or name.lower().startswith(FORWARDED_PREFIXES)}
    request = urllib.request.Request(origin + uri, data=body or None, method=method, headers=sent)
    try:
        answer = send(request, timeout=GATE_TIMEOUT)
    except urllib.error.HTTPError as exc:
        answer = exc
    with answer:
        kept = [(name, answer.headers[name]) for name in ANSWER_HEADERS if answer.headers.get(name)]
        return answer.getcode(), kept, answer.read()


def set_up(config: KibanaConfig, send=send_json, pause=time.sleep):
    try:
        with open(config.objects, "rb") as objects:
            ndjson = objects.read()
    except OSError as exc:
        return f"no saved objects at {config.objects}: {exc}"
    return bring_up(config.base, ndjson, send, pause)


def bring_up(base, ndjson, send, pause):
    last = "could not reach Kibana"
    for _ in range(ATTEMPTS):
        try:
            count = settle(base, ndjson, send)
            return f"kibana: {count} saved objects imported, default route set"
        except Refused as exc:
            return f"kibana: {exc}"
        except urllib.error.HTTPError as exc:
            with exc:
                if exc.code not in NOT_READY:
                    return f"kibana answered {exc.code} to {exc.url}: {exc.read()[:500].decode('utf-8', 'replace')}"
            last = f"Kibana still answered {exc.code}, not ready"
        except (urllib.error.URLError, OSError, ValueError):
            last = "could not reach Kibana"
        pause(PAUSE)
    return f"{last}; the data view, alert search and dashboard are missing"


if __name__ == "__main__":
    print(set_up(build().kibana), flush=True)
