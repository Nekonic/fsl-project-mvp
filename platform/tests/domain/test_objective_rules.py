from datetime import datetime, timedelta, timezone

from domain.scoring.fall import BY_ACTION, fall_of
from domain.scoring.objectives import Attempt, attribute, breaches
from domain.types import RESPONSE_ORIGIN, ObjectiveRecord, ResponseRecord

T0 = datetime(2026, 12, 11, 9, 0, 0, tzinfo=timezone.utc)
ATTACKER = "5.188.10.10"
OTHER = "181.8.0.10"


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def action(marker, start, case_id="request", malicious=None, alerted=False, source_ip=ATTACKER, lasted=1.0,
           refused_at=None):
    return Attempt(case_id=case_id, marker=marker, started_at=at(start), ended_at=at(start + lasted),
                   malicious=malicious, detected=alerted, detection_ids=(f"alert-{marker}",) if alerted else (),
                   source_ip=source_ip, refused_at=refused_at)


def deny(seconds, source_ip=ATTACKER):
    return ResponseRecord(at(seconds), RESPONSE_ORIGIN, source_ip, by="deny")


def test_a_defender_failed_penalty_loss_is_neither_detected_nor_answered_whatever_the_round_held():
    sqli = action("m-sqli", 0, case_id="sqli", malicious=True, alerted=True, refused_at=at(12))
    penalty = ObjectiveRecord("db", "db", achieved_at=at(30), penalty=True)

    [lost] = breaches([penalty], [sqli], [deny(10)])

    assert lost.penalty
    assert (lost.detected, lost.responded, lost.response_seconds, lost.response) == (False, False, None, None), (
        "DECISIONS Scoring: the third mistake records every objective not yet lost as lost without a response, marked "
        "penalty; it is the platform's rule, not the attacker's achievement")
    assert (lost.window_actions, lost.window_origins, lost.attributed_marker, lost.detection_ids,
            lost.first_action_at) == (0, (), None, (), None)


def loot(key="board-auth-user-partial", fell=30, timed_marker=None):
    return ObjectiveRecord(key, key, achieved_at=at(fell), by_loot=True, timed_marker=timed_marker)


def test_every_loot_objective_holds_the_round_s_attack_actions_before_it_fell_and_names_the_one_that_took_it():
    objectives = [loot("board-auth-user-partial", timed_marker="m-sqlmap"),
                  loot("board-auth-user-admin", timed_marker="m-sqlmap"),
                  loot("board-auth-user-full", timed_marker="m-sqlmap")]
    sqlmap = action("m-sqlmap", 0, case_id="board-sqli-orderby-sqlmap", malicious=True, alerted=True)
    xss = action("m-xss", 5, case_id="board-xss-script-tag-in-search", malicious=True)

    lost = breaches(objectives, [sqlmap, xss])

    assert [(one.key, one.window_actions, one.attributed_marker, one.detected) for one in lost] == [
        ("board-auth-user-partial", 2, "m-sqlmap", True), ("board-auth-user-admin", 2, "m-sqlmap", True),
        ("board-auth-user-full", 2, "m-sqlmap", True)], (
        "user-orders #242 drops review r19 A1: the xss case another objective names is one of the round's attack "
        "actions before the fall; the sqlmap run whose answer took the loot stays the one named")


CUSTOMER = "10.20.0.31"


def test_a_benign_request_overlapping_a_change_is_not_one_of_its_attack_actions():
    overwrite = action("m-overwrite", 44.6, case_id="corp-content-write", malicious=True, lasted=0.6)
    customer = action("m-customer", 44.95, case_id="corp-normal-read-post", malicious=False, alerted=True,
                      source_ip=CUSTOMER, lasted=0.1, refused_at=at(45))
    change = ObjectiveRecord("corp-content-overwrite", "corp-content-overwrite", achieved_at=at(45))

    [lost] = breaches([change], [overwrite, customer])

    assert (lost.window_actions, lost.window_origins, lost.attributed_marker, lost.detected, lost.responded) == (
        1, (ATTACKER,), "m-overwrite", False, False), (
        "DECISIONS Scoring: an objective's attack actions come from the round's attacker origins; a customer's benign "
        "request, its alert and its refusal are never one of them, even when it lands on the change")


def test_a_deny_no_origin_spent_before_the_loss_is_no_response():
    sqli = action("m-sqli", 0, case_id="sqli", malicious=True, alerted=True, refused_at=at(31))

    [lost] = breaches([loot()], [sqli], [deny(40), deny(5, OTHER)])

    assert (lost.responded, lost.response_seconds, lost.response) == (False, None, None)


def test_6a_the_action_that_times_a_loot_fall_is_always_one_of_the_objective_s_attack_actions():
    case = action("m-case", 1, case_id="board-sqli-orderby-sqlmap", malicious=True)
    other = action("m-free", 3, source_ip=OTHER)
    submitted = at(10)

    fall = fall_of(lambda held: True, frozenset({"admin"}), [], submitted, attribute(submitted, [case, other]))
    [lost] = breaches([loot(fell=(fall.at - T0).total_seconds(), timed_marker=fall.marker)], [case, other],
                      [deny(2.5)])

    assert (fall.at, fall.by, fall.marker) == (at(4), BY_ACTION, "m-free"), "the fall time is unchanged"
    assert (lost.window_actions, lost.window_origins, lost.attributed_marker) == (2, (OTHER, ATTACKER), "m-free")
    assert (lost.responded, lost.response_seconds) == (True, 2), (
        "STATE 6a, as found and waiting for the user's ruling: another origin's free request times the fall at 4 s, "
        "so the deny at 2.5 s reads O today; a ruling that times a loot fall only by attacks changes this line")
