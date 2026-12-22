from datetime import timedelta
from functools import partial

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from telemetry import alerts as alert_feed
from telemetry import edge_log, elastic
from telemetry.models import Detection, Event
from tests import rounds
from tests.shape import refused
from tests.training.defence.conftest import url
from training.models import Origin, Round

ATTACKER, CUSTOMER, THROUGH_THE_WAF = "198.51.100.9", "203.0.113.50", "10.30.0.1"


def suricata(at, marker="m1", ip=ATTACKER, **over):
    return {"@timestamp": at, "event": {"module": "suricata"}, "event_type": "alert", "timestamp": at, "src_ip": ip,
            "alert": {"signature_id": 1001, "signature": "SQL injection in search"},
            "http": {"url": "/search/?q=x", "request_headers": [{"name": "X-Request-ID", "value": marker}]}, **over}


def http_record(at, flow, marker, ip=ATTACKER):
    return {"@timestamp": at, "event": {"module": "suricata"}, "event_type": "http", "flow_id": flow, "tx_id": 0,
            "src_ip": THROUGH_THE_WAF, "xff": ip,
            "http": {"request_headers": [{"name": "X-Request-ID", "value": marker}]}}


def unmarked(at, flow):
    return suricata(at, ip=THROUGH_THE_WAF, flow_id=flow, tx_id=0, http={"url": "/search/?q=x"})


def modsecurity(at, marker="m2", ip=ATTACKER, **over):
    return {"@timestamp": at, "event": {"module": "modsecurity"},
            "transaction": {"time_stamp": at, "client_ip": ip,
                            "request": {"uri": "/admin/", "headers": {"X-Request-ID": marker}},
                            "messages": [{"message": "SQL Injection Attack", "details": {"ruleId": "942100",
                                                                                        "severity": "2"}}], **over}}


def access(at, status, ip=ATTACKER, marker=None):
    return {"@timestamp": at, "time": at, "event": {"module": "edge_record"}, "client_ip": ip, "status": status,
            "request": "GET /admin/ HTTP/1.1", **({"request_id": marker} if marker else {})}


def stamp(at, seconds=0):
    return (at + timedelta(seconds=seconds)).isoformat()


@pytest.fixture
def read_at(monkeypatch):
    return lambda moment: monkeypatch.setattr(edge_log, "read_now", lambda: moment)


def test_the_state_shows_the_defender_its_own_round_and_what_it_defends(as_defender, started, es, at):
    es.add("s1", suricata(stamp(at)))
    alert_feed.ingest_alerts(started)

    shown = as_defender.get(url(started, "state/")).json()

    assert (shown["round"], shown["phase"], shown["brief"]["title"]) == (started.pk, "running", "Placeholder round")
    assert shown["target"] == {"public_url": "https://w1.range.fsl.aps.or.kr", "hosts": ["w1.range.fsl.aps.or.kr"]}
    assert [(one["key"], one["state"], one["seen"], one["penalty"]) for one in shown["objectives"]] == [
        (objective["key"], "kept", False, False) for objective in started.snapshot["objectives"]]
    assert (shown["ids"], shown["waf"], shown["alerts_total"]) == ({"version": 1}, {"version": 1}, 1)
    assert shown["mistakes"] == {"counted": True, "allowed": 3, "left": 3, "made": []}


def test_the_defender_reads_each_alert_once_and_goes_on_from_the_last_it_read(as_defender, w1_round, es, at):
    def read(**query):
        Round.objects.filter(pk=w1_round.pk).update(read_at=timezone.now() - timedelta(days=1))
        return as_defender.get(url(w1_round, "alerts/"), query).json()

    es.add("s1", suricata(stamp(at))).add("w1", modsecurity(stamp(at, 1))).add("a1", access(stamp(at, 2), 403))
    es.add("a2", access(stamp(at, 3), 200))
    first = read()
    es.add("s2", suricata(stamp(at, 4), marker="m4"))
    later = read(after=first["next"])

    assert [(row["engine"], row["rule"], row["request_id"], row["blocked"]) for row in first["alerts"]] == [
        ("ids", "1001", "m1", False), ("waf", "942100", "m2", False), ("waf", "403", None, True)]
    assert first["alerts"][0] | {"id": 0, "time": ""} == {
        "id": 0, "time": "", "engine": "ids", "rule": "1001", "signature": "SQL injection in search",
        "src_ip": ATTACKER, "request_id": "m1", "uri": "/search/?q=x", "blocked": False}
    assert [row["request_id"] for row in later["alerts"]] == ["m4"] and (later["more"], later["total"]) == (False, 4)
    told = Event.objects.filter(round_id=w1_round.pk, kind="alert.seen")
    assert [(event.body["engine"], event.player_side) for event in told.order_by("id")] == [
        (engine, "defence") for engine in ("ids", "waf", "waf", "ids")]


@pytest.mark.parametrize("query, shown", [
    ({"engine": "waf"}, ["942100"]), ({"rule": "1001"}, ["1001"]), ({"src": CUSTOMER}, ["942100"])])
def test_the_alerts_are_narrowed_by_engine_rule_or_source(as_defender, w1_round, es, at, query, shown):
    es.add("s1", suricata(stamp(at))).add("w1", modsecurity(stamp(at, 1), ip=CUSTOMER))
    alert_feed.ingest_alerts(w1_round)

    answer = as_defender.get(url(w1_round, "alerts/"), query).json()

    assert ([row["rule"] for row in answer["alerts"]], answer["total"]) == (shown, 1)


@pytest.mark.parametrize("record_first", [False, True])
def test_an_alert_takes_its_marker_and_client_from_its_transaction_s_record_read_apart(
        w1_round, es, at, record_first):
    es.add("s8", unmarked(stamp(at), 8))
    reads = [("s7", unmarked(stamp(at), 7)), ("h7", http_record(stamp(at), 7, "m7"))]
    for name, document in reversed(reads) if record_first else reads:
        es.add(name, document)
        alert_feed.ingest_alerts(w1_round)

    assert {(stored.detection_id, stored.marker, stored.src_ip) for stored in alert_feed.detections(w1_round)} == {
        ("s7", "m7", ATTACKER), ("s8", None, THROUGH_THE_WAF)}


@pytest.mark.parametrize("sent, kept", [
    (suricata("", http={"url": "/?a=\x00"}), (None, "/?a=")),
    (suricata("", marker="x" * 300), (None, "/search/?q=x")),
    (modsecurity("", marker="x" * 300), (None, "/admin/")),
], ids=["a NUL", "a long IDS marker", "a long WAF marker"])
def test_an_attacker_s_request_the_store_cannot_hold_as_sent_does_not_stop_the_alerts_after_it(
        w1_round, es, at, sent, kept):
    sent["@timestamp"] = sent["timestamp"] = stamp(at)
    es.add("odd", sent)
    alert_feed.ingest_alerts(w1_round)
    es.add("later", suricata(stamp(at, 1), marker="m9"))
    alert_feed.ingest_alerts(w1_round)

    rows = Detection.objects.filter(round=w1_round).order_by("id")
    assert [(row.marker, row.uri) for row in rows] == [kept, ("m9", "/search/?q=x")]
    assert "\\x00" not in repr(rows[0].raw)


def test_a_flood_of_alerts_is_stored_with_queries_per_read_not_per_alert(w1_round, es, at):
    def queries(batch, flows):
        moment = at + timedelta(hours=batch)
        for flow in range(flows):
            name, marker, ip = f"{batch}-{flow}", f"m{batch}-{flow}", f"198.51.{batch}.{flow}"
            es.add(f"s{name}", unmarked(stamp(moment), name))
            es.add(f"h{name}", http_record(stamp(moment), name, marker, ip))
            es.add(f"w{name}", modsecurity(stamp(moment), marker, ip, response={"http_code": 403},
                                           producer={"secrules_engine": "Enabled"}))
            es.add(f"a{name}", access(stamp(moment, 1), 403, ip, marker))
        with CaptureQueriesContext(connection) as asked:
            alert_feed.ingest_alerts(w1_round)
        return len(asked.captured_queries)

    queries(1, 1)
    assert queries(2, 3) == queries(3, 40)
    rows = Detection.objects.filter(round=w1_round)
    assert sorted(rows.values_list("marker", "src_ip", "rule", "blocked")) == sorted(
        (f"m{batch}-{flow}", f"198.51.{batch}.{flow}", rule, blocked)
        for batch, flows in ((1, 1), (2, 3), (3, 40)) for flow in range(flows)
        for rule, blocked in (("1001", False), ("942100", True)))


def test_the_traffic_counts_each_request_once_by_origin_and_names_the_origins_the_defence_spent(
        as_defender, w1_round, es, at, read_at, monkeypatch):
    monkeypatch.setattr(elastic, "settled_access_events", partial(elastic.settled_access_events, size=2))
    for found, ip in ((w1_round, ATTACKER), (w1_round, "192.0.2.7"), (Round.objects.first(), CUSTOMER)):
        Origin.objects.create(round=found, origin_id=ip, ip=ip, label=ip, spent_at=at, spent_by="deny")
    for second, status, ip in ((0, 200, ATTACKER), (1, 403, ATTACKER), (2, 400, ATTACKER), (3, 200, CUSTOMER)):
        es.add(f"a{second}", access(stamp(at, second), status, ip))
    es.add("alert", suricata(stamp(at, 3)))

    def read(moment, **query):
        read_at(moment)
        shown = as_defender.get(url(w1_round, "traffic/"), query).json()
        return shown["next"], [(row["ip"], row["requests"], row["refused"], row["spent_by"])
                               for row in shown["by_origin"]]

    cursor, first = read(at + timedelta(seconds=elastic.SETTLE_SECONDS + 3.5))
    es.add("a4", access(stamp(at, 4), 400))
    _, second = read(at + timedelta(minutes=1), after=cursor)

    assert first == [("192.0.2.7", 0, 0, "deny"), (ATTACKER, 3, 2, "deny"), (CUSTOMER, 1, 0, "")]
    assert second == [(ATTACKER, 1, 1, "deny")]


def test_the_traffic_never_reaches_before_the_round_s_own_logs(as_defender, w1_round, es, at, read_at, learner):
    read_at(at + timedelta(minutes=1))
    es.add("before", access(stamp(at, -600), 200, ip="192.0.2.8")).add("during", access(stamp(at), 200))
    es.add("between", access(stamp(at, 20), 200, ip=CUSTOMER))

    def origins(found, **query):
        return [row["ip"] for row in as_defender.get(url(found, "traffic/"), query).json()["by_origin"]]

    assert origins(w1_round, after=edge_log.encoded({"at": stamp(at, -3600)})) == [ATTACKER, CUSTOMER]

    Round.objects.filter(pk=w1_round.pk).update(phase="ended", ended=at + timedelta(seconds=10))
    waiting = Round.objects.create(allocation=w1_round.allocation, problem=w1_round.problem, matchup=w1_round.matchup,
                                   snapshot=w1_round.snapshot)
    rounds.playing(waiting, "defence", user=learner)
    assert origins(waiting) == [CUSTOMER]


@pytest.mark.parametrize("tail, query, path, code", [
    ("traffic/", {"after": "not-a-cursor"}, "after", "invalid"),
    ("traffic/", {"after": edge_log.encoded({"at": "soon"})}, "after", "invalid"),
    ("alerts/", {"engine": "kql"}, "engine", "invalid_choice"), ("alerts/", {"after": "-1"}, "after", "min_value")])
def test_a_read_asked_for_with_a_value_it_does_not_take_is_refused_by_name(
        as_defender, w1_round, es, tail, query, path, code):
    refused(as_defender.get(url(w1_round, tail), query), 400, code, path=path)
