from datetime import datetime, timedelta, timezone

import pytest

from domain.round_rules import (
    AllocationState,
    Matchup,
    Phase,
    RoundState,
    ended,
    final_reason,
    may_start_scored,
    mistake_kinds,
    mistakes_counted,
    mistakes_left,
    one_player_holds_both_seats,
    plays_a_problem,
)

T0 = datetime(2026, 9, 18, 12, 0, 0, tzinfo=timezone.utc)
LIMIT = {"time_limit_s": 60}
FAILED = {"defender_mistakes": 3, "defender_counted": True}
ALL_LOST = {"objectives_lost": 2}
SPENT = {"origins_left": 0}


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def state(*given, now=30, third=None, spent=None):
    held = {"phase": Phase.RUNNING, "objectives_total": 2, "origins_total": 3, "origins_left": 3, "benign_passes": 1}
    for one in given:
        held |= one
    return RoundState(now=at(now), started_at=T0, third_mistake_at=None if third is None else at(third),
                      origins_spent_at=None if spent is None else at(spent), **held)


@pytest.mark.parametrize("held, reason", [
    (state(), None),
    (state(LIMIT, now=59), None),
    (state(LIMIT, now=60), "time_limit"),
    (state({"objectives_lost": 1}), None),
    (state(ALL_LOST), "all_objectives_lost"),
    (state({"objectives_total": 0}), None),
    (state({"origins_left": 1}), None),
    (state(SPENT), "origins_spent"),
    (state(SPENT, {"benign_passes": 0}), None),
    (state(SPENT, {"benign_passes": 0, "benign_listed": False}), "origins_spent"),
    (state(SPENT, {"origins_total": 0}), None),
    (state(FAILED, {"defender_mistakes": 2}), None),
    (state(FAILED), "defender_failed"),
    (state(FAILED, {"defender_counted": False, "defender_mistakes": 9}), None),
    (state(LIMIT, FAILED, ALL_LOST, SPENT), "defender_failed"),
    (state(LIMIT, FAILED, now=99, third=59), "defender_failed"),
    (state(LIMIT, FAILED, now=99, third=60), "time_limit"),
    (state(LIMIT, FAILED, now=99), "time_limit"),
    (state(LIMIT, FAILED, {"defender_mistakes": 2}, now=99, third=5), "time_limit"),
    (state(LIMIT, ALL_LOST, SPENT, now=99), "time_limit"),
    (state(ALL_LOST, SPENT), "all_objectives_lost"),
    *((state({"phase": phase}, LIMIT, FAILED, ALL_LOST, SPENT, now=99, third=5), None)
      for phase in (Phase.CREATED, Phase.STARTING, Phase.ENDED)),
])
def test_a_running_round_ends_for_the_first_of_the_limit_the_third_mistake_every_loss_and_spent_origins(held, reason):
    assert ended(held) == reason


@pytest.mark.parametrize("reason, held, final", [
    ("time_limit", state(LIMIT, FAILED, now=60, third=59), "defender_failed"),
    ("time_limit", state(LIMIT, FAILED, now=60, third=60), "time_limit"),
    ("time_limit", state(LIMIT, FAILED, now=60), "time_limit"),
    ("time_limit", state(LIMIT, FAILED, {"defender_counted": False}, now=60, third=5), "time_limit"),
    ("time_limit", state(LIMIT, FAILED, {"defender_mistakes": 2}, now=60, third=5), "time_limit"),
    ("origins_spent", state(FAILED, spent=40, third=39), "defender_failed"),
    ("origins_spent", state(FAILED, spent=40, third=40), "origins_spent"),
    ("origins_spent", state(FAILED, third=5), "origins_spent"),
    ("all_objectives_lost", state(LIMIT, FAILED, spent=40, third=5), "all_objectives_lost"),
    ("ended_by_operator", state(LIMIT, FAILED, spent=40, third=5), "ended_by_operator"),
])
def test_a_third_mistake_found_after_the_end_changes_the_reason_only_when_it_came_before_that_end(reason, held, final):
    assert final_reason(reason, held) == final


@pytest.mark.parametrize("matchup, plays, counts, both_seats", [
    (Matchup.DEF_VS_BOT, True, True, False), (Matchup.ATK_VS_BOT, True, False, False), (Matchup.PVP, False, True, False),
    (Matchup.SANDBOX, False, True, True),
])
def test_a_matchup_says_whether_it_plays_a_problem_counts_mistakes_and_seats_one_player_twice(matchup, plays, counts, both_seats):
    assert (plays_a_problem(matchup), mistakes_counted(matchup), one_player_holds_both_seats(matchup)) == (plays, counts, both_seats)


def test_a_mistake_names_each_check_that_found_it_and_the_third_leaves_none():
    refused, denied = [{"case": "normal-search"}], ["73.0.0.11"]

    assert [mistake_kinds(*found) for found in ((refused, []), ([], denied), (refused, denied), ([], []))] == [
        ("replay_refused",), ("customer_denied",), ("customer_denied", "replay_refused"), ()]
    assert [mistakes_left(count) for count in range(5)] == [3, 2, 1, 0, 0]


@pytest.mark.parametrize("fallen, rotates, allowed", [(False, False, True), (True, False, False), (True, True, True)])
def test_a_range_whose_objective_fell_takes_no_other_round_unless_its_secret_rotates(fallen, rotates, allowed):
    assert may_start_scored(AllocationState(objective_fallen=fallen, secret_rotates=rotates)) is allowed
