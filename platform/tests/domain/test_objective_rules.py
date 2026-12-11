from datetime import datetime, timedelta, timezone

from domain.scoring.objectives import Attempt, Missed, breaches
from domain.types import RESPONSE_ORIGIN, RESPONSE_VERSION, ObjectiveRecord, ResponseRecord

T0 = datetime(2026, 12, 11, 9, 0, 0, tzinfo=timezone.utc)
ATTACKER = "5.188.10.10"


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def action(marker, start, case_id="request", malicious=None, alerted=False, source_ip=ATTACKER, lasted=1.0):
    return Attempt(case_id=case_id, marker=marker, started_at=at(start), ended_at=at(start + lasted),
                   malicious=malicious, detected=alerted, detection_ids=(f"alert-{marker}",) if alerted else (),
                   source_ip=source_ip, first_alert_at=at(start) if alerted else None)


def version(seconds, number, replayed=(), refused=(), denies=()):
    return ResponseRecord(at(seconds), RESPONSE_VERSION, replayed=frozenset(replayed), refused=frozenset(refused),
                          version=number, denies=frozenset(denies))


def deny(seconds, source_ip=ATTACKER):
    return ResponseRecord(at(seconds), RESPONSE_ORIGIN, source_ip, by="deny")


def test_a_defender_failed_penalty_loss_is_neither_detected_nor_answered_whatever_the_round_held():
    sqli = action("m-sqli", 0, case_id="sqli", malicious=True, alerted=True)
    penalty = ObjectiveRecord("db", "db", achieved_at=at(30), penalty=True, cases=("sqli",))

    [lost] = breaches([penalty], [sqli], [deny(10), version(12, 2, {"m-sqli"}, {"m-sqli"})])

    assert lost.penalty
    assert (lost.detected, lost.responded, lost.response_seconds, lost.response) == (False, False, None, None), (
        "CLAUDE.md: the third mistake records every objective not yet lost as lost without a response, marked "
        "penalty; it is the platform's rule, not the attacker's achievement")
    assert (lost.window_actions, lost.window_origins, lost.attributed_marker, lost.detection_ids,
            lost.missed, lost.first_action_at) == (0, (), None, (), (), None)


def loot(key="board-auth-user-partial", fell=30, cases=()):
    return ObjectiveRecord(key, key, achieved_at=at(fell), by_loot=True, cases=cases)


def test_a_waf_version_whose_replay_held_only_free_requests_answers_the_loss_when_it_refused_any_one_of_them():
    requests = [action("m-free-1", 0), action("m-free-2", 5)]

    refusing_one = version(10, 2, {"m-free-1", "m-free-2"}, {"m-free-2"})

    [refused_one] = breaches([loot()], requests, [refusing_one])
    [refused_none] = breaches([loot()], requests, [version(10, 2, {"m-free-1", "m-free-2"})])

    assert (refused_one.responded, refused_one.response_seconds, refused_one.response) == (True, 10, refusing_one), (
        "CLAUDE.md: the WAF refused the attack among the replayed requests: any one when only free requests "
        "were replayed")
    assert refused_none.responded is False


def test_with_no_alert_a_waf_version_answers_when_it_refused_every_replayed_case_attack_though_a_free_request_passed():
    case = action("m-case", 0, case_id="board-sqli-orderby-sqlmap", malicious=True)
    browse = action("m-free", 5)
    refusing_the_case = version(10, 2, {"m-case", "m-free"}, {"m-case"})

    [answered] = breaches([loot()], [case, browse], [refusing_the_case])
    [let_through] = breaches([loot()], [case, browse], [version(10, 2, {"m-case", "m-free"}, {"m-free"})])

    assert (answered.detected, answered.responded, answered.response) == (False, True, refusing_the_case), (
        "CLAUDE.md: when none alerted, the WAF refused the attack when it refused every replayed case attack")
    assert let_through.responded is False


def test_a_case_several_objectives_name_stays_in_each_one_s_attack_actions_and_one_only_another_names_does_not():
    sqlmap_case = ("board-sqli-orderby-sqlmap",)
    objectives = [loot("board-auth-user-partial", cases=sqlmap_case), loot("board-auth-user-admin", cases=sqlmap_case),
                  loot("board-auth-user-full", cases=sqlmap_case),
                  ObjectiveRecord("board-xss-session", "board-xss-session", cases=("board-xss-script-tag-in-search",))]
    sqlmap = action("m-sqlmap", 0, case_id="board-sqli-orderby-sqlmap", malicious=True, alerted=True)
    xss = action("m-xss", 5, case_id="board-xss-script-tag-in-search", malicious=True)

    lost = breaches(objectives, [sqlmap, xss])

    assert [(one.key, one.window_actions, one.attributed_marker, one.detected) for one in lost] == [
        ("board-auth-user-partial", 1, "m-sqlmap", True), ("board-auth-user-admin", 1, "m-sqlmap", True),
        ("board-auth-user-full", 1, "m-sqlmap", True)], (
        "review r19 A1: an action is never this objective's when another objective names its case and this one "
        "does not; w1 names its four sqlmap cases under all three loot objectives")


CUSTOMER = "10.20.0.31"


def test_a_benign_request_overlapping_a_change_is_not_one_of_its_attack_actions():
    overwrite = action("m-overwrite", 44.6, case_id="corp-content-write", malicious=True, lasted=0.6)
    customer = action("m-customer", 44.95, case_id="corp-normal-read-post", malicious=False, alerted=True,
                      source_ip=CUSTOMER, lasted=0.1)
    change = ObjectiveRecord("corp-content-overwrite", "corp-content-overwrite", achieved_at=at(45),
                             cases=("corp-content-write",))

    [lost] = breaches([change], [overwrite, customer])

    assert (lost.window_actions, lost.window_origins, lost.attributed_marker, lost.detected) == (
        1, (ATTACKER,), "m-overwrite", False), (
        "CLAUDE.md: an objective's attack actions come from the round's attacker origins; a customer's benign "
        "request and its alert are never one of them, even when it lands on the change")


def test_with_no_alert_a_version_whose_test_replayed_only_a_free_request_says_the_case_attack_was_not_replayed():
    case = action("m-case", 0, case_id="board-sqli-orderby-sqlmap", malicious=True)
    browse = action("m-free", 5)

    [lost] = breaches([loot()], [case, browse], [version(10, 2, {"m-free"})])

    assert lost.missed == (Missed("version_not_replayed", at(10), version=2, attacks=0, attacks_refused=0),), (
        "with no alert the attack is the case attack, which version 2's test never replayed")


def test_a_spend_after_the_loss_names_the_live_version_whose_deny_refused_the_origin_not_an_earlier_one_dropped():
    sqli = action("m-sqli", 0, case_id="sqli", malicious=True, alerted=True)
    responses = [version(5, 2, {"m-sqli"}, denies={ATTACKER}), version(10, 3, {"m-sqli"}),
                 version(20, 4, {"m-sqli"}, denies={ATTACKER}), deny(40)]

    [lost] = breaches([loot()], [sqli], responses)

    assert lost.missed == (Missed("version_deny_not_met", at(5), version=2, attacks=1, attacks_refused=0),
                           Missed("version_did_not_refuse", at(10), version=3, attacks=1, attacks_refused=0),
                           Missed("origin_spent_after_loss", at(40), ip=ATTACKER, version=4, by="deny",
                                  version_at=at(20))), (
        "review r24 A4: a spent origin's line carries its deny's version and the time it went live; version 3 "
        "dropped version 2's deny, so the deny that refused the origin at 40 s is version 4's")
