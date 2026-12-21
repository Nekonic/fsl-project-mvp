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


def audit(status, engine="Enabled", marker=MARKER, after=timedelta(0), uri="/search/"):
    stamp = (AT + after).isoformat()
    return {"@timestamp": stamp, "event": {"module": "modsecurity"},
            "transaction": {"time_stamp": stamp, "client_ip": rounds.ATTACKER_IP, "response": {"http_code": status},
                            "producer": {"secrules_engine": engine},
                            "request": {"uri": uri, "headers": {"X-Request-ID": marker} if marker else {}},
                            "messages": [{"message": "SQL Injection Attack Detected via libinjection",
                                          "details": {"ruleId": "942100"}}]}}


def edge(status, site, marker=MARKER, after=timedelta(0), line="GET /search/?q=1 HTTP/1.1"):
    stamp = (AT + after + timedelta(milliseconds=40)).isoformat()
    return {"@timestamp": stamp, "time": stamp, "event": {"module": "edge_record"}, "client_ip": rounds.ATTACKER_IP,
            "status": status, "site_status": site, "request": line, **({"request_id": marker} if marker else {})}


def read_all(found, reads):
    es = FakeElastic()
    with patch("telemetry.elastic.requests.post", es.post):
        for turn, read in enumerate(reads):
            for doc_id, document in read:
                es.add(doc_id, document, ingested=(AT + timedelta(seconds=10 * turn)).isoformat())
            alerts.ingest_alerts(found)
    return sorted(Detection.objects.filter(round=found).values_list("detection_id", "blocked"))


def read_in(found, order, audited, logged):
    return read_all(found, {"together": [[("w1", audited), ("e1", logged)]],
                            "audit first": [[("w1", audited)], [("e1", logged)]],
                            "edge first": [[("e1", logged)], [("w1", audited)]]}[order])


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


SHARED = {"marked": (audit(403), edge(403, "403"), audit(403, after=timedelta(milliseconds=500)),
                     edge(403, "-", after=timedelta(milliseconds=500), line="GET /search/?q=2 HTTP/1.1")),
          "unmarked": (audit(403, marker=None, uri="/register/"),
                       edge(403, "403", marker=None, line="POST /register/ HTTP/1.1"),
                       audit(403, marker=None, uri="/register/", after=timedelta(seconds=1)),
                       edge(403, "-", marker=None, after=timedelta(seconds=1), line="POST /register/ HTTP/1.1"))}


@pytest.mark.parametrize("shared", sorted(SHARED))
@pytest.mark.parametrize("order", ["together", "audits, the site's answer, the refusal",
                                   "the site's answer, the audits, the refusal", "the refusal, the site's answer, the audits"])
def test_a_waf_refusal_that_shares_its_request_key_with_a_site_s_own_403_stays_refused(shared, order):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=5))
    site_audit, site_edge, waf_audit, waf_edge = SHARED[shared]
    a1, e1, a2, e2 = ("a1", site_audit), ("e1", site_edge), ("a2", waf_audit), ("e2", waf_edge)
    reads = {"together": [[a1, e1, a2, e2]], "audits, the site's answer, the refusal": [[a1, a2], [e1], [e2]],
             "the site's answer, the audits, the refusal": [[e1], [a1, a2], [e2]],
             "the refusal, the site's answer, the audits": [[e2], [e1], [a1, a2]]}[order]

    stored = read_all(found, reads)

    assert stored == [("a1:0", True), ("a2:0", True)], (
        "an action's requests share a marker, and unmarked ones share an address and a path within 2 s, so the edge "
        "record of one cannot be told from another's: a site's own 403 never clears an alert whose key a WAF "
        "refusal also holds, and the site's 403 there keeps the audit record's reading")
    assert shared == "unmarked" or refused_by_rules(found) == 2
