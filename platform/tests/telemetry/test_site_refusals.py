from datetime import datetime, timedelta, timezone
from itertools import permutations
from threading import Event, Thread
from unittest.mock import patch

import pytest

from domain.scoring.correlate import correlate
from domain.scoring.metrics import free_actions
from domain.types import ActionRecord
from telemetry import alerts
from telemetry.models import Detection
from testing.fakes import FakeElastic
from tests import rounds

pytestmark = pytest.mark.django_db

AT = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=2)
REFUSED_ONCE = [("audit", True)]


def record(seconds, module, **said):
    stamp = (AT + timedelta(seconds=seconds)).isoformat()
    return {"@timestamp": stamp, "time": stamp, "timestamp": stamp, "event": {"module": module}, **said}


def audit(seconds=0, marker=None, uri="/search/", engine="Enabled", status=403):
    made = record(seconds, "modsecurity")
    made["transaction"] = {"time_stamp": made["time"], "client_ip": rounds.ATTACKER_IP, "response": {"http_code": status},
                           "producer": {"secrules_engine": engine},
                           "request": {"uri": uri, "headers": {"X-Request-ID": marker} if marker else {}},
                           "messages": [{"message": "SQL Injection Attack", "details": {"ruleId": "942100"}}]}
    return made


def edge(site, seconds=0.04, marker=None, line="GET /search/ HTTP/1.1", ip=rounds.ATTACKER_IP, status=403):
    return record(seconds, "edge_record", client_ip=ip, status=status, site_status=site, request=line,
                  **({"request_id": marker} if marker else {}))


def ids(marker):
    return record(0, "suricata", event_type="alert", src_ip=rounds.ATTACKER_IP, alert={"signature_id": 1001, "signature": "sqli"},
                  http={"url": "/search/", "request_headers": [{"name": "X-Request-ID", "value": marker}]})


def read_in(found, reads):
    es = FakeElastic()
    with patch("telemetry.elastic.requests.post", es.post):
        for turn, read in enumerate(reads):
            for name, document in read:
                es.add(name, document, ingested=(AT + timedelta(seconds=10 * turn)).isoformat())
            alerts.ingest_alerts(found)
    return sorted((name.partition(":")[0], blocked)
                  for name, blocked in Detection.objects.filter(round=found).values_list("detection_id", "blocked"))


@pytest.mark.parametrize("records, stored", [
    pytest.param({"audit": audit(marker="m1"), "edge": edge("-", marker="m1")}, REFUSED_ONCE, id="refused by the WAF"),
    pytest.param({"audit": audit(), "edge": edge("-", 1)}, REFUSED_ONCE, id="refused by the WAF, with no marker"),
    pytest.param({"audit": audit(), "edge": edge("-", 1, line="GET https://w1.range.fsl.aps.or.kr/search/ HTTP/1.1")}, REFUSED_ONCE,
                 id="the same, its target written whole"),
    pytest.param({"audit": audit(marker="m1"), "edge": edge("-", marker="m1"), "ids": ids("m1")}, [*REFUSED_ONCE, ("ids", False)],
                 id="seen by the IDS as well"),
    pytest.param({"audit": audit(marker="m1"), "edge": edge("403", marker="m1")}, [("audit", False)], id="refused by the site itself"),
    pytest.param({"audit": audit(marker="m1", engine="DetectionOnly"), "edge": edge("403", marker="m1")}, [("audit", False)],
                 id="refused by the site while the WAF only detects"),
    pytest.param({"audit": audit(marker="m1"), "edge": edge("403", marker="m2")}, REFUSED_ONCE, id="another request refused by the site"),
    pytest.param({"edge": edge("-"), "edge:again": edge("-", 1)}, [("edge", True)] * 2, id="two requests a deny refused"),
    pytest.param({"audit": audit(status=503), "edge": edge("-", status=503)}, [("audit", False), ("edge", True)],
                 id="matched by a rule and answered by limit_req"),
    *(pytest.param({"audit": audit(marker=marker), "edge": other}, [*REFUSED_ONCE, ("edge", True)], id=f"two requests, {apart}")
      for marker, other, apart in (("m1", edge("-", marker="m2"), "two markers"), (None, edge("-", ip="198.51.100.10"), "two addresses"),
                                   (None, edge("-", 3), "three seconds apart"),
                                   (None, edge("-", line="GET /login/ HTTP/1.1"), "two paths"))),
])
def test_a_request_is_one_alert_refused_only_when_the_waf_refused_it_in_whatever_order_its_records_come(records, stored):
    other = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=5))
    kept = read_in(other, [[("edge", edge("-")), ("ids", ids("m1"))]])

    for reads in ([list(records.items())], *([[one] for one in order] for order in permutations(records.items()))):
        found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=5))
        assert read_in(found, reads) == stored, [[name for name, _ in read] for read in reads]

    assert sorted(Detection.objects.filter(round=other).values_list("detection_id", "blocked")) == kept == [
        ("edge", True), ("ids", False)]


@pytest.mark.parametrize("marker, apart", [("m1", 0.5), (None, 1)])
def test_a_waf_refusal_that_cannot_be_told_from_a_refusal_of_the_site_stays_refused(marker, apart):
    a1, e1 = ("a1", audit(marker=marker)), ("e1", edge("403", marker=marker))
    a2, e2 = ("a2", audit(apart, marker)), ("e2", edge("-", apart + 0.04, marker))
    other = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=5))
    read_in(other, [[("ids", ids(marker or "m1"))]])

    for reads in ([[a1, e1, a2, e2]], [[a1, a2], [e1], [e2]], [[e1], [a1, a2], [e2]], [[e2], [e1], [a1, a2]]):
        found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=5))
        seen = read_in(found, [[("ids", ids(marker or "m1"))], *reads])
        assert seen == [("a1", True), ("a2", True), ("ids", False)], [[name for name, _ in read] for read in reads]
        assert not other.detections.filter(blocked=True).exists()


@pytest.mark.parametrize("marker", ["run", None])
@pytest.mark.parametrize("status, cells", [(429, (3, 0, 5)), (503, (3, 0, 5)), (404, (3, 0, 0))])
def test_each_request_nginx_refused_by_itself_counts_beside_the_ones_a_rule_refused_at_the_same_address_in_the_same_second(
        marker, status, cells):
    by_rule = [(f"{kind}{n}", made) for n in range(3)
               for kind, made in (("audit", audit(marker=marker)), ("edge", edge("-", 0.1 + n / 100, marker)))]
    by_nginx = [(f"alone{n}", edge("-", 0.2 + n / 100, marker, status=status)) for n in range(5)]
    by_the_site = [("site", edge(str(status), 0.3, marker, status=status)), ("dead", edge("502", 0.4, marker, status=502))]
    sent = ActionRecord("run", "tool", "run", "marker" if marker else "window", rounds.ATTACKER_IP, AT, AT + timedelta(seconds=1), requests=10)

    for reads in ([by_rule + by_nginx + by_the_site], [by_nginx, by_the_site, by_rule], [by_rule, by_the_site, by_nginx]):
        found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=5))
        read_in(found, reads)
        seen = alerts.detections(found)
        [origin] = free_actions(correlate([sent.as_case()], seen), [sent.as_case()], seen)
        assert (origin.rule_refused, origin.denied, origin.limited) == cells and origin.refused == sum(cells)


def test_the_requests_a_deny_refused_in_a_run_whose_first_request_a_rule_refused_are_counted_as_nginx_s():
    by_rule = [("audit", audit(marker="run")), ("edge", edge("-", marker="run"))]
    by_deny = [(f"denied{n}", edge("-", 10 + n, "run", line=f"GET /?sort={n} HTTP/1.1")) for n in range(5)]
    sent = ActionRecord("run", "tool", "run", "marker", rounds.ATTACKER_IP, AT, AT + timedelta(seconds=20), requests=6)

    for reads in ([by_rule + by_deny], [by_deny, by_rule], [by_rule, by_deny]):
        found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=5))
        read_in(found, reads)
        seen = alerts.detections(found)
        [origin] = free_actions(correlate([sent.as_case()], seen), [sent.as_case()], seen)
        assert (origin.rule_refused, origin.denied) == (1, 5)


def test_a_round_s_alerts_are_read_by_one_reader_at_a_time(monkeypatch):
    found, began, go_on, reading = rounds.opened(rounds.problem()), Event(), Event(), []

    def read(one, config, last):
        reading.append("in")
        began.set()
        go_on.wait(5)
        reading.append("out")

    monkeypatch.setattr(alerts, "ingest", read)
    readers = [Thread(target=alerts.ingest_alerts, args=(found,)) for _ in range(2)]
    readers[0].start()
    began.wait(5)
    readers[1].start()
    readers[1].join(0.2)
    assert reading == ["in"]
    go_on.set()
    for one in readers:
        one.join(5)
    assert reading == ["in", "out"] * 2
