from datetime import datetime, timedelta, timezone

import pytest

from domain.round_rules import (
    ALLOWED_MATCHUPS,
    PLAYERS,
    AllocationState,
    Matchup,
    Phase,
    RoundState,
    Side,
    ended,
    final_reason,
    may_end,
    may_start_scored,
    mistake_kinds,
    mistakes_counted,
    mistakes_left,
    one_player_holds_both_seats,
    plays_a_problem,
)

T0 = datetime(2026, 9, 18, 12, 0, 0, tzinfo=timezone.utc)


def state(**fields):
    base = dict(phase=Phase.RUNNING, now=T0 + timedelta(seconds=60), started_at=T0, time_limit_s=None,
                objectives_total=2, objectives_lost=0, origins_total=3, origins_left=3, benign_passes=0)
    return RoundState(**{**base, **fields})


def test_a_running_round_with_nothing_happened_goes_on():
    assert ended(state()) is None


def test_the_time_limit_ends_the_round():
    assert ended(state(time_limit_s=60)) == "time_limit"
    assert ended(state(time_limit_s=61)) is None


def test_a_human_defender_s_third_mistake_ends_the_round_and_a_bot_s_never_does():
    assert ended(state(defender_mistakes=2, defender_counted=True)) is None
    assert ended(state(defender_mistakes=3, defender_counted=True, objectives_lost=2)) == "defender_failed"
    assert ended(state(defender_mistakes=5, defender_counted=False)) is None


def test_a_mistake_holds_the_kind_of_each_check_that_found_it():
    assert mistake_kinds([], ["73.0.0.11"]) == ("customer_denied",)
    assert mistake_kinds([{"case": "normal-search"}], []) == ("replay_refused",)
    assert mistake_kinds([{"case": "normal-search"}], ["73.0.0.11"]) == ("customer_denied", "replay_refused")
    assert mistake_kinds([], []) == ()


def test_a_third_mistake_made_before_the_time_limit_ends_the_round_as_defender_failed_though_read_after_it():
    read_late = dict(now=T0 + timedelta(seconds=120), time_limit_s=60, defender_mistakes=3, defender_counted=True)

    assert ended(state(**read_late, third_mistake_at=T0 + timedelta(seconds=59))) == "defender_failed"
    assert ended(state(**read_late, third_mistake_at=T0 + timedelta(seconds=60))) == "time_limit"
    assert ended(state(**read_late, third_mistake_at=None)) == "time_limit"
    assert ended(state(**{**read_late, "defender_counted": False}, third_mistake_at=T0)) == "time_limit"


def test_mistakes_left_counts_down_and_stops_at_zero():
    assert [mistakes_left(count) for count in range(5)] == [3, 2, 1, 0, 0]


def test_a_time_limit_end_whose_final_reads_count_a_third_mistake_before_the_limit_is_a_defender_failure():
    over = dict(phase=Phase.ENDED, now=T0 + timedelta(seconds=60), time_limit_s=60, defender_mistakes=3,
                defender_counted=True)

    assert final_reason("time_limit", state(**over, third_mistake_at=T0 + timedelta(seconds=59))) == "defender_failed"
    assert final_reason("time_limit", state(**over, third_mistake_at=T0 + timedelta(seconds=60))) == "time_limit"
    assert final_reason("time_limit", state(**{**over, "defender_mistakes": 2}, third_mistake_at=T0)) == "time_limit"
    assert final_reason("time_limit", state(**{**over, "defender_counted": False}, third_mistake_at=T0)) == "time_limit"
    assert final_reason("ended_by_operator", state(**over, third_mistake_at=T0)) == "ended_by_operator"


def test_an_origins_spent_end_whose_final_reads_count_a_third_mistake_before_the_last_spend_is_a_defender_failure():
    spent = T0 + timedelta(seconds=40)
    over = dict(phase=Phase.ENDED, origins_left=0, origins_spent_at=spent, defender_mistakes=3, defender_counted=True)

    assert final_reason("origins_spent", state(**over, third_mistake_at=spent - timedelta(seconds=5))) == "defender_failed"
    assert final_reason("origins_spent", state(**over, third_mistake_at=spent)) == "origins_spent"
    assert final_reason("origins_spent", state(**{**over, "defender_mistakes": 2}, third_mistake_at=T0)) == "origins_spent"
    assert final_reason("origins_spent", state(**{**over, "defender_counted": False}, third_mistake_at=T0)) == "origins_spent"
    assert final_reason("origins_spent", state(**{**over, "origins_spent_at": None}, third_mistake_at=T0)) == "origins_spent"
    assert final_reason("all_objectives_lost", state(**over, third_mistake_at=T0)) == "all_objectives_lost"


def test_losing_every_objective_ends_the_round():
    assert ended(state(objectives_lost=2)) == "all_objectives_lost"
    assert ended(state(objectives_total=0, objectives_lost=0)) is None


def test_spent_origins_end_the_round_only_after_one_full_benign_pass():
    assert may_end(state(benign_passes=0)) is False
    assert ended(state(origins_left=0, benign_passes=0)) is None
    assert ended(state(origins_left=0, benign_passes=1)) == "origins_spent"


def test_spent_origins_end_a_round_with_no_benign_requests_at_once():
    assert may_end(state(benign_passes=0, benign_listed=False)) is True
    assert ended(state(origins_left=0, benign_passes=0, benign_listed=False)) == "origins_spent"


def test_a_round_without_origins_never_ends_on_origins():
    assert ended(state(origins_total=0, origins_left=0, benign_passes=5)) is None


@pytest.mark.parametrize("phase", [Phase.CREATED, Phase.STARTING, Phase.ENDED])
def test_only_a_running_round_ends(phase):
    assert ended(state(phase=phase, objectives_lost=2)) is None




def test_a_both_sides_problem_takes_both_matchups_against_a_bot():
    assert ALLOWED_MATCHUPS[Side.BOTH] == {Matchup.DEF_VS_BOT, Matchup.ATK_VS_BOT}


@pytest.mark.parametrize(("fallen", "rotates", "allowed"), [
    (False, False, True), (True, False, False), (True, True, True), (False, True, True)])
def test_a_fallen_objective_refuses_a_scored_round_only_when_its_secret_does_not_rotate(fallen, rotates, allowed):
    assert may_start_scored(AllocationState(objective_fallen=fallen, secret_rotates=rotates)) is allowed


def test_a_sandbox_round_is_a_1_1_round_one_player_holds_both_seats_of():
    assert set(PLAYERS[Matchup.SANDBOX].values()) == set(PLAYERS[Matchup.PVP].values()) == {"human"}
    assert plays_a_problem("sandbox") is plays_a_problem("pvp") is False
    assert mistakes_counted("sandbox") is mistakes_counted("pvp") is True
    assert one_player_holds_both_seats("sandbox") is True
    assert [one for one in Matchup if one_player_holds_both_seats(one)] == [Matchup.SANDBOX]


def test_no_problem_offers_the_sandbox_matchup():
    assert all(Matchup.SANDBOX not in offered for offered in ALLOWED_MATCHUPS.values())
