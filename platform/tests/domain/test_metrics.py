import gzip
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from domain.scoring.correlate import correlate
from domain.scoring.metrics import OriginActivity, alerted_requests, folded_into_page_loads, free_actions, request_cells, sent_to
from domain.types import ActionRecord, DetectionRecord, SentRequest

T0 = datetime(2026, 9, 18, 12, 0, 0, tzinfo=timezone.utc)
A, B, C, CUSTOMER = "5.188.10.10", "36.128.0.10", "73.0.0.10", "10.20.0.31"
STORED = Path(__file__).resolve().parents[1] / "fixtures" / "round-1079.json.gz"


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def action(marker, start, source_ip=A, kind="request", requests=1, path=None, malicious=None):
    return ActionRecord(marker, kind, marker, "marker", source_ip, at(start), at(start + 1), requests=requests, path=path,
                        case_id=marker if kind == "case" else None, malicious=malicious)


def alert(detection_id, marker, rule="942100", start=0.0, blocked=False, engine="waf", signature=None, uri="/", src_ip=A):
    return DetectionRecord(detection_id, at(start), src_ip, marker, engine, rule, signature or f"SQL Injection {rule}", uri, blocked)


def edge_refusal(detection_id, marker, status, start=0.0):
    return alert(detection_id, marker, status, start, True, signature=f"{status} GET / HTTP/1.1")


def origins(actions, alerts):
    cases = [one.as_case() for one in actions]
    return list(free_actions(correlate(cases, alerts), cases, alerts, folded_into_page_loads(actions)))


def test_each_origin_counts_its_actions_its_cases_and_what_the_rules_the_deny_and_the_limit_refused():
    actions = [action("typed", 20, B), action("run", 1, kind="tool", requests=40), action("sqli", 5, kind="case", malicious=True),
               action("xss", 6, kind="case", malicious=True), action("lone", 40, C, kind="case", malicious=True),
               action("normal", 0, CUSTOMER, kind="case", malicious=False)]
    alerts = [alert("1:0", "run", start=1), alert("1:1", "run", "949110", start=1, blocked=True), alert("2:0", "run", start=2),
              edge_refusal("e1", "run", "403", start=1), edge_refusal("e2", "run", "403", start=3), edge_refusal("e3", "run", "503", start=4),
              edge_refusal("e4", "run", "503", start=3), alert("3:0", "sqli", start=5, blocked=True),
              edge_refusal("e5", "xss", "429", start=6), alert("4:0", "normal", src_ip=CUSTOMER)]

    assert origins(actions, alerts) == [
        OriginActivity(ip=A, actions=1, refused=4, cases=2, case_refused=2, requests=42, rule_refused=2, denied=1, limited=3),
        OriginActivity(ip=B, actions=1, refused=0, requests=1),
        OriginActivity(ip=C, actions=0, refused=0, cases=1, requests=1)]


def test_each_refusal_of_one_address_asked_several_times_in_a_second_counts_and_one_both_logs_hold_counts_once():
    typed = [ActionRecord(f"typed{n}", "origin_request", f"typed{n}", "window", A, at(n / 10), at(n / 10), path="/") for n in range(9)]
    seen = [*(alert(f"w{n}:{rule}", None, blocked=True) for n in range(3) for rule in range(2)), edge_refusal("w0 again", None, "403", start=0.4),
            *(edge_refusal(f"deny{n}", None, "403", start=1 + n / 10) for n in range(4)), edge_refusal("limit", None, "503", start=1.5)]

    assert origins(typed, seen) == [OriginActivity(ip=A, actions=9, refused=8, requests=9, rule_refused=3, denied=4, limited=1)]


def test_a_request_the_limit_refused_is_never_the_second_record_of_one_a_rule_refused_and_a_malformed_one_is_not_the_limit_s():
    typed = [ActionRecord(f"typed{n}", "origin_request", f"typed{n}", "window", A, at(n / 10), at(n / 10), path="/") for n in range(9)]
    seen = [*(alert(f"w{n}:0", None, blocked=True) for n in range(3)), edge_refusal("w0 again", None, "403", start=0.4),
            *(edge_refusal(f"limit{n}", None, status, start=0.5 + n / 10) for n, status in enumerate(("503", "503", "429"))),
            edge_refusal("malformed", None, "400", start=2)]

    assert origins(typed, seen) == [OriginActivity(ip=A, actions=9, refused=7, requests=9, rule_refused=3, denied=1, limited=3)]


def test_a_page_load_counts_once_with_the_styles_images_and_fonts_it_pulled_in():
    asked = [("/", 0, A), ("/static/site.css", 0.2, A), ("/logo.PNG?v=3", 10, A), ("/fonts/n.woff2", 10.1, A), ("/static/lone.js", 1, B),
             ("/view/7", 30, A), ("/static/site.css", 30.1, A)]
    site = [action(f"s{n}", start, source_ip, kind="site", path=path) for n, (path, start, source_ip) in enumerate(asked)]
    typed = [action("t0", 0.3, path="/robots.css")]

    assert [(row.ip, row.actions, row.requests) for row in origins(site + typed, [])] == [(A, 4, 7), (B, 1, 1)]


def test_a_row_puts_each_request_in_the_cells_of_what_happened_to_it():
    seen = [alert("rule", "run", "949110", blocked=True), edge_refusal("rule 403", "run", "403"), edge_refusal("deny", "run", "403"),
            edge_refusal("deny 503", "run", "503"), edge_refusal("limit", "run", "503"), alert("logged", "run"),
            alert("own number", "run", "949", signature="scored 949", blocked=True),
            alert("numbered", "run", "9000001", engine="ids", signature="9000001 SQLi"),
            alert("elsewhere", "run", blocked=True), alert("unowned", "run", blocked=True)]
    owners = {"rule": "by rule", "rule 403": "by rule", "deny": "by deny", "deny 503": "by deny", "limit": "by limit",
              "logged": "only logged", "own number": "own number", "numbered": "numbered", "elsewhere": "of another row"}

    cells = request_cells(["by rule", "by deny", "by limit", "only logged", "own number", "numbered", "quiet"], owners, seen)

    assert cells.shown() == {"count": 7, "alerted_requests": 4, "blocked": 2, "denied": 1, "limited": 1}


@pytest.mark.parametrize("alerts, count", [
    ([alert("w1:0", "run"), alert("w1:1", "run")], 1), ([alert("w1:0", "run"), alert("w2:0", "run")], 2),
    ([alert("w1", "run"), alert("w2", "run")], 1), ([alert("w1:x", "run"), alert("w2:x", "run")], 1),
    *(([alert("i", "run", start=at, engine="ids"), alert("w1:0", "run"), alert("i2", "run", start=at, engine="ids")], count)
      for at, count in ((0.9, 1), (1.9, 1), (-0.1, 1), (2, 2), (-1.1, 2))),
    ([alert("i", "run", engine="ids"), alert("i2", "run", start=0.9, engine="ids"), alert("i3", "run", start=1, engine="ids")], 2),
    ([alert("w1:0", "run"), alert("i", "run", engine="ids", uri="/b"), alert("i2", "run2", engine="ids"),
      alert("i3", "run", engine="ids", src_ip=B)], 4),
    ([edge_refusal("e", "run", "403")], 0), ([alert("i", "run", "403", engine="ids", signature="403 on the login page")], 1),
    ([alert("w1:0", "run", "949110", signature="949110 Anomaly Score Exceeded")], 1),
])
def test_alerts_come_from_as_many_requests_as_the_waf_logged_and_those_only_the_ids_saw_in_another_second(alerts, count):
    assert alerted_requests(alerts) == count


def sent(key, start, ended, path="/", marker="run", ip=A):
    return SentRequest(key, ip, at(start), at(ended), path, marker)


@pytest.mark.parametrize("requests, alerts, owners", [
    pytest.param([sent("first", 0.1, 0.2), sent("second", 0.6, 0.7)],
                 [alert("w1:0", "run"), alert("w1:1", "run"), alert("w2:0", "run"), alert("i1", "run", start=0.2, engine="ids"),
                  alert("i2", "run", start=0.7, engine="ids")],
                 {"w1:0": "second", "w1:1": "second", "w2:0": "first", "i1": "first", "i2": "second"},
                 id="two alike in one second take one WAF entry each"),
    pytest.param([sent("first", 0.1, 0.2), sent("second", 0.6, 0.7)], [alert("i", "run", start=0.7, engine="ids")], {"i": "second"},
                 id="the IDS's alert goes to the request that ended nearest"),
    pytest.param([sent("first", 0.4, 0.5), sent("second", 0.9, 1)], [alert("w1:0", "run")], {"w1:0": "first"},
                 id="the WAF's whole second goes to the request that began nearest its middle"),
    pytest.param([sent("first", 0.3, 0.4), sent("second", 0.45, 0.55)], [alert("w1:0", "run"), alert("i", "run", start=0.4, engine="ids")],
                 {"w1:0": "second", "i": "second"}, id="the IDS's alert joins the WAF's on one request before a nearer one"),
    pytest.param([sent("first", 0.1, 0.2), sent("second", 0.1, 0.2)],
                 [alert("i", "run", start=0.2, engine="ids"), edge_refusal("e", "run", "403", start=0.2)], {"i": "first", "e": "first"},
                 id="a refusal of the edge joins the alert on its request"),
    pytest.param([sent("slow", 0, 5), sent("retry", 5, 5.1)],
                 [alert("w1:0", "run"), alert("i1", "run", start=5, engine="ids"), alert("w2:0", "run", start=5)],
                 {"w1:0": "slow", "i1": "slow", "w2:0": "retry"}, id="the alert on a slow answer goes to the slow request"),
    pytest.param([sent("a", 0, 1, "/a"), sent("b", 0, 1, "/b")], [alert("1", "run", uri="/b"), alert("2", "run", uri="/c")], {"1": "b"},
                 id="by the path"),
    pytest.param([sent("ours", 0, 1), sent("theirs", 0, 1, ip=B), sent("unmarked", 0, 1, marker=None)],
                 [alert("1", "run", src_ip=B), alert("2", "other"), alert("3", None)], {"1": "theirs", "2": "unmarked", "3": "unmarked"},
                 id="by the address and the marker"),
    pytest.param([sent("marked", 0, 1, "/a"), sent("unmarked", 0, 1, "/b", marker=None)], [alert("1", "run", uri="/b")], {},
                 id="a marked request's alert never to an unmarked one"),
    pytest.param([sent("late", 60, 61), sent("later", 70, 71), sent("early", 0, 1)],
                 [alert("1", "run", uri="", engine="ids"), alert("2", "run", start=60, uri="", engine="ids")], {"1": "early", "2": "late"}, id="an alert that names no path, by its time, in whatever order the requests come"),
    pytest.param([sent("older", 0, 1), sent("long ago", 5, 6), sent("read", 0, 1, "/b", None), sent("unknown", 0, 1, None, None)],
                 [alert("1", "run", start=60), alert("2", None, start=60, uri="/b"), alert("3", None, start=60, uri="/c")],
                 {"1": "long ago", "2": "read"}, id="late, to the newest with its marker or its path"),
    pytest.param([sent("unknown", 0, 1, None, None)], [alert(str(when), None, start=when) for when in (-2.001, -2, 3, 3.001)],
                 {"-2": "unknown", "3": "unknown"}, id="with neither, within two seconds"),
])
def test_an_alert_is_put_down_to_the_request_that_drew_it(requests, alerts, owners):
    assert sent_to(requests, alerts) == owners


def test_a_request_typed_on_kali_is_known_by_its_path_and_the_time_the_edge_logged_it_and_by_no_marker():
    typed = [ActionRecord(name, "origin_request", name, "window", A, at(began), at(ended), path=path,
                          logged_at=logged and at(logged), took=ended - began)
             for name, path, began, ended, logged in (
                 ("slow", "/a", 0, 5, 5.4), ("quick", "/a", 9, 9.1, 9.1), ("other", "/b", 5, 5.4, 5.4), ("unlogged", "/c", 5, 5.1, None))]
    alerts = [alert("i", None, start=5.4, engine="ids", uri="/a"), alert("w1:0", None, start=9, uri="/a"),
              alert("w2:0", "slow", start=5, uri="/b"), alert("w3:0", None, start=5, uri="/c")]

    [origin] = origins(typed, alerts)

    assert sent_to([action.as_sent() for action in typed], alerts) == {
        "i": "slow", "w1:0": "quick", "w2:0": "other", "w3:0": "unlogged"}
    assert (origin.actions, origin.requests) == (4, 4)


def test_every_alert_of_round_1079_s_sqlmap_run_is_put_down_to_one_of_the_2187_requests_it_sent():
    held = json.loads(gzip.decompress(STORED.read_bytes()))
    [(marker, logged)] = held["marked"].items()
    requests = [SentRequest(key, ip, datetime.fromisoformat(end or began) - timedelta(seconds=took),
                            datetime.fromisoformat(end or began), held["uris"][path], marker)
                for key, began, ip, _, path, took, _, end in logged]
    seen = [DetectionRecord(key, datetime.fromisoformat(stamp), ip, named, engine, *held["rules"][rule], held["uris"][path], bool(blocked))
            for key, stamp, ip, named, engine, rule, path, blocked in held["detections"]]
    slow = sorted((one for one in requests if "SLEEP%285%29%29%29hiFE" in one.path), key=lambda one: one.started)

    owners = sent_to(requests, seen)
    cells = request_cells([one.key for one in requests], owners, seen)

    assert (cells.count, cells.alerted_requests, len(owners)) == (2187, 2187, len(seen))
    assert [owners[one.detection_id] for one in sorted(seen, key=lambda one: one.timestamp)
            if one.engine == "ids" and one.uri == slow[0].path] == [one.key for one in slow]
