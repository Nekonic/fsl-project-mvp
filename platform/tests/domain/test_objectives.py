import math
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from domain.scoring.correlate import correlate
from domain.scoring.objectives import (
    Attempt,
    attempts,
    attribute,
    breaches,
)
from domain.types import (RESPONSE_ORIGIN, RESPONSE_REFUSED, RESPONSE_VERSION, CaseRecord, DetectionRecord,
                          ObjectiveRecord, ResponseRecord, SentRequest)

T0 = datetime(2026, 9, 18, 12, 0, 0, tzinfo=timezone.utc)


def attempt(start, case_id="sqli", lasted=1, detected=False, malicious=True):
    return Attempt(case_id=case_id, marker=case_id, started_at=T0 + timedelta(seconds=start),
                   ended_at=T0 + timedelta(seconds=start + lasted), malicious=malicious,
                   detected=detected, detection_ids=("d1",) if detected else ())


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def sqli(marker, start, source_ip="198.51.100.7", expect=None, malicious=True):
    return CaseRecord("sqli", "sqli", malicious, "marker", marker, source_ip, at(start), at(start + 2), expect=expect)


def lost_at(seconds):
    return [ObjectiveRecord("db", "db", achieved_at=at(seconds))]


def scored(cases, alerts, responses=(), taken=30):
    return breaches(lost_at(taken), attempts(cases, correlate(cases, alerts), alerts), responses)[0]


def test_an_objective_is_credited_to_the_last_attempt_before_it():
    assert attribute(T0 + timedelta(seconds=12), [attempt(0, "first"), attempt(10, "second")]).case_id == "second"


def test_an_attack_long_before_the_loss_still_belongs_to_it_and_one_after_it_does_not():
    assert attribute(T0 + timedelta(minutes=40), [attempt(0)]) is not None
    assert attribute(T0 - timedelta(seconds=1), [attempt(0)]) is None


def test_an_attack_started_after_the_submission_is_never_credited_with_the_loot():
    credited = attribute(T0 + timedelta(seconds=0.33) - timedelta(milliseconds=25),
                         [attempt(0, "before"), attempt(0.33, "after")])

    assert credited.case_id == "before"


def test_a_change_the_target_stamped_just_before_its_own_attack_still_belongs_to_it():
    changed = ObjectiveRecord("rogue-admin", "rogue-admin", achieved_at=at(0.33) - timedelta(milliseconds=25))

    [breach] = breaches([changed], [attempt(0, "before", lasted=0.2), attempt(0.33, "took-it")])

    assert breach.attributed_marker == "took-it"


def test_the_action_whose_answer_took_the_loot_is_before_the_fall_though_its_own_clock_stamps_it_after():
    cases = [CaseRecord("free", "request", None, "marker", "took-it", "198.51.100.7", at(30.004), at(30.006))]
    looted = ObjectiveRecord("db", "db", achieved_at=at(30), by_loot=True, timed_marker="took-it")

    [breach] = breaches([looted], attempts(cases, correlate(cases, []), []))

    assert (breach.attributed_marker, breach.window_actions) == ("took-it", 1)


def test_a_breach_late_in_a_long_window_belongs_to_that_window():
    window = attempt(0, "terminal", lasted=300)

    assert attribute(T0 + timedelta(seconds=181), [window]) is window


def test_traffic_meant_to_pass_never_takes_an_objective_but_a_free_action_may():
    browsing = attempt(0, "benign-browse", detected=True, malicious=False)
    free = attempt(0, "a9", malicious=None)

    assert attribute(T0 + timedelta(seconds=5), [browsing]) is None
    assert attribute(T0 + timedelta(seconds=5), [browsing, free]) is free


def test_breaches_attribute_each_lost_objective_and_skip_kept_ones():
    cases = [CaseRecord("sqli", "sqli", True, "marker", "m-sqli", None, T0, T0 + timedelta(seconds=2))]
    result = correlate(cases, [DetectionRecord("d1", T0, None, "m-sqli")])
    objectives = [
        ObjectiveRecord("db", "db", achieved_at=T0 + timedelta(seconds=1)),
        ObjectiveRecord("admin", "admin"),
    ]

    lost = breaches(objectives, attempts(cases, result, [DetectionRecord("d1", T0, None, "m-sqli")]))

    assert [(b.key, b.detected, b.attributed_marker, b.detection_ids) for b in lost] == [
        ("db", True, "m-sqli", ("d1",))]


def test_a_case_fired_again_later_does_not_lend_its_alert_to_the_firing_that_took_the_objective():
    cases = [CaseRecord("sqli", "sqli", True, "marker", "m1", None, T0, T0 + timedelta(seconds=2)),
             CaseRecord("sqli", "sqli", True, "marker", "m2", None, T0 + timedelta(minutes=5),
                        T0 + timedelta(minutes=5, seconds=2))]
    alerts = [DetectionRecord("a", T0 + timedelta(minutes=5), None, "m2")]
    result = correlate(cases, alerts)
    objectives = [ObjectiveRecord("db", "db", achieved_at=T0 + timedelta(seconds=10))]

    lost = breaches(objectives, attempts(cases, result, alerts))

    assert [(b.detected, b.attributed_marker, b.detection_ids) for b in lost] == [(False, "m1", ())]


def test_a_plain_request_sent_after_a_detected_attack_leaves_the_loss_detected():
    cases = [sqli("m-attack", 0), sqli("m-noise", 20, malicious=None)]

    assert scored(cases, [DetectionRecord("d1", at(1), None, "m-attack")]).detected is True


def test_an_alert_that_misses_the_attack_s_mechanism_does_not_detect_it():
    cases = [sqli("m-attack", 0, expect="sql injection")]

    assert scored(cases, [DetectionRecord("d1", at(1), None, "m-attack", signature="ET SCAN Nmap")]).detected is False


def test_a_detected_loss_with_no_response_is_marked_detected_and_unanswered():
    found = scored([sqli("m-attack", 0)], [DetectionRecord("d1", at(1), None, "m-attack")])

    assert (found.detected, found.responded, found.response_seconds) == (True, False, None)


def modsecurity_refused(detection_id, seconds, marker, source_ip="198.51.100.7"):
    return DetectionRecord(detection_id, at(seconds), source_ip, marker, "waf", "949110",
                           "Inbound Anomaly Score Exceeded", uri="/", blocked=True)


def with_refusal(case, seconds, status=403, by_the_waf=True):
    answered = SentRequest(key=f"{case.marker}@{seconds}", ip=case.source_ip, started=at(seconds) - timedelta(
        milliseconds=40), ended=at(seconds), path="/", marker=case.marker, status=status, waf_refusal=by_the_waf)
    return replace(case, sent=(*case.sent, answered))


def test_a_waf_refusal_of_an_attack_request_before_the_fall_answers_a_loss_no_alert_survived():
    found = scored([with_refusal(sqli("m-attack", 0, expect="SQL"), 10)], [modsecurity_refused("r1", 10, "m-attack")])

    assert (found.detected, found.responded, found.response_seconds) == (False, True, 10)
    assert (found.response.kind, found.response.at, found.response.source_ip) == (
        RESPONSE_REFUSED, at(10), "198.51.100.7"), (
        "user-orders #242: 대응 is whether the WAF refused the attack before the data left, read from the live record")


def test_one_refused_request_answers_the_loss_though_the_other_attack_requests_got_through():
    cases = [sqli("m-first", 0), with_refusal(sqli("m-refused", 5), 6), sqli("m-after", 12)]

    found = scored(cases, [DetectionRecord("d1", at(1), None, "m-first"), modsecurity_refused("r1", 6, "m-refused")])

    assert (found.detected, found.responded, found.response_seconds) == (True, True, 6)


def test_a_refusal_before_the_first_alert_still_answers_the_loss():
    found = scored([with_refusal(sqli("m-refused", 0), 1), sqli("m-alerted", 10)],
                   [modsecurity_refused("r1", 1, "m-refused"), DetectionRecord("d1", at(11), None, "m-alerted")])

    assert (found.responded, found.response_seconds) == (True, 1)


def test_the_response_time_runs_from_the_first_attack_action_to_the_first_response():
    found = scored([sqli("m-attack", 0), with_refusal(sqli("m-later", 20), 25)],
                   [DetectionRecord("d1", at(1), None, "m-attack"), modsecurity_refused("r1", 25, "m-later")],
                   [ResponseRecord(at(13), RESPONSE_ORIGIN, "198.51.100.7", by="deny")])

    assert (found.responded, found.response_seconds, found.response.kind) == (True, 13, RESPONSE_ORIGIN), (
        "user 2026-12-03 \"1번으로 하고\": from the objective's first attack action, not its first alert")


def test_a_deny_on_the_attacking_origin_before_the_theft_answers_it():
    found = scored([sqli("m-attack", 0)], [DetectionRecord("d1", at(1), None, "m-attack")],
                   [ResponseRecord(at(13), RESPONSE_ORIGIN, "198.51.100.7", by="deny")])

    assert (found.responded, found.response_seconds) == (True, 13)


def test_a_limit_req_on_the_attacking_origin_before_the_theft_is_no_response():
    found = scored([sqli("m-attack", 0)], [DetectionRecord("d1", at(1), None, "m-attack")],
                   [ResponseRecord(at(13), RESPONSE_ORIGIN, "198.51.100.7", by="limit_req")])

    assert (found.responded, found.response_seconds, found.response) == (False, None, None), (
        "user 2026-12-08 \"deny만 대응 O (추천)\": limit_req only slows the origin, the attacker keeps it")


@pytest.mark.parametrize("status", ["429", "503", "400"])
def test_a_limit_req_answer_or_nginx_s_own_400_is_no_refusal(status):
    found = scored([with_refusal(free("a-dump", 0, ORIGIN_A), 5, status=int(status), by_the_waf=status == "400")],
                   [refused_line("edge", 5, ORIGIN_A, "a-dump", status=status)])

    assert (found.responded, found.response) == (False, None), (
        "a 429 or 503 is limit_req, which spends nothing, and a 400 is a request nginx could not parse")


def test_an_ids_alert_marked_blocked_is_no_refusal():
    blocked = DetectionRecord("ids", at(5), ORIGIN_A, "a-dump", "ids", "9000001", "SQLi attempt - URI", blocked=True)

    found = scored([with_refusal(free("a-dump", 0, ORIGIN_A), 5, status=400)], [blocked])

    assert (found.detected, found.responded) == (True, False), (
        "DECISIONS Scoring: an IDS alert never counts as a response, so its blocked flag never makes the WAF's "
        "400 ModSecurity's refusal")


def test_a_400_the_waf_made_is_a_refusal_when_modsecurity_s_audit_record_of_that_request_says_it_refused():
    refusing = DetectionRecord("r1", at(5), ORIGIN_A, "a-dump", "waf", "200002", "Failed to parse request body.",
                               uri="/", blocked=True)

    found = scored([with_refusal(free("a-dump", 0, ORIGIN_A), 5.4, status=400)], [refusing])
    elsewhere = scored([with_refusal(free("a-dump", 0, ORIGIN_A), 8.4, status=400)], [refusing])

    assert (found.responded, found.response.at) == (True, at(5.4)), (
        "modsecurity.conf refuses a body it cannot parse with a 400 (rules 200002, 200003, 200007); the audit "
        "record's whole second falls in the span of the request the edge timed")
    assert (elsewhere.responded, elsewhere.response) == (False, None), (
        "nginx's own 400 never counts: the only audit record of a refusal lies outside this request's span")


def test_a_403_the_site_answered_itself_is_no_refusal_however_modsecurity_logged_it():
    logged = modsecurity_refused("r1", 5, "m-attack")

    found = scored([with_refusal(sqli("m-attack", 0), 5, by_the_waf=False)], [logged])

    assert (found.responded, found.response) == (False, None), (
        "review of wave 4: the audit record carries the site's own 403 while the engine is On; the edge's record "
        "of the request (X-Upstream-Status) says who made it")


def test_a_refusal_is_timed_by_the_edge_s_record_of_the_request_not_by_the_audit_record_s_second():
    audited = modsecurity_refused("r1", 5, "m-run")

    after = scored([with_refusal(sqli("m-run", 1), 5.7)], [audited], taken=5.3)
    before = scored([with_refusal(sqli("m-run", 1), 5.2)], [audited], taken=5.3)

    assert (after.responded, after.response) == (False, None), (
        "review of wave 4: the audit record's whole second put a refusal logged at 5.7 s before a fall at 5.3 s")
    assert (before.responded, before.response.at) == (True, at(5.2))


def test_nginx_s_own_400_is_no_refusal_though_modsecurity_refused_another_request_of_the_action_in_that_second():
    run = with_refusal(with_refusal(sqli("m-run", 1), 5.1, status=400), 5.8)
    audited = modsecurity_refused("r1", 5, "m-run")

    found = scored([run], [audited], taken=5.5)

    assert (found.responded, found.response) == (False, None), (
        "review of wave 4 fixes: the audit record's whole second (5 s) lies within 1 s of nginx's own 400 at 5.1 s, "
        "but it is the record of the 403 at 5.8 s, after the fall at 5.5 s")


SCANNER = "45.155.205.233"
CUSTOMER_ADDRESS = "10.20.0.31"


def test_a_refusal_counts_only_for_the_attack_action_whose_own_request_the_waf_refused():
    attack = sqli("m-attack", 0, source_ip=ORIGIN_A)
    customer = with_refusal(sqli("m-customer", 2, source_ip=CUSTOMER_ADDRESS, malicious=False), 3)
    scanned = DetectionRecord("scan", at(4), SCANNER, None, "waf", "949110", "Inbound Anomaly Score Exceeded",
                              uri="/", blocked=True)

    others = scored([attack, customer], [scanned])
    no_audit_of_its_own = scored([with_refusal(attack, 4.3, status=400), customer], [scanned])
    own = scored([with_refusal(attack, 5), customer], [scanned])

    assert (others.responded, others.response) == (False, None), (
        "review of wave 4: a refused customer request (itself a mistake) or a refused scanner request answered "
        "every objective")
    assert (no_audit_of_its_own.responded, no_audit_of_its_own.response) == (False, None), (
        "a scanner's ModSecurity refusal in the same second does not make the attack's 400 ModSecurity's")
    assert (own.responded, own.response.at, own.response.source_ip) == (True, at(5), ORIGIN_A)


def test_spending_an_origin_that_sent_nothing_or_refusing_after_the_theft_is_no_response():
    found = scored([sqli("m-attack", 0), with_refusal(sqli("m-late", 31), 32)],
                   [DetectionRecord("d1", at(1), None, "m-attack"), modsecurity_refused("r1", 32, "m-late")],
                   [ResponseRecord(at(10), RESPONSE_ORIGIN, "203.0.113.9", by="deny")])

    assert (found.responded, found.response) == (False, None)


def test_benign_traffic_is_never_part_of_a_loss():
    found = scored([with_refusal(sqli("m-customer", 0, malicious=False), 2)],
                   [DetectionRecord("d1", at(1), None, "m-customer"), modsecurity_refused("r1", 2, "m-customer")])

    assert (found.detected, found.responded, found.attributed_marker) == (False, False, None)


def test_a_loss_says_how_many_attack_actions_it_holds_so_an_x_can_say_why():
    alerted = DetectionRecord("d1", at(1), "198.51.100.7", "m0", "waf", "942100", "SQL Injection")
    long_before = scored([sqli("m0", 0)], [alerted], taken=300)
    unalerted = scored([sqli("m1", 0), sqli("m2", 10)], [], taken=30)
    after = scored([sqli("m3", 40)], [], taken=30)

    assert (long_before.detected, long_before.window_actions) == (True, 1)
    assert (unalerted.detected, unalerted.window_actions) == (False, 2)
    assert (after.detected, after.window_actions) == (False, 0)


ORIGIN_A, ORIGIN_B = "5.188.10.10", "181.8.0.10"


def free(marker, start, source_ip):
    return sqli(marker, start, source_ip=source_ip, malicious=None)


def refused_line(detection_id, seconds, source_ip, marker, status="403"):
    return DetectionRecord(detection_id, at(seconds), source_ip, marker, "waf", status, f"{status} GET / HTTP/1.1",
                           uri="/", blocked=True)


def test_spending_the_origin_that_dumped_the_table_answers_loot_submitted_minutes_later_from_another():
    cases = [free("dump", 0, ORIGIN_A), free("browse", 280, ORIGIN_B)]
    alerts = [DetectionRecord("d1", at(1), ORIGIN_A, "dump", "waf", "942100", "SQL Injection")]
    spent = [ResponseRecord(at(60), RESPONSE_ORIGIN, ORIGIN_A, by="deny")]

    found = scored(cases, alerts, spent, taken=300)

    assert (found.detected, found.responded, found.response_seconds) == (True, True, 60)
    assert found.window_origins == (ORIGIN_B, ORIGIN_A)


def test_every_attacker_origin_that_sent_anything_before_the_loss_is_one_the_response_may_spend():
    cases = [free("dump", 0, ORIGIN_A), free("browse", 20, ORIGIN_B), free("after", 400, "203.0.113.9")]
    alerts = [DetectionRecord("d1", at(1), ORIGIN_A, "dump", "waf", "942100", "SQL Injection")]

    found = scored(cases, alerts, [ResponseRecord(at(25), RESPONSE_ORIGIN, ORIGIN_B, by="deny")], taken=300)

    assert (found.responded, found.response_seconds, found.window_origins, found.window_actions) == (
        True, 25, (ORIGIN_B, ORIGIN_A), 2), (
        "user-orders #242: the attack actions are one set for the whole round, every action from an attacker "
        "origin before the fall; the origin that only browsed is one of them")


def test_a_waf_access_log_refusal_is_no_alert_but_answers_the_loss_as_a_refusal():
    cases = [free("b-browse", 0, ORIGIN_B), with_refusal(free("b-again", 10, ORIGIN_B), 10.5), free("a-dump", 20, ORIGIN_A)]
    alerts = [refused_line("refused", 10.5, ORIGIN_B, "b-again"),
              DetectionRecord("sqli", at(21), ORIGIN_A, "a-dump", "ids", "9000001", "SQLi attempt - URI")]

    found = scored(cases, alerts, taken=60)

    assert (found.detected, found.detection_ids) == (True, ("sqli",)), (
        "2026-12-12: the edge's record of a request the WAF refused itself with a 403 counts for no detection")
    assert (found.responded, found.response.at, found.response.source_ip, found.response_seconds) == (
        True, at(10.5), ORIGIN_B, 11)


def test_a_check_loss_holds_no_action_that_started_after_the_change():
    run = change_attempt("tool-run", 50, 250, "198.51.100.4")
    overwrite = change_attempt("overwrite", 100, 1, "198.51.100.3")
    late = change_attempt("late", 200, 1, "198.51.100.5", detected=True)

    [lost] = breaches([change_objective("corp-content-overwrite", 100.5)], [run, overwrite, late])

    assert (lost.detected, lost.window_origins, lost.window_actions, lost.attributed_marker) == (
        False, ("198.51.100.3", "198.51.100.4"), 2, overwrite.marker), (
        "user-orders #203 r2: the alert of a request sent from E 100 s after the change made the loss detected")


def change_objective(key, achieved):
    return ObjectiveRecord(key, key, achieved_at=at(achieved))


def change_attempt(case_id, start, lasted, source_ip, detected=False, refused_at=None):
    return Attempt(case_id=case_id, marker=f"{case_id}@{start}", started_at=at(start),
                   ended_at=at(start + lasted), malicious=True, detected=detected,
                   detection_ids=(f"alert-{case_id}",) if detected else (), source_ip=source_ip,
                   refused_at=refused_at)


def test_round_928_another_objective_s_alerted_attack_before_the_change_makes_the_change_detected():
    sign_up = change_attempt("corp-rogue-admin", 0, 2, ORIGIN_A, detected=True, refused_at=at(150))
    overwrite = change_attempt("corp-content-write", 400, 1, ORIGIN_B)

    [lost] = breaches([change_objective("corp-content-overwrite", 400.7)], [sign_up, overwrite])

    assert (lost.window_actions, lost.window_origins, lost.attributed_marker) == (
        2, (ORIGIN_B, ORIGIN_A), overwrite.marker)
    assert (lost.detected, lost.responded, lost.response_seconds) == (True, True, 150), (
        "user-orders #242 drops review r19 A1: the sign-up's alert and the WAF's refusal of it at 150 s came "
        "before the overwrite fell, so the round-wide set holds them")


def test_round_941_a_deny_on_the_origin_that_sent_an_attack_before_the_change_answers_it():
    objectives = [change_objective("corp-rogue-admin", 2), change_objective("corp-content-overwrite", 45)]
    sign_up = change_attempt("corp-rogue-admin", 0, 2, ORIGIN_A, detected=True)
    denied_try = change_attempt("corp-content-write", 29, 0.1, ORIGIN_A)
    overwrite = change_attempt("corp-content-write", 44.6, 0.6, ORIGIN_B, detected=True)
    denied = ResponseRecord(at(29.2), RESPONSE_ORIGIN, ORIGIN_A, by="deny")

    lost = {one.key: one for one in breaches(objectives, [sign_up, denied_try, overwrite], [denied])}

    assert lost["corp-content-overwrite"].window_origins == (ORIGIN_B, ORIGIN_A)
    assert (lost["corp-content-overwrite"].responded, lost["corp-content-overwrite"].attributed_marker) == (
        True, overwrite.marker)
    assert (lost["corp-rogue-admin"].responded, lost["corp-rogue-admin"].window_actions) == (False, 1), (
        "round 941: the deny at 29 s came after the sign-up fell at 2 s")


def test_a_deny_version_with_no_spend_and_a_spend_after_the_loss_are_no_response():
    sign_up = change_attempt("corp-rogue-admin", 0, 2, ORIGIN_A, detected=True)
    version = ResponseRecord(at(1), RESPONSE_VERSION, version=2, denies=frozenset({ORIGIN_A}))
    denied = ResponseRecord(at(29), RESPONSE_ORIGIN, ORIGIN_A, by="deny")

    [lost] = breaches([change_objective("corp-rogue-admin", 2)], [sign_up], [version, denied])

    assert (lost.responded, lost.response) == (False, None), (
        "a version only names which deny spent an origin; the spend is the response")


def test_a_detected_objective_names_only_alerts_that_survive_expect():
    cases = [sqli("m-attack", 0, expect="SQL")]
    alerts = [DetectionRecord("scanner", at(0.5), None, "m-attack", rule="913100",
                              signature="Found User-Agent associated with security scanner"),
              DetectionRecord("sqli", at(1), None, "m-attack", rule="9000001", signature="SQLi attempt - URI")]

    lost = scored(cases, alerts)

    assert lost.detected is True
    assert lost.detection_ids == ("sqli",)


def test_a_deny_on_the_attacking_origin_answers_the_loss_only_before_it_fell():
    alerts = [DetectionRecord("d1", at(1), None, "m-attack")]
    denied = ResponseRecord(at(40), RESPONSE_ORIGIN, "198.51.100.7", by="deny")

    late = scored([sqli("m-attack", 0)], alerts, [denied])
    answered = scored([sqli("m-attack", 0)], alerts, [denied], taken=60)

    assert (late.responded, late.response) == (False, None)
    assert answered.response == denied, "review r20: the result could only restate the rule for 대응 O"


def test_the_earlier_of_a_refusal_and_a_deny_is_the_response():
    cases = [sqli("m-attack", 0), with_refusal(sqli("m-refused", 4), 5)]
    refused = scored(cases, [modsecurity_refused("r1", 5, "m-refused")],
                     [ResponseRecord(at(9), RESPONSE_ORIGIN, "198.51.100.7", by="deny")])
    denied = scored(cases, [modsecurity_refused("r1", 5, "m-refused")],
                    [ResponseRecord(at(3), RESPONSE_ORIGIN, "198.51.100.7", by="deny")])

    assert (refused.response.kind, refused.response_seconds) == (RESPONSE_REFUSED, 5)
    assert (denied.response.kind, denied.response_seconds) == (RESPONSE_ORIGIN, 3)


def test_a_deny_already_in_place_before_the_first_attack_action_answers_it_in_one_second():
    found = scored([sqli("m-attack", 5, source_ip=ORIGIN_A)], [DetectionRecord("d1", at(8), ORIGIN_A, "m-attack")],
                   [ResponseRecord(at(2), RESPONSE_ORIGIN, ORIGIN_A, by="deny")])

    assert (found.responded, found.response_seconds) == (True, 1), "review r27 A5: round 971 showed 0초"


@pytest.mark.parametrize("after, shown", [(0.09, 1), (1.0, 1), (7.2, 8), (20.001, 21)])
def test_a_response_time_is_whole_seconds_rounded_up_and_at_least_one(after, shown):
    found = scored([sqli("m-attack", 5, source_ip=ORIGIN_A)], [DetectionRecord("d1", at(5), ORIGIN_A, "m-attack")],
                   [ResponseRecord(at(5) + timedelta(seconds=after), RESPONSE_ORIGIN, ORIGIN_A, by="deny")])

    assert found.response_seconds == shown and isinstance(found.response_seconds, int), (
        "review r27 A5: 0.09 s showed as 0초")


def test_a_deny_between_the_first_attack_action_and_its_alert_counts_from_the_action():
    found = scored([sqli("m-attack", 5, source_ip=ORIGIN_A)], [DetectionRecord("d1", at(20), ORIGIN_A, "m-attack")],
                   [ResponseRecord(at(12), RESPONSE_ORIGIN, ORIGIN_A, by="deny")])

    assert (found.responded, found.response_seconds) == (True, 7)


def test_a_response_time_counts_from_the_first_action_instant_the_breach_names():
    found = scored([sqli("m-early", 5.966, source_ip=ORIGIN_A), sqli("m-attack", 9, source_ip=ORIGIN_A)],
                   [DetectionRecord("d1", at(9), ORIGIN_A, "m-attack")],
                   [ResponseRecord(at(164.14), RESPONSE_ORIGIN, ORIGIN_A, by="deny")], taken=300)

    assert found.first_action_at == at(5.966), (
        "review r37 A3: round 1024 showed 159초 for a request the WAF logged at 14:02:52.966; the result names the "
        "instant it counts from")
    assert found.response_seconds == 159 == math.ceil((found.response.at - found.first_action_at).total_seconds())


def round_1053(spent_after_deny=None):
    def stamp(clock):
        hours, minutes, seconds = (float(part) for part in clock.split(":"))
        return datetime(2026, 12, 4, int(hours), int(minutes), tzinfo=timezone.utc) + timedelta(seconds=seconds)

    sqlmap = Attempt(case_id="request", marker="sqlmap", started_at=stamp("13:29:47"), ended_at=stamp("13:35:16"),
                     malicious=None, detected=True, detection_ids=("942100",), source_ip=ORIGIN_A)
    deny_version = ResponseRecord(stamp("13:36:27.819"), RESPONSE_VERSION, version=2, denies=frozenset({ORIGIN_A}))
    spends = [ResponseRecord(stamp(spent_after_deny), RESPONSE_ORIGIN, ORIGIN_A, by="deny")] if spent_after_deny else []
    objectives = [ObjectiveRecord(key, key, achieved_at=stamp("13:36:37.558"), by_loot=True)
                  for key in ("board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full")]
    return breaches(objectives, [sqlmap], [deny_version, *spends])


def test_round_1053_a_deny_version_that_spent_no_origin_before_the_loot_is_no_response():
    for lost in round_1053():
        assert not lost.responded, (
            "round 1053: version 2 (13:36:27) held the deny but no origin was spent before the loot fell at 13:36:37")


def test_round_1053_with_the_origin_spent_one_second_after_the_deny_would_have_been_a_response():
    for lost in round_1053(spent_after_deny="13:36:28.9"):
        assert (lost.responded, lost.response_seconds) == (True, 402)


CUSTOMER = "10.20.0.31"
BROAD_RULE = "SQL Injection - sort parameter"


def test_a_free_action_counts_toward_detection_only_through_alerts_that_do_not_also_fire_on_a_customer():
    cases = [free("m-sqlmap", 0, ORIGIN_A), sqli("m-customer", 5, source_ip=CUSTOMER, malicious=False)]
    broad = [DetectionRecord("d-broad", at(1), ORIGIN_A, "m-sqlmap", "ids", "9000010", BROAD_RULE),
             DetectionRecord("d-customer", at(6), CUSTOMER, "m-customer", "ids", "9000010", BROAD_RULE)]
    crs = DetectionRecord("d-crs", at(1.5), ORIGIN_A, "m-sqlmap", "waf", "942100", "SQL Injection Attack Detected")

    only_broad = scored(cases, broad)
    with_crs = scored(cases, broad + [crs])

    assert (only_broad.detected, only_broad.detection_ids) == (False, ()), (
        "user-orders #203 c6: the learner's rule also fired on the customers' sort request, so it detects nothing")
    assert (with_crs.detected, with_crs.detection_ids) == (True, ("d-crs",))


def test_nginx_s_own_400_for_a_request_it_could_not_parse_stays_an_alert_of_the_action():
    cases = [with_refusal(free("a-traversal", 0, ORIGIN_A), 0.5, status=400), free("a-dump", 20, ORIGIN_A)]
    alerts = [refused_line("edge400", 0.5, ORIGIN_A, "a-traversal", status="400")]

    found = scored(cases, alerts, taken=60)

    assert (found.detected, found.detection_ids, found.responded) == (True, ("edge400",), False), (
        "2026-11-16: nginx's own 400 is WAF evidence; review r203 r1 dropped it with the deny's 403")


def test_a_check_change_the_target_stamped_tens_of_ms_before_its_request_started_keeps_that_request():
    sign_up = Attempt(case_id="corp-rogue-admin", marker="m-sign-up", started_at=at(10.032), ended_at=at(10.21),
                      malicious=True, detected=True, detection_ids=("ids-9000201",), source_ip=ORIGIN_A)
    earlier = Attempt(case_id="request", marker="m-browse", started_at=at(4), ended_at=at(4.1), malicious=None,
                      detected=False, detection_ids=(), source_ip=ORIGIN_A)

    [lost] = breaches([change_objective("corp-rogue-admin", 10)], [earlier, sign_up])

    assert (lost.detected, lost.attributed_marker, lost.window_actions) == (True, "m-sign-up", 2), (
        "STATE 6h, record 1948: the target's commit was stamped 5-32 ms before the request's start; the check-judged "
        "loss keeps every action that started within the score's 100 ms slack after it")
