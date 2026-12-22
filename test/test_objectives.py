import plays
from shared_rounds import DUMP, ENDS_WITHIN_S, JUDGED_WITHIN_S, LIMIT_S

OBJECTIVES = [objective["key"] for objective in plays.example("w1")["objectives"]]


def test_attacks_alone_take_no_objective(full_run):
    assert full_run["objectives"] == dict.fromkeys(OBJECTIVES, "kept")


def test_the_hashes_a_tool_run_read_take_every_objective_credited_to_that_run_and_marked_detected(full_run):
    assert full_run["dump"]["exit_code"] == 0, full_run["dump"]["output"][-2000:]
    assert full_run["loot"].ok and full_run["loot"].body["lost"], full_run["loot"].text
    assert plays.lost_in(full_run["score"]) == dict.fromkeys(OBJECTIVES, (full_run["markers"][DUMP], True))


def test_the_hashes_of_one_round_take_nothing_in_the_next(full_run):
    assert full_run["stale_loot"].ok and full_run["stale_loot"].body["lost"] is False, full_run["stale_loot"].text
    assert full_run["stale_objectives"] == dict.fromkeys(OBJECTIVES, "kept")


def test_a_round_nobody_asks_about_ends_at_its_time_limit_and_is_judged(full_run):
    shown = full_run["timed"]["shown"]
    told = {event["kind"]: plays.at(event["at"]) for event in full_run["timed"]["events"]}

    assert (shown["phase"], shown["end_reason"]) == ("ended", "time_limit"), shown
    assert abs(plays.at(shown["ends_at"]) - plays.at(shown["started"]) - LIMIT_S) < 1, shown
    assert 0 <= told["round.ending"] - plays.at(shown["ends_at"]) <= ENDS_WITHIN_S, told
    assert "round.judged" in told and told["round.judged"] - plays.at(shown["judge_at"]) <= JUDGED_WITHIN_S, told
