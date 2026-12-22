from datetime import timedelta
from functools import partial

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from sandbox import crs
from telemetry import alerts as alert_feed
from telemetry import elastic
from telemetry import edge_log
from telemetry.models import Detection, Event
from tests import rounds
from tests.shape import refused
from tests.training.defence.conftest import BASELINE, SEARCH_RULE
from training.defence import rules as service
from training.models import Origin, Round
from training.round.player_tokens import issue_token

BASE = "/api/rounds/{round}/defence/"
HTTP = "/etc/nginx/defence/http.conf"
SERVER_CONF = "/etc/nginx/defence/server.conf"
SETUP = "/etc/nginx/modsecurity/crs/crs-setup.conf"
ATTACKER = "198.51.100.9"
CUSTOMER = "203.0.113.50"
LATER_LOG = timedelta(seconds=1.5)


def url(found, tail):
    return BASE.format(round=found.pk) + tail


def suricata(at, marker="m1", ip=ATTACKER):
    return {"@timestamp": at, "event": {"module": "suricata"}, "event_type": "alert", "timestamp": at, "src_ip": ip,
            "alert": {"signature_id": 1001, "signature": "SQL injection in search"},
            "http": {"url": "/search/?q=x", "request_headers": [{"name": "X-Request-ID", "value": marker}]}}


def modsecurity(at, marker="m2", ip=ATTACKER):
    return {"@timestamp": at, "event": {"module": "modsecurity"},
            "transaction": {"time_stamp": at, "client_ip": ip,
                            "request": {"uri": "/accounts/login/", "headers": {"X-Request-ID": marker}},
                            "messages": [{"message": "SQL Injection Attack", "details": {"ruleId": "942100",
                                                                                        "severity": "2"}}]}}


def access(at, status, ip=ATTACKER, marker=None):
    return {"@timestamp": at, "time": at, "event": {"module": "edge_record"}, "client_ip": ip, "status": status,
            "request": "GET /admin/ HTTP/1.1", **({"request_id": marker} if marker else {})}


def stamp(at, seconds=0):
    return (at + timedelta(seconds=seconds)).isoformat()


def read_due(found):
    Round.objects.filter(pk=found.pk).update(read_at=timezone.now() - timedelta(days=1))


def test_alerts_requests_store_each_alert_once_with_its_engine_rule_and_marker(as_defender, w1_round, cyber_range,
                                                                              es, at):
    es.add("s1", suricata(stamp(at))).add("w1", modsecurity(stamp(at, 1))).add("a1", access(stamp(at, 2), 403))
    es.add("a2", access(stamp(at, 3), 200))

    read_due(w1_round)
    first = as_defender.get(url(w1_round, "alerts/")).json()
    read_due(w1_round)
    as_defender.get(url(w1_round, "alerts/"))

    assert [(row["engine"], row["rule"], row["request_id"], row["blocked"]) for row in first["alerts"]] == [
        ("ids", "1001", "m1", False), ("waf", "942100", "m2", False), ("waf", "403", None, True)]
    assert Detection.objects.filter(round=w1_round).count() == 3
    assert [record.detection_id for record in alert_feed.detections(w1_round)] == ["s1", "w1:0", "a1"]
    seen = Event.objects.filter(round_id=w1_round.pk, kind="alert.seen")
    assert seen.count() == 3 and {event.player_side for event in seen} == {"defence"}


@pytest.mark.parametrize("first", ["modsecurity", "access"])
@pytest.mark.parametrize("marker", ["m2", None])
def test_a_request_modsecurity_refused_is_one_blocked_alert_not_a_second_access_log_one(w1_round, cyber_range,
                                                                                       es, at, first, marker):
    modsecurity_at, access_at = (stamp(at), stamp(at, 1)) if first == "modsecurity" else (stamp(at, 1), stamp(at))
    refused = modsecurity(modsecurity_at, marker=marker or "")
    refused["transaction"]["response"] = {"http_code": 403}
    refused["transaction"]["producer"] = {"secrules_engine": "Enabled"}
    reads = {"modsecurity": ("w1", refused),
             "access": ("a1", dict(access(access_at, 403, marker=marker), request="GET /accounts/login/ HTTP/1.1"))}

    es.add(*reads[first])
    alert_feed.ingest_alerts(w1_round)
    es.add(*reads["access" if first == "modsecurity" else "modsecurity"])
    alert_feed.ingest_alerts(w1_round)

    assert [(row.rule, row.blocked) for row in Detection.objects.filter(round=w1_round)] == [("942100", True)]


def test_an_alert_carrying_a_nul_character_is_stored_without_it_and_the_cursor_moves_on(w1_round, cyber_range,
                                                                                       es, at):
    alert = suricata(stamp(at))
    alert["alert"]["signature"] = "Null byte\x00 in request"
    alert["http"]["url"] = "/?a=\x00"
    es.add("s1", alert)
    alert_feed.ingest_alerts(w1_round)
    es.add("s2", suricata(stamp(at, 1), marker="m3"))
    alert_feed.ingest_alerts(w1_round)

    rows = Detection.objects.filter(round=w1_round).order_by("id")
    assert [(row.detection_id, row.signature, row.uri) for row in rows] == [
        ("s1", "Null byte in request", "/?a="), ("s2", "SQL injection in search", "/search/?q=x")]
    assert "\x00" not in str(rows[0].raw)


@pytest.mark.parametrize("make", [suricata, modsecurity])
def test_an_alert_whose_request_id_is_too_long_for_a_marker_is_stored_unmarked_and_later_alerts_still_are(
        w1_round, cyber_range, es, at, make):
    es.add("long", make(stamp(at), marker="x" * 300))
    alert_feed.ingest_alerts(w1_round)
    es.add("later", make(stamp(at, 1), marker="m9"))
    alert_feed.ingest_alerts(w1_round)

    rows = Detection.objects.filter(round=w1_round).order_by("id")
    assert [(row.detection_id.partition(":")[0], row.marker) for row in rows] == [("long", None), ("later", "m9")]


@pytest.mark.parametrize("first", ["alert", "http"])
def test_an_alert_and_its_transaction_s_http_record_read_apart_still_join_marker_and_client(w1_round, cyber_range,
                                                                                          es, at, first):
    alert_at, record_at = (stamp(at), stamp(at, 1)) if first == "alert" else (stamp(at, 1), stamp(at))
    alert = {**suricata(alert_at, ip="10.30.0.1"), "flow_id": 7, "tx_id": 0, "http": {"url": "/search/?q=x"}}
    record = {"@timestamp": record_at, "event": {"module": "suricata"}, "event_type": "http", "flow_id": 7,
              "tx_id": 0, "src_ip": "10.30.0.1", "xff": ATTACKER,
              "http": {"request_headers": [{"name": "X-Request-ID", "value": "m7"}]}}
    reads = {"alert": ("s7", alert), "http": ("h7", record)}

    es.add(*reads[first])
    alert_feed.ingest_alerts(w1_round)
    es.add(*reads["http" if first == "alert" else "alert"])
    alert_feed.ingest_alerts(w1_round)

    [stored] = alert_feed.detections(w1_round)
    assert (stored.marker, stored.src_ip) == ("m7", ATTACKER)


def test_a_flood_of_alerts_read_with_their_http_records_is_not_written_again_one_by_one(w1_round, cyber_range, es, at):
    for flow in range(5):
        es.add(f"s{flow}", {**suricata(stamp(at, flow), ip="10.30.0.1"), "flow_id": flow, "tx_id": 0,
                            "http": {"url": "/search/?q=x"}})
        es.add(f"h{flow}", {"@timestamp": stamp(at, flow), "event": {"module": "suricata"}, "event_type": "http",
                            "flow_id": flow, "tx_id": 0, "src_ip": "10.30.0.1", "xff": ATTACKER,
                            "http": {"request_headers": [{"name": "X-Request-ID", "value": f"m{flow}"}]}})

    with CaptureQueriesContext(connection) as asked:
        alert_feed.ingest_alerts(w1_round)

    assert {(row.marker, row.src_ip) for row in alert_feed.detections(w1_round)} == {
        (f"m{flow}", ATTACKER) for flow in range(5)}
    assert not [one["sql"] for one in asked.captured_queries if one["sql"].startswith('UPDATE "telemetry_detection"')]


def test_alerts_page_by_detection_id_and_filter_by_engine_rule_and_source(as_defender, w1_round, cyber_range, es,
                                                                         at):
    es.add("s1", suricata(stamp(at))).add("w1", modsecurity(stamp(at, 1), ip=CUSTOMER))
    read_due(w1_round)

    every = as_defender.get(url(w1_round, "alerts/")).json()
    waf = as_defender.get(url(w1_round, "alerts/"), {"engine": "waf"}).json()
    by_rule = as_defender.get(url(w1_round, "alerts/"), {"rule": "1001"}).json()
    by_source = as_defender.get(url(w1_round, "alerts/"), {"src": CUSTOMER}).json()
    later = as_defender.get(url(w1_round, "alerts/"), {"after": every["next"]}).json()

    assert [alert["engine"] for alert in every["alerts"]] == ["ids", "waf"]
    assert every["alerts"][0] | {"id": 0, "time": ""} == {
        "id": 0, "time": "", "engine": "ids", "rule": "1001", "signature": "SQL injection in search",
        "src_ip": ATTACKER, "request_id": "m1", "uri": "/search/?q=x", "blocked": False}
    assert [alert["rule"] for alert in waf["alerts"]] == ["942100"]
    assert [alert["engine"] for alert in by_rule["alerts"]] == ["ids"]
    assert [alert["src_ip"] for alert in by_source["alerts"]] == [CUSTOMER]
    assert later == {"alerts": [], "next": every["next"], "more": False, "total": 2}
    assert as_defender.get(url(w1_round, "alerts/"), {"engine": "kql"}).status_code == 400


def test_traffic_counts_requests_and_refusals_by_origin_from_the_access_log(as_defender, w1_round, cyber_range,
                                                                           es, at, monkeypatch):
    clock = [at + timedelta(seconds=elastic.SETTLE_SECONDS + 3.5)]
    monkeypatch.setattr("telemetry.edge_log.read_now", lambda: clock[0])
    es.add("a1", access(stamp(at), 200)).add("a2", access(stamp(at, 1), 403)).add("a3", access(stamp(at, 2), 200,
                                                                                               ip=CUSTOMER))
    es.add("s1", suricata(stamp(at, 3)))

    first = as_defender.get(url(w1_round, "traffic/")).json()
    es.add("a4", access(stamp(at, 4), 400))
    clock[0] = at + timedelta(minutes=1)
    second = as_defender.get(url(w1_round, "traffic/"), {"after": first["next"]}).json()

    assert [(row["ip"], row["requests"], row["refused"]) for row in first["by_origin"]] == [
        (ATTACKER, 2, 1), (CUSTOMER, 1, 0)]
    assert [(row["ip"], row["requests"], row["refused"]) for row in second["by_origin"]] == [(ATTACKER, 1, 1)]
    assert as_defender.get(url(w1_round, "traffic/"), {"after": "not-a-cursor"}).status_code == 400


def test_the_traffic_cursor_stays_one_timestamp_however_many_requests_share_a_second(as_defender, w1_round,
                                                                                     cyber_range, es, at, monkeypatch):
    monkeypatch.setattr("telemetry.edge_log.read_now", lambda: at + timedelta(minutes=1))
    for n in range(400):
        es.add(f"busy{n}", access(stamp(at), 200))

    first = as_defender.get(url(w1_round, "traffic/")).json()
    second = as_defender.get(url(w1_round, "traffic/"), {"after": first["next"]})

    assert [(row["ip"], row["requests"]) for row in first["by_origin"]] == [(ATTACKER, 400)]
    assert second.status_code == 200 and second.json()["by_origin"] == []
    assert len(first["next"]) < 100


def test_a_traffic_cursor_from_before_the_round_started_reads_from_the_start(as_defender, w1_round, cyber_range,
                                                                            es, at, monkeypatch):
    monkeypatch.setattr("telemetry.edge_log.read_now", lambda: at + timedelta(minutes=1))
    es.add("before", access(stamp(at, -600), 200, ip=CUSTOMER)).add("during", access(stamp(at), 200))

    forged = as_defender.get(url(w1_round, "traffic/"), {"after": edge_log.encoded({"at": stamp(at, -3600)})})

    assert [(row["ip"], row["requests"]) for row in forged.json()["by_origin"]] == [(ATTACKER, 1)]


def test_before_its_round_starts_the_traffic_view_counts_no_request_of_the_allocation_s_earlier_round(
        as_defender, w1_round, cyber_range, es, at, monkeypatch, learner):
    monkeypatch.setattr("telemetry.edge_log.read_now", lambda: at + timedelta(minutes=1))
    Round.objects.filter(pk=w1_round.pk).update(phase="ended", ended=at + timedelta(seconds=10))
    joined = Round.objects.create(allocation=w1_round.allocation, problem=w1_round.problem,
                                  matchup=w1_round.matchup, snapshot=w1_round.snapshot)
    rounds.playing(joined, "defence", user=learner)
    es.add("earlier", access(stamp(at), 200)).add("between", access(stamp(at, 20), 200, ip=CUSTOMER))

    shown = as_defender.get(url(joined, "traffic/")).json()

    assert [(row["ip"], row["requests"]) for row in shown["by_origin"]] == [(CUSTOMER, 1)]


@pytest.mark.parametrize("moment", ["soon", 5])
def test_a_traffic_cursor_whose_time_does_not_parse_is_refused(as_defender, w1_round, cyber_range, es, moment):
    refused(as_defender.get(url(w1_round, "traffic/"), {"after": edge_log.encoded({"at": moment})}), 400, "invalid",
            path="after")


def test_traffic_counts_every_page_of_the_log_and_names_an_origin_the_defence_spent(as_defender, w1_round,
                                                                                   cyber_range, es, at, monkeypatch):
    monkeypatch.setattr("telemetry.edge_log.read_now", lambda: at + timedelta(minutes=1))
    monkeypatch.setattr(elastic, "settled_access_events", partial(elastic.settled_access_events, size=2))
    Origin.objects.create(round=w1_round, origin_id="o1", ip=ATTACKER, label="o1", spent_at=at, spent_by="deny")
    for n in range(5):
        es.add(f"p{n}", access(stamp(at, n), 403))
    es.add("c1", access(stamp(at, 6), 200, ip=CUSTOMER))

    shown = as_defender.get(url(w1_round, "traffic/")).json()

    assert [(row["ip"], row["requests"], row["spent_by"]) for row in shown["by_origin"]] == [
        (ATTACKER, 5, "deny"), (CUSTOMER, 1, "")]


def test_an_origin_the_defence_spent_is_listed_before_its_requests_settle_and_only_on_a_whole_read(
        as_defender, w1_round, cyber_range, es, at, monkeypatch):
    monkeypatch.setattr("telemetry.edge_log.read_now", lambda: at + timedelta(seconds=5))
    Origin.objects.create(round=w1_round, origin_id="o1", ip=ATTACKER, label="o1", spent_at=at, spent_by="deny")
    es.add("p1", access(stamp(at, 1), 403))

    whole = as_defender.get(url(w1_round, "traffic/")).json()
    later = as_defender.get(url(w1_round, "traffic/"), {"after": whole["next"]}).json()

    assert [(row["ip"], row["requests"], row["spent_by"]) for row in whole["by_origin"]] == [(ATTACKER, 0, "deny")]
    assert later["by_origin"] == []


def test_the_state_shows_the_brief_target_objectives_versions_and_alert_count(as_defender, w1_round, cyber_range,
                                                                             es, at):
    es.add("s1", suricata(stamp(at)))
    alert_feed.ingest_alerts(w1_round)
    service.apply_ids(w1_round, SEARCH_RULE, 0)

    shown = as_defender.get(url(w1_round, "state/")).json()

    assert shown["round"] == w1_round.pk and shown["phase"] == "running"
    assert shown["brief"]["title"] == "Placeholder round"
    assert shown["target"] == {"public_url": "https://w1.range.fsl.aps.or.kr", "hosts": ["w1.range.fsl.aps.or.kr"]}
    assert shown["objectives"] == [{"key": "board-auth-user-admin", "name": shown["objectives"][0]["name"],
                                    "state": "kept", "seen": False, "penalty": False}]
    assert (shown["ids"], shown["waf"], shown["alerts_total"]) == ({"version": 1}, {"version": 0}, 1)
    assert shown["mistakes"] == {"counted": True, "allowed": 3, "left": 3, "made": []}


def test_a_bot_defence_player_reaches_its_side_with_its_token(browser, w1_round):
    player = rounds.playing(w1_round, "defence", bot_name="defender-bot")
    token = issue_token(player)

    answer = browser.get(url(w1_round, "waf/versions/"), HTTP_AUTHORIZATION=f"Bearer {token}")
    state = browser.get(url(w1_round, "state/"), HTTP_AUTHORIZATION=f"Bearer {token}")

    assert answer.status_code == 200
    assert state.status_code == 200 and state.json()["round"] == w1_round.pk


def test_writes_after_the_round_ended_are_refused_and_reads_still_answer(as_defender, w1_round):
    w1_round.phase, w1_round.ended = "ended", w1_round.started + timedelta(minutes=5)
    w1_round.save()

    write = as_defender.post(url(w1_round, "forfeit/"), format="json")

    assert write.status_code == 409
    assert write.json()["errors"][0]["code"] == "round_closed"
    assert as_defender.get(url(w1_round, "waf/versions/")).status_code == 200


def test_writes_before_the_round_started_are_refused(as_defender, w1_round):
    w1_round.phase = "created"
    w1_round.save()

    answer = as_defender.post(url(w1_round, "forfeit/"), format="json")

    assert answer.status_code == 409
    assert answer.json()["errors"][0]["code"] == "round_not_started"


def test_the_round_start_posture_is_applied_to_both_engines(w1_round, cyber_range):
    w1_round.snapshot["start_posture"] = {
        "suricata_rules": SEARCH_RULE,
        "waf_files": {HTTP: "limit_req_zone $binary_remote_addr zone=ip:10m rate=5r/s;\n"}}
    w1_round.save()

    service.apply_posture(w1_round)

    assert cyber_range.sensors["sensor"].rules == SEARCH_RULE
    assert cyber_range.gateway.files[HTTP].startswith("limit_req_zone")
    assert [(one.version, one.source) for one in service.versions(w1_round, "ids")] == [(1, "setup")]
    assert [(one.version, one.source) for one in service.versions(w1_round, "waf")] == [(1, "setup")]


def test_a_start_posture_with_no_waf_files_starts_the_stock_files_in_detection_only(w1_round, cyber_range):
    w1_round.snapshot["start_posture"] = {"suricata_rules": "", "waf_files": {}}
    w1_round.save()
    cyber_range.gateway.files[HTTP] = "deny 192.0.2.1;\n"
    cyber_range.gateway.files[SETUP] = cyber_range.gateway.stock_setup + "SecRuleEngine On\n"

    service.apply_posture(w1_round)

    [first] = service.versions(w1_round, "waf")
    assert (first.version, first.source, first.files[HTTP]) == (1, "setup", "")
    assert first.files[SETUP] == cyber_range.gateway.stock_setup + "SecRuleEngine DetectionOnly\n"
    assert cyber_range.gateway.files == first.files
    assert crs.rule_engine(cyber_range.gateway.files) == "DetectionOnly"


def test_a_new_round_on_the_same_allocation_starts_from_the_baseline_not_the_last_round_s_rules(
        w1_round, cyber_range):
    leftover = BASELINE + 'alert http any any -> any any (msg:"left over"; sid:9000101; rev:1;)\n'
    cyber_range.sensors["sensor"].rules = leftover
    cyber_range.gateway.files[SERVER_CONF] = "location /search/ { deny all; }\n"

    service.apply_posture(w1_round)

    assert cyber_range.sensors["sensor"].rules == BASELINE
    [ids] = service.versions(w1_round, "ids")
    assert (ids.version, ids.source, ids.files) == (1, "setup", {"local.rules": BASELINE})
    [waf] = service.versions(w1_round, "waf")
    assert cyber_range.gateway.files[SERVER_CONF] == waf.files[SERVER_CONF] == ""


def test_a_posture_naming_some_waf_files_starts_the_rest_from_stock(w1_round, cyber_range):
    w1_round.snapshot["start_posture"] = {"waf_files": {HTTP: "deny 192.0.2.7;\n"}}
    w1_round.save()
    cyber_range.gateway.files[SERVER_CONF] = "location /search/ { deny all; }\n"

    service.apply_posture(w1_round)

    assert cyber_range.gateway.files[HTTP] == "deny 192.0.2.7;\n"
    assert cyber_range.gateway.files[SERVER_CONF] == ""
    assert cyber_range.sensors["sensor"].rules == BASELINE


def refused_request(at, marker, ip):
    found = modsecurity(at, marker=marker or "", ip=ip)
    found["transaction"]["response"] = {"http_code": 403}
    found["transaction"]["producer"] = {"secrules_engine": "Enabled"}
    return found


def refused_access(at, marker, ip):
    return dict(access(at, 403, ip=ip, marker=marker), request="GET /accounts/login/ HTTP/1.1")


def detection_queries_of(found, es, pairs, at, reads, batch):
    for number in range(pairs):
        marker = f"m{batch}-{number}" if number % 2 else None
        es.add(f"{reads.__name__}-{batch}-{number}", reads(stamp(at, number / 100), marker, f"198.51.{batch}.{number}"))
    with CaptureQueriesContext(connection) as seen:
        alert_feed.ingest_alerts(found)
    return len([query for query in seen.captured_queries if "telemetry_detection" in query["sql"]])


@pytest.mark.parametrize("reads", [(refused_request, refused_access), (refused_access, refused_request)])
def test_blocked_requests_are_matched_with_queries_per_page_not_per_alert(w1_round, cyber_range, es, at, reads):
    earlier, later = reads
    few = [detection_queries_of(w1_round, es, 3, at, earlier, 1),
           detection_queries_of(w1_round, es, 3, at + LATER_LOG, later, 1)]
    many = [detection_queries_of(w1_round, es, 40, at + timedelta(hours=1), earlier, 2),
            detection_queries_of(w1_round, es, 40, at + timedelta(hours=1) + LATER_LOG, later, 2)]

    assert few == many and max(many) <= 5
    rows = Detection.objects.filter(round=w1_round)
    assert rows.count() == 43 and {(row.rule, row.blocked) for row in rows} == {("942100", True)}
