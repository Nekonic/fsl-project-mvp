from datetime import datetime

import plays
from shared_rounds import CONTROL


def test_a_w1_round_starts_with_no_objective_lost(w1_round):
    held = w1_round["objectives_at_start"]

    assert {line["key"] for line in held} == set(plays.objective_keys("w1")), held
    assert {line["state"] for line in held} == {"kept"}, held


def test_a_breach_is_scored_and_attributed_to_the_attack_that_took_it(w1_round):
    submitted = w1_round["real_loot"]
    assert submitted.status == 200, submitted.text
    assert submitted.body["lost"], "the exfiltrated hashes lost no objective"

    lost = w1_round["scored"]["objectives"]["lost"]
    assert {breach["key"] for breach in lost} == set(plays.objective_keys("w1")), lost
    assert w1_round["control_alerts"], (
        "the attack that took the loot drew no alert, so a breach tied to it reads exactly like one tied to nothing"
    )
    assert lost, "nothing was taken, so attribution proves nothing"
    answered = w1_round["answered"]
    assert answered.status == 200 and answered.body["status"] not in (403, 429, 503), (
        f"the request sent after the WAF version was refused, so no attack after the version brought anything back: "
        f"{answered.text}")
    assert w1_round["refused_before"]["status"] == 403, (
        f"the SQLi case fired after the WAF version went live and before the answered request was not refused, so "
        f"the response mark of a live refusal before the fall goes unchecked: {w1_round['refused_before']}")
    assert w1_round["refused_after"]["status"] == 403, (
        f"the SQLi case fired after the WAF version went through, so skipping a refused request goes unchecked: "
        f"{w1_round['refused_after']}")
    for breach in lost:
        assert (breach["attributed_marker"], breach["detected"], breach["responded"]) == (
            answered.body["marker"], True, True), (
            f"after the WAF version the driver sent a request the WAF answered and then the SQLi case it refused, so "
            f"each breach must be tied to the answered request, the last attack before the loot that brought "
            f"anything back, detected through the first SQLi case's alerts and answered by the WAF's refusal of the "
            f"SQLi case fired before it; {breach['key']} carried {breach}"
        )
        fell, submitted = (datetime.fromisoformat(breach[name]) for name in ("fell_at", "submitted_at"))
        assert breach["timed_by"] == "action" and fell < submitted, (
            f"no answer held the hashes the driver read itself, so the loss falls when the last attack before the "
            f"submission that the WAF did not refuse ended (DECISIONS 2026-12-11); {breach['key']} carried {breach}")


def test_attacks_the_defence_detected_take_no_objective_without_the_target_s_own_record(full_run):
    objectives = full_run["score"]["objectives"]

    assert plays.marked(full_run["alerts"], full_run["markers"][CONTROL])
    assert objectives["lost"] == [], (
        f"no loot was submitted and the target's data did not change, yet the score marked objectives lost: "
        f"{objectives['lost']}. Only the target decides an objective")
    assert {line["key"] for line in objectives["kept"]} == set(plays.objective_keys("w1")), objectives["kept"]
    assert set(objectives) == {"lost", "kept"}, objectives
