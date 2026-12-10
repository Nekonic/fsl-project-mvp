from datetime import datetime

import plays
from shared_rounds import CONTROL


def test_a_board_round_starts_with_no_objective_lost(board_round):
    held = board_round["objectives_at_start"]

    assert {line["key"] for line in held} == set(plays.objective_keys("w1")), held
    assert {line["state"] for line in held} == {"kept"}, held


def test_a_breach_is_scored_and_attributed_to_the_attack_that_took_it(board_round):
    submitted = board_round["real_loot"]
    assert submitted.status == 200, submitted.text
    assert submitted.body["lost"], "the exfiltrated hashes lost no objective"

    lost = board_round["scored"]["objectives"]["lost"]
    assert {breach["key"] for breach in lost} == set(plays.objective_keys("w1")), lost
    assert board_round["control_alerts"], (
        "the attack that took the loot drew no alert, so a breach tied to it reads exactly like one tied to nothing"
    )
    assert lost, "nothing was taken, so attribution proves nothing"
    for breach in lost:
        assert (breach["attributed_marker"], breach["detected"]) == (board_round["last_marker"], True), (
            f"the loot went in right after the second SQLi case, so each breach must be tied to that case and "
            f"detected through the first one's alerts; {breach['key']} carried {breach}"
        )
        fell, submitted = (datetime.fromisoformat(breach[name]) for name in ("fell_at", "submitted_at"))
        assert breach["timed_by"] == "action" and fell < submitted, (
            f"no answer held the hashes the driver read itself, so the loss falls when the last attack before the "
            f"submission ended (DECISIONS 2026-12-11); {breach['key']} carried {breach}")


def test_attacks_the_defence_detected_take_no_objective_without_the_target_s_own_record(full_run):
    objectives = full_run["score"]["objectives"]

    assert plays.marked(full_run["alerts"], full_run["markers"][CONTROL])
    assert objectives["lost"] == [], (
        f"no loot was submitted and the board's data did not change, yet the score marked objectives lost: "
        f"{objectives['lost']}. Only the target decides an objective")
    assert {line["key"] for line in objectives["kept"]} == set(plays.objective_keys("w1")), objectives["kept"]
    assert set(objectives) == {"lost", "kept"}, objectives
