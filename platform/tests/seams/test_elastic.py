import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
import requests

from cr import config
from cr.config import ElasticConfig
from telemetry import elastic
from testing.fakes import FakeElastic

URL = "http://es:9200"
READ = elastic.ALERT_MODULES
AT = datetime(2026, 9, 18, 12, 0, 2, tzinfo=timezone.utc)
CLIENT, PROXY = "5.188.10.10", "10.30.0.1"
REQUEST = {"uri": "/search/", "headers": {"x-request-id": "m1"}}
SQLI = {"message": "SQL Injection", "details": {"ruleId": "942100"}}


def suricata(event_type="alert", marker="m1", **given):
    headers = [{"name": "Host", "value": "w1"}, *([{"name": "X-Request-ID", "value": marker}] if marker else [])]
    return {"event": {"module": "suricata"}, "event_type": event_type, "timestamp": "2026-09-18T12:00:02+0000",
            "src_ip": CLIENT, "alert": {"signature": "ET SQLi"}, "http": {"request_headers": headers}, **given}


def modsecurity(*messages, marker="m1", engine="DetectionOnly", at="Fri Sep 18 12:00:02 2026"):
    return {"event": {"module": "modsecurity"}, "@timestamp": "2026-09-18T12:00:02Z", "src_geo": {"country_name": "X"},
            "transaction": {"time_stamp": at, "client_ip": CLIENT, "host_ip": "10.20.0.10",
                            "request": {**REQUEST, "headers": {"x-request-id": marker}}, "response": {"http_code": 403},
                            "producer": {"secrules_engine": engine}, "messages": list(messages)}}


def edge(status=200, site="", marker="m1", module="edge_record", at="2026-09-18T12:00:02+00:00", **given):
    return {"event": {"module": module}, "@timestamp": at, "time": at, "client_ip": CLIENT,
            "request": "GET / HTTP/1.1", "http": {"status": status}, "site_status": site, "request_id": marker, **given}


@pytest.mark.parametrize("document, detections", [
    (suricata(), [("d", "suricata", "ET SQLi", False)]),
    (suricata(alert={"signature": "ET SQLi", "action": "blocked"}), [("d", "suricata", "ET SQLi", True)]),
    (suricata(event_type="http"), []),
    (modsecurity(SQLI, {"details": {"ruleId": "949110"}}),
     [("d:0", "modsecurity", "SQL Injection", False), ("d:1", "modsecurity", "ruleId 949110", False)]),
    (modsecurity(SQLI, engine="Enabled"), [("d:0", "modsecurity", "SQL Injection", True)]),
    (modsecurity(SQLI, at="no time"), [("d:0", "modsecurity", "SQL Injection", False)]),
    (modsecurity(), []),
    (edge(400), [("d", "nginx", "400 GET / HTTP/1.1", True)]),
    (edge(403), [("d", "nginx", "403 GET / HTTP/1.1", True)]),
    (edge(403, site="403"), []),
    (edge(404), []),
    (edge(403, module="nginx_access"), []),
], ids=["ids-alert", "ids-drop", "ids-http", "waf-two-rules", "waf-enforcing", "waf-no-time", "waf-no-rule", "edge-400",
        "edge-403", "site-403", "edge-404", "waf-access-log"])
def test_a_log_record_becomes_the_alerts_its_engine_raised_and_blocks_only_what_the_waf_refused(document, detections):
    found = elastic.normalize("d", document)

    assert [(one["detection_id"], one["source"], one["signature"], one["blocked"]) for one in found] == detections
    assert {(one["src_ip"], one["marker"], one["timestamp"]) for one in found} <= {(CLIENT, "m1", AT)}


def test_an_answer_of_404_429_or_503_is_a_refusal_of_nginx_s_own_only_when_the_site_was_never_asked():
    given = [("limit", 429, "", "edge_record"), ("limit-by-default", 503, "-", "edge_record"), ("return", 404, "", "edge_record"),
             ("site-503", 503, "503", "edge_record"), ("site-tried-twice", 503, "502, 503", "edge_record"),
             ("site-404", 404, "404", "edge_record"), ("site-dead", 502, "502", "edge_record"), ("waf-dead", 502, "", "edge_record"),
             ("passed", 200, "200", "edge_record"), ("by-a-deny", 403, "", "edge_record"), ("waf-log", 503, "", "nginx_access")]

    found = elastic.refused_by_nginx_alone([(name, edge(status, site, module=module)) for name, status, site, module in given])

    assert [(one["detection_id"], one["signature"]) for one in found] == [
        ("limit", "429 GET / HTTP/1.1"), ("limit-by-default", "503 GET / HTTP/1.1"), ("return", "404 GET / HTTP/1.1")]
    assert {(one["source"], one["src_ip"], one["marker"], one["timestamp"], one["blocked"]) for one in found} == {
        ("nginx", CLIENT, "m1", AT, True)}


def test_a_waf_alert_keeps_its_rule_and_request_and_nothing_else_of_the_audit_record():
    [found] = elastic.normalize("d", modsecurity(SQLI))

    assert found["raw"] == {**SQLI, "request": REQUEST}


@pytest.mark.parametrize("carrying", [
    lambda marker: suricata(marker=marker), lambda marker: modsecurity(SQLI, marker=marker),
    lambda marker: edge(403, marker=marker)], ids=["suricata", "modsecurity", "edge"])
def test_only_a_request_id_nginx_itself_would_log_is_a_marker(carrying):
    given = ["log:Ab-9_x." + "z" * 117, "x" * 129, "a b", "<script>", "mé"]

    assert [elastic.normalize("d", carrying(marker))[0]["marker"] for marker in given] == [given[0], *[None] * 4]


def test_an_alert_takes_the_marker_of_its_own_transaction_alone():
    def alert(flow, tx, marker=None):
        return f"{flow}/{tx}", suricata(marker=marker, flow_id=flow, tx_id=tx)

    documents = [alert(7, 0), alert(7, 1), alert(7, 2), alert(8, 0), alert(7, 3, "own"),
                 *((f"h{tx}", suricata("http", marker, flow_id=7, tx_id=tx))
                   for tx, marker in enumerate(["first", "second", None, "other"]))]

    assert {one["detection_id"]: one["marker"] for one in elastic.normalize_all(documents)} == {
        "7/0": "first", "7/1": "second", "7/2": None, "8/0": None, "7/3": "own"}


@pytest.mark.parametrize("sent_by, record, source", [
    (PROXY, {"src_ip": PROXY, "xff": CLIENT}, CLIENT),
    (PROXY, {"src_ip": CLIENT, "proxy_ip": PROXY, "xff": CLIENT}, CLIENT),
    (CLIENT, {"src_ip": CLIENT, "xff": "8.8.8.8"}, CLIENT),
    (CLIENT, {"src_ip": CLIENT, "proxy_ip": None, "xff": "8.8.8.8"}, CLIENT),
], ids=["by-the-proxy", "moved-by-the-pipeline", "by-the-client", "by-the-client-past-the-pipeline"])
def test_only_the_edge_proxy_s_forwarded_address_moves_an_alert_to_another_source(sent_by, record, source):
    [found] = elastic.normalize_all([("a", suricata(src_ip=sent_by, flow_id=7, tx_id=0)),
                                     ("h", suricata("http", flow_id=7, tx_id=0, **record))])

    assert found["src_ip"] == source


def test_each_document_is_handed_once_in_pages_and_a_waf_record_dated_back_to_its_request_is_not_missed():
    es, pages, cursor = FakeElastic(), [], None
    for name, second in (("a", 0), ("b", 1), ("c", 1), ("d", 1), ("e", 2)):
        es.add(name, edge(at=f"2026-12-11T13:51:0{second}Z"))

    def read(cursor):
        documents, moved = elastic.fetch_after(URL, "logs-1-*", cursor, size=2, modules=READ)
        pages.append([name for name, _ in documents])
        return moved

    with patch("telemetry.elastic.requests.post", es.post):
        for _ in range(4):
            cursor = read(cursor)
        es.add("busy", edge(at="2026-12-11T13:51:58Z"))
        cursor = read(cursor)
        es.add("slow", edge(at="2026-12-11T13:51:00Z"), ingested="2026-12-11T13:52:00Z")
        cursor = read(cursor)
        assert read(cursor) == cursor

    assert pages == [["a", "b"], ["c", "d"], ["e"], [], ["busy"], ["slow"], []], (
        "round 1667: a request that took 45 s was dated 45 s back, behind a cursor that looked back 30 s")
    assert set(cursor["seen"]) == {"busy", "slow"}, "the cursor forgets what no late document can stand beside"


def test_a_settled_read_hands_each_request_once_past_a_millisecond_busier_than_a_page_and_leaves_the_last_seconds():
    es, handed, since = FakeElastic(), [], "2026-11-27T04:59:00Z"
    for number in range(25):
        es.add(f"busy{number}", edge(at="2026-11-27T05:00:00.000Z"))
    for number in range(12):
        es.add(f"next{number}", edge(at=f"2026-11-27T05:00:0{1 + number // 4}Z"))
    es.add("unsettled", edge(at="2026-11-27T05:01:20Z"))

    with patch("telemetry.elastic.requests.post", es.post):
        for _ in range(20):
            events, moved = elastic.settled_access_events(
                URL, "logs-edge-1", since, now=datetime(2026, 11, 27, 5, 1, 30, tzinfo=timezone.utc), size=10)
            handed += [one["id"] for one in events]
            if moved == since:
                break
            since = moved

    assert sorted(handed) == sorted([f"busy{number}" for number in range(25)] + [f"next{number}" for number in range(12)])


def answering(status, text="", hits=()):
    answer = MagicMock(ok=status < 400, status_code=status, text=text)
    answer.json.return_value = {"hits": {"hits": list(hits)}}
    return answer


NOT_STARTED = answering(503, "Search rejected due to missing shards [[.ds-logs-3-sensors][0]]")


@pytest.mark.parametrize("answer, error", [
    (requests.ConnectionError("refused"), elastic.ElasticUnavailable), (answering(400), elastic.ElasticUnavailable),
    (answering(503, "search_phase_execution"), elastic.ElasticUnavailable), (answering(404), elastic.IndexMissing),
], ids=["refused", "400", "503", "404"])
def test_a_search_that_failed_is_never_read_as_no_records(answer, error):
    with patch("telemetry.elastic.requests.post", side_effect=[answer]):
        with pytest.raises(error):
            elastic.fetch_after(URL, "logs-1-*", modules=READ)


def test_a_new_index_whose_shard_is_not_started_is_searched_again_and_then_reads_as_nothing_yet(monkeypatch):
    monkeypatch.setattr(elastic, "SHARD_WAITS", (0, 0))
    cursor, since = {"at": "2026-11-30T11:00:00Z", "seen": {}}, "2026-11-30T11:00:00Z"
    hit = {"_id": "d1", "_source": edge(), "sort": [since]}
    with patch("telemetry.elastic.requests.post", side_effect=[NOT_STARTED, NOT_STARTED, answering(200, hits=[hit])]):
        documents, _ = elastic.fetch_after(URL, "logs-1-*", modules=READ)
    with patch("telemetry.elastic.requests.post", return_value=NOT_STARTED):
        assert elastic.fetch_after(URL, "logs-1-*", cursor, modules=READ) == ([], cursor)
        assert elastic.settled_after(URL, "logs-1-*", since, AT + timedelta(days=90), modules=READ) == ([], since)
        with pytest.raises(elastic.ElasticUnavailable):
            elastic.fetch_after(URL, "logs-1-*", cursor, modules=READ, last=True)

    assert [name for name, _ in documents] == ["d1"]


def test_a_search_names_its_modules_refuses_a_partial_answer_and_leaves_out_the_raw_line():
    with patch("telemetry.elastic.requests.post", return_value=answering(200)) as posted:
        elastic.fetch_after(URL, "logs-1-*,logs-edge-1", modules=READ)
        with pytest.raises(ValueError):
            elastic.fetch_after(URL, "logs-1-*", modules=())

    assert posted.call_args.args[0] == (
        f"{URL}/logs-1-*,logs-edge-1/_search?allow_partial_search_results=false&ignore_unavailable=true"), (
        "the edge's index is made by its first line; until then naming it would fail the sensors' read beside it")
    assert posted.call_args.kwargs["json"]["_source"] == {"excludes": ["message"]}, "38 MB of an 80 MB read"


def test_the_shipped_pipeline_stamps_each_document_with_the_time_the_cursor_reads():
    with open(config.build({}).elastic.pipeline_file) as shipped:
        steps = [step["set"] for step in json.load(shipped)["processors"] if "set" in step]

    assert {"field": elastic.INGESTED, "value": "{{_ingest.timestamp}}"} in steps


def test_the_pipeline_is_put_again_until_elasticsearch_takes_it_and_a_store_that_never_does_is_told(tmp_path):
    (tmp_path / "pipeline.json").write_text('{"processors": []}')
    held = ElasticConfig(url=URL, pipeline_file=str(tmp_path / "pipeline.json"))
    paused = []

    with patch("telemetry.elastic.requests.put",
               side_effect=[requests.ConnectionError("refused"), answering(503), answering(200)]) as put:
        assert elastic.register_pipeline(held, tries=5, pause=paused.append)
    with patch("telemetry.elastic.requests.put", return_value=answering(500)):
        assert not elastic.register_pipeline(held, tries=2, pause=paused.append)

    assert (put.call_args.args[0], put.call_args.kwargs["data"]) == (
        f"{URL}/_ingest/pipeline/geoip", b'{"processors": []}')
    assert len(paused) == 4


@pytest.mark.parametrize("streams, put_status, taken, urls", [
    (["commands-2", "logs-2-sensors"], 200, True,
     ["_ilm/policy/logs-retention", "_index_template/commands", "commands-2,logs-2-sensors/_settings"]),
    ([], 200, True, ["_ilm/policy/logs-retention", "_index_template/commands"]),
    (["logs-1-sensors"], 500, False, ["_ilm/policy/logs-retention"]),
])
def test_every_log_stream_rolls_over_and_loses_only_indices_past_the_retention_days(streams, put_status, taken, urls):
    es = FakeElastic(put_status=put_status, streams=streams)

    with patch("telemetry.elastic.requests.put", es.put_pipeline), \
            patch("telemetry.elastic.requests.get", es.get_streams):
        assert elastic.register_retention(ElasticConfig(url=URL, retention_days=30, rollover_after="7d"), tries=1,
                                          pause=lambda _: None) is taken

    assert [url.removeprefix(f"{URL}/") for url, _ in es.put] == urls
    phases = json.loads(es.put[0][1])["policy"]["phases"]
    assert phases["hot"]["actions"] == {"rollover": {"max_age": "7d"}}, "one index would grow for the whole year"
    assert phases["delete"] == {"min_age": "30d", "actions": {"delete": {}}}
    assert {json.loads(body).get("index.lifecycle.name", "logs-retention") for _, body in es.put} == {"logs-retention"}
