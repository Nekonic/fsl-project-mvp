from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from cr.config import ElasticConfig
from telemetry import alerts
from testing.fakes import FakeElastic

START = datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)
MARKER, OTHER = "try-aaaaaaaaaaaa", "try-bbbbbbbbbbbb"
CONFIG = ElasticConfig(url="http://es:9200")


def at(seconds: float) -> str:
    return (START + timedelta(seconds=seconds)).isoformat()


def ids_alert(seconds, flow, signature, marker=None, sid=9000101):
    http = {"request_headers": [{"name": "X-Request-ID", "value": marker}]} if marker else {"url": "/"}
    return {"@timestamp": at(seconds), "timestamp": at(seconds), "event": {"module": "suricata"},
            "event_type": "alert", "flow_id": flow, "tx_id": 0, "src_ip": "5.188.10.10",
            "alert": {"signature": signature, "signature_id": sid}, "http": http}


def ids_http(seconds, flow, marker):
    return {"@timestamp": at(seconds), "event": {"module": "suricata"}, "event_type": "http", "flow_id": flow,
            "tx_id": 0, "http": {"request_headers": [{"name": "X-Request-ID", "value": marker}]}}


def waf_alert(seconds, marker, *messages):
    return {"@timestamp": at(seconds), "event": {"module": "modsecurity"},
            "transaction": {"time_stamp": at(seconds), "client_ip": "5.188.10.10",
                            "request": {"headers": {"X-Request-ID": marker}, "uri": "/"},
                            "messages": [{"message": text, "details": {"ruleId": rule}} for rule, text in messages]}}


def read(es: FakeElastic, marker: str, slot: int = 2) -> list[dict]:
    watch = alerts.Marked(slot, START, CONFIG)
    with patch("telemetry.elastic.requests.post", es.post):
        watch.read()
    return watch.of(marker)


def test_the_alerts_a_marked_request_raised_are_read_from_its_slot_s_logs_with_source_signature_and_rule():
    es = FakeElastic()
    es.add("i1", ids_alert(1, 7, "CORP users_can_register flip", marker=MARKER))
    es.add("w1", waf_alert(1, MARKER, ("942100", "SQL Injection Attack Detected via libinjection")))
    es.add("o1", waf_alert(2, OTHER, ("941100", "XSS Attack Detected via libinjection")))

    found = read(es, MARKER)

    assert found == [
        {"engine": "ids", "signature": "CORP users_can_register flip", "rule": "9000101"},
        {"engine": "waf", "signature": "SQL Injection Attack Detected via libinjection", "rule": "942100"}]
    assert es.posted[0][0] == (
        "http://es:9200/logs-2-*,logs-edge-2/_search?allow_partial_search_results=false&ignore_unavailable=true")


def test_an_ids_alert_without_the_header_is_tied_to_the_marker_its_transaction_s_http_record_carries():
    es = FakeElastic()
    es.add("i1", ids_alert(1, 9, "ET WEB_SERVER SQL Errors"))
    es.add("h1", ids_http(2, 9, MARKER))

    assert read(es, MARKER) == [{"engine": "ids", "signature": "ET WEB_SERVER SQL Errors", "rule": "9000101"}]


def test_the_http_record_read_on_a_later_poll_still_ties_an_alert_read_before_it():
    es = FakeElastic()
    es.add("i1", ids_alert(1, 9, "ET WEB_SERVER SQL Errors"))
    watch = alerts.Marked(1, START, CONFIG)
    with patch("telemetry.elastic.requests.post", es.post):
        watch.read()
        assert watch.of(MARKER) == []
        es.add("h1", ids_http(2, 9, MARKER))
        watch.read()

    assert [one["signature"] for one in watch.of(MARKER)] == ["ET WEB_SERVER SQL Errors"]


def test_no_index_yet_reads_as_no_alert():
    class Missing(FakeElastic):
        def post(self, url, json=None, timeout=0.0):
            from testing.fakes import FakeResponse
            return FakeResponse(status_code=404, body={})

    assert read(Missing(), MARKER) == []
