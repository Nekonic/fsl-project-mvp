from datetime import datetime, timedelta, timezone

from domain.scoring.correlate import correlate
from domain.scoring.metrics import OriginActivity, folded_into_page_loads, free_actions
from domain.types import ActionRecord, DetectionRecord

T0 = datetime(2026, 9, 18, 12, 0, 0, tzinfo=timezone.utc)
A, B, C, CUSTOMER = "5.188.10.10", "36.128.0.10", "73.0.0.10", "10.20.0.31"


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
