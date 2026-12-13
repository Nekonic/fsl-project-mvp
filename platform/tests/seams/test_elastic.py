from datetime import datetime, timezone

import pytest

from telemetry.elastic import normalize

MARKER = "11111111-1111-4111-8111-111111111111"

def suricata_alert(**overrides):
    doc = {
        "event": {"module": "suricata"},
        "event_type": "alert",
        "timestamp": "2026-09-18T12:00:01.500000+0000",
        "src_ip": "172.20.0.5",
        "alert": {"signature": "ET WEB SQL Injection", "severity": 1},
        "http": {
            "hostname": "waf",
            "request_headers": [{"name": "X-Request-ID", "value": MARKER}],
        },
    }
    doc.update(overrides)
    return doc

def test_suricata_alert_becomes_one_detection():
    [det] = normalize("es1", suricata_alert())

    assert det["source"] == "suricata"
    assert det["signature"] == "ET WEB SQL Injection"
    assert det["src_ip"] == "172.20.0.5"
    assert det["marker"] == MARKER
    assert det["timestamp"] == datetime(2026, 9, 18, 12, 0, 1, 500000, tzinfo=timezone.utc)
    assert det["detection_id"] == "es1"
    assert det["raw"] == suricata_alert()

def test_an_alert_on_a_request_the_edge_proxy_sent_is_attributed_to_the_client_its_transaction_names():
    from telemetry.elastic import normalize_all

    alert = suricata_alert(src_ip="10.30.0.1", flow_id=7, tx_id=0)
    request = {"event": {"module": "suricata"}, "event_type": "http", "flow_id": 7, "tx_id": 0,
               "src_ip": "10.30.0.1", "xff": "5.188.10.10"}

    [det] = normalize_all([("es1", alert), ("es2", request)])

    assert det["src_ip"] == "5.188.10.10", (
        "Suricata raises a URI alert before it has read the headers, so only the transaction's http record "
        "carries the X-Forwarded-For address")


@pytest.mark.parametrize("pipelined", [True, False])
def test_an_x_forwarded_for_a_client_wrote_itself_never_moves_the_alert_s_source(pipelined):
    from telemetry.elastic import normalize_all

    alert = suricata_alert(src_ip="5.188.10.10", flow_id=8, tx_id=0)
    request = {"event": {"module": "suricata"}, "event_type": "http", "flow_id": 8, "tx_id": 0,
               "src_ip": "5.188.10.10", "xff": "8.8.8.8", **({"proxy_ip": None} if pipelined else {})}

    [det] = normalize_all([("es1", alert), ("es2", request)])

    assert det["src_ip"] == "5.188.10.10", "only the edge proxy's X-Forwarded-For names the client"


def test_a_record_the_pipeline_already_moved_to_the_client_still_joins_its_alert():
    from telemetry.elastic import normalize_all

    alert = suricata_alert(src_ip="10.30.0.1", flow_id=9, tx_id=0)
    request = {"event": {"module": "suricata"}, "event_type": "http", "flow_id": 9, "tx_id": 0,
               "src_ip": "5.188.10.10", "proxy_ip": "10.30.0.1", "xff": "5.188.10.10"}

    [det] = normalize_all([("es1", alert), ("es2", request)])

    assert det["src_ip"] == "5.188.10.10"

def test_suricata_non_alert_events_are_dropped():
    assert normalize("es1", suricata_alert(event_type="http")) == []

@pytest.mark.parametrize("http", [{"hostname": "waf"}, None])
def test_suricata_alert_without_marker_has_none(http):
    doc = suricata_alert(http=http)
    if http is None:
        del doc["http"]

    [det] = normalize("es1", doc)

    assert det["marker"] is None

def modsec_doc(messages):
    return {
        "event": {"module": "modsecurity"},
        "transaction": {
            "time_stamp": "2026-09-18T12:00:02.000000+0000",
            "client_ip": "172.20.0.5",
            "request": {"headers": {"X-Request-ID": MARKER}},
            "messages": messages,
        },
    }

def test_modsecurity_header_name_is_matched_case_insensitively():
    doc = modsec_doc([{"message": "SQLi"}])
    doc["transaction"]["request"]["headers"] = {"x-request-id": MARKER}

    [det] = normalize("es2", doc)

    assert det["marker"] == MARKER

def test_modsecurity_message_becomes_one_detection():
    [det] = normalize("es2", modsec_doc([{"message": "SQL Injection Attack Detected"}]))

    assert det["source"] == "modsecurity"
    assert det["signature"] == "SQL Injection Attack Detected"
    assert det["marker"] == MARKER
    assert det["src_ip"] == "172.20.0.5"
    assert det["detection_id"] == "es2:0"

def test_modsecurity_multiple_messages_become_multiple_detections():
    dets = normalize("es2", modsec_doc([{"message": "first"}, {"message": "second"}]))

    assert [d["signature"] for d in dets] == ["first", "second"]
    assert [d["detection_id"] for d in dets] == ["es2:0", "es2:1"]

def test_modsecurity_transaction_without_messages_is_dropped():
    assert normalize("es2", modsec_doc([])) == []

def test_modsecurity_falls_back_to_rule_id_when_message_is_missing():
    [det] = normalize("es2", modsec_doc([{"details": {"ruleId": "942100"}}]))

    assert det["signature"] == "ruleId 942100"

@pytest.mark.parametrize("doc", [{"event": {"module": "nginx-access"}}, {"message": "hello"}])
def test_unknown_source_is_dropped(doc):
    assert normalize("es3", doc) == []

def suricata_http_event(marker=MARKER, flow_id=42, doc_id="h1"):
    return (
        doc_id,
        {
            "event": {"module": "suricata"},
            "event_type": "http",
            "flow_id": flow_id,
            "timestamp": "2026-09-18T12:00:01.000000+0000",
            "src_ip": "172.20.0.5",
            "http": {
                "url": "/rest/products/search",
                "request_headers": [
                    {"name": "Host", "value": "localhost"},
                    {"name": "X-Request-ID", "value": marker},
                ],
            },
        },
    )

def suricata_alert_event(flow_id=42, doc_id="a1"):
    doc = suricata_alert()
    doc["flow_id"] = flow_id
    doc["http"] = {"url": "/rest/products/search"}
    return (doc_id, doc)

def test_normalize_all_joins_marker_from_http_event_by_flow_id():
    from telemetry.elastic import normalize_all

    [det] = normalize_all([suricata_alert_event(), suricata_http_event()])

    assert det["detection_id"] == "a1"
    assert det["marker"] == MARKER

def test_normalize_all_does_not_join_across_different_flows():
    from telemetry.elastic import normalize_all

    [det] = normalize_all(
        [suricata_alert_event(flow_id=1), suricata_http_event(flow_id=2)]
    )

    assert det["marker"] is None

def test_normalize_all_keeps_a_marker_the_document_already_carries():
    from telemetry.elastic import normalize_all

    own = suricata_alert()
    own["flow_id"] = 42
    other = "99999999-9999-4999-8999-999999999999"

    [det] = normalize_all([suricata_http_event(marker=other), ("a1", own)])

    assert det["marker"] == MARKER, (
        "a different marker is recorded first for this flow, so only the "
        "preservation guard keeps the alert's own marker from being overwritten"
    )

def test_modsecurity_ctime_timestamp_is_parsed_as_utc():
    doc = modsec_doc([{"message": "SQLi"}])
    doc["transaction"]["time_stamp"] = "Fri Sep 18 15:25:02 2026"

    [det] = normalize("es2", doc)

    assert det["timestamp"] == datetime(2026, 9, 18, 15, 25, 2, tzinfo=timezone.utc)

def test_modsecurity_unparseable_timestamp_falls_back_to_beat_timestamp():
    doc = modsec_doc([{"message": "SQLi"}])
    doc["transaction"]["time_stamp"] = "not a shape anything can parse"
    doc["@timestamp"] = "2026-09-18T15:25:02.000Z"

    [det] = normalize("es2", doc)

    assert det["timestamp"] == datetime(2026, 9, 18, 15, 25, 2, tzinfo=timezone.utc)


def keepalive_pair(tx_id, marker, flow_id=7):
    alert = suricata_alert()
    alert["flow_id"] = flow_id
    alert["tx_id"] = tx_id
    alert["http"] = {"url": f"/tx/{tx_id}"}

    http = {
        "event": {"module": "suricata"},
        "event_type": "http",
        "flow_id": flow_id,
        "tx_id": tx_id,
        "timestamp": "2026-09-18T12:00:01.000000+0000",
        "http": {
            "url": f"/tx/{tx_id}",
            "request_headers": [{"name": "X-Request-ID", "value": marker}],
        },
    }
    return [(f"a{tx_id}", alert), (f"h{tx_id}", http)]

def test_keepalive_transactions_keep_their_own_markers():
    from telemetry.elastic import normalize_all

    first = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    second = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    documents = keepalive_pair(0, first) + keepalive_pair(1, second)

    by_id = {d["detection_id"]: d["marker"] for d in normalize_all(documents)}

    assert by_id["a0"] == first
    assert by_id["a1"] == second, (
        "the second transaction on this flow inherited the first one's marker, "
        "so under keep-alive every alert lands on the first request"
    )

def test_marker_does_not_leak_to_a_transaction_without_one():
    from telemetry.elastic import normalize_all

    marked = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    documents = keepalive_pair(0, marked)

    alert = suricata_alert()
    alert["flow_id"] = 7
    alert["tx_id"] = 1
    alert["http"] = {"url": "/tx/1"}
    documents.append(("a1", alert))

    by_id = {d["detection_id"]: d["marker"] for d in normalize_all(documents)}

    assert by_id["a0"] == marked
    assert by_id["a1"] is None

def test_a_waf_detection_keeps_its_message_and_request_and_nothing_else_of_the_audit_record():
    doc = modsec_doc([{"message": "SQL Injection Attack Detected", "details": {"ruleId": "942100"}}])
    doc["src_geo"] = {"country_name": "Brazil", "location": {"lat": -23.5, "lon": -46.6}}
    doc["transaction"].update(host_ip="10.20.0.10", host_port=80)

    [det] = normalize("es1", doc)

    assert det["raw"] == {"message": "SQL Injection Attack Detected", "details": {"ruleId": "942100"},
                          "request": {"headers": {"X-Request-ID": MARKER}}}


def test_a_search_that_lost_a_shard_is_refused_rather_than_read_as_complete():
    from unittest.mock import patch

    from telemetry import elastic

    with patch("telemetry.elastic.requests.post") as posted:
        posted.return_value.ok = True
        posted.return_value.json.return_value = {"hits": {"hits": []}}
        elastic.fetch_after("http://es:9200", "logs-*", modules=elastic.ALERT_MODULES)

    assert "allow_partial_search_results=false" in posted.call_args.args[0], (
        "a search that lost a shard answers 200 with fewer hits, and ingest "
        "read the window as complete"
    )


def test_a_search_of_a_slot_index_not_made_yet_reads_as_no_records():
    from unittest.mock import patch

    from telemetry import elastic

    with patch("telemetry.elastic.requests.post") as posted:
        posted.return_value.ok = True
        posted.return_value.json.return_value = {"hits": {"hits": []}}
        elastic.fetch_after("http://es:9200", "logs-1-*,logs-edge-1", modules=elastic.ALERT_MODULES)

    assert posted.call_args.args[0] == (
        "http://es:9200/logs-1-*,logs-edge-1/_search?allow_partial_search_results=false&ignore_unavailable=true"), (
        "the edge's record index is made by its first line; until then a search naming it would answer 404 and "
        "fail the alerts read of the sensors' index beside it")


def test_a_search_names_the_modules_it_reads():
    from telemetry import elastic

    with pytest.raises(ValueError):
        elastic.fetch_after("http://es:9200", "logs-1-*", modules=())


def test_a_search_leaves_out_filebeat_s_copy_of_the_raw_log_line_that_no_detection_reads():
    from unittest.mock import patch

    from telemetry import elastic

    with patch("telemetry.elastic.requests.post") as posted:
        posted.return_value.ok = True
        posted.return_value.json.return_value = {"hits": {"hits": []}}
        elastic.fetch_after("http://es:9200", "logs-*", modules=elastic.ALERT_MODULES)

    assert posted.call_args.kwargs["json"]["_source"] == {"excludes": ["message"]}, (
        "walk: closing a c2 session re-read about 80 MB, 38 MB of it this field, and took 14.1 s")


@pytest.mark.parametrize("status, said", [(503, "503"), (404, "does not exist")])
def test_a_failed_search_is_reported_as_unavailable_not_as_no_records(status, said):
    from unittest.mock import MagicMock, patch

    from telemetry import elastic

    answer = MagicMock(ok=False, status_code=status, text='{"error":{"type":"search_phase_execution_exception"}}')
    with patch("telemetry.elastic.requests.post", MagicMock(return_value=answer)):
        with pytest.raises(elastic.ElasticUnavailable, match=said):
            elastic.fetch_after("http://es:9200", "logs-*", modules=elastic.ALERT_MODULES)


ACCESS = {"event": {"module": "edge_record"}, "time": "2026-11-16T05:40:01+00:00", "client_ip": "5.188.10.10",
          "request": "GET /static/..%2F..%2Fetc/passwd HTTP/1.1", "http": {"status": 400}, "waf_status": "400",
          "site_status": "", "request_id": "action-9"}


def test_a_request_the_waf_refused_is_waf_evidence_with_the_client_s_address_and_marker():
    [det] = normalize("es9", ACCESS)

    assert det["source"] == "nginx" and det["src_ip"] == "5.188.10.10" and det["marker"] == "action-9"
    assert det["signature"] == "400 GET /static/..%2F..%2Fetc/passwd HTTP/1.1"
    assert det["timestamp"] == datetime(2026, 11, 16, 5, 40, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize("status", [200, 302, 404, 500])
def test_an_access_record_the_waf_did_not_refuse_makes_no_detection(status):
    assert normalize("es9", dict(ACCESS, http={"status": status}, waf_status=str(status))) == []


def test_a_refusal_the_site_answered_itself_makes_no_detection():
    assert normalize("es9", dict(ACCESS, site_status="400")) == []


def test_the_old_refused_log_module_is_no_evidence_any_more():
    assert normalize("es9", dict(ACCESS, event={"module": "nginx"})) == []


def test_the_waf_s_own_access_log_is_no_evidence_any_more():
    assert normalize("es9", dict(ACCESS, event={"module": "nginx_access"}, refused=True)) == [], (
        "user-orders #210: the WAF's access log goes to Kibana; the edge's record holds every request it passed")


@pytest.mark.parametrize(("engine", "blocked"), [("DetectionOnly", False), ("Enabled", True)])
def test_a_refusing_status_in_the_audit_log_is_blocked_only_when_modsecurity_enforced_its_rules(engine, blocked):
    doc = modsec_doc([{"message": "SQL Injection Attack Detected"}])
    doc["transaction"]["response"] = {"http_code": 403}
    doc["transaction"]["producer"] = {"secrules_engine": engine}

    [det] = normalize("es11", doc)

    assert det["blocked"] is blocked


def with_marker(source, marker):
    if source == "suricata":
        return suricata_alert(http={"request_headers": [{"name": "X-Request-ID", "value": marker}]})
    if source == "modsecurity":
        doc = modsec_doc([{"message": "SQLi"}])
        doc["transaction"]["request"]["headers"] = {"X-Request-ID": marker}
        return doc
    return dict(ACCESS, request_id=marker)


@pytest.mark.parametrize("source", ["suricata", "modsecurity", "edge_record"])
@pytest.mark.parametrize("marker", ["x" * 129, "a b", "<script>", "mé"])
def test_a_request_id_nginx_would_not_log_is_no_marker(source, marker):
    [det] = normalize("es12", with_marker(source, marker))

    assert det["marker"] is None


@pytest.mark.parametrize("source", ["suricata", "modsecurity", "edge_record"])
def test_a_request_id_nginx_logs_is_kept_as_the_marker(source):
    [det] = normalize("es13", with_marker(source, "log:Ab-9_x." + "z" * 117))

    assert det["marker"] == "log:Ab-9_x." + "z" * 117
