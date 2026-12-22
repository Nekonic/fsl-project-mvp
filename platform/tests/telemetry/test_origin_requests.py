from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from telemetry import edge_log
from testing.fakes import FakeElastic
from tests import rounds
from training.models import Action, Origin
from training.round import lifecycle

pytestmark = pytest.mark.django_db

START = datetime(2026, 11, 24, 9, 0, tzinfo=timezone.utc)
CURRENT, SPENT, CUSTOMER = "5.188.10.10", "5.188.10.11", "203.0.113.50"


def played(ip=CURRENT):
    found = rounds.opened(rounds.problem(), phase="ended", started=START, ended=START + timedelta(minutes=10))
    Origin.objects.create(round=found, origin_id="o1", ip=ip)
    return found


def logged(seconds, ip=CURRENT, marker=None, request="GET /search/?q=x HTTP/1.1", **given):
    at = (START + timedelta(seconds=seconds)).isoformat()
    return {"@timestamp": at, "time": at, "event": {"module": "edge_record"}, "client_ip": ip, "status": 200,
            "vhost": "w1.range.fsl.aps.or.kr", "request": request, "site_status": "200", **({"request_id": marker} if marker else {}), **given}


def read(found, documents, **ingested):
    es = FakeElastic()
    for name, document in documents.items():
        es.add(name, document, ingested=(START + timedelta(seconds=ingested[name])).isoformat() if name in ingested else None)
    with patch("telemetry.elastic.requests.post", es.post):
        return edge_log.origin_requests(found)


def test_a_round_s_free_actions_are_the_requests_of_its_attacker_s_addresses_that_no_action_sent():
    played(CUSTOMER)
    found = played()
    Origin.objects.create(round=found, origin_id="o2", ip=SPENT, spent_at=START, spent_by="deny")
    Action.objects.create(round=found, player=rounds.playing(found, "attack", bot_name="red"), kind="request", marker="m1",
                          correlation="marker", source_ip=SPENT, started=START, ended=START)

    requests = read(found, {
        "before": logged(-60), "typed": logged(10, request_time=5.004), "sent-by-m1": logged(20, SPENT, marker="m1"),
        "spent": logged(30, SPENT, request="POST /accounts/login/ HTTP/1.1"), "copied-marker": logged(40, marker="m1"),
        "customer": logged(50, CUSTOMER), "after": logged(900)})

    assert [(one.id, one.marker, one.ip, one.method, one.path) for one in requests] == [
        ("typed", "log:typed", CURRENT, "GET", "/search/?q=x"), ("spent", "log:spent", SPENT, "POST", "/accounts/login/"),
        ("copied-marker", "log:copied-marker", CURRENT, "GET", "/search/?q=x")]
    typed = requests[0]
    assert (typed.host, typed.status, typed.at) == ("w1.range.fsl.aps.or.kr", 200, START + timedelta(seconds=10))
    assert typed.started == typed.at - timedelta(seconds=5.004) and edge_log.from_kept(edge_log.kept(typed)) == typed


def test_a_request_elasticsearch_took_in_after_one_from_past_the_end_is_still_the_round_s():
    requests = read(played(), {"in-round": logged(598), "past-the-end": logged(601), "in-round-late": logged(599), "long-after": logged(700)},
                    **{"in-round-late": 601.5})

    assert [one.id for one in requests] == ["in-round", "in-round-late"]


def test_a_judged_round_keeps_its_free_actions_when_the_log_store_is_wiped():
    found, other = played(), played(SPENT)
    es = FakeElastic().add("typed", logged(10)).add("other", logged(10, SPENT))
    with patch("telemetry.elastic.requests.post", es.post):
        assert lifecycle.judge_late(other) and lifecycle.judge_late(found)

    assert [one.id for one in read(found, {})] == ["typed"]


@pytest.mark.parametrize("line, sent", [
    ("POST https://w2.range.fsl.aps.or.kr/register/ HTTP/1.1", ("POST", "/register/")),
    ("GET HTTP://w1.range.fsl.aps.or.kr/search/?q=x HTTP/1.1", ("GET", "/search/?q=x")),
    ("GET https://w1.range.fsl.aps.or.kr HTTP/1.1", ("GET", "/")),
    ("OPTIONS * HTTP/1.1", ("OPTIONS", "*")),
    ("GET http://[::1 HTTP/1.1", ("GET", "http://[::1")),
    ("GET", None),
    (" /search/ HTTP/1.1", None),
    ("GET  HTTP/1.1", None),
])
def test_a_request_line_names_the_path_whatever_form_an_attacker_gave_its_target(line, sent):
    assert edge_log.request_line(line) == sent
