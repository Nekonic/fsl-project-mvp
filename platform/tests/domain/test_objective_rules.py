from datetime import datetime, timedelta, timezone

from domain.scoring.fall import BY_ACTION, fall_of
from domain.scoring.objectives import Attempt, attribute, breaches
from domain.types import ObjectiveRecord

T0 = datetime(2026, 12, 11, 9, 0, 0, tzinfo=timezone.utc)
ATTACKER = "5.188.10.10"
OTHER = "181.8.0.10"


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def action(marker, start, case_id="request", malicious=None, alerted=False, source_ip=ATTACKER, lasted=1.0):
    return Attempt(case_id=case_id, marker=marker, started_at=at(start), ended_at=at(start + lasted),
                   malicious=malicious, detected=alerted, detection_ids=(f"alert-{marker}",) if alerted else (),
                   source_ip=source_ip)


def test_a_defender_failed_penalty_loss_is_not_detected_whatever_the_round_held():
    sqli = action("m-sqli", 0, case_id="sqli", malicious=True, alerted=True)
    penalty = ObjectiveRecord("db", "db", achieved_at=at(30), penalty=True)

    [lost] = breaches([penalty], [sqli])

    assert lost.penalty
    assert lost.detected is False, (
        "DECISIONS Scoring: the third mistake records every objective not yet lost as lost, marked penalty; it is the "
        "platform's rule, not the attacker's achievement")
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
                      source_ip=CUSTOMER, lasted=0.1)
    change = ObjectiveRecord("corp-content-overwrite", "corp-content-overwrite", achieved_at=at(45))

    [lost] = breaches([change], [overwrite, customer])

    assert (lost.window_actions, lost.window_origins, lost.attributed_marker, lost.detected) == (
        1, (ATTACKER,), "m-overwrite", False), (
        "DECISIONS Scoring: an objective's attack actions come from the round's attacker origins; a customer's benign "
        "request and its alert are never one of them, even when it lands on the change")


SQLMAP = "board-sqli-orderby-sqlmap"
AIMED = frozenset({SQLMAP, "board-sqli-orderby-sqlmap-tamper"})


def fall_timed_by(candidates, aimed=AIMED, submitted=at(10)):
    return fall_of(lambda held: True, frozenset({"admin"}), [], submitted, attribute(submitted, candidates, aimed))


def test_6a_the_action_that_times_a_loot_fall_is_always_one_of_the_objective_s_attack_actions():
    case = action("m-case", 1, case_id=SQLMAP, malicious=True)
    other = action("m-free", 3, source_ip=OTHER)

    fall = fall_timed_by([case, other])
    [lost] = breaches([loot(fell=(fall.at - T0).total_seconds(), timed_marker=fall.marker)], [case, other])

    assert (fall.at, fall.by, fall.marker) == (at(2), BY_ACTION, "m-case"), (
        "user-orders #257, the user's ruling on STATE 6a: a loot fall is timed by the objective's own attack, so "
        "another origin's free request at 3 s no longer times it at 4 s")
    assert (lost.window_actions, lost.window_origins, lost.attributed_marker) == (1, (ATTACKER,), "m-case")


def test_a_bot_attacker_s_loot_fall_is_timed_by_the_last_case_that_names_the_objective():
    sqlmap = action("m-sqlmap", 1, case_id=SQLMAP, malicious=True, lasted=4)
    search = action("m-search", 6, case_id="board-sqli-search", malicious=True)
    typed = action("m-typed", 8, source_ip=OTHER)

    fall = fall_timed_by([sqlmap, search, typed])

    assert (fall.at, fall.by, fall.marker) == (at(5), BY_ACTION, "m-sqlmap"), (
        "user-orders #257: a later case that names no objective and the bot's own later free request are attacks, "
        "but not this objective's")


def test_a_human_attacker_s_loot_fall_is_still_timed_by_the_last_request_before_the_submission():
    browse = action("m-browse", 1)
    dump = action("m-dump", 4, source_ip=OTHER, lasted=2)

    fall = fall_timed_by([browse, dump])

    assert (fall.at, fall.by, fall.marker) == (at(6), BY_ACTION, "m-dump"), (
        "user-orders #257: a human's requests from kali carry no case, so no case names the objective and the last "
        "attack action before the submission times the fall, as before; the submission times it only with none")
