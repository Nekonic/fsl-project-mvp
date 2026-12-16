import base64
import json

import pytest

from cr.config import KibanaConfig
from sandbox import kibana

MINE = {"soc-logs-1": "logs-1-*"}
SPACE = "/kibana/s/soc-logs-1/"
DISCOVER_SEARCH = {
    "params": {
        "index": "logs-1-*",
        "body": {
            "sort": [{"@timestamp": {"order": "desc", "unmapped_type": "boolean"}}],
            "fields": [{"field": "rule"}, {"field": "@timestamp", "format": "strict_date_optional_time"}],
            "query": {"bool": {"filter": [{"range": {"@timestamp": {"gte": "now-15m"}}}]}},
            "runtime_mappings": {"rule": {"type": "keyword", "script": {"source": "emit('x')"}}},
            "aggs": {"0": {"date_histogram": {"field": "@timestamp", "fixed_interval": "30s"}}},
        },
        "track_total_hits": True,
        "preference": 1763300000000,
    },
    "legacyHitsTotal": False,
}


def body(given):
    return json.dumps(given).encode()


DISCOVER_CALLS = [
    ("GET", "api/banners/info", b""),
    ("GET", "api/licensing/info", b""),
    ("GET", "api/saved_objects_tagging/tags", b""),
    ("GET", "api/index_patterns/has_user_index_pattern", b""),
    ("GET", "internal/data_views/has_data_views", b""),
    ("GET", "internal/spaces/_active_space", b""),
    ("GET", "internal/telemetry/config", b""),
    ("GET", "internal/kibana/settings", b""),
    ("GET", "internal/core/pricing", b""),
    ("POST", "api/core/capabilities", body({"applications": ["discover", "kibana"]})),
    ("POST", "internal/licensing/feature_usage/register", body([{"featureName": "x", "licenseType": "gold"}])),
    ("POST", "api/content_management/rpc/get", body({"contentTypeId": "index-pattern", "id": "soc-logs-1",
                                                     "version": 1})),
    ("POST", "api/content_management/rpc/search", body({"contentTypeId": "index-pattern", "query": {"limit": 10000},
                                                        "options": {"fields": ["title"]}, "version": 1})),
    ("GET", "internal/data_views/fields?pattern=logs-1-*&meta_fields=_source&allow_no_index=true&apiVersion=1", b""),
    ("POST", "internal/data_views/_fields_for_wildcard?pattern=logs-1-*&meta_fields=_source&allow_no_index=true",
     body({"index_filter": {"bool": {"filter": [{"range": {"@timestamp": {"gte": "now-15m"}}}]}}})),
    ("GET", "internal/data_views/fields?pattern=logs-1-%2A&meta_fields=_source&allow_no_index=true&apiVersion=1", b""),
    ("POST", "internal/data_views/_fields_for_wildcard?pattern=logs-1-%2A&meta_fields=_source&allow_no_index=true"
             "&include_empty_fields=false",
     body({"index_filter": {"bool": {"filter": [{"range": {"@timestamp": {"gte": "now-15m"}}}]}}})),
    ("POST", "internal/kibana/suggestions/values/logs-1-*",
     body({"query": "", "field": "event_type", "filters": [], "method": "terms_enum"})),
    ("POST", "internal/search/ese", body(DISCOVER_SEARCH)),
    ("POST", "internal/search/ese/FkxWT3JVeHZNU2FtaEs4ZjNNSWJ1amcdMVlY=",
     body({"id": "FkxWT3JVeHZNU2FtaEs4ZjNNSWJ1amcdMVlY=", **DISCOVER_SEARCH})),
    ("DELETE", "internal/search/ese/FkxWT3JVeHZNU2FtaEs4ZjNNSWJ1amcdMVlY=", b""),
    ("POST", "internal/search/ese/FlplNi1MLVJoVC1tdFYxQVkwYUVkRVEca2hGQ01DdHVSZnVrdG1WWjZFX3BTZzo0NTg0Nw%3D%3D",
     body({"id": "FlplNi1MLVJoVC1tdFYxQVkwYUVkRVEca2hGQ01DdHVSZnVrdG1WWjZFX3BTZzo0NTg0Nw==", **DISCOVER_SEARCH})),
    ("DELETE", "internal/search/ese/FlplNi1MLVJoVC1tdFYxQVkwYUVkRVEca2hGQ01DdHVSZnVrdG1WWjZFX3BTZzo0NTg0Nw%3D%3D", b""),
]


@pytest.mark.parametrize("method, route, sent", DISCOVER_CALLS)
def test_every_call_discover_makes_in_the_learner_s_own_space_goes_through(method, route, sent):
    assert kibana.refusal(method, SPACE + route, sent, MINE) is None


def searching(index, **body_extra):
    return body({"params": {"index": index, "body": {"query": {"match_all": {}}, **body_extra}}})


@pytest.mark.parametrize("method, uri, sent", [
    ("POST", "/kibana/s/soc-logs-2/internal/search/ese", searching("logs-2-*")),
    ("POST", SPACE + "internal/search/ese", searching("logs-2-*")),
    ("POST", SPACE + "internal/search/ese", searching("logs-*")),
    ("POST", SPACE + "internal/search/ese", searching("*")),
    ("POST", SPACE + "internal/search/ese", searching("logs-1-*,logs-2-*")),
    ("POST", SPACE + "internal/search/ese", searching(".ds-logs-2-sensors-2026.11.15-000001")),
    ("POST", SPACE + "internal/search/ese", searching(["logs-1-*", "logs-2-*"])),
    ("POST", SPACE + "internal/search/ese", body({"params": {"body": {"query": {"match_all": {}}}}})),
    ("POST", SPACE + "internal/search/ese", searching("logs-1-*", query={"terms": {"source_ip": {
        "index": "logs-2-sensors", "id": "x", "path": "src_ip"}}})),
    ("POST", SPACE + "internal/search/ese", searching("logs-1-*", query={"more_like_this": {
        "like": [{"_index": "logs-2-sensors", "_id": "x"}]}})),
    ("POST", SPACE + "internal/search/es", searching("logs-2-*")),
    ("POST", SPACE + "internal/search/esql", body({"params": {"query": "FROM logs-2-* | LIMIT 5"}})),
    ("POST", SPACE + "internal/search/sql", body({"params": {"query": "SELECT * FROM \"logs-2-*\""}})),
    ("POST", SPACE + "internal/search/eql", body({"params": {"index": "logs-2-*", "body": {"query": "any where true"}}})),
    ("POST", SPACE + "internal/bsearch", body({"batch": [{"request": {"params": {"index": "logs-2-*"}},
                                                        "options": {"strategy": "es"}}]})),
    ("POST", SPACE + "api/console/proxy?path=logs-2-*/_search&method=GET", b""),
    ("GET", SPACE + "internal/data_views/fields?pattern=logs-2-*", b""),
    ("GET", SPACE + "internal/data_views/fields?pattern=logs-1-*&pattern=logs-2-*", b""),
    ("GET", SPACE + "internal/data_views/fields?%70attern=logs-2-*&pattern=logs-1-*", b""),
    ("GET", SPACE + "internal/data_views/fields?pattern=logs-2-%2A", b""),
    ("GET", SPACE + "internal/data_views/fields?pattern=logs-1-%252A", b""),
    ("GET", SPACE + "internal/data_views/fields?pattern=logs-1-*%2Clogs-2-*", b""),
    ("POST", SPACE + "internal/data_views/_fields_for_wildcard?pattern=logs-2-*", body({"index_filter": {}})),
    ("POST", SPACE + "internal/kibana/suggestions/values/logs-2-*", body({"field": "url", "query": ""})),
    ("GET", SPACE + "internal/index-pattern-management/resolve_index/*", b""),
    ("POST", SPACE + "api/content_management/rpc/create", body({"contentTypeId": "index-pattern",
                                                               "data": {"title": "logs-2-*"}, "version": 1})),
    ("POST", SPACE + "api/content_management/rpc/search", body({"contentTypeId": "index-pattern",
                                                               "options": {"namespaces": ["*"]}, "version": 1})),
    ("POST", SPACE + "api/saved_objects/index-pattern", body({"attributes": {"title": "logs-2-*"}})),
    ("GET", SPACE + "api/saved_objects/_find?type=index-pattern&namespaces=*", b""),
    ("POST", SPACE + "internal/search/ese/../../api/console/proxy", searching("logs-1-*")),
    ("POST", SPACE + "internal/search/%65se", searching("logs-1-*")),
    ("POST", SPACE + "internal/search/ese/x%2F..%2F..%2Fapi%2Fconsole%2Fproxy", searching("logs-1-*")),
    ("POST", SPACE + "internal/search/ese%3D", searching("logs-1-*")),
    ("POST", SPACE + "Internal/search/ese", searching("logs-1-*")),
    ("POST", "/kibana/S/soc-logs-1/internal/search/ese", searching("logs-1-*")),
    ("POST", SPACE + "internal/search/ese", b"{\"params\": "),
    ("POST", SPACE + "internal/search/ese", b"logs-1-*"),
    ("PUT", SPACE + "internal/kibana/settings", body({"changes": {"bfetch:disable": False}})),
    ("POST", SPACE + "internal/kibana/settings", body({"changes": {"defaultIndex": "x"}})),
    ("DELETE", SPACE + "internal/search/ese", b""),
])
def test_a_learner_reaches_no_index_beyond_the_session_s_own_slot(method, uri, sent):
    assert kibana.refusal(method, uri, sent, MINE)


def one_document(backing):
    return searching("logs-1-*", query={"bool": {"filter": [{"ids": {"values": ["YI-k6KEB4D26E1k_qnIo"]}},
                                                            {"term": {"_index": backing}}]}},
                     stored_fields=["*"], version=True, _source=True,
                     fields=[{"field": "*", "include_unmapped": True}],
                     runtime_mappings={"url": {"type": "keyword"}, "request_header": {"type": "composite"}})


def test_the_document_flyout_reads_one_document_of_the_session_s_own_backing_index():
    assert kibana.refusal("POST", SPACE + "internal/search/ese",
                          one_document(".ds-logs-1-sensors-2026.11.17-000001"), MINE) is None
    assert kibana.refusal("POST", SPACE + "internal/search/ese", one_document("logs-1-sensors"), MINE) is None


@pytest.mark.parametrize("backing", [
    ".ds-logs-2-sensors-2026.11.17-000001", ".ds-logs-10-sensors-2026.11.17-000001", ".kibana", "*",
    ["logs-1-sensors"], {"value": ".ds-logs-1-sensors-2026.11.17-000001"},
])
def test_the_document_flyout_names_no_index_outside_the_session_s_pattern(backing):
    assert kibana.refusal("POST", SPACE + "internal/search/ese", one_document(backing), MINE)


def test_the_document_flyout_s_json_shows_only_what_the_data_view_shows():
    sent = json.loads(kibana.shown_as_the_view_shows(
        "POST", SPACE + "internal/search/ese", one_document(".ds-logs-1-sensors-2026.11.17-000001")))
    search = sent["params"]["body"]

    assert {"event", "log", "agent", "message", "http.request_headers*"} <= set(search["_source"]["excludes"])
    assert not {"stored_fields", "docvalue_fields", "script_fields"} & set(search)
    assert search["fields"] == [{"field": "url"}, {"field": "url.*"},
                                {"field": "request_header"}, {"field": "request_header.*"}], (
        "the fields API asked for * would hand back the raw syslog line and the request headers the data view "
        "hides; the view's own runtime fields are what the table shows")
    assert search["query"]["bool"]["filter"][0] == {"ids": {"values": ["YI-k6KEB4D26E1k_qnIo"]}}
    assert kibana.shown_as_the_view_shows("POST", SPACE + "internal/search/ese", body(DISCOVER_SEARCH)) == body(
        DISCOVER_SEARCH)


def test_an_index_term_counts_only_as_a_whole_clause_of_its_own():
    widened = searching("logs-1-*", query={"bool": {"filter": [
        {"term": {"_index": ".ds-logs-1-sensors-2026.11.17-000001"}, "terms": {"x": {"index": "logs-2-x"}}}]}})
    assert kibana.refusal("POST", SPACE + "internal/search/ese", widened, MINE)


ANOTHER_SLOT_S_SOURCES = {"terms": {"source_ip": {"index": "logs-2-sensors", "id": "x", "path": "src_ip"}}}
WRAPPED = {"wrapper": {"query": base64.b64encode(json.dumps(ANOTHER_SLOT_S_SOURCES).encode()).decode()}}
QUERIES_READING_ELSEWHERE = [
    WRAPPED,
    {"more_like_this": {"fields": ["url"], "like": [{"_id": "YI-k6KEB4D26E1k_qnIo"}], "min_term_freq": 1}},
    {"percolate": {"field": "query", "document": {"url": "/"}}},
    {"pinned": {"ids": ["YI-k6KEB4D26E1k_qnIo"], "organic": {"match_all": {}}}},
    {"geo_shape": {"source.geo.location": {"indexed_shape": {"id": "x", "path": "location"}}}},
    {"rule": {"match_criteria": {"query": "x"}, "ruleset_ids": ["r"], "organic": {"match_all": {}}}},
    {"rule_query": {"match_criteria": {"query": "x"}, "ruleset_id": "r", "organic": {"match_all": {}}}},
]


@pytest.mark.parametrize("query", QUERIES_READING_ELSEWHERE)
def test_a_query_whose_source_the_gate_cannot_check_is_refused_wherever_it_sits(query):
    places = [
        ("internal/search/ese", searching("logs-1-*", query=query)),
        ("internal/search/ese", searching("logs-1-*", query={"bool": {"filter": [{"bool": {"should": [query]}}]}})),
        ("internal/search/ese", past_the_query(size=0, aggs={"f": {"filter": query}})),
        ("internal/kibana/suggestions/values/logs-1-*", body({"field": "url", "query": "/", "filters": [query]})),
        ("internal/data_views/_fields_for_wildcard?pattern=logs-1-*", body({"index_filter": query})),
    ]
    for route, sent in places:
        assert kibana.refusal("POST", SPACE + route, sent, MINE), (route, query)
        assert kibana.refusal("POST", SPACE + route, sent, None), (route, query)


def test_a_wrapper_query_is_refused_though_its_decoded_text_is_what_the_key_scan_catches():
    assert kibana.refusal("POST", SPACE + "internal/search/ese", searching("logs-1-*", query=ANOTHER_SLOT_S_SOURCES),
                          MINE)
    assert "wrapper" in kibana.refusal("POST", SPACE + "internal/search/ese", searching("logs-1-*", query=WRAPPED),
                                       MINE)


def test_a_field_or_runtime_field_named_rule_is_still_read():
    assert kibana.refusal("POST", SPACE + "internal/search/ese", searching(
        "logs-1-*", query={"bool": {"filter": [{"term": {"rule": "x"}}, {"exists": {"field": "rule"}}]}},
        runtime_mappings={"rule": {"type": "keyword", "script": {"source": "emit('x')"}}}), MINE) is None


def test_staff_open_any_space_and_any_index_but_the_same_short_list_of_calls():
    assert kibana.refusal("POST", "/kibana/s/soc-logs-2/internal/search/ese", searching("logs-*"), None) is None
    assert kibana.refusal("GET", "/kibana/s/soc-logs-7/internal/data_views/fields?pattern=logs-*", b"", None) is None
    assert kibana.refusal("POST", SPACE + "api/console/proxy?path=_search&method=GET", b"", None)
    assert kibana.refusal("POST", SPACE + "internal/bsearch", b"{}", None)
    assert kibana.refusal("POST", SPACE + "internal/search/ese", searching("logs-*", query={"terms": {"x": {
        "index": ".kibana", "id": "x", "path": "y"}}}), None)


def test_request_batching_is_off_so_every_search_arrives_as_its_own_checked_request():
    assert kibana.SPACE_SETTINGS["bfetch:disable"] is True


class Answer:
    def __init__(self):
        self.headers = {"Content-Type": "application/json; charset=utf-8", "kbn-name": "kibana",
                        "Set-Cookie": "sid=x", "Content-Encoding": "gzip"}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def getcode(self):
        return 200

    def read(self):
        return b'{"rawResponse": {}}'


def test_the_gate_forwards_the_raw_uri_and_kibana_s_own_headers_alone():
    sent = []

    def send(request, timeout):
        sent.append(request)
        return Answer()

    status, headers, answer = kibana.forward(
        "POST", SPACE + "internal/search/ese?x=1", {
            "Content-Type": "application/json", "kbn-version": "8.19.26", "x-elastic-internal-origin": "Kibana",
            "elastic-api-version": "1", "Cookie": "cr_session=secret", "Host": "range", "Accept-Encoding": "gzip",
        }, b"{}", KibanaConfig(url="http://kibana:5601/kibana"), send=send)

    assert sent[0].full_url == "http://kibana:5601/kibana/s/soc-logs-1/internal/search/ese?x=1"
    assert {name.lower() for name, _ in sent[0].header_items()} == {
        "content-type", "kbn-version", "x-elastic-internal-origin", "elastic-api-version"}
    assert (status, answer) == (200, b'{"rawResponse": {}}')
    assert {name for name, _ in headers} == {"Content-Type", "kbn-name"}


def past_the_query(params=None, **body_extra):
    return body({"params": {"index": "logs-1-*", "body": {"query": {"match_all": {}}, **body_extra}, **(params or {})}})


EVERY_EARLIER_LOG = {"top_hits": {"size": 100, "sort": [{"@timestamp": "asc"}]}}


@pytest.mark.parametrize("sent", [
    past_the_query(size=0, aggs={"g": {"global": {}, "aggs": {"h": EVERY_EARLIER_LOG}}}),
    past_the_query(size=0, aggregations={"g": {"global": {}}}),
    past_the_query(aggs={"0": {"date_histogram": {"field": "@timestamp", "fixed_interval": "30s"},
                               "aggs": {"g": {"global": {}, "aggs": {"h": EVERY_EARLIER_LOG}}}}}),
    past_the_query(aggs={"t": {"terms": {"field": "source_ip", "min_doc_count": 0, "size": 500}}}),
    past_the_query(aggs={"t": {"significant_terms": {"field": "url", "min_doc_count": "0"}}}),
    past_the_query(params={"aggs": {"g": {"global": {}, "aggs": {"h": EVERY_EARLIER_LOG}}}}),
    past_the_query(params={"query": {"match_all": {}}}),
    past_the_query(params={"q": "*"}),
    past_the_query(suggest={"s": {"text": "/", "term": {"field": "url"}}}),
    past_the_query(knn={"field": "v", "query_vector": [1], "k": 10, "num_candidates": 10}),
    body({"params": {"index": "logs-1-*", "body": "{\"query\": {\"match_all\": {}}}"}}),
    past_the_query(runtime_mappings={"earlier": {"type": "lookup", "target_index": "logs-1-*", "input_field": "x",
                                                 "target_field": "x", "fetch_fields": ["url"]}}),
])
def test_a_search_never_reads_documents_its_query_does_not_match(sent):
    assert kibana.refusal("POST", SPACE + "internal/search/ese", sent, MINE), (
        "secure review 12-08: a global aggregation returned whole documents from earlier allocations on the slot")


def test_discover_s_histogram_and_a_terms_aggregation_that_counts_matches_go_through():
    assert kibana.refusal("POST", SPACE + "internal/search/ese", past_the_query(
        aggs={"0": {"date_histogram": {"field": "@timestamp", "fixed_interval": "30s", "min_doc_count": 0}},
              "t": {"terms": {"field": "source_ip", "min_doc_count": 1}}}), MINE) is None


HISTOGRAM_BOUNDS = {"min": 1765152000000, "max": 1765155600000}
SAMPLED = {"sampler": {"shard_size": 5000}}


def field_stats(aggs=None, size=0, **body_extra):
    return body({"params": {"index": "logs-1-*", "body": {
        "query": {"bool": {"filter": [{"range": {"@timestamp": {"gte": "now-1h", "lte": "now",
                                                                "format": "strict_date_optional_time"}}},
                                      {"match_all": {}}]}},
        **({"aggs": aggs} if aggs else {}), "runtime_mappings": {}, **body_extra},
        "track_total_hits": True, "size": size}})


@pytest.mark.parametrize("sent", [
    past_the_query(size=0, aggs={"0": {"date_histogram": {
        "field": "@timestamp", "fixed_interval": "1m", "time_zone": "Asia/Seoul", "min_doc_count": 1,
        "extended_bounds": HISTOGRAM_BOUNDS}}}),
    past_the_query(size=0, aggs={"0": {"date_histogram": {
        "field": "@timestamp", "calendar_interval": "1d", "time_zone": "Asia/Seoul", "min_doc_count": 0,
        "extended_bounds": HISTOGRAM_BOUNDS}}}),
    past_the_query(size=0, aggs={"1": {
        "terms": {"field": "source_ip", "order": {"_count": "desc"}, "size": 3, "shard_size": 25},
        "aggs": {"0": {"date_histogram": {"field": "@timestamp", "fixed_interval": "1m",
                                          "time_zone": "Asia/Seoul", "min_doc_count": 1}}}}}),
    past_the_query(size=0, aggs={"other-filter": {
        "filters": {"filters": {"": {"bool": {"must": [], "filter": [{"exists": {"field": "source_ip"}}],
                                              "should": [], "must_not": [{"match_phrase": {"source_ip": "10.0.0.5"}}]}}}},
        "aggs": {"0": {"date_histogram": {"field": "@timestamp", "fixed_interval": "1m",
                                          "time_zone": "Asia/Seoul", "min_doc_count": 1}}}}}),
    field_stats({"sample": {**SAMPLED, "aggs": {
        "sample_count": {"value_count": {"field": "url"}},
        "top_values": {"terms": {"field": "url", "size": 10, "shard_size": 25}}}}}),
    field_stats({"sample": {**SAMPLED, "aggs": {"min_max_summary": {
        "filter": {"exists": {"field": "status"}},
        "aggs": {"min": {"min": {"field": "status"}}, "max": {"max": {"field": "status"}}}}}}}),
    field_stats({"sample": {**SAMPLED, "aggs": {
        "min_value": {"min": {"field": "status"}}, "max_value": {"max": {"field": "status"}},
        "sample_count": {"value_count": {"field": "status"}},
        "top_values": {"terms": {"field": "status", "size": 10}}}}}),
    field_stats({"sample": {**SAMPLED, "aggs": {"histo": {"histogram": {"field": "status", "interval": 50}}}}}),
    field_stats({"histo": {"date_histogram": {"field": "@timestamp", "fixed_interval": "360000ms"}}}),
    field_stats(size=100, fields=[{"field": "request_body"}], _source=False),
])
def test_the_aggregations_discover_s_histogram_and_field_popover_send_go_through(sent):
    assert kibana.refusal("POST", SPACE + "internal/search/ese", sent, MINE) is None


EARLIER_ADMIN_VISIT = {"bool": {"filter": [{"range": {"@timestamp": {"lt": "2026-12-08T00:00:00Z"}}},
                                           {"prefix": {"url": "/adm"}}]}}


@pytest.mark.parametrize("sent", [
    past_the_query(size=0, aggs={"s": {"significant_terms": {
        "field": "event_type", "min_doc_count": 1, "background_filter": EARLIER_ADMIN_VISIT}}}),
    past_the_query(size=0, aggs={"s": {"significant_terms": {"field": "url"}}}),
    past_the_query(size=0, aggs={"s": {"significant_text": {"field": "url", "background_filter": EARLIER_ADMIN_VISIT}}}),
    past_the_query(size=0, aggs={"t": {"terms": {"field": "url", "background_filter": EARLIER_ADMIN_VISIT}}}),
    past_the_query(size=0, aggs={"m": {"multi_terms": {"terms": [{"field": "source_ip"}, {"field": "url"}],
                                                       "min_doc_count": 0}}}),
    past_the_query(size=0, aggs={"sample": {**SAMPLED, "aggs": {
        "t": {"terms": {"field": "url", "min_doc_count": 0}}}}}),
    past_the_query(size=0, aggs={"0": {"date_histogram": {"field": "@timestamp", "fixed_interval": "1m"},
                                       "aggs": {"t": {"terms": {"field": "url", "min_doc_count": "0"}}}}}),
    past_the_query(size=0, aggs={"t": {"terms": {"field": "url", "min_doc_count": "none"}}}),
    past_the_query(size=0, aggs={"t": {"terms": {"field": "url", "min_doc_count": None}}}),
    past_the_query(size=0, aggs={"r": {"rare_terms": {"field": "url"}}}),
    past_the_query(size=0, aggs={"c": {"composite": {"sources": [{"u": {"terms": {"field": "url"}}}]}}}),
    past_the_query(size=0, aggs={"h": EVERY_EARLIER_LOG}),
    past_the_query(size=0, aggs={"s": {"scripted_metric": {"map_script": "state.x = 1"}}}),
    past_the_query(size=0, aggs={"t": {"terms": {"script": {"source": "emit('x')"}}}}),
    past_the_query(size=0, aggs={"t": {"terms": {"field": "url"}, "global": {}}}),
    past_the_query(size=0, aggs={"t": {}}),
    past_the_query(size=0, aggs={"t": "terms"}),
    past_the_query(size=0, aggs=[{"terms": {"field": "url"}}]),
    past_the_query(size=0, aggs={"t": {"terms": "url"}}),
    past_the_query(size=0, aggs={"f": {"filter": "x"}}),
])
def test_an_aggregation_discover_does_not_send_is_refused(sent):
    assert kibana.refusal("POST", SPACE + "internal/search/ese", sent, MINE), (
        "secure review 12-08: significant_terms counted earlier allocations' logs through its background set, "
        "which ignores the query")


FIELD_STATISTICS_RANGE = {"range": {"@timestamp": {"gte": 1765152000000, "lte": 1765155600000,
                                                   "format": "epoch_millis||strict_date_optional_time"}}}
FIELD_STATISTICS_QUERY = {"bool": {"filter": [FIELD_STATISTICS_RANGE, {"match_all": {}}]}}
EVERY_FIFTH_PERCENT = list(range(5, 105, 5))


def field_statistics(search, **params):
    return body({"params": {"index": "logs-1-*", "body": {"query": FIELD_STATISTICS_QUERY, **search}, **params}})


def randomly_sampled(aggs, probability=1, seed="1234"):
    return {"sample": {"random_sampler": {"probability": probability, "seed": seed}, "aggs": aggs}}


@pytest.mark.parametrize("sent", [
    field_statistics({"aggs": {"sampler": {
        "aggs": {"eventRate": {"date_histogram": {"field": "@timestamp", "fixed_interval": "60000ms",
                                                  "min_doc_count": 0, "extended_bounds": HISTOGRAM_BOUNDS}}},
        "random_sampler": {"probability": 0.000001, "seed": "1234"}}}}, track_total_hits=False, size=0),
    field_statistics({"aggs": randomly_sampled({
        "url_count": {"filter": {"exists": {"field": "url"}}},
        "url_cardinality": {"cardinality": {"field": "url"}},
        "status_count": {"filter": {"exists": {"field": "status"}}},
        "status_cardinality": {"cardinality": {"field": "status"}}}, probability=0.1)},
        track_total_hits=False, size=0),
    field_statistics({"aggs": {"sample": {"sampler": {"shard_size": 5000}, "aggs": {
        "url_count": {"filter": {"exists": {"field": "url"}}},
        "url_cardinality": {"cardinality": {"field": "url"}}}}}}, track_total_hits=False, size=0),
    field_statistics({"aggs": {"sample": {"aggs": {"url_cardinality": {"cardinality": {"field": "url"}}},
                                          "random_sampler": {"probability": 1}}}}, track_total_hits=False, size=0),
    body({"params": {"index": "logs-1-*", "body": {"query": {"bool": {"filter": [
        FIELD_STATISTICS_RANGE, {"match_all": {}}, {"exists": {"field": "request_body"}}]}}},
        "size": 0, "track_total_hits": 1}}),
    field_statistics({"fields": ["request_body"], "_source": False, "size": 1000}),
    field_statistics({"aggs": randomly_sampled({
        "status_field_stats": {"filter": {"exists": {"field": "status"}},
                               "aggs": {"actual_stats": {"stats": {"field": "status"}}}},
        "status_min_max": {"filter": {"exists": {"field": "status"}},
                           "aggs": {"min": {"min": {"field": "status"}}, "max": {"max": {"field": "status"}}}},
        "status_percentiles": {"percentiles": {"field": "status", "percents": EVERY_FIFTH_PERCENT, "keyed": False}},
        "status_top": {"terms": {"field": "status", "size": 10, "order": {"_count": "desc"}}}})}, size=0),
    field_statistics({"aggs": randomly_sampled({
        "url_top": {"terms": {"field": "url", "size": 10, "order": {"_count": "desc"}}},
        "source_ip_top": {"terms": {"field": "source_ip", "size": 10, "order": {"_count": "desc"}}}},
        probability=0.01)}, size=0),
    field_statistics({"aggs": randomly_sampled({
        "@timestamp_field_stats": {"filter": {"exists": {"field": "@timestamp"}},
                                   "aggs": {"actual_stats": {"stats": {"field": "@timestamp"}}}}})}, size=0),
    field_statistics({"aggs": randomly_sampled({
        "refused_value_count": {"filter": {"exists": {"field": "refused"}}},
        "refused_values": {"terms": {"field": "refused", "size": 2}}})}, size=0),
    body({"params": {"index": "logs-1-*", "body": {
        "fields": ["url"], "_source": False,
        "query": {"bool": {"filter": [FIELD_STATISTICS_RANGE, {"match_all": {}}, {"exists": {"field": "url"}}]}}},
        "size": 100}}),
])
def test_the_requests_discover_s_field_statistics_tab_sends_go_through(sent):
    assert kibana.refusal("POST", SPACE + "internal/search/ese", sent, MINE) is None, (
        "secure review 12-08 round 2: the allow-list refused the Field statistics tab's random_sampler "
        "and cardinality aggregations")


@pytest.mark.parametrize("sent", [
    field_statistics({"aggs": randomly_sampled({"g": {"global": {}, "aggs": {"h": EVERY_EARLIER_LOG}}})}, size=0),
    field_statistics({"aggs": randomly_sampled({"s": {"significant_terms": {
        "field": "url", "background_filter": EARLIER_ADMIN_VISIT}}})}, size=0),
    field_statistics({"aggs": randomly_sampled({"t": {"terms": {"field": "url", "min_doc_count": 0}}})}, size=0),
    field_statistics({"aggs": {"sample": {"random_sampler": {"probability": 1, "background_filter":
                                                             EARLIER_ADMIN_VISIT}}}}, size=0),
    field_statistics({"aggs": {"c": {"cardinality": {"script": {"source": "emit('x')"}}}}}, size=0),
    field_statistics({"aggs": {"c": {"cardinality": {"field": "url", "missing": "x"}}}}, size=0),
    field_statistics({"aggs": {"p": {"percentiles": {"field": "status", "script": "1"}}}}, size=0),
    field_statistics({"aggs": {"s": {"stats": {"field": "status", "script": "1"}}}}, size=0),
])
def test_a_field_statistics_shape_with_an_aggregation_past_the_query_is_refused(sent):
    assert kibana.refusal("POST", SPACE + "internal/search/ese", sent, MINE)


@pytest.mark.parametrize("sent", [
    body({"field": "url", "query": "/", "filters": {"match_all": {}}}),
    body({"field": "url", "query": "/", "filters": "x"}),
    body({"field": "url", "query": "/", "fieldMeta": {"name": "url", "runtimeField": {
        "type": "lookup", "target_index": "logs-2-*"}}}),
    b"",
])
def test_a_value_suggestion_carries_a_list_of_filters_and_no_other_index(sent):
    assert kibana.refusal("POST", SPACE + "internal/kibana/suggestions/values/logs-1-*", sent, MINE)


def test_a_value_suggestion_with_no_filters_goes_through_to_be_held_to_the_round():
    assert kibana.refusal("POST", SPACE + "internal/kibana/suggestions/values/logs-1-*",
                          body({"field": "url", "query": "/"}), MINE) is None


def test_the_gate_sends_kibana_a_value_suggestion_held_to_the_round_s_start():
    sent = []

    def send(request, timeout):
        sent.append(request)
        return Answer()

    kibana.forward("POST", SPACE + "internal/kibana/suggestions/values/logs-1-*", {"Content-Type": "application/json"},
                   body({"field": "url", "query": "/", "method": "terms_enum"}),
                   KibanaConfig(url="http://kibana:5601/kibana"), since="2026-12-08T00:00:00+00:00", send=send)

    assert json.loads(sent[0].data) == {"field": "url", "query": "/", "method": "terms_agg",
                                        "filters": [{"range": {"@timestamp": {"gte": "2026-12-08T00:00:00+00:00"}}}]}
