from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from domain.scoring.fall import BY_ACTION, BY_ANSWER, BY_SUBMISSION, Answer
from domain.types import RESPONSE_ORIGIN, RESPONSE_VERSION, ResponseRecord, SentRequest
from scoring import baseline as baselines
from scoring import losses
from scoring import score as service
from scoring.models import ObjectiveLoss
from telemetry.edge_log import OriginRequest
from tests import rounds
from tests.scoring.targets import TRUTH
from training.attack.actions import origin_record

pytestmark = pytest.mark.django_db

UTC9 = timezone(timedelta(hours=9))
ORIGIN = "5.188.10.108"
PARTIAL = "board-auth-user-partial"
DUMP_STARTED = datetime(2026, 12, 11, 0, 33, 33, tzinfo=UTC9)
DUMP_ENDED = datetime(2026, 12, 11, 0, 35, 12, tzinfo=UTC9)
WAF_ON = datetime(2026, 12, 11, 0, 35, 50, tzinfo=UTC9)
SUBMITTED = datetime(2026, 12, 11, 0, 36, 47, tzinfo=UTC9)


def sqlmap(marker="run-1", started=DUMP_STARTED, ended=DUMP_ENDED):
    return rounds.action(marker, started, kind="tool", source_ip=ORIGIN, seconds=(ended - started).total_seconds())


def looted(board_target, answers, actions=()):
    found = rounds.opened(rounds.problem(objectives=[PARTIAL]), started=DUMP_STARTED - timedelta(minutes=5))
    baselines.take_baseline(found, board_target)
    taken = {"admin": TRUTH["admin"]}
    verdict = losses.submit_loot(found, taken, actions=actions, at=SUBMITTED, answers=lambda: answers)
    return found, verdict


def test_the_loss_is_timed_by_the_tool_run_whose_output_held_the_values(board_target):
    run = sqlmap()
    found, verdict = looted(board_target, [Answer(run.marker, DUMP_ENDED, frozenset({"admin"}))], [run])

    [lost] = ObjectiveLoss.objects.filter(round=found)

    assert verdict.lost
    assert (lost.achieved_at, lost.submitted_at, lost.timed_by, lost.timed_marker) == (
        DUMP_ENDED, SUBMITTED, BY_ANSWER, "run-1")


def test_round_1628_a_waf_version_and_a_deny_after_the_data_left_are_no_response(board_target):
    run = sqlmap()
    refused = rounds.action("refused", WAF_ON + timedelta(seconds=5), source_ip=ORIGIN)
    found, _ = looted(board_target, [Answer(run.marker, DUMP_ENDED, frozenset({"admin"}))], [run, refused])
    responses = [ResponseRecord(at=WAF_ON, kind=RESPONSE_VERSION, version=2, replayed=frozenset({"run-1"}),
                                refused=frozenset({"run-1"})),
                 ResponseRecord(at=WAF_ON + timedelta(seconds=20), kind=RESPONSE_ORIGIN, source_ip=ORIGIN,
                                by="deny")]

    [lost] = service.score(found, [run, refused], [], responses=responses).shown()["objectives"]["lost"]

    assert (lost["responded"], lost["response_seconds"]) == (False, None)
    assert [one["why"] for one in lost["missed"]] == ["version_after_loss", "origin_spent_after_loss"]
    assert (datetime.fromisoformat(lost["fell_at"]), datetime.fromisoformat(lost["submitted_at"]),
            lost["timed_by"]) == (DUMP_ENDED, SUBMITTED, BY_ANSWER)


def test_a_deny_before_the_data_left_is_a_response(board_target):
    run = sqlmap()
    found, _ = looted(board_target, [Answer(run.marker, DUMP_ENDED, frozenset({"admin"}))], [run])
    denied = [ResponseRecord(at=DUMP_ENDED - timedelta(seconds=12), kind=RESPONSE_ORIGIN, source_ip=ORIGIN,
                             by="deny")]

    [lost] = service.score(found, [run], [], responses=denied).shown()["objectives"]["lost"]

    assert (lost["responded"], lost["response_seconds"]) == (True, 87)


def test_with_no_answer_holding_the_values_the_credited_action_s_end_times_the_loss(board_target):
    run = sqlmap()
    found, _ = looted(board_target, [Answer(run.marker, DUMP_ENDED, frozenset())], [run])

    [lost] = ObjectiveLoss.objects.filter(round=found)

    assert (lost.achieved_at, lost.timed_by, lost.timed_marker) == (DUMP_ENDED, BY_ACTION, "run-1")


def test_with_nothing_to_go_by_the_submission_times_the_loss(board_target):
    found, _ = looted(board_target, [])

    [lost] = ObjectiveLoss.objects.filter(round=found)

    assert (lost.achieved_at, lost.submitted_at, lost.timed_by) == (SUBMITTED, SUBMITTED, BY_SUBMISSION)


def test_each_objective_one_submission_takes_is_timed_by_the_values_it_needs(board_target):
    found = rounds.opened(rounds.problem(objectives=[PARTIAL, "board-auth-user-admin"]),
                          started=DUMP_STARTED - timedelta(minutes=5))
    baselines.take_baseline(found, board_target)
    other = next(name for name in TRUTH if name != "admin")
    first, second = sqlmap("first", ended=DUMP_ENDED), sqlmap("second", ended=DUMP_ENDED + timedelta(seconds=30))
    answers = [Answer("first", DUMP_ENDED, frozenset({other})),
               Answer("second", DUMP_ENDED + timedelta(seconds=30), frozenset({"admin"}))]

    losses.submit_loot(found, {"admin": TRUTH["admin"], other: TRUTH[other]}, actions=[first, second],
                       at=SUBMITTED, answers=lambda: answers)

    fell = {one.key: one.timed_marker for one in ObjectiveLoss.objects.filter(round=found)}
    assert fell == {PARTIAL: "first", "board-auth-user-admin": "second"}


def test_an_answer_names_only_the_reset_values_it_shows(board_target):
    found = rounds.opened(rounds.problem(objectives=[PARTIAL]), started=DUMP_STARTED)
    baselines.take_baseline(found, board_target)

    assert baselines.held_in(found, f"| admin | {TRUTH['admin']} |") == ["admin"]
    assert baselines.held_in(found, "<html>no rows</html>") == []


def test_the_judge_credits_a_request_typed_in_the_terminal_when_no_answer_showed_the_values(board_target):
    found, _ = looted(board_target, [])
    typed = [origin_record(OriginRequest(id=f"t{n}", at=DUMP_STARTED + timedelta(seconds=30 * n), ip=ORIGIN,
                                         method="GET", host="w1.range.fsl.aps.or.kr", path="/?sort=1")) for n in range(4)]

    service.settle(found, typed, [])

    [lost] = ObjectiveLoss.objects.filter(round=found)
    assert (lost.achieved_at, lost.timed_by, lost.timed_marker) == (typed[-1].ended_at, BY_ACTION, "log:t3")
    assert lost.submitted_at == SUBMITTED


def test_the_judge_leaves_a_loss_an_answer_timed(board_target):
    run = sqlmap()
    found, _ = looted(board_target, [Answer(run.marker, DUMP_ENDED, frozenset({"admin"}))], [run])
    later = [origin_record(OriginRequest(id="t9", at=WAF_ON, ip=ORIGIN, method="GET", host="w1.range.fsl.aps.or.kr",
                                         path="/"))]

    service.settle(found, [run, *later], [])

    assert ObjectiveLoss.objects.get(round=found).achieved_at == DUMP_ENDED


HOST = "w1.range.fsl.aps.or.kr"
READ = datetime(2026, 12, 11, 0, 34, 10, tzinfo=UTC9)
LET_THROUGH_LAST = datetime(2026, 12, 11, 0, 35, 49, tzinfo=UTC9)
RUN_EXIT = datetime(2026, 12, 11, 0, 36, 30, tzinfo=UTC9)


def typed_at(n, at, status):
    return origin_record(OriginRequest(id=f"t{n}", at=at, ip=ORIGIN, method="GET", host=HOST, path="/?sort=1",
                                       status=status))


def denied_at(at):
    return [ResponseRecord(at=at, kind=RESPONSE_ORIGIN, source_ip=ORIGIN, by="deny")]


def logged(run, *requests):
    return replace(run, sent=tuple(SentRequest(key=f"r{n}", ip=ORIGIN, started=at, ended=at, marker=run.marker,
                                               status=status) for n, (at, status) in enumerate(requests)))


def cut_off_by_a_deny(run):
    return logged(run, (READ, 200), (LET_THROUGH_LAST, 200), (WAF_ON + timedelta(seconds=1), 403),
                  (RUN_EXIT - timedelta(seconds=1), 403))


def lost_shown(found, actions, responses):
    [lost] = service.score(found, actions, [], responses=responses).shown()["objectives"]["lost"]
    return lost


def test_the_judge_credits_no_request_the_defence_refused(board_target):
    found, _ = looted(board_target, [])
    read, refused = typed_at(0, READ, 200), typed_at(1, WAF_ON + timedelta(seconds=50), 403)
    deny = denied_at(WAF_ON + timedelta(seconds=20))

    service.settle(found, [read, refused], [], responses=deny)

    [lost] = ObjectiveLoss.objects.filter(round=found)
    assert (lost.achieved_at, lost.timed_by, lost.timed_marker) == (read.ended_at, BY_ACTION, "log:t0")
    assert lost_shown(found, [read, refused], deny)["responded"] is False


def test_the_submission_credits_no_action_the_defence_refused(board_target):
    earlier = replace(rounds.action("earlier", READ, source_ip=ORIGIN), status=200)
    refused = replace(rounds.action("refused", WAF_ON + timedelta(seconds=50), source_ip=ORIGIN), status=403)

    found, _ = looted(board_target, [], [earlier, refused])

    [lost] = ObjectiveLoss.objects.filter(round=found)
    assert (lost.achieved_at, lost.timed_by, lost.timed_marker, lost.attributed_marker) == (
        earlier.ended_at, BY_ACTION, "earlier", "earlier")


def test_a_run_cut_off_by_a_deny_falls_at_its_last_request_the_waf_let_through(board_target):
    run = sqlmap(ended=RUN_EXIT)
    found, _ = looted(board_target, [Answer(run.marker, RUN_EXIT, frozenset({"admin"}))], [run])
    deny = denied_at(WAF_ON)

    service.settle(found, [cut_off_by_a_deny(run)], [], responses=deny)

    [lost] = ObjectiveLoss.objects.filter(round=found)
    assert (lost.achieved_at, lost.timed_by, lost.timed_marker) == (LET_THROUGH_LAST, BY_ANSWER, "run-1")
    assert lost_shown(found, [cut_off_by_a_deny(run)], deny)["responded"] is False


def test_a_run_still_going_at_the_submission_falls_there_until_the_judge_reads_its_requests(board_target):
    run = sqlmap(ended=DUMP_STARTED)
    found, _ = looted(board_target, [Answer(run.marker, SUBMITTED, frozenset({"admin"}), going=True)],
                      [replace(run, ended_at=SUBMITTED)])

    [lost] = ObjectiveLoss.objects.filter(round=found)
    assert (lost.achieved_at, lost.timed_by) == (SUBMITTED, BY_SUBMISSION)

    service.settle(found, [cut_off_by_a_deny(run)], [], running=frozenset({run.action_id}))

    lost.refresh_from_db()
    assert (lost.achieved_at, lost.timed_by, lost.timed_marker) == (LET_THROUGH_LAST, BY_ANSWER, "run-1")


def test_the_judge_never_moves_a_loss_to_the_start_of_a_run_still_going(board_target):
    run = sqlmap(ended=DUMP_STARTED)
    found, _ = looted(board_target, [], [replace(run, ended_at=SUBMITTED)])

    service.settle(found, [run], [], running=frozenset({run.action_id}))

    [lost] = ObjectiveLoss.objects.filter(round=found)
    assert (lost.achieved_at, lost.timed_by, lost.timed_marker) == (SUBMITTED, BY_ACTION, "run-1")


LOOT_LEFT = DUMP_ENDED + timedelta(milliseconds=358)


def round_1677(board_target, refused_at):
    answered = replace(rounds.action("7148", LOOT_LEFT - timedelta(milliseconds=40), source_ip=ORIGIN, seconds=0.04),
                       status=200)
    refused = replace(rounds.case("7149", refused_at, malicious=True, expect="sql injection", source_ip=ORIGIN,
                                  seconds=0.02), status=403)
    found, _ = looted(board_target, [Answer("7148", LOOT_LEFT, frozenset({"admin"}))], [answered, refused])
    service.settle(found, [answered, refused], [])
    [lost] = ObjectiveLoss.objects.filter(round=found)
    return lost, lost_shown(found, [answered, refused], [])


def test_round_1677_a_case_sent_82_ms_after_the_data_left_is_not_an_action_before_the_loss(board_target):
    lost, shown = round_1677(board_target, LOOT_LEFT + timedelta(milliseconds=82))

    assert (lost.achieved_at, lost.timed_marker) == (LOOT_LEFT, "7148")
    assert (lost.attributed_marker, shown["attributed_marker"], shown["window_actions"]) == ("7148", "7148", 1), (
        "acceptance round 1677: the loot left with the answered GET 7148 and the refused SQLi case 7149 went out 82 ms "
        "later, inside the 100 ms clock slack, so it became the loss's action")


def test_a_case_the_waf_refused_before_the_data_left_is_an_attack_action_but_never_the_loss_s_action(board_target):
    lost, shown = round_1677(board_target, LOOT_LEFT - timedelta(milliseconds=20))

    assert (lost.attributed_marker, shown["attributed_marker"], shown["window_actions"]) == ("7148", "7148", 2)
