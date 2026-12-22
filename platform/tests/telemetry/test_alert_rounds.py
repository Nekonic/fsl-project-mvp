from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
import requests

from cr.config import ElasticConfig
from telemetry import alerts
from telemetry.models import Detection
from testing.fakes import FakeElastic, FakeResponse
from tests import rounds
from training.models import Round
from training.round import deadlines, due

pytestmark = pytest.mark.django_db

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def ago(minutes, seconds=0):
    return NOW - timedelta(minutes=minutes) + timedelta(seconds=seconds)


def suricata(at, marker=None, kind="alert", flow=1):
    return {"@timestamp": at.isoformat(), "timestamp": at.isoformat(), "event": {"module": "suricata"}, "event_type": kind,
            "src_ip": rounds.ATTACKER_IP, "flow_id": flow, "tx_id": 0, "alert": {"signature_id": 1001, "signature": "SQL injection in search"},
            "http": {"url": "/search/?q=x", "request_headers": [{"name": "X-Request-ID", "value": marker}] if marker else []}}


def answered(at):
    return {"@timestamp": at.isoformat(), "time": at.isoformat(), "event": {"module": "edge_record"}, "client_ip": rounds.ATTACKER_IP,
            "status": 200, "request": "GET / HTTP/1.1", "site_status": "200"}


def read(es, found):
    with patch("telemetry.elastic.requests.post", es.post):
        alerts.ingest_alerts(found)


def stored(found):
    return sorted(Detection.objects.filter(round=found).values_list("detection_id", flat=True))


def ended_round():
    return rounds.opened(rounds.problem(), phase="ended", started=ago(50), ended=ago(40))


@pytest.mark.parametrize("pause", [20, 600])
def test_rounds_that_follow_each_other_on_one_range_share_no_alert_and_lose_none(pause):
    first = ended_round()
    es = FakeElastic().add("before", suricata(ago(55), "z1")).add("in-first", suricata(ago(45), "a1"))
    read(es, first)
    second = Round.objects.create(allocation=first.allocation, problem=first.problem, matchup=first.matchup, phase="running",
                                  snapshot=first.snapshot, started=ago(40, pause))
    es.add("late-of-first", suricata(ago(40, -5), "a2")).add("tail-of-first", suricata(ago(40, 10), "a3"))
    es.add("in-second", suricata(ago(40, pause + 5), "b1"))

    read(es, second)
    read(es, first)

    assert (stored(first), stored(second)) == (["in-first", "late-of-first", "tail-of-first"], ["in-second"])


def test_a_running_round_reads_a_few_pages_at_a_time_and_an_ended_one_all_up_to_its_end(monkeypatch):
    monkeypatch.setattr(alerts, "MOST_PAGES", 1)
    found = ended_round()
    Round.objects.filter(pk=found.pk).update(ended=None)
    es = FakeElastic()
    for n in range(2_100):
        es.add(f"request-{n}", answered(ago(45, n / 1000)))
    es.add("behind-them", suricata(ago(44), "m1"))
    for n in range(2_100):
        es.add(f"after-the-end-{n}", answered(ago(30, n / 1000)))

    read(es, Round.objects.get(pk=found.pk))
    assert (stored(found), len(es.posted)) == ([], 1)
    read(es, found)
    assert (stored(found), len(es.posted)) == (["behind-them"], 3)


def test_the_judge_waits_for_elasticsearch_instead_of_judging_a_round_without_its_alerts():
    found = ended_round()
    es = FakeElastic().add("sqli", suricata(ago(42), "m1"))

    with patch("telemetry.elastic.requests.post", side_effect=requests.ConnectionError("refused")):
        due.judge_when_due(found.pk)
    found.refresh_from_db()
    assert (found.judged_at, stored(found)) == (None, [])
    assert deadlines.timers.armed_at(deadlines.judge(found.pk)) <= deadlines.timers.now() + 5

    with patch("telemetry.elastic.requests.post", es.post):
        due.judge_when_due(found.pk)
    found.refresh_from_db()
    assert found.judged_at is not None and stored(found) == ["sqli"]


LISTED = [("ids", "1001", "5.188.10.10"), *[("waf", "942100", "5.188.10.10")] * 4, ("waf", "941100", "5.188.10.11")]


@pytest.mark.parametrize("asked, pages, total", [
    ({}, [[5, 4, 3], [2, 1, 0]], 6),
    ({"engine": "waf"}, [[5, 4, 3], [2, 1]], 5),
    ({"rule": "942100"}, [[4, 3, 2], [1]], 4),
    ({"src": "5.188.10.11"}, [[5]], 1),
])
def test_the_alert_list_pages_back_from_the_newest_and_a_follower_reads_on_from_its_cursor(monkeypatch, asked, pages, total):
    monkeypatch.setattr(alerts, "ALERTS_PAGE", 3)
    found, other = rounds.opened(rounds.problem()), rounds.opened(rounds.problem())
    ids = []
    for engine, rule, src in LISTED:
        for one in (other, found):
            row = Detection.objects.create(round=one, detection_id=str(len(ids)), engine=engine, rule=rule, src_ip=src, timestamp=NOW)
        ids.append(row.pk)

    def read_through(cursor, start, **given):
        read_pages, more = [], True
        while more:
            page = alerts.alert_page(found, **{cursor: start}, **asked)
            assert page.total == total
            read_pages.append([ids.index(row.pk) for row in page.alerts])
            start, more = page.next, page.more
        return read_pages, start

    assert read_through("before", 0)[0] == pages
    forward, cursor = read_through("after", 0)
    assert sum(forward, []) == sorted(sum(pages, []))
    assert alerts.alert_page(found, after=cursor, **asked).alerts == []


def test_a_tried_attack_gets_the_alerts_of_its_own_marker_from_its_range_even_when_only_a_later_record_names_it():
    waf = {"@timestamp": ago(2).isoformat(), "event": {"module": "modsecurity"},
           "transaction": {"time_stamp": ago(2).isoformat(), "client_ip": rounds.ATTACKER_IP, "request": {"headers": {"X-Request-ID": "try-a"}, "uri": "/"},
                           "messages": [{"message": "SQL Injection Attack", "details": {"ruleId": "942100"}}]}}
    es = FakeElastic().add("w1", waf).add("i1", suricata(ago(2), flow=9)).add("i2", suricata(ago(2), "try-b"))
    watch = alerts.Marked(2, ago(5), ElasticConfig(url="http://es:9200"))

    with patch("telemetry.elastic.requests.post", return_value=FakeResponse(status_code=404, body={})):
        watch.read()
    with patch("telemetry.elastic.requests.post", es.post):
        watch.read()
        seen_first = watch.of("try-a")
        es.add("h1", suricata(ago(1), "try-a", kind="http", flow=9))
        watch.read()

    of_the_waf = {"engine": "waf", "signature": "SQL Injection Attack", "rule": "942100"}
    assert seen_first == [of_the_waf]
    assert watch.of("try-a") == [of_the_waf, {"engine": "ids", "signature": "SQL injection in search", "rule": "1001"}]
    assert {url.split("/")[3] for url, _ in es.posted} == {"logs-2-*,logs-edge-2"}
