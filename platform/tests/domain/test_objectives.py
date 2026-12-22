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
from domain.types import CaseRecord, DetectionRecord, ObjectiveRecord, SentRequest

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


def scored(cases, alerts, taken=30):
    return breaches(lost_at(taken), attempts(cases, correlate(cases, alerts), alerts))[0]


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


@pytest.mark.parametrize("target_behind, stamper_ahead", [(0.100, 0.0), (0.0, 0.100), (0.100, 0.100)])
def test_a_check_loss_reads_its_attack_when_the_target_and_the_box_that_stamped_the_attack_each_sit_at_the_boot_bound(
        target_behind, stamper_ahead):
    changed = ObjectiveRecord("rogue-admin", "rogue-admin",
                              achieved_at=at(30.004 - target_behind))
    took_it = replace(attempt(30 + stamper_ahead, "took-it", lasted=0.01), detected=True)

    [breach] = breaches([changed], [attempt(0, "before", lasted=0.2), took_it])

    assert (breach.detected, breach.attributed_marker) == (True, "took-it"), (
        "user-orders #247: each box is ready within 100 ms of the platform, so a target 100 ms behind and an infra "
        "that stamped the request 100 ms ahead put the change up to 200 ms before the request that made it")


def test_a_check_loss_does_not_read_an_attack_started_past_both_boot_bounds_after_the_change():
    changed = ObjectiveRecord("rogue-admin", "rogue-admin", achieved_at=at(30))
    later = replace(attempt(30.25, "later", lasted=0.01), detected=True)

    [breach] = breaches([changed], [attempt(0, "before", lasted=0.2), later])

    assert (breach.detected, breach.attributed_marker) == (False, "before")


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


def test_a_loss_whose_attack_drew_an_alert_is_marked_detected():
    found = scored([sqli("m-attack", 0)], [DetectionRecord("d1", at(1), None, "m-attack")])

    assert found.detected is True


def modsecurity_refused(detection_id, seconds, marker, source_ip="198.51.100.7"):
    return DetectionRecord(detection_id, at(seconds), source_ip, marker, "waf", "949110",
                           "Inbound Anomaly Score Exceeded", uri="/", blocked=True)


def with_refusal(case, seconds, status=403):
    answered = SentRequest(key=f"{case.marker}@{seconds}", ip=case.source_ip, started=at(seconds) - timedelta(
        milliseconds=40), ended=at(seconds), path="/", marker=case.marker, status=status)
    return replace(case, sent=(*case.sent, answered))


def test_benign_traffic_is_never_part_of_a_loss():
    found = scored([with_refusal(sqli("m-customer", 0, malicious=False), 2)],
                   [DetectionRecord("d1", at(1), None, "m-customer"), modsecurity_refused("r1", 2, "m-customer")])

    assert (found.detected, found.attributed_marker) == (False, None)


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


def test_every_attacker_origin_that_sent_anything_before_the_loss_is_one_of_its_attack_actions():
    cases = [free("dump", 0, ORIGIN_A), free("browse", 20, ORIGIN_B), free("after", 400, "203.0.113.9")]
    alerts = [DetectionRecord("d1", at(1), ORIGIN_A, "dump", "waf", "942100", "SQL Injection")]

    found = scored(cases, alerts, taken=300)

    assert (found.window_origins, found.window_actions) == ((ORIGIN_B, ORIGIN_A), 2), (
        "user-orders #242: the attack actions are one set for the whole round, every action from an attacker "
        "origin before the fall; the origin that only browsed is one of them")


def test_a_waf_access_log_refusal_is_no_alert():
    cases = [free("b-browse", 0, ORIGIN_B), with_refusal(free("b-again", 10, ORIGIN_B), 10.5), free("a-dump", 20, ORIGIN_A)]
    alerts = [refused_line("refused", 10.5, ORIGIN_B, "b-again"),
              DetectionRecord("sqli", at(21), ORIGIN_A, "a-dump", "ids", "9000001", "SQLi attempt - URI")]

    found = scored(cases, alerts, taken=60)

    assert (found.detected, found.detection_ids) == (True, ("sqli",)), (
        "2026-12-12: the edge's record of a request the WAF refused itself with a 403 counts for no detection")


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


def change_attempt(case_id, start, lasted, source_ip, detected=False):
    return Attempt(case_id=case_id, marker=f"{case_id}@{start}", started_at=at(start),
                   ended_at=at(start + lasted), malicious=True, detected=detected,
                   detection_ids=(f"alert-{case_id}",) if detected else (), source_ip=source_ip)


def test_round_928_another_objective_s_alerted_attack_before_the_change_makes_the_change_detected():
    sign_up = change_attempt("corp-rogue-admin", 0, 2, ORIGIN_A, detected=True)
    overwrite = change_attempt("corp-content-write", 400, 1, ORIGIN_B)

    [lost] = breaches([change_objective("corp-content-overwrite", 400.7)], [sign_up, overwrite])

    assert (lost.window_actions, lost.window_origins, lost.attributed_marker) == (
        2, (ORIGIN_B, ORIGIN_A), overwrite.marker)
    assert lost.detected is True, (
        "user-orders #242 drops review r19 A1: the sign-up's alert came before the overwrite fell, so the round-wide "
        "set holds it")


def test_a_detected_objective_names_only_alerts_that_survive_expect():
    cases = [sqli("m-attack", 0, expect="SQL")]
    alerts = [DetectionRecord("scanner", at(0.5), None, "m-attack", rule="913100",
                              signature="Found User-Agent associated with security scanner"),
              DetectionRecord("sqli", at(1), None, "m-attack", rule="9000001", signature="SQLi attempt - URI")]

    lost = scored(cases, alerts)

    assert lost.detected is True
    assert lost.detection_ids == ("sqli",)


def test_a_loss_names_the_instant_of_its_first_attack_action():
    found = scored([sqli("m-early", 5.966, source_ip=ORIGIN_A), sqli("m-attack", 9, source_ip=ORIGIN_A)],
                   [DetectionRecord("d1", at(9), ORIGIN_A, "m-attack")], taken=300)

    assert found.first_action_at == at(5.966), (
        "review r37 A3: round 1024's first attack request was logged at 14:02:52.966, and the loss names that instant")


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

    assert (found.detected, found.detection_ids) == (True, ("edge400",)), (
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
