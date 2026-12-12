from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from telemetry import alerts
from telemetry.models import Detection
from testing.fakes import FakeElastic
from tests import rounds
from training.models import Allocation, Round

pytestmark = pytest.mark.django_db

ATTACKER = "198.51.100.9"


def suricata(at, marker):
    stamp = at.isoformat()
    return {"@timestamp": stamp, "event": {"module": "suricata"}, "event_type": "alert", "timestamp": stamp,
            "src_ip": ATTACKER, "alert": {"signature_id": 1001, "signature": "SQL injection in search"},
            "http": {"url": "/search/?q=x", "request_headers": [{"name": "X-Request-ID", "value": marker}]}}


def ended_round(now, started_ago, ended_ago):
    found = rounds.opened(rounds.problem(), phase="ended", started=now - started_ago, ended=now - ended_ago)
    Allocation.objects.filter(pk=found.allocation_id).update(opened=now - timedelta(hours=1))
    found.allocation.refresh_from_db()
    return found


def next_round(first, started):
    return Round.objects.create(allocation=first.allocation, problem=first.problem, matchup=first.matchup,
                                phase="running", snapshot=first.snapshot, started=started)


def stored(found):
    return sorted(Detection.objects.filter(round=found).values_list("detection_id", flat=True))


def modsecurity(started, marker):
    return {"@timestamp": started.isoformat(), "event": {"module": "modsecurity"},
            "transaction": {"time_stamp": started.strftime("%a %b %d %H:%M:%S %Y"), "client_ip": ATTACKER,
                            "request": {"uri": "/search/", "headers": {"X-Request-ID": marker}},
                            "messages": [{"message": "XSS Attack Detected via libinjection",
                                          "details": {"ruleId": "941100"}}]}}


def test_the_waf_alert_of_a_request_that_took_longer_than_the_look_back_reaches_its_round():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    found = rounds.opened(rounds.problem(), started=now - timedelta(minutes=10))
    sent = now - timedelta(minutes=2)
    es = FakeElastic().add("ids-alert", suricata(sent, "probe-1"))
    with patch("telemetry.elastic.requests.post", es.post):
        alerts.ingest_alerts(found)
        es.add("later-traffic", suricata(sent + timedelta(seconds=40), "other"))
        alerts.ingest_alerts(found)
        es.add("waf-record", modsecurity(sent, "probe-1"), ingested=(sent + timedelta(seconds=45)).isoformat())
        alerts.ingest_alerts(found)

    assert sorted(Detection.objects.filter(round=found, marker="probe-1").values_list("engine", "rule")) == [
        ("ids", "1001"), ("waf", "941100")], (
        "round 1667: a POST whose body came 45 s after its headers had its ModSecurity record in Elasticsearch, "
        "dated at the request's start, and the round held only the IDS alerts of its marker")


def test_the_round_judged_late_does_not_take_the_alerts_of_the_next_round_on_the_same_range(settings):
    from training.round import lifecycle

    settings.JUDGE_AFTER_SECONDS = 0
    now = datetime.now(timezone.utc)
    first = ended_round(now, timedelta(minutes=50), timedelta(minutes=40))
    second = next_round(first, now - timedelta(minutes=30))
    es = FakeElastic().add("in-first", suricata(now - timedelta(minutes=45), "a1"))
    with patch("telemetry.elastic.requests.post", es.post):
        alerts.ingest_alerts(first)
        es.add("in-second", suricata(now - timedelta(minutes=20), "b1"))
        assert lifecycle.judge_late(first)
        alerts.ingest_alerts(second)

    assert (stored(first), stored(second)) == (["in-first"], ["in-second"])


def test_an_alert_of_a_round_read_after_its_end_read_is_not_stored_into_the_next_round():
    now = datetime.now(timezone.utc)
    first = ended_round(now, timedelta(minutes=50), timedelta(minutes=40))
    es = FakeElastic().add("early", suricata(now - timedelta(minutes=45), "a1"))
    with patch("telemetry.elastic.requests.post", es.post):
        alerts.ingest_alerts(first)
        second = next_round(first, now - timedelta(minutes=30))
        es.add("late-of-first", suricata(now - timedelta(minutes=40, seconds=5), "a2"))
        alerts.ingest_alerts(second)
        alerts.ingest_alerts(first)

    assert (stored(first), stored(second)) == (["early", "late-of-first"], [])


def test_rounds_started_close_together_on_one_range_share_no_alert_and_lose_none():
    now = datetime.now(timezone.utc)
    first = ended_round(now, timedelta(minutes=50), timedelta(minutes=40))
    second = next_round(first, now - timedelta(minutes=40) + timedelta(seconds=20))
    es = FakeElastic()
    es.add("tail-of-first", suricata(now - timedelta(minutes=40) + timedelta(seconds=10), "a1"))
    es.add("start-of-second", suricata(second.started + timedelta(seconds=5), "b1"))
    es.add("before-first", suricata(first.started - timedelta(minutes=5), "z1"))
    with patch("telemetry.elastic.requests.post", es.post):
        alerts.ingest_alerts(second)
        alerts.ingest_alerts(first)

    assert (stored(first), stored(second)) == (["tail-of-first"], ["start-of-second"])


def access(at):
    stamp = at.isoformat()
    return {"@timestamp": stamp, "time": stamp, "event": {"module": "nginx_access"}, "client_ip": ATTACKER,
            "status": 200, "request": "GET / HTTP/1.1", "upstream_time": "0.001"}


@pytest.mark.parametrize("backlog", [9_000, 10_001])
def test_an_alert_behind_a_backlog_at_the_round_end_is_stored_by_the_reads_after_the_end(settings, monkeypatch,
                                                                                         backlog):
    from training.round import lifecycle

    settings.JUDGE_AFTER_SECONDS = 0
    now = datetime.now(timezone.utc)
    found = ended_round(now, timedelta(minutes=50), timedelta(minutes=10))
    Round.objects.filter(pk=found.pk).update(ending_since=now - timedelta(minutes=10))
    found.refresh_from_db()
    flood = now - timedelta(minutes=12)
    es = FakeElastic()
    for n in range(backlog):
        es.add(f"req-{n}", access(flood + timedelta(milliseconds=n)))
    es.add("sqli", suricata(flood + timedelta(seconds=20), "m1"))
    monkeypatch.setattr(lifecycle.customers, "stop", lambda one: None)
    with patch("telemetry.elastic.requests.post", es.post):
        assert lifecycle.end_reads(found)
        found.refresh_from_db()
        assert lifecycle.judge_late(found)

    assert stored(found) == ["sqli"]


def test_an_ended_round_stops_reading_once_its_reads_pass_its_end():
    now = datetime.now(timezone.utc)
    found = ended_round(now, timedelta(minutes=50), timedelta(minutes=40))
    es = FakeElastic().add("in-round", suricata(now - timedelta(minutes=45), "a1"))
    after = now - timedelta(minutes=30)
    for n in range(3_500):
        es.add(f"later-{n}", access(after + timedelta(milliseconds=n)))
    with patch("telemetry.elastic.requests.post", es.post):
        alerts.ingest_alerts(found)

    assert (stored(found), len(es.posted)) == (["in-round"], 1)
