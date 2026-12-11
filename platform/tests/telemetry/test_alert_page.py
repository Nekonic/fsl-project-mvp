from datetime import datetime, timedelta, timezone

import pytest

from telemetry import alerts as alert_feed
from telemetry import elastic
from telemetry.models import Detection
from tests import rounds

pytestmark = pytest.mark.django_db

AT = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
ATTACKER = "5.188.10.10"


def stored(found, count: int, engine: str = "waf") -> list[int]:
    return [Detection.objects.create(round=found, detection_id=f"{engine}-{n}", engine=engine, rule="942100",
                                     timestamp=AT + timedelta(seconds=n), src_ip="5.188.10.10").pk
            for n in range(count)]


def test_the_newest_page_comes_first_and_the_next_page_goes_on_from_where_it_stopped(monkeypatch):
    monkeypatch.setattr(alert_feed, "ALERTS_PAGE", 3)
    found = rounds.opened(rounds.problem())
    ids = stored(found, 5)

    first = alert_feed.alert_page(found, before=0)
    second = alert_feed.alert_page(found, before=first.next)

    assert [row.pk for row in first.alerts] == ids[:1:-1] and first.more and first.total == 5
    assert [row.pk for row in second.alerts] == ids[1::-1] and not second.more


def test_a_page_that_lists_everything_says_there_is_no_more_and_the_total_follows_the_filter():
    found = rounds.opened(rounds.problem())
    stored(found, 2)
    ids = stored(found, 3, engine="ids")

    page = alert_feed.alert_page(found, before=0, engine="ids")

    assert [row.pk for row in page.alerts] == ids[::-1] and not page.more and page.total == 3
    assert alert_feed.alert_page(found, before=0).total == 5


def test_the_cursor_after_an_id_still_reads_forward_for_the_bots():
    found = rounds.opened(rounds.problem())
    ids = stored(found, 3)

    page = alert_feed.alert_page(found, after=ids[0])

    assert [row.pk for row in page.alerts] == ids[1:] and page.next == ids[-1] and not page.more


def modsecurity_refusal(doc_id, seconds, uri, marker=None, ip=ATTACKER):
    at = (AT + timedelta(seconds=seconds)).isoformat()
    return doc_id, {"@timestamp": at, "event": {"module": "modsecurity"},
                    "transaction": {"time_stamp": at, "client_ip": ip, "response": {"http_code": 403},
                                    "producer": {"secrules_engine": "Enabled"},
                                    "request": {"uri": uri, "headers": {"X-Request-ID": marker} if marker else {}},
                                    "messages": [{"message": "SQL Injection Attack",
                                                  "details": {"ruleId": "942100"}}]}}


def access_refusal(doc_id, seconds, line, marker=None, ip=ATTACKER):
    at = (AT + timedelta(seconds=seconds)).isoformat()
    return doc_id, {"@timestamp": at, "time": at, "event": {"module": "nginx_access"}, "client_ip": ip,
                    "status": 403, "request": line, **({"request_id": marker} if marker else {})}


def ingested(found, *reads):
    for documents in reads:
        alert_feed.stored_all(found, elastic.normalize_all(list(documents)))
    return sorted((row.detection_id, row.blocked) for row in Detection.objects.filter(round=found))


@pytest.mark.parametrize("line", ["POST /register/ HTTP/1.1",
                                  "POST https://w2.range.fsl.aps.or.kr/register/ HTTP/1.1"])
@pytest.mark.parametrize("order", ["together", "modsecurity first", "access first"])
def test_an_unmarked_request_modsecurity_refused_is_one_blocked_alert_whatever_form_its_target_takes(line, order):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=5))
    refused = modsecurity_refusal("w1", 0, "/register/")
    logged = access_refusal("a1", 1, line)
    reads = {"together": [[refused, logged]], "modsecurity first": [[refused], [logged]],
             "access first": [[logged], [refused]]}[order]

    assert ingested(found, *reads) == [("w1:0", True)]


@pytest.mark.parametrize(("refused", "logged"), [
    (modsecurity_refusal("w1", 0, "/register/", marker="m1"),
     access_refusal("a1", 1, "POST /register/ HTTP/1.1", marker="m2")),
    (modsecurity_refusal("w1", 0, "/register/"), access_refusal("a1", 1, "POST /register/ HTTP/1.1", ip="5.188.10.11")),
    (modsecurity_refusal("w1", 0, "/register/"), access_refusal("a1", 3, "POST /register/ HTTP/1.1")),
    (modsecurity_refusal("w1", 0, "/register/"), access_refusal("a1", 1, "GET /search/ HTTP/1.1")),
], ids=["other marker", "other origin", "three seconds apart", "other path"])
@pytest.mark.parametrize("order", ["together", "modsecurity first", "access first"])
def test_a_modsecurity_refusal_and_an_nginx_refusal_of_different_requests_both_stay(refused, logged, order):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=5))
    reads = {"together": [[refused, logged]], "modsecurity first": [[refused], [logged]],
             "access first": [[logged], [refused]]}[order]

    assert ingested(found, *reads) == [("a1", True), ("w1:0", True)]
