import json
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from cr.config import ElasticConfig
from telemetry import elastic
from testing.fakes import FakeElastic

URL = "http://es:9200"


def access(at, status=200, ip="5.188.10.10", marker=None, module="nginx_access"):
    return {"@timestamp": at, "time": at, "event": {"module": module}, "client_ip": ip, "status": status,
            "request": "GET / HTTP/1.1", **({"request_id": marker} if marker else {})}


def test_fetch_after_moves_its_cursor_and_never_hands_a_document_twice():
    es = FakeElastic()
    for n, at in enumerate(["2026-11-19T10:00:00Z", "2026-11-19T10:00:01Z", "2026-11-19T10:00:01Z",
                            "2026-11-19T10:00:02Z"]):
        es.add(f"d{n}", access(at))

    with patch("telemetry.elastic.requests.post", es.post):
        first, cursor = elastic.fetch_after(URL, "logs-1-*", None, size=2)
        second, cursor = elastic.fetch_after(URL, "logs-1-*", cursor, size=2)
        third, cursor = elastic.fetch_after(URL, "logs-1-*", cursor, size=2)
        fourth, kept = elastic.fetch_after(URL, "logs-1-*", cursor, size=2)

    ids = [doc_id for page in (first, second, third) for doc_id, _ in page]
    assert ids == ["d0", "d1", "d2", "d3"]
    assert fourth == [] and kept == cursor
    assert cursor["at"] == "2026-11-19T10:00:02Z" and sorted(cursor["seen"]) == ["d0", "d1", "d2", "d3"]


def test_a_document_indexed_after_a_later_one_is_still_handed_once():
    es = FakeElastic()
    es.add("waf", access("2026-11-27T05:43:49Z"))

    with patch("telemetry.elastic.requests.post", es.post):
        first, cursor = elastic.fetch_after(URL, "logs-1-*", None)
        es.add("ids", access("2026-11-27T05:43:48.811Z", module="suricata"))
        second, cursor = elastic.fetch_after(URL, "logs-1-*", cursor)
        third, cursor = elastic.fetch_after(URL, "logs-1-*", cursor)

    assert [d for d, _ in first] == ["waf"] and [d for d, _ in second] == ["ids"] and third == []


def test_the_cursor_forgets_documents_older_than_the_late_window():
    es = FakeElastic()
    es.add("old", access("2026-11-19T10:00:00Z"))
    es.add("new", access("2026-11-19T10:05:00Z"))

    with patch("telemetry.elastic.requests.post", es.post):
        _, cursor = elastic.fetch_after(URL, "logs-1-*", None)

    assert list(cursor["seen"]) == ["new"]


def test_documents_sharing_the_cursor_s_timestamp_across_pages_are_all_handed_once():
    es = FakeElastic()
    for n in range(3):
        es.add(f"same{n}", access("2026-11-19T10:00:00Z"))

    with patch("telemetry.elastic.requests.post", es.post):
        first, cursor = elastic.fetch_after(URL, "logs-*", None, size=2)
        second, cursor = elastic.fetch_after(URL, "logs-*", cursor, size=2)

    assert [d for d, _ in first + second] == ["same0", "same1", "same2"]
    assert sorted(cursor["seen"]) == ["same0", "same1", "same2"]


def modsecurity(started, marker):
    return {"@timestamp": started, "event": {"module": "modsecurity"},
            "transaction": {"time_stamp": "Fri Dec 11 13:51:23 2026", "client_ip": "5.188.10.10",
                            "request": {"uri": "/search/", "headers": {"X-Request-ID": marker}},
                            "messages": [{"message": "XSS Attack Detected via libinjection",
                                          "details": {"ruleId": "941100"}}]}}


def test_a_waf_record_indexed_long_after_its_request_started_is_still_handed():
    es = FakeElastic()
    es.add("ids", access("2026-12-11T13:51:23.100Z", module="suricata"))

    with patch("telemetry.elastic.requests.post", es.post):
        first, cursor = elastic.fetch_after(URL, "logs-1-*", None)
        es.add("busy", access("2026-12-11T13:52:03Z"))
        second, cursor = elastic.fetch_after(URL, "logs-1-*", cursor)
        es.add("waf", modsecurity("2026-12-11T13:51:23.000Z", "probe-1"), ingested="2026-12-11T13:52:08.400Z")
        third, cursor = elastic.fetch_after(URL, "logs-1-*", cursor)
        fourth, _ = elastic.fetch_after(URL, "logs-1-*", cursor)

    assert [[doc_id for doc_id, _ in page] for page in (first, second, third, fourth)] == [
        ["ids"], ["busy"], ["waf"], []], (
        "round 1667: ModSecurity writes its record when the request ends and dates it at the request's start, so a "
        "request that took 45 s reached Elasticsearch dated 45 s back, behind a cursor that looked back only 30 s")


def test_every_document_carries_the_time_elasticsearch_took_it_in_which_the_cursor_reads():
    from cr import config

    processors = json.loads(open(config.build({}).elastic.pipeline_file).read())["processors"]
    stamped = [step["set"] for step in processors if "set" in step and step["set"]["field"] == elastic.INGESTED]

    assert stamped == [{"field": elastic.INGESTED, "value": "{{_ingest.timestamp}}"}]


def test_access_events_read_only_the_nginx_access_module():
    es = FakeElastic()
    es.add("a1", access("2026-11-19T10:00:00Z", status=403, marker="action-2"))
    es.add("s1", {"@timestamp": "2026-11-19T10:00:01Z", "event": {"module": "suricata"}, "event_type": "alert"})
    es.add("a2", access("2026-11-19T10:00:02Z", status=200))

    with patch("telemetry.elastic.requests.post", es.post):
        events, cursor = elastic.access_events(URL, "logs-1-*", None)

    assert [(one["id"], one["status"], one["refused"], one["marker"]) for one in events] == [
        ("a1", 403, True, "action-2"), ("a2", 200, False, None)]
    sent = es.posted[0][1]
    assert {"term": {"event.module": "nginx_access"}} in sent["query"]["bool"]["filter"]


def test_error_events_read_only_the_nginx_error_module_and_hand_each_line_with_its_time():
    es = FakeElastic()
    es.add("e1", {"@timestamp": "2026-11-19T10:00:00Z", "event": {"module": "nginx_error"},
                  "error": {"message": "access forbidden by rule, client: 5.188.10.10, server: w1.range.fsl.aps.or.kr"}})
    es.add("a1", access("2026-11-19T10:00:01Z", status=403))

    with patch("telemetry.elastic.requests.post", es.post):
        events, cursor = elastic.error_events(URL, "logs-1-*", None)

    assert [(one["id"], one["at"].isoformat(), one["line"]) for one in events] == [
        ("e1", "2026-11-19T10:00:00+00:00", "access forbidden by rule, client: 5.188.10.10, server: w1.range.fsl.aps.or.kr")]
    assert {"term": {"event.module": "nginx_error"}} in es.posted[0][1]["query"]["bool"]["filter"]
    assert cursor == {"at": "2026-11-19T10:00:00Z", "seen": {"e1": "2026-11-19T10:00:00Z"}}


def test_settled_access_events_hand_each_request_once_under_a_cursor_of_one_timestamp():
    es = FakeElastic()
    for n in range(300):
        es.add(f"a{n}", access(f"2026-11-27T05:00:{n % 60:02d}Z"))
    later = datetime(2026, 11, 27, 5, 1, 30, tzinfo=timezone.utc)

    with patch("telemetry.elastic.requests.post", es.post):
        first, since = elastic.settled_access_events(URL, "logs-1-*", "2026-11-27T05:00:00Z", now=later, size=100)
        rest, since = elastic.settled_access_events(URL, "logs-1-*", since, now=later, size=1000)
        none, kept = elastic.settled_access_events(URL, "logs-1-*", since, now=later, size=1000)

    handed = [one["id"] for one in first + rest]
    assert sorted(handed) == sorted(f"a{n}" for n in range(300)) and len(handed) == 300
    assert none == [] and kept == since and len(since) < 40


@pytest.mark.parametrize("busy", [10, 1000, 2500])
def test_a_millisecond_busier_than_a_page_is_handed_once_and_the_reader_moves_past_it(busy):
    es = FakeElastic()
    for n in range(busy):
        es.add(f"b{n}", access("2026-11-27T05:00:00.000Z"))
    es.add("next", access("2026-11-27T05:00:01.000Z", status=403))
    later = datetime(2026, 11, 27, 5, 1, 30, tzinfo=timezone.utc)
    handed, since = [], "2026-11-27T04:59:00Z"

    with patch("telemetry.elastic.requests.post", es.post):
        for _ in range(busy + 2):
            events, moved = elastic.settled_access_events(URL, "logs-1-*", since, now=later)
            handed += [one["id"] for one in events]
            if not events or moved == since:
                break
            since = moved

    assert sorted(handed) == sorted([f"b{n}" for n in range(busy)] + ["next"])


@pytest.mark.parametrize("stamped", ["2026-12-10T21:39:07.000Z", "2026-12-10T21:39:07+00:00"])
def test_a_date_bound_finer_than_a_millisecond_reads_as_its_millisecond_as_elasticsearch_does(stamped):
    es = FakeElastic().add("a", access(stamped))

    with patch("telemetry.elastic.requests.post", es.post):
        documents, _ = elastic.settled_after(URL, "logs-1-*", "2026-12-10T21:39:07.000001Z",
                                             datetime(2026, 12, 10, 21, 40, tzinfo=timezone.utc))
        before, _ = elastic.settled_after(URL, "logs-1-*", "2026-12-10T21:39:00Z",
                                          datetime(2026, 12, 10, 21, 39, 7, 999, tzinfo=timezone.utc))

    assert ([doc_id for doc_id, _ in documents], before) == (["a"], [])


def test_the_ingest_pipeline_is_put_from_its_file_and_retried_until_elasticsearch_answers(tmp_path):
    pipeline = tmp_path / "ingest-pipeline.json"
    pipeline.write_text(json.dumps({"processors": []}))
    config = ElasticConfig(url=URL, pipeline_file=str(pipeline))
    answers = iter([OSError, 503, 200])
    put = []

    def answering(url, data=b"", timeout=0.0, headers=None):
        answer = next(answers)
        put.append((url, data))
        if answer is OSError:
            raise elastic.requests.ConnectionError("refused")
        return type("Answer", (), {"status_code": answer})()

    paused = []
    with patch("telemetry.elastic.requests.put", answering):
        assert elastic.register_pipeline(config, tries=5, pause=paused.append) is True

    assert put[-1] == (f"{URL}/_ingest/pipeline/geoip", pipeline.read_bytes())
    assert len(paused) == 2


def test_a_pipeline_elasticsearch_never_takes_is_reported_false(tmp_path):
    pipeline = tmp_path / "p.json"
    pipeline.write_text("{}")
    es = FakeElastic(put_status=500)

    with patch("telemetry.elastic.requests.put", es.put_pipeline):
        assert elastic.register_pipeline(ElasticConfig(pipeline_file=str(pipeline)), tries=3,
                                         pause=lambda _: None) is False
    assert len(es.put) == 3


def test_the_shipped_pipeline_file_is_the_one_the_config_points_at():
    from cr import config

    assert __import__("pathlib").Path(config.build({}).elastic.pipeline_file).is_file()


def test_an_unreachable_elasticsearch_is_a_domain_unavailable():
    with patch("telemetry.elastic.requests.post", side_effect=elastic.requests.ConnectionError("x")):
        with pytest.raises(elastic.ElasticUnavailable) as refused:
            elastic.fetch_after(URL, "logs-*")
    assert refused.value.code == "elastic_unavailable" and refused.value.status == 503


MISSING_SHARDS = json.dumps({"error": {"type": "search_phase_execution_exception", "reason": (
    "Search rejected due to missing shards [[.ds-logs-3-sensors-2026.11.30-000001][0]]. "
    "Consider using `allow_partial_search_results` setting to bypass this error.")}, "status": 503})


def missing_shards():
    from unittest.mock import MagicMock

    return MagicMock(ok=False, status_code=503, text=MISSING_SHARDS)


def test_a_new_index_whose_shard_is_not_started_yet_is_searched_again_after_a_short_wait(monkeypatch):
    from unittest.mock import MagicMock

    monkeypatch.setattr(elastic, "SHARD_WAITS", (0, 0, 0))
    found = MagicMock(ok=True, status_code=200)
    found.json.return_value = {"hits": {"hits": [{"_id": "d1", "_source": access("2026-11-30T11:00:00Z"),
                                                   "sort": ["2026-11-30T11:00:00Z"]}]}}
    with patch("telemetry.elastic.requests.post", side_effect=[missing_shards(), missing_shards(), found]):
        documents, _ = elastic.fetch_after(URL, "logs-*")

    assert [doc_id for doc_id, _ in documents] == ["d1"], (
        "just after a deploy a search of a just-made sensors index answered 503 'missing shards' once and "
        "defence_alerts answered elastic_unavailable")


def test_a_shard_still_not_started_after_the_waits_reads_as_nothing_yet_and_keeps_the_cursor(monkeypatch):
    monkeypatch.setattr(elastic, "SHARD_WAITS", (0, 0))
    cursor = {"at": "2026-11-30T11:00:00Z", "seen": {}}
    with patch("telemetry.elastic.requests.post", side_effect=lambda *a, **k: missing_shards()) as posted:
        documents, kept = elastic.fetch_after(URL, "logs-*", cursor)
        settled, since = elastic.settled_after(URL, "logs-*", "2026-11-30T11:00:00Z",
                                               datetime(2026, 11, 30, 11, 5, tzinfo=timezone.utc))

    assert (documents, kept, settled, since) == ([], cursor, [], "2026-11-30T11:00:00Z"), (
        "a settled read that took no answer for an empty window would skip the window's records")
    assert posted.call_count == 6
