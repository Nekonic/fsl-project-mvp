import math
from datetime import datetime, timedelta, timezone

import pytest

from domain.scoring.correlate import correlate
from domain.scoring.objectives import (
    Attempt,
    VERSION_BEFORE_ATTACK,
    attempts,
    attribute,
    breaches,
)
from domain.types import RESPONSE_ORIGIN, RESPONSE_VERSION, CaseRecord, DetectionRecord, ObjectiveRecord, ResponseRecord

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


def test_the_target_s_own_stamp_bounds_the_window():
    stamped = T0 + timedelta(seconds=75)

    assert attribute(stamped, [attempt(0, lasted=0.02)], earliest=stamped - timedelta(milliseconds=100),
                     latest=stamped + timedelta(milliseconds=101)) is None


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


def refusing(seconds, *markers):
    return ResponseRecord(at(seconds), RESPONSE_VERSION, replayed=frozenset(markers), refused=frozenset(markers))


def test_a_version_applied_after_the_first_action_answers_a_loss_no_alert_saw():
    found = scored([sqli("m-attack", 0)], [], [refusing(10, "m-attack")])

    assert (found.detected, found.responded, found.response_seconds) == (False, True, 10.0), (
        "user 2026-12-03: the response time is a number whenever the loss was answered")


def test_a_version_answers_a_loss_only_when_its_test_replayed_the_attack_s_requests_and_refused_them():
    cases = [sqli("m-attack", 0), sqli("m-probe", 3)]
    untested = ResponseRecord(at(10), RESPONSE_VERSION)
    other = refusing(10, "m-elsewhere")
    let_through = ResponseRecord(at(10), RESPONSE_VERSION, replayed=frozenset({"m-attack", "m-probe"}),
                                 refused=frozenset({"m-attack"}))

    assert [scored(cases, [], [one]).responded for one in (untested, other, let_through)] == [False, False, False]
    assert scored(cases, [], [refusing(10, "m-attack", "m-probe")]).responded is True


def test_a_plain_request_the_waf_let_through_does_not_cancel_a_version_that_refused_the_attack():
    cases = [sqli("m-attack", 0), sqli("m-noise", 5, malicious=None)]
    refused_attack = ResponseRecord(at(10), RESPONSE_VERSION, replayed=frozenset({"m-attack", "m-noise"}),
                                    refused=frozenset({"m-attack"}))

    assert scored(cases, [DetectionRecord("d1", at(1), None, "m-attack")], [refused_attack]).responded is True


def test_a_version_applied_before_the_first_alert_is_no_response_to_it():
    found = scored([sqli("m-attack", 5)], [DetectionRecord("d1", at(8), None, "m-attack")],
                   [refusing(6, "m-attack")])

    assert found.responded is False


def test_the_response_time_runs_from_the_first_attack_action_to_the_first_response():
    found = scored([sqli("m-attack", 0)], [DetectionRecord("d1", at(1), None, "m-attack")],
                   [refusing(25, "m-attack"), ResponseRecord(at(13), RESPONSE_ORIGIN, "198.51.100.7", by="deny")])

    assert (found.responded, found.response_seconds) == (True, 13.0), (
        "user 2026-12-03 \"1번으로 하고\": from the objective's first attack action, not its first alert")


def test_a_deny_on_the_attacking_origin_before_the_theft_answers_it():
    found = scored([sqli("m-attack", 0)], [DetectionRecord("d1", at(1), None, "m-attack")],
                   [ResponseRecord(at(13), RESPONSE_ORIGIN, "198.51.100.7", by="deny")])

    assert (found.responded, found.response_seconds) == (True, 13)


def test_a_limit_req_on_the_attacking_origin_before_the_theft_is_no_response():
    found = scored([sqli("m-attack", 0)], [DetectionRecord("d1", at(1), None, "m-attack")],
                   [ResponseRecord(at(13), RESPONSE_ORIGIN, "198.51.100.7", by="limit_req")])

    assert (found.responded, found.response_seconds, found.missed) == (False, None, ()), (
        "user 2026-12-08 \"deny만 대응 O (추천)\": limit_req only slows the origin, the attacker keeps it")


def test_a_version_whose_replay_refused_the_attack_answers_it_beside_a_limit_req_spend():
    found = scored([sqli("m-attack", 0)], [DetectionRecord("d1", at(1), None, "m-attack")],
                   [ResponseRecord(at(13), RESPONSE_ORIGIN, "198.51.100.7", by="limit_req"),
                    refusing(25, "m-attack")])

    assert (found.responded, found.response_seconds) == (True, 25)


def test_spending_another_origin_or_acting_after_the_theft_is_no_response():
    found = scored([sqli("m-attack", 0)], [DetectionRecord("d1", at(1), None, "m-attack")],
                   [ResponseRecord(at(10), RESPONSE_ORIGIN, "203.0.113.9", by="deny"), refusing(31, "m-attack")])

    assert found.responded is False


def test_benign_traffic_is_never_part_of_a_loss():
    found = scored([sqli("m-customer", 0, malicious=False)], [DetectionRecord("d1", at(1), None, "m-customer")],
                   [refusing(10, "m-customer")])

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


def test_spending_the_origin_that_dumped_the_table_answers_loot_submitted_minutes_later_from_another():
    cases = [free("dump", 0, ORIGIN_A), free("browse", 280, ORIGIN_B)]
    alerts = [DetectionRecord("d1", at(1), ORIGIN_A, "dump", "waf", "942100", "SQL Injection")]
    spent = [ResponseRecord(at(60), RESPONSE_ORIGIN, ORIGIN_A, by="deny")]

    found = scored(cases, alerts, spent, taken=300)

    assert (found.detected, found.responded, found.response_seconds) == (True, True, 60.0)
    assert found.window_origins == (ORIGIN_A,)


def test_an_origin_that_sent_no_attack_is_not_the_objective_s_while_another_origin_s_attack_alerted():
    cases = [free("dump", 0, ORIGIN_A), free("browse", 20, ORIGIN_B)]
    alerts = [DetectionRecord("d1", at(1), ORIGIN_A, "dump", "waf", "942100", "SQL Injection")]

    found = scored(cases, alerts, [ResponseRecord(at(25), RESPONSE_ORIGIN, ORIGIN_B, by="deny")], taken=300)

    assert (found.responded, found.window_origins, found.window_actions) == (False, (ORIGIN_A,), 1)


def test_a_declared_attack_case_makes_its_origin_the_objective_s_without_an_alert():
    cases = [sqli("case", 0, source_ip=ORIGIN_A), free("browse", 20, ORIGIN_B)]

    found = scored(cases, [], [ResponseRecord(at(10), RESPONSE_ORIGIN, ORIGIN_A, by="deny")], taken=300)

    assert (found.responded, found.window_origins) == (True, (ORIGIN_A,))


def test_with_no_alert_and_no_attack_case_every_attacker_origin_before_the_loss_is_the_objective_s():
    cases = [free("a1", 0, ORIGIN_A), free("b1", 100, ORIGIN_B), free("b2", 400, ORIGIN_B)]

    found = scored(cases, [], [ResponseRecord(at(200), RESPONSE_ORIGIN, ORIGIN_B, by="deny")], taken=300)

    assert (found.responded, found.window_origins, found.window_actions) == (True, (ORIGIN_B, ORIGIN_A), 2)


def test_a_loss_without_a_response_names_what_the_defender_did_and_why_none_of_it_counted():
    from domain.scoring.objectives import Missed

    alerts = [DetectionRecord("d1", at(5), None, "m-attack")]
    responses = [ResponseRecord(at(2), RESPONSE_VERSION, replayed=frozenset({"m-attack"}),
                                refused=frozenset({"m-attack"}), version=2),
                 ResponseRecord(at(10), RESPONSE_ORIGIN, "203.0.113.9", by="deny"),
                 ResponseRecord(at(12), RESPONSE_VERSION, replayed=frozenset({"m-attack"}), version=3),
                 ResponseRecord(at(40), RESPONSE_ORIGIN, "198.51.100.7", by="deny"),
                 ResponseRecord(at(45), RESPONSE_VERSION, replayed=frozenset({"m-attack"}),
                                refused=frozenset({"m-attack"}), version=4),
                 ResponseRecord(at(50), RESPONSE_VERSION, replayed=frozenset({"m-attack"}),
                                refused=frozenset({"m-attack"}), version=5)]

    found = scored([sqli("m-attack", 1)], alerts, responses)

    assert found.responded is False
    assert found.window_origins == ("198.51.100.7",)
    assert found.missed == (Missed("version_before_alert", at(2), version=2, attacks=1, attacks_refused=1),
                            Missed("other_origin_spent", at(10), ip="203.0.113.9", by="deny"),
                            Missed("version_did_not_refuse", at(12), version=3, attacks=1, attacks_refused=0),
                            Missed("origin_spent_after_loss", at(40), ip="198.51.100.7", by="deny"),
                            Missed("version_after_loss", at(45), version=4, attacks=1, attacks_refused=1),
                            Missed("version_after_loss", at(50), version=5, attacks=1, attacks_refused=1)), (
        "review r24 A5: every WAF version line carries how many of the attack its test replayed and refused")


def test_every_waf_version_after_the_loss_is_its_own_line_with_how_many_attacks_it_refused():
    from domain.scoring.objectives import Missed

    alerts = [DetectionRecord("d1", at(1), None, "m-attack")]
    responses = [ResponseRecord(at(40), RESPONSE_VERSION, replayed=frozenset({"m-attack"}), version=2),
                 ResponseRecord(at(50), RESPONSE_VERSION, replayed=frozenset({"m-attack"}),
                                refused=frozenset({"m-attack"}), version=3)]

    found = scored([sqli("m-attack", 0)], alerts, responses)

    assert found.missed == (Missed("version_after_loss", at(40), version=2, attacks=1, attacks_refused=0),
                            Missed("version_after_loss", at(50), version=3, attacks=1, attacks_refused=1)), (
        "review r25 A1: round 963 showed WAF 2 that let the attack through and dropped WAF 3 that refused it")


def test_a_loss_with_no_attack_action_before_it_says_so_and_a_responded_loss_names_nothing_missed():
    from domain.scoring.objectives import Missed

    assert scored([], []).missed == (Missed("no_actions"),)
    assert scored([sqli("m-attack", 0)], [], [refusing(10, "m-attack")]).missed == ()


def test_a_responded_loss_still_names_the_earlier_waf_version_that_did_not_count_and_how_many_attacks_passed_it():
    from domain.scoring.objectives import Missed

    markers = [f"m{n}" for n in range(3)]
    cases = [sqli(marker, n) for n, marker in enumerate(markers)]
    alerts = [DetectionRecord(f"d{n}", at(n + 1), None, marker) for n, marker in enumerate(markers)]
    responses = [ResponseRecord(at(12), RESPONSE_VERSION, replayed=frozenset(markers), refused=frozenset(markers[:2]),
                                version=2),
                 ResponseRecord(at(20), RESPONSE_ORIGIN, "198.51.100.7", by="deny")]

    found = scored(cases, alerts, responses)

    assert found.responded is True
    assert found.missed == (Missed("version_did_not_refuse", at(12), version=2, attacks=3, attacks_refused=2),), (
        "review r23 A7: WAF 2 went live before the loss, refused 1178 of 1196 alerted attacks, and no line said why")


def change_objective(key, achieved, cases, earliest=None, latest=None):
    return ObjectiveRecord(key, key, achieved_at=at(achieved), earliest=earliest, latest=latest,
                           cases=cases)


def change_attempt(case_id, start, lasted, source_ip, detected=False):
    return Attempt(case_id=case_id, marker=f"{case_id}@{start}", started_at=at(start),
                   ended_at=at(start + lasted), malicious=True, detected=detected,
                   detection_ids=(f"alert-{case_id}",) if detected else (), source_ip=source_ip,
                   first_alert_at=at(start) if detected else None)


def test_a_w2_change_whose_window_was_not_stored_takes_the_action_that_overlaps_it_not_the_origin_s_others():
    sign_up = change_attempt("corp-rogue-admin", 0, 2, "5.188.10.10", detected=True)
    overwrite = change_attempt("corp-content-write", 400, 1, "181.8.0.10")
    version = ResponseRecord(at=at(150), kind=RESPONSE_VERSION, replayed=frozenset({sign_up.marker}),
                             refused=frozenset({sign_up.marker}), version=2)

    [lost] = breaches([change_objective("corp-content-overwrite", 400.7, ("corp-content-write",))], [sign_up, overwrite],
                      [version])

    assert (lost.window_actions, lost.window_origins, lost.attributed_marker) == (1, ("181.8.0.10",), overwrite.marker)
    assert (lost.detected, lost.responded) == (False, False), (
        "round 928: the sign-up attack's alert and the version that refused it are another objective's")


def test_with_no_overlapping_action_an_origin_s_other_objective_cases_are_not_this_objective_s_attack():
    objectives = [change_objective("corp-rogue-admin", 2, ("corp-rogue-admin",), at(0), at(2)),
                  change_objective("corp-content-overwrite", 900, ("corp-content-write",))]
    sign_up = change_attempt("corp-rogue-admin", 0, 2, "5.188.10.10", detected=True)
    overwrite = change_attempt("corp-content-write", 400, 1, "5.188.10.10")
    version = ResponseRecord(at=at(150), kind=RESPONSE_VERSION, replayed=frozenset({sign_up.marker}),
                             refused=frozenset({sign_up.marker}), version=2)

    lost = {one.key: one for one in breaches(objectives, [sign_up, overwrite], [version])}

    assert lost["corp-content-overwrite"].window_actions == 1
    assert not lost["corp-content-overwrite"].detected and not lost["corp-content-overwrite"].responded
    assert lost["corp-rogue-admin"].detected


def test_a_version_whose_test_never_replayed_the_alerted_attack_says_so_rather_than_that_it_let_it_through():
    plain = Attempt(case_id="request", marker="plain", started_at=at(0), ended_at=at(1), malicious=None,
                    detected=False, detection_ids=(), source_ip="5.188.10.10")
    dump = change_attempt("board-sqli-orderby-sqlmap", 10, 200, "5.188.10.10", detected=True)
    version = ResponseRecord(at=at(100), kind=RESPONSE_VERSION, replayed=frozenset({"plain"}), refused=frozenset(),
                             version=2)
    objective = ObjectiveRecord("board-auth-user-partial", "partial", achieved_at=at(300),
                                by_loot=True)

    [lost] = breaches([objective], [plain, dump], [version])

    assert not lost.responded
    assert [one.why for one in lost.missed] == ["version_not_replayed"], (
        "round 930: the sqlmap run was still going when version 2 was tested, so its requests were never replayed")


def test_a_detected_objective_names_only_alerts_that_survive_expect():
    cases = [sqli("m-attack", 0, expect="SQL")]
    alerts = [DetectionRecord("scanner", at(0.5), None, "m-attack", rule="913100",
                              signature="Found User-Agent associated with security scanner"),
              DetectionRecord("sqli", at(1), None, "m-attack", rule="9000001", signature="SQLi attempt - URI")]

    lost = scored(cases, alerts)

    assert lost.detected is True
    assert lost.detection_ids == ("sqli",)


def test_a_spent_origin_names_how_it_was_spent_whether_it_answered_the_loss_or_came_too_late():
    from domain.scoring.objectives import Missed

    alerts = [DetectionRecord("d1", at(1), None, "m-attack")]
    denied = ResponseRecord(at(40), RESPONSE_ORIGIN, "198.51.100.7", by="deny")

    late = scored([sqli("m-attack", 0)], alerts, [denied])
    answered = scored([sqli("m-attack", 0)], alerts, [denied], taken=60)

    assert late.missed == (Missed("origin_spent_after_loss", at(40), ip="198.51.100.7", by="deny"),)
    assert answered.response == denied, "review r20: the result could only restate the rule for 대응 O"


def test_a_version_that_answered_the_loss_is_named_with_its_number_and_time():
    version = ResponseRecord(at(10), RESPONSE_VERSION, replayed=frozenset({"m-attack"}),
                             refused=frozenset({"m-attack"}), version=2)

    assert scored([sqli("m-attack", 0)], [DetectionRecord("d1", at(1), None, "m-attack")], [version]).response == version


def test_a_version_live_before_the_first_action_of_a_loss_no_alert_saw_has_a_reason_of_its_own():
    from domain.scoring.objectives import Missed

    found = scored([sqli("m-attack", 5)], [], [refusing(2, "m-attack")])

    assert found.missed == (Missed("version_before_attack", at(2), refused_attack=True, attacks=1,
                                   attacks_refused=1),)


def test_an_origin_that_sent_this_objective_s_attack_before_the_loss_counts_though_another_made_the_change():
    objectives = [change_objective("corp-rogue-admin", 2, ("corp-rogue-admin",), at(0), at(2)),
                  change_objective("corp-content-overwrite", 45, ("corp-content-write",), at(44.5), at(45.2))]
    sign_up = change_attempt("corp-rogue-admin", 0, 2, "5.188.10.10", detected=True)
    denied_try = change_attempt("corp-content-write", 29, 0.1, "5.188.10.10")
    overwrite = change_attempt("corp-content-write", 44.6, 0.6, "181.8.0.10", detected=True)
    denied = ResponseRecord(at(29.2), RESPONSE_ORIGIN, "5.188.10.10", by="deny")

    lost = {one.key: one for one in breaches(objectives, [sign_up, denied_try, overwrite], [denied])}

    assert lost["corp-content-overwrite"].window_origins == ("181.8.0.10", "5.188.10.10")
    assert lost["corp-content-overwrite"].responded, "round 941: the origin that sent the same attack was denied"
    assert lost["corp-content-overwrite"].attributed_marker == overwrite.marker


def test_a_version_that_only_added_a_deny_is_one_line_with_the_deny_it_set():
    from domain.scoring.objectives import Missed

    sign_up = change_attempt("corp-rogue-admin", 0, 2, "5.188.10.10", detected=True)
    version = ResponseRecord(at(23), RESPONSE_VERSION, replayed=frozenset({sign_up.marker}), refused=frozenset(),
                             version=2, denies=frozenset({"5.188.10.10"}))
    denied = ResponseRecord(at(29), RESPONSE_ORIGIN, "5.188.10.10", by="deny")

    [lost] = breaches([change_objective("corp-rogue-admin", 2, ("corp-rogue-admin",), at(0), at(2))], [sign_up],
                      [version, denied])

    assert lost.missed == (Missed("origin_spent_after_loss", at(29), ip="5.188.10.10", version=2, by="deny",
                                  version_at=at(23)),), (
        "round 941: version 2 and its deny were one change, listed twice; review r24 A4: deny함 at the version's time")


def test_a_version_live_before_the_attack_was_sent_says_so_even_when_the_attack_then_drew_an_alert():
    from domain.scoring.objectives import Missed

    sign_up = change_attempt("corp-rogue-admin", 0, 2, "5.188.10.10", detected=True)
    overwrite = change_attempt("corp-content-write", 120, 1, "5.188.10.10", detected=True)
    version = ResponseRecord(at(110), RESPONSE_VERSION, replayed=frozenset({sign_up.marker}),
                             refused=frozenset({sign_up.marker}), version=2)
    objectives = [change_objective("corp-rogue-admin", 2, ("corp-rogue-admin",), at(0), at(2)),
                  change_objective("corp-content-overwrite", 120.7, ("corp-content-write",), at(119.9), at(121))]

    lost = {one.key: one for one in breaches(objectives, [sign_up, overwrite], [version])}

    assert lost["corp-content-overwrite"].missed == (Missed("version_before_attack", at(110), version=2,
                                                            refused_attack=False, attacks=0, attacks_refused=0),), (
        "round 937: version 2 refused only the sign-up and was live before the overwrite was sent; "
        "review r24 A5: round 956 left attacks null on this line")


def test_a_version_between_the_attack_and_its_alert_that_did_not_refuse_it_says_it_did_not():
    late_alert = Attempt(case_id="sqli", marker="m-attack", started_at=at(0), ended_at=at(60), malicious=True,
                         detected=True, detection_ids=("d1",), source_ip="198.51.100.7", first_alert_at=at(50))
    version = ResponseRecord(at(20), RESPONSE_VERSION, replayed=frozenset({"m-attack"}), refused=frozenset(),
                             version=2)

    [lost] = breaches(lost_at(90), [late_alert], [version])

    assert [one.why for one in lost.missed] == ["version_did_not_refuse"]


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

    assert (found.responded, found.response_seconds) == (True, 7.0)


def test_a_version_live_before_the_attack_says_whether_its_test_refused_that_attack():
    cases = [sqli("m-attack", 5)]
    let_through = ResponseRecord(at(2), RESPONSE_VERSION, version=2)
    refused = ResponseRecord(at(2), RESPONSE_VERSION, replayed=frozenset({"m-attack"}),
                             refused=frozenset({"m-attack"}), version=3)

    (missed,) = scored(cases, [], [let_through]).missed
    (stopped,) = scored(cases, [], [refused]).missed

    assert (missed.why, missed.refused_attack) == (VERSION_BEFORE_ATTACK, False), (
        "review r22 A3: the line says the version did not stop this attack")
    assert (stopped.why, stopped.refused_attack) == (VERSION_BEFORE_ATTACK, True)


def test_a_response_time_counts_from_the_first_action_instant_the_breach_names():
    found = scored([sqli("m-early", 5.966, source_ip=ORIGIN_A), sqli("m-attack", 9, source_ip=ORIGIN_A)],
                   [DetectionRecord("d1", at(9), ORIGIN_A, "m-attack")],
                   [ResponseRecord(at(164.14), RESPONSE_ORIGIN, ORIGIN_A, by="deny")], taken=300)

    assert found.first_action_at == at(5.966), (
        "review r37 A3: round 1024 showed 159초 beside a debrief whose command row read 14:02:51 for a request "
        "the WAF logged at 14:02:52.966; the result names the instant it counts from")
    assert found.response_seconds == 159 == math.ceil((found.response.at - found.first_action_at).total_seconds())


ROUND_1053_START = datetime(2026, 12, 4, 13, 29, 47, tzinfo=timezone.utc)


def round_1053(spent_after_deny=None):
    def stamp(clock):
        hours, minutes, seconds = (float(part) for part in clock.split(":"))
        return datetime(2026, 12, 4, int(hours), int(minutes), tzinfo=timezone.utc) + timedelta(seconds=seconds)

    sqlmap = Attempt(case_id="request", marker="sqlmap", started_at=stamp("13:29:47"), ended_at=stamp("13:35:16"),
                     malicious=None, detected=True, detection_ids=("942100",), source_ip=ORIGIN_A,
                     first_alert_at=stamp("13:29:55"))
    deny_version = ResponseRecord(stamp("13:36:27.819"), RESPONSE_VERSION, replayed=frozenset({"sqlmap"}),
                                  refused=frozenset(), version=2, denies=frozenset({ORIGIN_A}))
    spends = [ResponseRecord(stamp(spent_after_deny), RESPONSE_ORIGIN, ORIGIN_A, by="deny")] if spent_after_deny else []
    objectives = [ObjectiveRecord(key, key, achieved_at=stamp("13:36:37.558"), by_loot=True)
                  for key in ("board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full")]
    return breaches(objectives, [sqlmap], [deny_version, *spends])


def test_round_1053_a_deny_no_request_met_before_the_loot_is_no_response_and_says_the_deny_was_not_met():
    from domain.scoring.objectives import Missed

    for lost in round_1053():
        assert not lost.responded, (
            "round 1053: 5.188.10.10 sent nothing after 13:35:16, so the deny of version 2 (13:36:27) refused nothing "
            "before the loot fell at 13:36:37; no origin was spent")
        assert lost.missed == (Missed("version_deny_not_met", ROUND_1053_START.replace(minute=36, second=27,
                                                                                       microsecond=819000),
                                      version=2, attacks=1, attacks_refused=0),), (
            "review r47 S1: the line said version_did_not_refuse while its rule test showed deny로 막힘 3,441")


def test_round_1053_with_a_403_one_second_after_the_deny_would_have_been_a_response():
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


def refused_line(detection_id, seconds, source_ip, marker, status="403"):
    return DetectionRecord(detection_id, at(seconds), source_ip, marker, "waf", status, f"{status} GET / HTTP/1.1",
                           uri="/", blocked=True)


def test_a_waf_access_log_refusal_is_no_alert_so_a_denied_origin_that_sent_no_attack_is_not_the_objective_s():
    cases = [free("b-browse", 0, ORIGIN_B), free("b-again", 10, ORIGIN_B), free("a-dump", 20, ORIGIN_A)]
    alerts = [refused_line("refused", 10.5, ORIGIN_B, "b-again"),
              DetectionRecord("sqli", at(21), ORIGIN_A, "a-dump", "ids", "9000001", "SQLi attempt - URI")]

    found = scored(cases, alerts, [ResponseRecord(at(10.5), RESPONSE_ORIGIN, ORIGIN_B, by="deny")], taken=60)

    assert (found.detected, found.detection_ids, found.window_origins, found.responded) == (
        True, ("sqli",), (ORIGIN_A,), False), (
        "user-orders #203 r1: the 403 of B's deny made B an attacking origin and its deny a response to A's dump")


def test_a_waf_access_log_refusal_does_not_open_the_response_clock():
    cases = [free("a-first", 0, ORIGIN_A), free("a-dump", 40, ORIGIN_A)]
    alerts = [refused_line("denied", 5, ORIGIN_A, "a-first"),
              DetectionRecord("sqli", at(40.5), ORIGIN_A, "a-dump", "ids", "9000001", "SQLi attempt - URI")]

    found = scored(cases, alerts, [refusing(20, "a-first", "a-dump")], taken=60)

    assert found.responded is False


SCANNER = "Found User-Agent associated with security scanner"


def test_the_response_clock_opens_at_the_first_alert_of_the_actions_even_one_that_does_not_survive_expect():
    cases = [sqli("m-tampered", 0, expect="SQL"), sqli("m-next", 40, expect="SQL")]
    alerts = [DetectionRecord("scanner", at(0.5), None, "m-tampered", "waf", "913100", SCANNER),
              DetectionRecord("sqli", at(40.5), None, "m-next", "waf", "942100", "SQL Injection Attack Detected")]

    found = scored(cases, alerts, [refusing(20, "m-tampered", "m-next")], taken=60)

    assert (found.responded, found.response_seconds) == (True, 20), (
        "user-orders #203 c7: the defender saw 913100 at 0.5 s and set version 2 at 20 s; the debrief said it came "
        "before any alert because only the SQL alert at 40.5 s opened the clock")


@pytest.mark.parametrize("second, version_at, responded", [
    (("920320", "Missing User Agent Header"), 3, False),
    (("920320", "Missing User Agent Header"), 20, True),
    (("942100", "SQL Injection Attack Detected"), 20, True),
])
def test_a_waf_version_between_two_alerts_of_one_action_counts_from_the_earlier(second, version_at, responded):
    cases = [CaseRecord("sqli", "sqli", True, "marker", "m-run", ORIGIN_A, at(0), at(60), expect="SQL")]
    alerts = [DetectionRecord("first", at(5), ORIGIN_A, "m-run", "waf", "913100", SCANNER),
              DetectionRecord("second", at(40), ORIGIN_A, "m-run", "waf", *second)]

    found = scored(cases, alerts, [refusing(version_at, "m-run")], taken=90)

    assert found.responded is responded, (
        "user-orders #203 r4: the clock opens at the earliest alert of the action, whether or not it survives "
        "expect; the first action's start only when no alert came at all")


def test_a_check_loss_s_stored_window_holds_no_action_that_started_after_the_change():
    run = change_attempt("tool-run", 50, 250, "198.51.100.4")
    overwrite = change_attempt("overwrite", 100, 1, "198.51.100.3")
    late = change_attempt("late", 200, 1, "198.51.100.5", detected=True)
    changed = change_objective("corp-content-overwrite", 100.5, (), at(49.9), at(300.1))

    [lost] = breaches([changed], [run, overwrite, late])

    assert (lost.detected, lost.window_origins, lost.window_actions) == (
        False, ("198.51.100.3", "198.51.100.4"), 2), (
        "user-orders #203 r2: the alert of a request sent from E 100 s after the change made the loss detected")


def test_nginx_s_own_400_for_a_request_it_could_not_parse_stays_an_alert_of_the_action():
    cases = [free("a-traversal", 0, ORIGIN_A), free("a-dump", 20, ORIGIN_A)]
    alerts = [refused_line("edge400", 0.5, ORIGIN_A, "a-traversal", status="400")]

    found = scored(cases, alerts, taken=60)

    assert (found.detected, found.detection_ids) == (True, ("edge400",)), (
        "2026-11-16: nginx's own 400 is WAF evidence; review r203 r1 dropped it with the deny's 403")


def test_a_version_that_refuses_the_alerted_action_answers_though_a_case_with_only_a_failed_alert_passed():
    cases = [sqli("m-case", 0, source_ip=ORIGIN_A, expect="SQL"), free("m-free", 10, ORIGIN_A)]
    alerts = [DetectionRecord("scanner", at(0.5), ORIGIN_A, "m-case", "waf", "913100", SCANNER),
              DetectionRecord("sqli", at(10.5), ORIGIN_A, "m-free", "ids", "9000001", "SQLi attempt - URI")]
    version = ResponseRecord(at(20), RESPONSE_VERSION, replayed=frozenset({"m-case", "m-free"}),
                             refused=frozenset({"m-free"}))

    found = scored(cases, alerts, [version], taken=60)

    assert (found.responded, found.response_seconds) == (True, 20), (
        "every replayed action that alerted means an alert that survives expect; 913100 does not mention SQL")
