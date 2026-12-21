from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from scoring import score as referee
from telemetry import alerts
from telemetry.models import Detection
from testing.fakes import FakeElastic
from tests import rounds

pytestmark = pytest.mark.django_db

AT = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=2)
MARKER = "board-sqli-search"


def audit(status, engine="Enabled", marker=MARKER):
    stamp = AT.isoformat()
    return {"@timestamp": stamp, "event": {"module": "modsecurity"},
            "transaction": {"time_stamp": stamp, "client_ip": rounds.ATTACKER_IP, "response": {"http_code": status},
                            "producer": {"secrules_engine": engine},
                            "request": {"uri": "/search/", "headers": {"X-Request-ID": marker}},
                            "messages": [{"message": "SQL Injection Attack Detected via libinjection",
                                          "details": {"ruleId": "942100"}}]}}


def edge(status, site, marker=MARKER):
    stamp = (AT + timedelta(milliseconds=40)).isoformat()
    return {"@timestamp": stamp, "time": stamp, "event": {"module": "edge_record"}, "client_ip": rounds.ATTACKER_IP,
            "status": status, "site_status": site, "request": "GET /search/?q=1 HTTP/1.1", "request_id": marker}


def read_in(found, order, audited, logged):
    es = FakeElastic()
    reads = {"together": [[("w1", audited), ("e1", logged)]], "audit first": [[("w1", audited)], [("e1", logged)]],
             "edge first": [[("e1", logged)], [("w1", audited)]]}[order]
    with patch("telemetry.elastic.requests.post", es.post):
        for read in reads:
            for doc_id, document in read:
                es.add(doc_id, document)
            alerts.ingest_alerts(found)
    return sorted(Detection.objects.filter(round=found).values_list("detection_id", "blocked"))


def refused_by_rules(found) -> int:
    action = rounds.case(MARKER, AT - timedelta(milliseconds=10), malicious=True, expect="sql injection")
    shown = referee.score(found, [action], alerts.detections(found)).shown()
    [origin] = shown["free_actions"]["by_origin"]
    return origin["rule_refused"]


@pytest.mark.parametrize("order", ["together", "audit first", "edge first"])
def test_a_site_s_own_403_while_the_engine_is_on_is_an_alert_the_rules_did_not_refuse(order):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=5))

    stored = read_in(found, order, audit(403), edge(403, "403"))

    assert stored == [("w1:0", False)], (
        "user-orders #242: ModSecurity's audit record carries the site's own 403 while the engine is On, and the "
        "alert list showed it as refused although the edge's record says the site answered it")
    assert refused_by_rules(found) == 0, "the result counted the site's own 403 as refused by the rules"


@pytest.mark.parametrize("order", ["together", "audit first", "edge first"])
def test_a_request_modsecurity_refused_is_still_one_refused_alert_whichever_record_comes_first(order):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=5))

    stored = read_in(found, order, audit(403), edge(403, "-"))

    assert stored == [("w1:0", True)]
    assert refused_by_rules(found) == 1


@pytest.mark.parametrize("order", ["together", "audit first", "edge first"])
def test_a_site_s_own_403_while_the_engine_only_detects_stays_an_alert_that_refused_nothing(order):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=5))

    assert read_in(found, order, audit(403, engine="DetectionOnly"), edge(403, "403")) == [("w1:0", False)]


def test_a_site_s_own_403_of_another_request_leaves_a_refusal_as_the_audit_and_its_edge_record_say():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=5))

    stored = read_in(found, "audit first", audit(403), edge(403, "403", marker="board-other-request"))

    assert stored == [("w1:0", True)]
