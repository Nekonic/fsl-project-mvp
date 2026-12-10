from datetime import datetime, timedelta, timezone

import pytest

from domain.scoring.fall import BY_ACTION, BY_ANSWER, BY_SUBMISSION, Answer
from domain.types import RESPONSE_ORIGIN, RESPONSE_VERSION, ResponseRecord
from scoring import baseline as baselines
from scoring import losses
from scoring import score as service
from scoring.models import ObjectiveLoss
from telemetry.waf_log import OriginRequest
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
