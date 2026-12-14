import pytest

import plays


def test_a_player_reads_no_score_while_the_round_runs_and_reads_it_once_ended(board_round):
    while_running = board_round["score_while_running"]
    assert while_running.status == 409 and "round_running" in while_running.codes, (
        f"the score leaked to a player before the round ended; a live tally lets either side play to the number: "
        f"{while_running.text}"
    )

    assert board_round["ended"].ok or "round_closed" in board_round["ended"].codes, board_round["ended"].text

    after = board_round["score_once_ended"]
    assert after.status == 200, after.text
    assert set(after.body) >= {"objectives", "free_actions"}, after.body
    assert "outcomes" not in after.body, "the per-case TP, FP, FN, TN classification is no longer part of the score"


@pytest.mark.parametrize("shared, wargame, detected_in_round, responded_in_round", [
    ("board_round", "w1", True, True), ("rogue_admin_round", "w2", True, False)])
def test_each_lost_objective_is_one_the_wargame_declares_and_carries_its_response_mark(
        shared, wargame, detected_in_round, responded_in_round, request):
    seen = request.getfixturevalue(shared)
    if "response" in seen:
        assert seen["response"].ok, f"the tested WAF rule refusing the attack did not go live: {seen['response'].text}"
    objectives = (seen["scored"] if "scored" in seen else seen["score"])["objectives"]

    assert objectives["lost"], f"no objective was lost in {shared}, so the sum proves nothing"
    assert any(breach["responded"] is responded_in_round for breach in objectives["lost"]), (
        f"{shared} lost no objective with responded {responded_in_round}, so that case goes unchecked: "
        f"{objectives['lost']}")
    assert {breach["key"] for breach in objectives["lost"]} <= set(plays.objective_keys(wargame)), objectives
    assert set(objectives) == {"lost", "kept"} and not any(
        "difficulty" in one for part in ("lost", "kept") for one in objectives[part]), (
        f"user-orders #186: the objectives' difficulty and their sum are deleted: {objectives}")


@pytest.mark.parametrize("shared, detected_in_round", [("board_round", True), ("rogue_admin_round", True)])
def test_a_lost_objective_carries_its_detection_mark_beside_the_score(shared, detected_in_round, request):
    seen = request.getfixturevalue(shared)
    lost = (seen["scored"] if "scored" in seen else seen["score"])["objectives"]["lost"]

    assert any(breach["detected"] is detected_in_round for breach in lost), (
        f"{shared} lost no objective with detected {detected_in_round}, so that mark goes unchecked: {lost}")
