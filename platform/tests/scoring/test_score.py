from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from domain.scoring.fall import Answer
from domain.types import RESPONSE_ORIGIN, DetectionRecord, ResponseRecord, SentRequest
from scoring import baseline as baselines
from scoring import losses
from scoring import score as service
from scoring.models import ObjectiveLoss
from telemetry.edge_log import OriginRequest
from tests import rounds
from tests.scoring.targets import TRUTH, w1_target
from training.attack.actions import origin_record

pytestmark = pytest.mark.django_db

AT = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
SQLI = "board-sqli-search"
ANY, ADMIN, FULL = "board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full"


def after(seconds):
    return AT + timedelta(seconds=seconds)


def started(*objectives):
    found = rounds.opened(rounds.problem(objectives=objectives), started=after(-1800))
    baselines.take_baseline(found, w1_target())
    return found


def lost_admin():
    found = started(ADMIN, FULL)
    losses.submit_loot(found, {"admin": TRUTH["admin"]}, at=AT)
    return found


ATTACK = rounds.case(SQLI, after(-20), malicious=True)
CUSTOMER = rounds.case("board-normal-search", after(-10), malicious=False)


def test_the_score_shows_each_objective_with_the_attack_it_is_put_down_to_and_the_attacker_s_requests():
    found = lost_admin()
    refusal = DetectionRecord("r1", after(-10), rounds.ATTACKER_IP, SQLI, "waf", "949110", "Anomaly Score", blocked=True)
    alert = DetectionRecord("d1", after(-19), rounds.ATTACKER_IP, SQLI, "ids", "1", "sql injection")
    twice = replace(ATTACK, requests=2, sent=tuple(SentRequest(key=f"r{n}", ip=ATTACK.source_ip, started=after(at), ended=after(at),
                                                               marker=SQLI, status=status) for n, at, status in ((1, -20, 200), (2, -10, 403))))

    shown = service.score(found, [twice, CUSTOMER], [refusal, alert]).shown()

    assert shown == {
        "objectives": {
            "lost": [{"key": ADMIN, "name": "게시판 관리자 계정 탈취", "attributed_marker": SQLI,
                      "penalty": False, "first_action_at": after(-20).isoformat(),
                      "fell_at": AT.isoformat(), "submitted_at": AT.isoformat(), "timed_by": "submission"}],
            "kept": [{"key": FULL, "name": "게시판 전체 계정 탈취"}]},
        "free_actions": {"by_origin": [
            {"ip": rounds.ATTACKER_IP, "actions": 0, "refused": 0, "cases": 1, "case_refused": 1,
             "requests": 2, "rule_refused": 1, "denied": 0, "limited": 0, "spent_at": None, "spent_by": None}]}}


def test_the_origin_table_says_when_and_how_each_address_was_lost_the_unused_ones_last_in_the_order_they_went():
    given_up = rounds.action("free", after(-40), source_ip="198.51.100.7")
    denied = [ResponseRecord(after(at), RESPONSE_ORIGIN, rounds.ATTACKER_IP, by="deny") for at in (-5, -2)]
    worn = [("9.9.9.9", after(-2), "deny"), ("10.0.0.1", after(-1), "limit_req"), ("198.51.100.7", after(-30), "player"),
            ("198.51.100.8", after(-3), "player"), ("198.51.100.6", None, "deny")]

    [*origins] = service.score(lost_admin(), [ATTACK, given_up], [], spends=denied, worn=worn).free_actions

    assert [(one.ip, one.cases, one.actions, one.spent_at, one.spent_by) for one in origins] == [
        ("198.51.100.7", 0, 1, after(-30), "player"), (rounds.ATTACKER_IP, 1, 0, after(-5), "deny"),
        ("9.9.9.9", 0, 0, after(-2), "deny"), ("10.0.0.1", 0, 0, after(-1), "limit_req")]


def test_a_forfeited_round_s_score_counts_up_to_its_end_and_lists_what_was_still_kept_as_a_penalty():
    found = lost_admin()
    found.ended = AT
    found.save(update_fields=["ended"])
    losses.penalise_kept(found, AT)
    late = [rounds.action("late", after(5)), rounds.action("free", after(-5))]
    refusals = [DetectionRecord(name, after(at), rounds.ATTACKER_IP, SQLI, "waf", "949110", "Anomaly Score", blocked=True)
                for name, at in (("r1", -19), ("r2", 0.5))]

    scored = service.score(found, [ATTACK, *late], refusals)

    assert [(one.key, one.penalty, one.fell_at) for one in scored.lost] == [(ADMIN, False, AT), (FULL, True, None)]
    assert scored.kept == () and [(one.actions, one.rule_refused) for one in scored.free_actions] == [(1, 1)]


def test_a_loss_kept_before_fall_times_were_recorded_shows_none():
    found = lost_admin()
    ObjectiveLoss.objects.update(timed_by="", submitted_at=None)

    [lost] = service.score(found, [], []).lost

    assert (lost.fell_at, lost.submitted_at, lost.timed_by) == (None, None, None)


def test_settling_names_the_action_of_each_loss_of_its_own_round_once():
    other, found = lost_admin(), lost_admin()

    assert (service.settle(found, [ATTACK]), service.settle(found, [ATTACK])) == (1, 0)

    assert [ObjectiveLoss.objects.get(round=one).attributed_marker for one in (found, other)] == [SQLI, None]


HOLDS_ADMIN = frozenset({"admin"})


def request(marker, at, status=200, **given):
    return replace(rounds.action(marker, after(at), **given), status=status)


def typed(marker, at, status=200):
    return origin_record(OriginRequest(id=marker, at=after(at), ip=rounds.ATTACKER_IP, method="GET", host="w1.range.fsl.aps.or.kr",
                                       path="/?sort=1", status=status))


def run(ended, *logged):
    return replace(rounds.action("run", after(-190), kind="tool", seconds=190 + ended), sent=tuple(
        SentRequest(key=str(at), ip=rounds.ATTACKER_IP, started=after(at), ended=after(at), marker="run", status=status)
        for at, status in logged))


CUT_OFF_BY_A_DENY = run(-17, (-150, 200), (-58, 200), (-56, 403), (-18, 403))
OWN_CASE = rounds.case("board-sqli-orderby-sqlmap", after(-190), malicious=True)


@pytest.mark.parametrize("sent, answers, at_the_submission, logged, running, judged", [
    pytest.param([run(-95)], [Answer("run", after(-95), HOLDS_ADMIN)], (-95, "answer", "run"),
                 [run(-95), typed("t9", -57)], (), (-95, "answer", "run"), id="the answer that held the values"),
    pytest.param([run(-95)], [Answer("run", after(-95), frozenset())], (-95, "action", "run"),
                 [run(-95)], (), (-95, "action", "run"), id="no answer held them: the last action"),
    pytest.param([request("read", -150), request("refused", -7, 403)], [], (-149, "action", "read"),
                 [request("read", -150), request("refused", -7, 403)], (), (-149, "action", "read"), id="never a refused one"),
    pytest.param([], [], (0, "submission", None),
                 [typed("t0", -150), typed("t1", -120), typed("t2", -7, 403)], (), (-120, "action", "log:t1"),
                 id="requests typed in the terminal are known to the judge only"),
    pytest.param([OWN_CASE, request("free", -170)], [], (-189, "action", OWN_CASE.marker),
                 [OWN_CASE, request("free", -170)], (), (-189, "action", OWN_CASE.marker), id="the objective's own case before a free one"),
    pytest.param([run(-17)], [Answer("run", after(-17), HOLDS_ADMIN)], (-17, "answer", "run"),
                 [CUT_OFF_BY_A_DENY], (), (-58, "answer", "run"), id="a run a deny cut off: its last request let through"),
    pytest.param([run(0)], [Answer("run", AT, HOLDS_ADMIN, going=True)], (0, "submission", "run"),
                 [replace(CUT_OFF_BY_A_DENY, ended_at=after(-190))], ("run",), (-58, "answer", "run"), id="a run still going"),
    pytest.param([run(0)], [], (0, "action", "run"),
                 [run(-190)], ("run",), (0, "action", "run"), id="a run still going with nothing logged"),
])
def test_a_loot_loss_falls_when_its_data_left_as_far_as_the_submission_and_then_the_judge_can_tell(
        sent, answers, at_the_submission, logged, running, judged):
    found = started(ANY)

    losses.submit_loot(found, {"admin": TRUTH["admin"]}, actions=sent, at=AT, answers=lambda: answers)
    first = ObjectiveLoss.objects.get()
    service.settle(found, logged, running=frozenset(running))
    then = ObjectiveLoss.objects.get()

    for lost, (at, by, marker) in ((first, at_the_submission), (then, judged)):
        assert (lost.achieved_at, lost.timed_by, lost.timed_marker, lost.submitted_at) == (after(at), by, marker, AT)
    assert then.attributed_marker == judged[2]


def test_a_loss_is_put_down_to_the_request_sent_before_it_and_not_to_a_later_one_of_the_same_second():
    found = started(ADMIN)
    ObjectiveLoss.objects.create(round=found, key=ADMIN, name="n", achieved_at=after(-19.6), timed_by="check")
    logged = [origin_record(OriginRequest(id=name, at=after(int(at // 1)), logged=after(at), took=0.05, ip=rounds.ATTACKER_IP,
                                          method="GET", host="w1.range.fsl.aps.or.kr", path=f"/?{name}=1", status=200))
              for name, at in (("taker", -19.6), ("later", -19.02))]

    service.settle(found, logged)

    assert ObjectiveLoss.objects.get().attributed_marker == "log:taker"


def test_each_objective_of_one_submission_is_timed_by_the_values_it_needs():
    found = started(ANY, ADMIN)
    answers = [Answer("first", after(-95), frozenset({"jiwoo"})), Answer("second", after(-65), HOLDS_ADMIN)]

    losses.submit_loot(found, {name: TRUTH[name] for name in ("admin", "jiwoo")}, at=AT, answers=lambda: answers)
    service.settle(found, [])

    assert dict(ObjectiveLoss.objects.values_list("key", "timed_marker")) == {ANY: "first", ADMIN: "second"}


@pytest.mark.parametrize("sent_at", [0.042, -0.06])
def test_a_case_refused_around_the_moment_the_data_left_is_never_the_action_that_took_it(sent_at):
    found = started(ANY)
    took = request("7148", -0.04, seconds=0.04)
    refused = replace(rounds.case("7149", after(sent_at), malicious=True, seconds=0.02), status=403)

    losses.submit_loot(found, {"admin": TRUTH["admin"]}, actions=[took, refused], at=after(60),
                       answers=lambda: [Answer("7148", AT, HOLDS_ADMIN)])
    service.settle(found, [took, refused])

    [lost] = service.score(found, [took, refused], []).lost
    assert (ObjectiveLoss.objects.get().attributed_marker, lost.attributed_marker) == ("7148", "7148")


def test_settling_names_no_action_sent_after_the_round_ended():
    found = rounds.opened(rounds.problem("w2", ("corp-rogue-admin",)), started=after(-1800), ended=AT)
    ObjectiveLoss.objects.create(round=found, key="corp-rogue-admin", name="admin", achieved_at=AT, timed_by="check")

    service.settle(found, [rounds.action("took", after(-1)), rounds.action("late", after(0.1))])

    assert ObjectiveLoss.objects.get().attributed_marker == "took"
