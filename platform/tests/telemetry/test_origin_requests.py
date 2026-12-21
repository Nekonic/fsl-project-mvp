from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from telemetry import edge_log
from testing.fakes import FakeElastic
from tests import rounds
from training.models import Action, Origin

pytestmark = pytest.mark.django_db

START = datetime(2026, 11, 24, 9, 0, tzinfo=timezone.utc)
CURRENT, SPENT, CUSTOMER = "5.188.10.10", "5.188.10.11", "203.0.113.50"


def logged(seconds, ip, marker=None, request="GET /search/?q=x HTTP/1.1"):
    at = (START + timedelta(seconds=seconds)).isoformat()
    return {"@timestamp": at, "time": at, "event": {"module": "edge_record"}, "client_ip": ip, "status": 200,
            "vhost": "w1.range.fsl.aps.or.kr", "request": request, "site_status": "200",
            **({"request_id": marker} if marker else {})}


def test_rows_from_the_round_s_attacker_origins_become_origin_requests_and_nothing_else_does():
    found = rounds.opened(rounds.problem(), started=START, ended=START + timedelta(minutes=10))
    player = rounds.playing(found, "attack", bot_name="attack-bot")
    Origin.objects.create(round=found, origin_id="o1", ip=CURRENT, label="current")
    Origin.objects.create(round=found, origin_id="o2", ip=SPENT, label="spent", spent_at=START, spent_by="deny")
    Action.objects.create(round=found, player=player, kind="request", marker="m1", correlation="marker",
                          source_ip=CURRENT, started=START, ended=START)
    es = FakeElastic()
    es.add("before", logged(-60, CURRENT))
    es.add("tunnelled", logged(10, CURRENT))
    es.add("from-spent", logged(20, SPENT, request="POST /accounts/login/ HTTP/1.1"))
    es.add("known", logged(30, CURRENT, marker="m1"))
    es.add("customer", logged(40, CUSTOMER))
    es.add("after", logged(900, CURRENT))

    with patch("telemetry.elastic.requests.post", es.post):
        found_requests = edge_log.origin_requests(found)

    assert found_requests == (
        edge_log.OriginRequest(id="tunnelled", at=START + timedelta(seconds=10), ip=CURRENT, method="GET",
                             host="w1.range.fsl.aps.or.kr", path="/search/?q=x", status=200),
        edge_log.OriginRequest(id="from-spent", at=START + timedelta(seconds=20), ip=SPENT, method="POST",
                             host="w1.range.fsl.aps.or.kr", path="/accounts/login/", status=200))
    assert [one.marker for one in found_requests] == ["log:tunnelled", "log:from-spent"]


def test_a_row_of_the_round_elasticsearch_took_in_after_a_row_past_the_end_is_still_the_round_s():
    found = rounds.opened(rounds.problem(), started=START, ended=START + timedelta(minutes=10))
    Origin.objects.create(round=found, origin_id="o1", ip=CURRENT, label="current")
    es = FakeElastic()
    es.add("in-round", logged(598, CURRENT), ingested=(START + timedelta(seconds=598.2)).isoformat())
    es.add("past-the-end", logged(601, CURRENT), ingested=(START + timedelta(seconds=601.0)).isoformat())
    es.add("in-round-taken-later", logged(599, CURRENT), ingested=(START + timedelta(seconds=601.5)).isoformat())
    es.add("long-after", logged(700, CURRENT), ingested=(START + timedelta(seconds=700)).isoformat())

    with patch("telemetry.elastic.requests.post", es.post):
        found_requests = edge_log.origin_requests(found)

    assert [one.id for one in found_requests] == ["in-round", "in-round-taken-later"]


def test_a_request_carrying_an_action_s_marker_from_another_origin_stays_an_origin_request():
    found = rounds.opened(rounds.problem(), started=START, ended=START + timedelta(minutes=10))
    player = rounds.playing(found, "attack", bot_name="attack-bot")
    Origin.objects.create(round=found, origin_id="o1", ip=SPENT, label="spent", spent_at=START, spent_by="deny")
    Origin.objects.create(round=found, origin_id="o2", ip=CURRENT, label="current")
    Action.objects.create(round=found, player=player, kind="request", marker="m1", correlation="marker",
                          source_ip=SPENT, started=START, ended=START)
    es = FakeElastic()
    es.add("sent", logged(5, SPENT, marker="m1"))
    es.add("forged", logged(30, CURRENT, marker="m1"))

    with patch("telemetry.elastic.requests.post", es.post):
        found_requests = edge_log.origin_requests(found)

    assert [(one.id, one.ip) for one in found_requests] == [("forged", CURRENT)]


def test_a_judged_round_keeps_its_origin_requests_so_a_wiped_log_store_does_not_drop_its_free_actions(settings):
    from training.round import lifecycle

    settings.JUDGE_AFTER_SECONDS = 0
    found = rounds.opened(rounds.problem(), phase="ended", started=START, ended=START + timedelta(minutes=10))
    Origin.objects.create(round=found, origin_id="o1", ip=CURRENT, label="current")
    es = FakeElastic()
    es.add("tunnelled", logged(10, CURRENT))
    with patch("telemetry.elastic.requests.post", es.post):
        assert lifecycle.judge_late(found)
        found.refresh_from_db()
        assert found.judged_at is not None

    with patch("telemetry.elastic.requests.post", FakeElastic().post):
        assert [one.marker for one in edge_log.origin_requests(found)] == ["log:tunnelled"]


def test_an_origin_request_keeps_how_long_nginx_took_so_it_starts_when_the_request_did():
    found = rounds.opened(rounds.problem(), started=START, ended=START + timedelta(minutes=10))
    Origin.objects.create(round=found, origin_id="o1", ip=CURRENT, label="current")
    es = FakeElastic()
    es.add("slept", {**logged(10, CURRENT), "request_time": 5.004})

    with patch("telemetry.elastic.requests.post", es.post):
        [request] = edge_log.origin_requests(found)

    assert (request.at, request.took, request.started) == (
        START + timedelta(seconds=10), 5.004, START + timedelta(seconds=10) - timedelta(seconds=5.004))
    assert edge_log.from_kept(edge_log.kept(request)) == request


def test_the_kept_requests_keep_which_400_or_403_the_waf_made_itself():
    found = rounds.opened(rounds.problem(), started=START, ended=START + timedelta(minutes=10))
    player = rounds.playing(found, "attack", bot_name="attack-bot")
    Origin.objects.create(round=found, origin_id="o1", ip=CURRENT, label="current")
    Action.objects.create(round=found, player=player, kind="tool", marker="m1", correlation="marker",
                          source_ip=CURRENT, started=START, ended=START + timedelta(seconds=60))
    es = FakeElastic()
    es.add("waf-made", {**logged(10, CURRENT), "status": 403, "site_status": ""})
    es.add("site-made", {**logged(20, CURRENT), "status": 403, "site_status": "403"})
    es.add("run-refused", {**logged(30, CURRENT, marker="m1"), "status": 400, "site_status": "-"})
    with patch("telemetry.elastic.requests.post", es.post):
        edge_log.keep_requests(found)

    with patch("telemetry.elastic.requests.post", FakeElastic().post):
        assert [(one.id, one.waf_refusal) for one in edge_log.origin_requests(found)] == [
            ("waf-made", True), ("site-made", False)]
        assert [(one.id, one.waf_refusal) for one in edge_log.marked_requests(found)["m1"]] == [("run-refused", True)]


@pytest.mark.parametrize(("line", "method", "path"), [
    ("POST /register/ HTTP/1.1", "POST", "/register/"),
    ("POST https://w2.range.fsl.aps.or.kr/register/ HTTP/1.1", "POST", "/register/"),
    ("GET HTTP://w1.range.fsl.aps.or.kr/search/?q=x HTTP/1.1", "GET", "/search/?q=x"),
    ("GET https://w1.range.fsl.aps.or.kr HTTP/1.1", "GET", "/"),
    ("OPTIONS * HTTP/1.1", "OPTIONS", "*"),
    ("GET http://[::1 HTTP/1.1", "GET", "http://[::1"),
])
def test_a_request_from_an_origin_is_a_free_action_whatever_form_its_target_takes(line, method, path):
    found = rounds.opened(rounds.problem(), started=START, ended=START + timedelta(minutes=10))
    Origin.objects.create(round=found, origin_id="o1", ip=CURRENT, label="current")
    es = FakeElastic()
    es.add("sent", logged(10, CURRENT, request=line))

    with patch("telemetry.elastic.requests.post", es.post):
        found_requests = edge_log.origin_requests(found)

    assert [(one.method, one.path) for one in found_requests] == [(method, path)]
