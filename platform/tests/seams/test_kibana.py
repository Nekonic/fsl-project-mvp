import json

import pytest

from cr.config import KibanaConfig
from sandbox import kibana

MINE = {"soc-logs-1": "logs-1-*"}
SPACE = "/kibana/s/soc-logs-1/"
ESE, SUGGESTED = "internal/search/ese", "internal/kibana/suggestions/values/logs-1-*"
FIELDS, WILDCARD = "internal/data_views/fields", "internal/data_views/_fields_for_wildcard"
SEARCH_ID = "FlplNi1MLVJoVC1tdFYxQVkwYUVkRVEca2hGQ01DdHVSZnVrdG1WWjZFX3BTZzo0NTg0Nw%3D%3D"
BACKING = ".ds-logs-1-sensors-2026.11.17-000001"
RECENT = {"range": {"@timestamp": {"gte": "now-15m"}}}
HISTOGRAM = {"date_histogram": {"field": "@timestamp", "fixed_interval": "30s", "min_doc_count": 0,
                                "extended_bounds": {"min": 1765152000000, "max": 1765155600000}}}
VIEW_FIELDS = {"rule": {"type": "keyword"}, "request_header": {"type": "composite"}}
EARLIER_LOGS = {"top_hits": {"size": 100, "sort": [{"@timestamp": "asc"}]}}
ON_THE_MAP = {"geotile_grid": {"field": "source_location", "precision": 6, "bounds": {
    "top_left": [-180, 85.05113], "bottom_right": [180, -66.51326]}}}
ANOTHER_SLOT_S = {"terms": {"source_ip": {"index": "logs-2-sensors", "id": "x", "path": "src_ip"}}}


def searching(query=None, index="logs-1-*", params=None, **search):
    return {"params": {"index": index, "body": {"query": query or {"match_all": {}}, **search}, **(params or {})}}


def counting(**aggs):
    return searching(size=0, aggs=aggs)


def terms(**settings):
    return {"t": {"terms": {"field": "url", **settings}}}


def placed(source=ON_THE_MAP, **settings):
    return {"compositeSplit": {"composite": {"size": 5957, "sources": [{"gridSplit": source}], **settings}, "aggs": {
        "gridCentroid": {"geo_centroid": {"field": "source_location"}},
        "terms_of_source_ip": {"terms": {"size": 1, "shard_size": 5, "field": "source_ip"}}}}}


def one_document(backing):
    return searching({"bool": {"filter": [{"ids": {"values": ["YI-k6"]}}, {"term": {"_index": backing}}]}},
                     stored_fields=["*"], _source=True, fields=[{"field": "*", "include_unmapped": True}],
                     runtime_mappings={"url": {"type": "keyword"}, "request_header": {"type": "composite"}})


def refusal(method, route, sent, patterns):
    uri = route if route.startswith("/") else SPACE + route
    return kibana.refusal(method, uri, sent if isinstance(sent, bytes) else json.dumps(sent).encode(), patterns)


@pytest.mark.parametrize("method, route, sent", [
    *(("GET", route, b"") for route in (
        "api/banners/info", "api/licensing/info", "api/saved_objects_tagging/tags",
        "api/index_patterns/has_user_index_pattern", "internal/data_views/has_data_views",
        "internal/spaces/_active_space", "internal/telemetry/config", "internal/kibana/settings",
        "internal/core/pricing", f"{FIELDS}?pattern=logs-1-*&meta_fields=_source&allow_no_index=true",
        f"{FIELDS}?pattern=logs-1-%2A&meta_fields=_source&apiVersion=1")),
    ("POST", "api/core/capabilities", {"applications": ["discover", "kibana"]}),
    ("POST", "internal/licensing/feature_usage/register", [{"featureName": "x", "licenseType": "gold"}]),
    ("POST", "api/content_management/rpc/get", {"contentTypeId": "index-pattern", "id": "soc-logs-1"}),
    ("POST", "api/content_management/rpc/search", {"contentTypeId": "index-pattern", "query": {"limit": 10000}}),
    ("POST", f"{WILDCARD}?pattern=logs-1-%2A&include_empty_fields=false", {"index_filter": {"bool": {"filter": [RECENT]}}}),
    ("POST", SUGGESTED, {"query": "", "field": "event_type", "filters": [], "method": "terms_enum"}),
    ("POST", SUGGESTED, {"query": "/", "field": "url"}),
    ("DELETE", f"{ESE}/{SEARCH_ID}", b""),
    ("POST", f"{ESE}/{SEARCH_ID}", {"id": "x", **counting(**{"0": HISTOGRAM})}),
    ("POST", ESE, one_document(BACKING)),
    ("POST", ESE, one_document("logs-1-sensors")),
    ("POST", ESE, searching({"bool": {"filter": [{"term": {"rule": "x"}}, {"exists": {"field": "rule"}}]}},
                            runtime_mappings={"rule": {"type": "keyword", "script": {"source": "emit('x')"}}})),
    ("POST", ESE, counting(**{"1": {"terms": {"field": "source_ip", "size": 3, "min_doc_count": 1},
                                    "aggs": {"0": HISTOGRAM}}})),
    ("POST", ESE, counting(other={"filters": {"filters": {"": {"bool": {"filter": [RECENT]}}}}, "aggs": {"0": HISTOGRAM}})),
    ("POST", ESE, counting(sample={"sampler": {"shard_size": 5000}, "aggs": {
        "count": {"value_count": {"field": "url"}}, "min": {"min": {"field": "status"}},
        "max": {"max": {"field": "status"}}, "h": {"histogram": {"field": "status", "interval": 50}}}})),
    ("POST", ESE, counting(sample={"random_sampler": {"probability": 0.1, "seed": "1234"}, "aggs": {
        "stats": {"filter": {"exists": {"field": "status"}}, "aggs": {"actual": {"stats": {"field": "status"}}}},
        "many": {"cardinality": {"field": "url"}},
        "p": {"percentiles": {"field": "status", "percents": [5, 95], "keyed": False}}}})),
    ("POST", ESE, searching(params={"preference": 1765152000000, "track_total_hits": False}, size=500, version=True,
                            sort=[{"@timestamp": {"order": "desc", "format": "strict_date_optional_time"}}],
                            fields=[{"field": "*"}], script_fields={}, stored_fields=["*"], _source=False,
                            runtime_mappings=VIEW_FIELDS, search_after=["2026-12-23T06:52:20.000Z", 7])),
    ("POST", ESE, searching(params={"size": 0, "track_total_hits": 1}, timeout="20s", aggs={
        "earliest_timestamp": {"min": {"field": "@timestamp", "format": "strict_date_optional_time"}},
        "latest_timestamp": {"max": {"field": "@timestamp", "format": "strict_date_optional_time"}}})),
    ("POST", "api/content_management/rpc/get", {"contentTypeId": "map", "id": "attack-map-soc-logs-1", "version": 1}),
    ("POST", ESE, searching({"bool": {"filter": [{"exists": {"field": "source_location"}}, {"geo_bounding_box": {
        "source_location": {"top_left": [-180, 85.5], "bottom_right": [180, -66.5]}}}]}}, size=0, aggs=placed())),
    ("POST", ESE, counting(**placed(after={"gridSplit": "6/33/21"}))),
    ("POST", ESE, counting(gridSplit={"geotile_grid": {**ON_THE_MAP["geotile_grid"], "size": 10000, "shard_size": 10000},
                                      "aggs": {"gridCentroid": {"geo_centroid": {"field": "source_location"}}}})),
    ("POST", ESE, counting(fitToBounds={"geo_bounds": {"field": "source_location"}})),
])
def test_every_call_discover_and_the_map_make_in_the_learner_s_own_space_goes_through(method, route, sent):
    assert refusal(method, route, sent, MINE) is None


UNCHECKABLE = [
    {"wrapper": {"query": "eyJ0ZXJtcyI6IHt9fQ=="}}, {"more_like_this": {"fields": ["url"], "like": [{"_id": "x"}]}},
    {"percolate": {"field": "query", "document": {"url": "/"}}},
    {"pinned": {"ids": ["x"], "organic": {"match_all": {}}}},
    {"geo_shape": {"location": {"indexed_shape": {"id": "x", "path": "location"}}}},
    {"rule": {"match_criteria": {}, "ruleset_ids": ["r"], "organic": {"match_all": {}}}},
    {"rule_query": {"match_criteria": {}, "ruleset_id": "r", "organic": {"match_all": {}}}},
]


@pytest.mark.parametrize("method, route, sent", [
    ("POST", ESE, searching(index="logs-2-*")),
    ("POST", ESE, searching(index="logs-1-*,logs-2-*")),
    ("POST", ESE, searching(index=["logs-1-*", "logs-2-*"])),
    ("POST", ESE, {"params": {"body": {"query": {"match_all": {}}}}}),
    ("POST", ESE, searching(ANOTHER_SLOT_S)),
    ("POST", ESE, searching({"more_like_this": {"like": [{"_index": "logs-2-sensors", "_id": "x"}]}})),
    *(("POST", ESE, one_document(backing)) for backing in (
        BACKING.replace("logs-1", "logs-2"), BACKING.replace("logs-1", "logs-10"), ".kibana", "*", ["logs-1-sensors"],
        {"value": BACKING})),
    ("POST", ESE, searching({"bool": {"filter": [{"term": {"_index": BACKING}, **ANOTHER_SLOT_S}]}})),
    *(("POST", ESE, searching({"bool": {"filter": [{"bool": {"should": [query]}}]}})) for query in UNCHECKABLE),
    ("POST", ESE, counting(f={"filter": UNCHECKABLE[0]})),
    ("POST", SUGGESTED, {"field": "url", "query": "/", "filters": [UNCHECKABLE[0]]}),
    ("POST", f"{WILDCARD}?pattern=logs-1-*", {"index_filter": UNCHECKABLE[0]}),
    ("GET", f"{FIELDS}?pattern=logs-2-*", b""),
    ("GET", f"{FIELDS}?pattern=logs-1-*&pattern=logs-2-*", b""),
    ("GET", f"{FIELDS}?%70attern=logs-2-*&pattern=logs-1-*", b""),
    ("GET", f"{FIELDS}?pattern=logs-1-%252A", b""),
    ("GET", f"{FIELDS}?pattern=logs-1-*%2Clogs-2-*", b""),
    ("POST", SUGGESTED.replace("logs-1", "logs-2"), {"field": "url", "query": ""}),
    ("POST", SUGGESTED, {"field": "url", "query": "/", "filters": "x"}),
    ("POST", SUGGESTED, {"field": "url", "runtimeField": {"type": "lookup", "target_index": "logs-2-*"}}),
    ("POST", "api/content_management/rpc/search", {"options": {"namespaces": ["*"]}}),
    ("GET", "internal/kibana/settings?namespaces=*", b""),
    ("PUT", "internal/kibana/settings", {"changes": {"bfetch:disable": False}}),
    ("POST", "internal/bsearch", {"batch": []}),
    ("GET", "internal/maps/mvt/getGridTile/1/0/0.pbf?index=logs-2-*&geometryFieldName=source_location", b""),
    ("POST", "api/content_management/rpc/create", {"contentTypeId": "map", "data": {"title": "x"}}),
    ("POST", "internal/search/esql", {"params": {"query": "FROM logs-2-* | LIMIT 5"}}),
    ("POST", "api/console/proxy?path=logs-2-*/_search&method=GET", b""),
    ("POST", f"{ESE}/../../api/console/proxy", searching()),
    ("POST", f"{ESE}/x%2F..%2F..%2Fapi%2Fconsole%2Fproxy", searching()),
    ("POST", "internal/search/%65se", searching()),
    ("POST", "Internal/search/ese", searching()),
    ("POST", ESE, b'{"params": '),
    ("DELETE", ESE, b""),
], ids=str)
def test_no_call_reads_past_the_index_it_names_or_through_a_query_the_gate_cannot_check(method, route, sent):
    assert refusal(method, route, sent, MINE)


def test_staff_open_any_space_under_the_same_short_list_of_calls():
    other = "/kibana/s/soc-logs-2/"

    assert refusal("POST", other + ESE, searching(index="logs-2-*"), MINE)
    assert refusal("POST", other + ESE, searching(index="logs-2-*"), None) is None
    assert refusal("GET", f"{other}{FIELDS}?pattern=logs-*", b"", None) is None
    assert refusal("POST", other + "internal/bsearch", {}, None)
    assert refusal("POST", other + ESE, searching(ANOTHER_SLOT_S, index="logs-2-*"), None)


@pytest.mark.parametrize("sent", [
    counting(g={"global": {}, "aggs": {"h": EARLIER_LOGS}}),
    searching(aggregations={"g": {"global": {}}}),
    counting(**{"0": {**HISTOGRAM, "aggs": {"g": {"global": {}}}}}),
    counting(sample={"random_sampler": {"probability": 1}, "aggs": terms(min_doc_count=0)}),
    counting(**terms(min_doc_count="0")),
    counting(**terms(min_doc_count="none")),
    counting(**terms(min_doc_count=None)),
    counting(**terms(background_filter=RECENT)),
    counting(**terms(script={"source": "emit('x')"})),
    counting(s={"significant_terms": {"field": "url"}}),
    counting(h=EARLIER_LOGS),
    counting(**placed(source={"terms": {"field": "url", "missing_bucket": True}})),
    counting(**placed(source={**ON_THE_MAP, "terms": {"field": "url"}})),
    counting(**placed(source={"geotile_grid": {"field": "source_location", "script": {"source": "emit('x')"}}})),
    counting(**placed(sources=[])), counting(**placed(sources=[{"gridSplit": ON_THE_MAP}, {"b": ON_THE_MAP}])),
    counting(**placed(sources="x")), counting(**placed(sources=[{"gridSplit": "x"}])), counting(**placed(format="x")),
    counting(c={"composite": "x"}),
    counting(g={"geotile_grid": {"field": "source_location", "script": {"source": "emit('x')"}}}),
    counting(c={**placed()["compositeSplit"], "aggs": {"g": {"global": {}}}}),
    counting(b={"geo_bounds": {"field": "source_location", "script": {"source": "emit('x')"}}}),
    counting(t={**terms()["t"], "global": {}}),
    counting(t={}), counting(t="terms"), counting(t={"terms": "url"}), counting(f={"filter": "x"}),
    searching(aggs=[terms()["t"]]),
    searching(params={"aggs": {"g": {"global": {}}}}),
    searching(params={"q": "*"}),
    searching(suggest={"s": {"text": "/", "term": {"field": "url"}}}),
    {"params": {"index": "logs-1-*", "body": '{"query": {"match_all": {}}}'}},
    searching(runtime_mappings={"earlier": {"type": "lookup", "target_index": "logs-1-*"}}),
    searching(runtime_mappings={"@timestamp": {"type": "date", "script": {"source": "emit(4102444800000L)"}}}),
    searching(params={"runtime_mappings": {"@timestamp": {"type": "date"}}}),
    searching(params={"suggest_field": "url", "suggest_text": "/", "suggest_mode": "always", "suggest_size": 100}),
], ids=str)
def test_a_search_never_reads_documents_its_query_does_not_match(sent):
    assert refusal("POST", ESE, sent, MINE), (
        "a global aggregation, a runtime @timestamp and suggest_field returned earlier allocations' logs on the slot")


def test_the_document_flyout_s_json_shows_only_what_the_data_view_shows():
    shown = json.loads(kibana.shown_as_the_view_shows("POST", SPACE + ESE, json.dumps(one_document(BACKING)).encode()))
    search, table = shown["params"]["body"], json.dumps(searching()).encode()

    assert {"event", "log", "agent", "message", "http.request_headers*"} <= set(search["_source"]["excludes"])
    assert "stored_fields" not in search and search["fields"] == [
        {"field": name} for name in ("url", "url.*", "request_header", "request_header.*")]
    assert search["query"] == one_document(BACKING)["params"]["body"]["query"]
    for untouched in (table, b'{"id": "Fm9", "params": {}}'):
        assert kibana.shown_as_the_view_shows("POST", SPACE + ESE, untouched) == untouched


class Answer:
    headers = {"Content-Type": "application/json", "kbn-name": "kibana", "Set-Cookie": "sid=x"}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def getcode(self):
        return 200

    def read(self):
        return b"{}"


def test_the_gate_forwards_the_uri_as_sent_with_kibana_s_own_headers_alone():
    sent = []

    answered = kibana.forward(
        "POST", f"{SPACE}{FIELDS}?pattern=logs-1-%2A", {
            "Content-Type": "application/json", "kbn-version": "8.19", "x-elastic-internal-origin": "Kibana",
            "Cookie": "cr_session=secret", "Host": "range", "Accept-Encoding": "gzip",
        }, b"[]", KibanaConfig(url="http://kibana:5601/kibana"),
        send=lambda request, timeout: sent.append(request) or Answer())

    assert sent[0].full_url == f"http://kibana:5601{SPACE}{FIELDS}?pattern=logs-1-%2A" and sent[0].data == b"[]"
    assert {name.lower() for name, _ in sent[0].header_items()} == {
        "content-type", "kbn-version", "x-elastic-internal-origin"}, "the platform's session cookie stays here"
    assert answered == (200, [("Content-Type", "application/json"), ("kbn-name", "kibana")], b"{}")
