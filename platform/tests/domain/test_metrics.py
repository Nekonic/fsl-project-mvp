import random
from datetime import datetime, timedelta, timezone

from domain.scoring.correlate import correlate
from domain.scoring.metrics import folded_into_page_loads, free_actions, per_case, request_cells
from domain.types import ActionRecord, CaseMatch, CaseRecord, CorrelationResult, DetectionRecord, SentRequest

T0 = datetime(2026, 9, 18, 12, 0, 0, tzinfo=timezone.utc)


def result(*matches):
    return CorrelationResult(matches=tuple(matches))


def match(case_id, malicious, detected):
    return CaseMatch(case_id=case_id, name=case_id, malicious=malicious,
                     detection_ids=("d",) if detected else (), detected=detected)


def case(case_id, malicious, correlation="marker", source_ip=None, expect=None, marker=None):
    return CaseRecord(case_id=case_id, name=case_id, malicious=malicious, correlation=correlation,
                      marker=marker or case_id, source_ip=source_ip, started_at=T0,
                      ended_at=T0 + timedelta(seconds=5), expect=expect)


def det(detection_id, marker=None, src_ip=None, signature="", blocked=False):
    return DetectionRecord(detection_id=detection_id, timestamp=T0 + timedelta(seconds=1), src_ip=src_ip,
                           marker=marker, signature=signature, blocked=blocked)


def test_per_case_holds_only_declared_cases_with_their_alerts_and_corroboration():
    cases = [case("sqli", True, expect="SQL"), case("browse", False), case("free", None, "window", "10.0.0.5")]
    alerts = [det("d1", marker="sqli", signature="SQL Injection Attack"), det("d2", src_ip="10.0.0.5")]

    rows = per_case(correlate(cases, alerts), cases, alerts)

    assert [(r.case_id, r.detected, r.corroborated, r.alerts) for r in rows] == [
        ("sqli", True, True, 1), ("browse", False, None, 0)]


def test_a_signature_that_also_fires_on_benign_traffic_corroborates_nothing():
    catch_all = "SQL XSS traversal"
    cases = [case("sqli", True, expect="SQL"), case("browse", False)]
    alerts = [det("d1", marker="sqli", signature=catch_all), det("d2", marker="browse", signature=catch_all)]

    rows = per_case(correlate(cases, alerts), cases, alerts)

    assert rows[0].corroborated is False
    assert rows[1].detected


def test_free_actions_are_reported_by_origin():
    cases = [case("a1", None, "window", "10.0.0.5"), case("a2", None, "window", "10.0.0.5"),
             case("a3", None, "window", "10.0.0.6"), case("sqli", True)]
    alerts = [det("d1", src_ip="10.0.0.5", blocked=True), det("d2", src_ip="10.0.0.5"), det("d3", marker="sqli")]

    rows = free_actions(correlate(cases, alerts), cases, alerts)

    assert [(r.ip, r.actions, r.alerts, r.refused) for r in rows] == [("10.0.0.5", 2, 2, 1), ("10.0.0.6", 1, 0, 0)]



def site_request(action_id, path, second, ip="10.0.0.5"):
    return ActionRecord(action_id=action_id, kind="site", marker=action_id, correlation="marker", source_ip=ip,
                        started_at=T0 + timedelta(seconds=second), ended_at=T0 + timedelta(seconds=second), path=path)


def test_a_site_pane_page_load_counts_once_with_the_images_styles_and_fonts_it_pulled_in():
    loaded = [site_request("p1", "/", 0), site_request("a1", "/static/site.css", 0.2),
              site_request("a2", "/static/logo.png?v=3", 0.4), site_request("a3", "/fonts/n.woff2", 0.5),
              site_request("p2", "/post/7", 30), site_request("a4", "/static/site.css", 30.1),
              site_request("a5", "/static/late.js", 55)]
    cases = [action.as_case() for action in loaded]

    rows = free_actions(correlate(cases, []), cases, [], folded_into_page_loads(loaded))

    assert [(row.ip, row.actions) for row in rows] == [("10.0.0.5", 3)]


def test_the_attacker_s_case_runs_are_counted_by_origin_beside_its_free_actions_and_customers_are_left_out():
    cases = [case("sqli", True, source_ip="10.0.0.7"), case("xss", True, source_ip="10.0.0.7"),
             case("browse", False, source_ip="10.0.0.9"), case("a1", None, "window", "10.0.0.5")]
    alerts = [det("d1", marker="sqli", blocked=True), det("d2", marker="xss"), det("d3", marker="browse")]

    rows = free_actions(correlate(cases, alerts), cases, alerts)

    assert [(r.ip, r.actions, r.alerts, r.cases, r.case_alerts, r.case_refused) for r in rows] == [
        ("10.0.0.5", 1, 0, 0, 0, 0), ("10.0.0.7", 0, 0, 2, 2, 1)]


def test_a_deny_refusal_counts_as_a_refused_request_and_not_as_an_alert_of_its_origin():
    cases = [case("sqli", True, source_ip="10.0.0.7"), case("write", True, source_ip="10.0.0.7")]
    denied = DetectionRecord(detection_id="d403", timestamp=T0 + timedelta(seconds=1), src_ip="10.0.0.7",
                             marker="write", engine="waf", rule="403", signature="403 GET /submit/ HTTP/1.1",
                             blocked=True)
    alerts = [det("d1", marker="sqli"), denied]

    [row] = free_actions(correlate(cases, alerts), cases, alerts)

    assert (row.case_alerts, row.case_refused) == (1, 1), (
        "review r22 A5: the origin table counted the deny's 403 as an alert beside the WAF refusal")


def test_the_origin_table_lists_the_origins_in_the_order_they_were_first_used():
    cases = [CaseRecord(case_id=f"a{n}", name=f"a{n}", malicious=None, correlation="window", marker=f"a{n}",
                        source_ip=ip, started_at=T0 + timedelta(seconds=second),
                        ended_at=T0 + timedelta(seconds=second + 1))
             for n, (ip, second) in enumerate([("1.128.0.10", 20), ("5.188.10.10", 0), ("36.128.0.10", 10),
                                               ("5.188.10.10", 30)])]

    rows = free_actions(correlate(cases, []), cases, [])

    assert [row.ip for row in rows] == ["5.188.10.10", "36.128.0.10", "1.128.0.10"], (
        "review r37 A5: round 1024's origin table read 1.128 → 36.128 → 5.188, sorted as strings")


def test_each_origin_counts_the_requests_it_sent_and_its_refusals_by_the_rules_apart_from_deny_and_limit_req():
    cases = [CaseRecord(case_id="run", name="tool", malicious=None, correlation="marker", marker="run",
                        source_ip="10.0.0.7", started_at=T0, ended_at=T0 + timedelta(seconds=5), requests=40),
             CaseRecord(case_id="r1", name="origin_request", malicious=None, correlation="window", marker="r1",
                        source_ip="10.0.0.7", started_at=T0, ended_at=T0 + timedelta(seconds=1)),
             case("sqli", True, source_ip="10.0.0.7")]
    refused = DetectionRecord(detection_id="d1", timestamp=T0 + timedelta(seconds=1), src_ip="10.0.0.7", marker="run",
                              engine="waf", rule="949110", signature="Inbound Anomaly Score Exceeded", blocked=True)
    denied = DetectionRecord(detection_id="d2", timestamp=T0 + timedelta(seconds=2), src_ip="10.0.0.7", marker="sqli",
                             engine="waf", rule="403", signature="403 GET / HTTP/1.1", blocked=True)
    limited = DetectionRecord(detection_id="d3", timestamp=T0 + timedelta(seconds=3), src_ip="10.0.0.7", marker="run",
                              engine="waf", rule="503", signature="503 GET / HTTP/1.1", blocked=True)
    alerts = [refused, denied, limited]

    [row] = free_actions(correlate(cases, alerts), cases, alerts)

    assert (row.requests, row.all_alerts, row.rule_refused, row.denied, row.limited) == (42, 1, 1, 1, 1), (
        "review r39 2.2, 2.3: the result's 행동 column held 2,244 requests and its WAF 차단 column counted deny's "
        "refusals as the rules'")


def test_each_origin_counts_the_requests_that_drew_an_alert_apart_from_the_rule_matches_on_them():
    cases = [CaseRecord(case_id="run", name="tool", malicious=None, correlation="marker", marker="run",
                        source_ip="10.0.0.7", started_at=T0, ended_at=T0 + timedelta(seconds=5), requests=3)]
    one_request = [DetectionRecord(detection_id=f"m1-{n}", timestamp=T0 + timedelta(seconds=1), src_ip="10.0.0.7",
                                   marker="run", engine="waf", rule=rule, signature=f"rule {rule}", uri="/?id=1")
                   for n, rule in enumerate(("942100", "942100", "949110"))]
    other = DetectionRecord(detection_id="m2", timestamp=T0 + timedelta(seconds=2), src_ip="10.0.0.7", marker="run",
                            engine="waf", rule="942100", signature="rule 942100", uri="/?id=2")
    alerts = [*one_request, other]

    [row] = free_actions(correlate(cases, alerts), cases, alerts)

    assert (row.all_alerts, row.alerted_requests) == (4, 2), (
        "review r51 T3: the result read 알림 23,318 beside 3,054 requests; it counted rule matches, not requests")


def test_a_row_counts_a_request_refused_by_the_rules_by_deny_and_by_limit_req_each_in_its_own_cell():
    def logged(detection_id, rule, signature, blocked):
        return DetectionRecord(detection_id=detection_id, timestamp=T0 + timedelta(seconds=1), src_ip="10.0.0.7",
                               marker="run", engine="waf", rule=rule, signature=signature, blocked=blocked)
    seen = [logged("crs", "949110", "Inbound Anomaly Score Exceeded", True),
            logged("crs-403", "403", "403 GET /?id=1 HTTP/1.1", True),
            logged("deny-403", "403", "403 GET / HTTP/1.1", True),
            logged("limit-503", "503", "503 GET / HTTP/1.1", True),
            logged("only-logged", "942100", "SQL Injection Attack", False),
            logged("another-row", "403", "403 GET / HTTP/1.1", True)]
    owners = {"crs": "by-rules", "crs-403": "by-rules", "deny-403": "by-deny", "limit-503": "by-limit",
              "only-logged": "detection-only", "another-row": "elsewhere"}

    cells = request_cells(["by-rules", "by-deny", "by-limit", "detection-only", "unanswered"], owners, seen)

    assert cells.shown() == {"count": 5, "alerted_requests": 2, "blocked": 1, "denied": 1, "limited": 1}


def alerts_on_requests(seed):
    pick = random.Random(seed)
    sent = []
    for n in range(pick.randrange(1, 30)):
        took = timedelta(seconds=pick.choice((0.03, 0.2, 5.04)))
        retried = sent[-1] if sent and pick.random() < 0.1 else None
        began = (retried[2] + timedelta(milliseconds=pick.randrange(1, 50)) if retried
                 else T0 + timedelta(seconds=pick.randrange(60), microseconds=pick.randrange(1_000_000)))
        path = retried[0].path if retried else pick.choice(("/?sort=title", "/?id=1", f"/search/?q={n}", f"/?page={n}", f"/?q={n}"))
        logged = (began + took).replace(microsecond=0)
        sent.append((SentRequest(key=f"r{n}", ip="10.0.0.7", started=logged - took, ended=logged, path=path,
                                 marker="run"), began, began + took))
    alerts = []
    alerted = set()
    for n, (request, began, answered) in enumerate(sent):
        logged = began.replace(microsecond=0)
        waf = pick.sample(("942100", "942151", "949110", "913100"), pick.randrange(0, 4))
        alerts.extend(DetectionRecord(detection_id=f"entry{n}:{position}", timestamp=logged, src_ip="10.0.0.7",
                                      marker="run", engine="waf", rule=rule, signature=f"rule {rule}",
                                      uri=request.path)
                      for position, rule in enumerate(waf))
        inspected = answered + timedelta(milliseconds=pick.randrange(500))
        ids = pick.sample(("9000001", "9000003", "9000004"), pick.randrange(0, 3)) if waf else []
        alerts.extend(DetectionRecord(detection_id=f"ids{n}-{rule}", timestamp=inspected, src_ip="10.0.0.7",
                                      marker="run", engine="ids", rule=rule, signature=f"rule {rule}",
                                      uri=request.path)
                      for rule in ids)
        if waf:
            alerted.add(request.key)
    return [request for request, _, _ in sent], alerts, alerted


def test_alerted_requests_are_the_requests_sent_that_drew_an_alert_whichever_engines_alerted():
    exact = 0
    for seed in range(200):
        sent, alerts, alerted = alerts_on_requests(seed)
        cases = [CaseRecord(case_id="run", name="tool", malicious=None, correlation="marker", marker="run",
                            source_ip="10.0.0.7", started_at=T0, ended_at=T0 + timedelta(minutes=2),
                            requests=len(sent), sent=tuple(sent))]
        [row] = free_actions(correlate(cases, alerts), cases, alerts)
        assert row.alerted_requests <= row.requests, (
            f"seed {seed}: review r55 N1, a row read more alerted requests than requests")
        if len({one.path for one in sent}) == len(sent):
            exact += 1
            assert row.alerted_requests == len(alerted), (
                f"seed {seed}: review r53 N1 counted a request once per engine that alerted on it, N2 counted "
                "identical requests in one second as one, and r55 N1 counted a slow request's IDS alert as one more")
    assert exact > 20
