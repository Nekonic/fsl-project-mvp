from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from domain.types import RESPONSE_ORIGIN, RESPONSE_VERSION, DetectionRecord, ResponseRecord, SentRequest
from scoring import baseline as baselines
from scoring import losses
from scoring import score as service
from scoring.models import ObjectiveLoss
from tests import rounds
from tests.scoring.targets import TRUTH
from training.models import Round

pytestmark = pytest.mark.django_db

AT = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
SQLI = "board-sqli-search"
BENIGN = "board-normal-search"


def lost_admin(w1_target):
    found = rounds.opened(rounds.problem(objectives=["board-auth-user-admin", "board-auth-user-full"]),
                          started=AT - timedelta(minutes=30))
    baselines.take_baseline(found, w1_target)
    losses.submit_loot(found, {"admin": TRUTH["admin"]}, at=AT)
    return found


def waf_refusal(detection_id, at):
    return DetectionRecord(detection_id=detection_id, timestamp=at, src_ip=rounds.ATTACKER_IP, marker=SQLI,
                           engine="waf", rule="949110", signature="Inbound Anomaly Score Exceeded", blocked=True)


def attack_and_customer():
    return [rounds.case(SQLI, AT - timedelta(seconds=20), malicious=True, expect="sql injection"),
            rounds.case(BENIGN, AT - timedelta(seconds=10), malicious=False)]


def let_through_then_refused(action, at):
    return replace(action, requests=2, sent=(
        SentRequest(key=f"{action.marker}@1", ip=action.source_ip, started=action.started_at,
                    ended=action.started_at + timedelta(milliseconds=80), marker=action.marker, status=200),
        SentRequest(key=f"{action.marker}@2", ip=action.source_ip, started=at - timedelta(milliseconds=30), ended=at,
                    marker=action.marker, status=403, waf_refusal=True)))


def test_the_score_is_what_was_taken_and_the_free_actions(w1_target):
    attack, customer = attack_and_customer()
    actions = [let_through_then_refused(attack, AT - timedelta(seconds=10)), customer]
    found = lost_admin(w1_target)
    alerts = [rounds.detection("d1", AT - timedelta(seconds=19), marker=SQLI, signature="ET WEB SQL Injection"),
              waf_refusal("r1", AT - timedelta(seconds=10))]

    scored = service.score(found, actions, alerts).shown()

    assert scored["objectives"] == {
        "lost": [{"key": "board-auth-user-admin", "name": "게시판 관리자 계정 탈취", "detected": True,
                  "responded": True, "response_seconds": 10.0, "attributed_marker": SQLI,
                  "penalty": False, "window_actions": 1, "detected_by": "ET WEB SQL Injection",
                  "detected_by_rule": "1", "window_origins": [rounds.ATTACKER_IP],
                  "responded_by": {"kind": "waf_refused", "at": (AT - timedelta(seconds=10)).isoformat(),
                                   "ip": rounds.ATTACKER_IP, "by": None, "version": None, "version_at": None},
                  "first_action_at": (AT - timedelta(seconds=20)).isoformat(), "fell_at": AT.isoformat(),
                  "submitted_at": AT.isoformat(), "timed_by": "submission"}],
        "kept": [{"key": "board-auth-user-full", "name": "게시판 전체 계정 탈취"}],
    }
    assert scored["free_actions"] == {"by_origin": [{"ip": rounds.ATTACKER_IP, "actions": 0, "alerts": 0, "refused": 0,
                                                     "cases": 1, "case_alerts": 2, "case_refused": 1,
                                                     "requests": 2, "all_alerts": 2, "alerted_requests": 2, "rule_refused": 1,
                                                     "denied": 0, "limited": 0,
                                                     "spent_at": None, "spent_by": None}]}
    assert set(scored) == {"objectives", "free_actions"}


def test_an_objective_lost_with_no_response_is_marked_detected_and_unanswered(w1_target):
    actions = attack_and_customer()
    found = lost_admin(w1_target)
    alerts = [rounds.detection("d1", AT - timedelta(seconds=19), marker=SQLI, signature="ET WEB SQL Injection")]

    unanswered = service.score(found, actions, alerts)

    assert (unanswered.lost[0].detected, unanswered.lost[0].responded) == (True, False)


def test_a_waf_version_live_before_the_fall_is_no_response_on_the_result_unless_the_waf_refused_or_a_deny_spent(
        w1_target):
    actions = attack_and_customer()
    found = lost_admin(w1_target)
    alerts = [rounds.detection("d1", AT - timedelta(seconds=19), marker=SQLI, signature="ET WEB SQL Injection")]
    reloaded = [ResponseRecord(at=AT - timedelta(seconds=15), kind=RESPONSE_VERSION, version=2)]

    [lost] = service.score(found, actions, alerts, responses=reloaded).shown()["objectives"]["lost"]

    assert (lost["responded"], lost["response_seconds"], lost["responded_by"]) == (False, None, None), (
        "user-orders #242: a reloaded version answers only through a deny that spent an origin or a request the WAF "
        "refused live; the replay of the attack requests is gone")


def test_an_objective_lost_unseen_and_unanswered_is_marked_neither(w1_target):
    actions = attack_and_customer()
    found = lost_admin(w1_target)

    unseen = service.score(found, actions, [])

    assert (unseen.lost[0].detected, unseen.lost[0].responded) == (False, False)


def test_a_lost_objective_stays_lost_whether_or_not_it_was_answered(w1_target):
    actions = attack_and_customer()
    found = lost_admin(w1_target)
    denied = [ResponseRecord(at=AT - timedelta(seconds=10), kind=RESPONSE_ORIGIN, source_ip=rounds.ATTACKER_IP,
                             by="deny")]

    for responses, responded in (((), False), (denied, True)):
        scored = service.score(found, actions, [], responses=responses)
        assert [(one.key, one.responded) for one in scored.lost] == [("board-auth-user-admin", responded)]


def test_free_actions_are_reported_by_origin(w1_target):
    declared = attack_and_customer()
    found = lost_admin(w1_target)
    free = [rounds.action(f"free-{n}", AT - timedelta(seconds=40 + n)) for n in range(25)]
    alerts = [rounds.detection(f"f{n}", AT - timedelta(seconds=40 + n), marker=f"free-{n}", signature="scan",
                               blocked=n % 2 == 0) for n in range(25)]

    scored = service.score(found, declared + free, alerts)

    assert [vars(origin) for origin in scored.free_actions] == [
        {"ip": rounds.ATTACKER_IP, "actions": 25, "alerts": 25, "refused": 13, "cases": 1, "case_alerts": 0,
         "case_refused": 0, "requests": 26, "all_alerts": 25, "alerted_requests": 25, "rule_refused": 13, "denied": 0, "limited": 0,
         "spent_at": None, "spent_by": None}]


def test_the_origin_table_counts_refused_requests_not_the_rules_one_refusal_matched(w1_target):
    declared = attack_and_customer()
    found = lost_admin(w1_target)
    free = [rounds.action("one-403", AT - timedelta(seconds=40))]
    alerts = [rounds.detection(f"doc:{n}", AT - timedelta(seconds=40), marker="one-403", signature=f"rule {n}",
                               blocked=True) for n in range(5)]

    scored = service.score(found, declared + free, alerts)

    assert [(origin.alerts, origin.refused) for origin in scored.free_actions] == [(5, 1)], (
        "round 938: one 403 that matched five CRS rules was counted as five refusals")


def test_the_origin_table_says_when_an_origin_was_lost_and_how(w1_target):
    from domain.types import RESPONSE_ORIGIN

    declared = attack_and_customer()
    found = lost_admin(w1_target)
    denied = ResponseRecord(AT - timedelta(seconds=5), RESPONSE_ORIGIN, rounds.ATTACKER_IP, by="deny")

    [origin] = service.score(found, declared, [], responses=[denied]).shown()["free_actions"]["by_origin"]

    assert (origin["spent_at"], origin["spent_by"]) == ((AT - timedelta(seconds=5)).isoformat(), "deny")


def test_a_signature_that_fires_on_customers_too_does_not_corroborate_the_attack(w1_target):
    actions = attack_and_customer()
    found = lost_admin(w1_target)
    alerts = [rounds.detection("d1", AT - timedelta(seconds=19), marker=SQLI, signature="sql injection anywhere"),
              rounds.detection("d2", AT - timedelta(seconds=9), marker=BENIGN, signature="sql injection anywhere")]

    scored = service.score(found, actions, alerts)
    without_customer_alert = service.score(found, actions, alerts[:1])

    assert (scored.lost[0].detected, without_customer_alert.lost[0].detected) == (False, True)
    assert [one.key for one in scored.lost] == [one.key for one in without_customer_alert.lost]


def test_a_forced_window_correlation_matches_by_source_and_time(w1_target):
    actions = attack_and_customer()
    found = lost_admin(w1_target)
    unmarked = [rounds.detection("d1", AT - timedelta(seconds=19.5), marker=None, signature="sql injection")]

    by_marker = service.score(found, actions, unmarked)
    by_window = service.score(found, actions, unmarked, correlation="window")

    assert (by_marker.lost[0].detected, by_window.lost[0].detected) == (False, True)


def test_settling_stores_whether_the_defence_saw_each_loss_and_shows_it_once_judged(w1_target):
    actions = attack_and_customer()
    found = lost_admin(w1_target)
    alerts = [rounds.detection("d1", AT - timedelta(seconds=19), marker=SQLI, signature="sql injection")]
    before = {one.key: one for one in losses.objectives(found)}

    changed = service.settle(found, actions, alerts)

    unjudged = {one.key: one for one in losses.objectives(found)}
    found.judged_at = AT + timedelta(minutes=5)
    found.save(update_fields=["judged_at"])
    after = {one.key: one for one in losses.objectives(found)}
    assert before["board-auth-user-admin"].seen is None
    assert unjudged["board-auth-user-admin"].seen is None, "the card reads 판정 대기 until the final judge"
    assert changed == 1
    assert after["board-auth-user-admin"] == losses.ObjectiveState(key="board-auth-user-admin",
                                                                   name="게시판 관리자 계정 탈취", state="lost",
                                                                   seen=True)
    assert after["board-auth-user-full"].state == "kept"
    assert service.settle(found, actions, alerts) == 0


def test_a_free_action_carrying_a_malicious_flag_is_still_a_free_action(w1_target):
    declared = attack_and_customer()
    found = lost_admin(w1_target)
    flagged = [rounds.action("free-flagged", AT - timedelta(seconds=50), malicious=True, kind="tool")]

    scored = service.score(found, declared + flagged, [])

    assert [origin.actions for origin in scored.free_actions] == [1]


def test_a_detected_loss_names_the_first_alert_that_counted_for_it(w1_target):
    actions = attack_and_customer()
    found = lost_admin(w1_target)
    alerts = [rounds.detection("d2", AT - timedelta(seconds=18), marker=SQLI, signature="later sql injection"),
              rounds.detection("d1", AT - timedelta(seconds=19), marker=SQLI, signature="first sql injection")]

    [lost] = service.score(found, actions, alerts).lost
    [unseen] = service.score(found, actions, []).lost

    assert (lost.detected, lost.detected_by) == (True, "first sql injection")
    assert (unseen.detected, unseen.detected_by) == (False, None)


def test_a_version_live_before_the_attack_is_no_response_on_the_result(w1_target):
    actions = attack_and_customer()
    found = lost_admin(w1_target)
    alerts = [rounds.detection("d1", AT - timedelta(seconds=19), marker=SQLI, signature="ET WEB SQL Injection")]
    earlier = [ResponseRecord(at=AT - timedelta(seconds=40), kind=RESPONSE_VERSION, version=2)]

    [lost] = service.score(found, actions, alerts, responses=earlier).shown()["objectives"]["lost"]

    assert (lost["responded"], lost["response_seconds"], lost["responded_by"]) == (False, None, None), (
        "review r22 A3: round 946: version 2 went live before the attack")


def test_a_loss_answered_by_a_deny_names_the_version_that_set_it_and_when_it_went_live(w1_target):
    actions = attack_and_customer()
    found = lost_admin(w1_target)
    alerts = [rounds.detection("d1", AT - timedelta(seconds=19), marker=SQLI, signature="ET WEB SQL Injection")]
    went_live, refused = AT - timedelta(seconds=15), AT - timedelta(seconds=5)
    responses = [ResponseRecord(at=went_live, kind=RESPONSE_VERSION, version=4,
                                denies=frozenset({rounds.ATTACKER_IP})),
                 ResponseRecord(at=refused, kind=RESPONSE_ORIGIN, source_ip=rounds.ATTACKER_IP, by="deny")]

    [lost] = service.score(found, actions, alerts, responses=responses).shown()["objectives"]["lost"]

    assert lost["responded_by"] == {"kind": "origin_spent", "at": refused.isoformat(), "ip": rounds.ATTACKER_IP,
                                    "by": "deny", "version": 4, "version_at": went_live.isoformat()}, (
        "review r24 A4: deny함 read the first refusal's time, not the time version 4 went live")


def test_an_origin_refused_before_it_sent_anything_follows_the_used_ones_in_the_order_it_was_lost(w1_target):
    declared = attack_and_customer()
    found = lost_admin(w1_target)
    worn = [("9.9.9.9", AT - timedelta(seconds=2), "deny"), ("10.0.0.1", AT - timedelta(seconds=1), "deny")]

    scored = service.score(found, declared, [], worn=worn)

    assert [origin.ip for origin in scored.free_actions] == [rounds.ATTACKER_IP, "9.9.9.9", "10.0.0.1"], (
        "review r37 A5: the origin table was sorted as strings")


def test_a_penalty_loss_and_a_loss_kept_before_its_fall_time_was_recorded_show_no_fell_at(w1_target):
    found = lost_admin(w1_target)
    ObjectiveLoss.objects.filter(round=found).update(timed_by="", submitted_at=None)
    losses.penalise_kept(found, AT + timedelta(minutes=1))

    lost = service.score(found, [], []).shown()["objectives"]["lost"]

    assert {one["key"]: (one["fell_at"], one["timed_by"]) for one in lost} == {
        "board-auth-user-admin": (None, None), "board-auth-user-full": (None, None)}


def test_a_defender_failed_round_s_score_lists_its_penalty_losses_and_a_loss_that_fell_as_it_ended(w1_target):
    found = rounds.opened(rounds.problem(objectives=["board-auth-user-admin", "board-auth-user-full"]),
                          phase="ended", started=AT - timedelta(minutes=30), ended=AT)
    Round.objects.filter(pk=found.pk).update(end_reason="defender_failed")
    baselines.take_baseline(found, w1_target)
    losses.submit_loot(found, {"admin": TRUTH["admin"]}, at=AT)
    losses.penalise_kept(found, found.ended)

    scored = service.score(found, [], [])

    assert [(one.key, one.penalty, one.detected, one.responded) for one in scored.lost] == [
        ("board-auth-user-admin", False, False, False), ("board-auth-user-full", True, False, False)]
    assert scored.kept == ()
