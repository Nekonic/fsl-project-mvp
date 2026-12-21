from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from domain.types import DetectionRecord
from scoring import score as service
from scoring.models import ObjectiveLoss
from testing.fakes import FakeElastic
from tests import rounds
from training.attack import actions
from training.models import Action, Origin

pytestmark = pytest.mark.django_db

START = datetime(2026, 12, 20, 0, 0, 0, tzinfo=timezone.utc)
ORIGIN = "5.188.10.10"
HOST = "w1.range.fsl.aps.or.kr"
ADMIN = "board-auth-user-admin"
RUN = "run-1"


def at(seconds):
    return START + timedelta(seconds=seconds)


def edge_record(seconds, status=200, site="200", marker=None, path="/?sort=1", took=0.05):
    logged = at(seconds)
    return {"@timestamp": logged.isoformat(), "time": logged.replace(microsecond=0).isoformat(),
            "msec": f"{logged.timestamp():.3f}", "event": {"module": "edge_record"}, "client_ip": ORIGIN,
            "vhost": HOST, "request": f"GET {path} HTTP/1.1", "status": status, "waf_status": str(status),
            "site_status": site, "request_time": took, **({"request_id": marker} if marker else {})}


def modsecurity_record(seconds, marker=None, path="/?sort=1"):
    return DetectionRecord(f"audit-{seconds}", at(seconds).replace(microsecond=0), ORIGIN, marker, "waf", "949110",
                           "Inbound Anomaly Score Exceeded", uri=path, blocked=True)


def round_with(fell, timed_marker=None):
    found = rounds.opened(rounds.problem(objectives=[ADMIN]), started=START - timedelta(minutes=5),
                          ended=START + timedelta(minutes=5))
    Origin.objects.create(round=found, origin_id="o1", ip=ORIGIN, label="current")
    ObjectiveLoss.objects.create(round=found, key=ADMIN, name=ADMIN, achieved_at=at(fell),
                                 timed_by="answer" if timed_marker else "submission", timed_marker=timed_marker)
    return found


def sqlmap(found):
    player = rounds.playing(found, "attack", bot_name="attack-bot")
    Action.objects.create(round=found, player=player, kind="tool", marker=RUN, correlation="marker",
                          source_ip=ORIGIN, started=at(1), ended=at(11))


def lost(found, records, detections):
    es = FakeElastic()
    for position, record in enumerate(records):
        es.add(f"edge-{position}", record)
    with patch("telemetry.elastic.requests.post", es.post):
        made = actions.actions(found)
    [one] = service.score(found, made, detections).lost
    return one


def test_a_403_the_site_answered_itself_is_no_refusal_though_modsecurity_logged_the_request():
    found = round_with(fell=10)

    one = lost(found, [edge_record(2, status=403, site="403", path="/admin/")],
               [modsecurity_record(2, path="/admin/")])

    assert (one.responded, one.responded_by) == (False, None), (
        "review of wave 4: ModSecurity's audit record carries the site's own 403 while the engine is On, and the "
        "edge's record of the same request says the site made it (X-Upstream-Status 403)")


def test_a_403_the_waf_made_itself_is_a_refusal_timed_by_the_edge_s_record_to_the_millisecond():
    found = round_with(fell=10)

    one = lost(found, [edge_record(2.4, status=403, site="", path="/admin/")], [modsecurity_record(2.4, path="/admin/")])

    assert (one.responded, one.responded_by["kind"], one.responded_by["at"]) == (True, "waf_refused",
                                                                                 at(2.4).isoformat())


def test_a_refusal_later_in_the_second_the_data_left_is_after_the_fall():
    found = round_with(fell=5.3, timed_marker=RUN)
    sqlmap(found)
    run = [edge_record(2, marker=RUN), edge_record(5.3, marker=RUN), edge_record(5.7, status=403, site="", marker=RUN)]

    one = lost(found, run, [modsecurity_record(5.7, marker=RUN)])

    assert (one.responded, one.responded_by) == (False, None), (
        "review of wave 4: the audit record's whole second put the refusal at 5.0 s, before a fall at 5.3 s, "
        "though the edge logged it at 5.7 s, after the data left (user-orders #193)")


def test_a_refusal_earlier_in_the_second_the_data_left_is_before_the_fall():
    found = round_with(fell=5.3, timed_marker=RUN)
    sqlmap(found)
    run = [edge_record(2, marker=RUN), edge_record(5.2, status=403, site="", marker=RUN), edge_record(5.3, marker=RUN)]

    one = lost(found, run, [modsecurity_record(5.2, marker=RUN)])

    assert (one.responded, one.responded_by["at"]) == (True, at(5.2).isoformat())
