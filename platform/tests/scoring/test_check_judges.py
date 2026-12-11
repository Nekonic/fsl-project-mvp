import json

import pytest

from scoring import baseline, loot
from scoring.loot import GroundTruthUnavailable
from testing.fakes import FakeRunner

VALUES = {"admin": "pbkdf2$admin", "jiwoo": "pbkdf2$jiwoo", "minsu": "pbkdf2$minsu"}
DUMP = "| username | password |\n| admin | pbkdf2$admin |\n| jiwoo | pbkdf2$jiwoo |\n"
CHECKED = [{"key": "rogue", "name": "a rogue admin", "rule": {"judge": "check", "check": "rogue-admin"}}]


def reach(runner):
    return lambda role: runner


def test_a_judge_file_s_owner_and_mode_are_read_on_the_site():
    runner = FakeRunner().answer("stat -c %U %a /opt/range/check", "root 700")

    found = baseline.judge_file_stat("check", reach(runner))

    assert (found.owner, found.mode) == ("root", 0o700)


def test_the_objectives_check_prints_lost_are_read_without_running_reset():
    runner = FakeRunner().answer("stat -c", "root 700").answer("timeout 120 /opt/range/check", json.dumps(
        {"lost": [{"objective": "rogue-admin", "at": "2026-12-10T00:00:00+00:00", "evidence": "user 9"}]}))

    assert baseline.lost_now(CHECKED, reach(runner)) == ["rogue"]
    assert not runner.matching("/opt/range/reset")


def test_a_check_output_off_the_contract_is_no_loss_but_unavailable():
    runner = FakeRunner().answer("stat -c", "root 700").answer("timeout 120 /opt/range/check", "nothing")

    with pytest.raises(GroundTruthUnavailable):
        baseline.lost_now(CHECKED, reach(runner))


def test_a_reset_output_with_one_empty_value_among_good_ones_is_no_ground_truth():
    runner = FakeRunner().answer("stat -c", "root 700").answer("timeout 120 /opt/range/reset", json.dumps(
        {"values": {**VALUES, "jiwoo": ""}}))

    with pytest.raises(GroundTruthUnavailable):
        loot.reset_values(runner)


@pytest.mark.parametrize("rule, text, taken", [
    ({"judge": "values_any", "min_matched": 1}, DUMP, True),
    ({"judge": "values_account", "account": "admin"}, DUMP, True),
    ({"judge": "values_account", "account": "minsu"}, DUMP, False),
    ({"judge": "values_all", "coverage": 1.0}, DUMP, False),
    ({"judge": "values_all", "coverage": 1.0}, DUMP + "| minsu | pbkdf2$minsu |\n", True),
    ({"judge": "values_any", "min_matched": 1}, "<html>no rows</html>", False),
])
def test_loot_in_an_attack_s_answer_takes_an_objective_by_the_objective_s_own_judge(rule, text, taken):
    assert baseline.takes(rule, text, VALUES) is taken
