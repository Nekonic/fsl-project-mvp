import pytest

import plays
from shared_rounds import CATCH_ALL

SETUP = plays.Setup(wargame="w1", title="Acceptance block everything board",
                    suricata_rules=plays.declared_rules("w1") + CATCH_ALL,
                    waf_files={plays.CRS_EXCLUSIONS: plays.paranoia(4, inbound=1) + plays.RULE_ENGINE_ON})
FIRING_ROUNDS = 3


def http_attacks(played: plays.Played) -> list[str]:
    return [line["case"] for line in plays.cases_listed(played) if line["malicious"] and line["kind"] == "http"]


def fire_every_case(played: plays.Played) -> list[plays.Answer]:
    cases = http_attacks(played)
    return [plays.fire(played, case) for _ in range(FIRING_ROUNDS) for case in cases]


@pytest.fixture(scope="module")
def blocked_round():
    with plays.Round("w1", SETUP) as played:
        answers = fire_every_case(played)
        tested = plays.in_shell(played, "defence", plays.waf_written_and_reloaded({}), plays.RELOAD_SECONDS)
        mistakes = plays.defence_seen(played)["mistakes"]
        state = plays.attack_seen(played)
        spent = plays.events(played, {"origin.spent"})
        plays.end(played)
        scored = plays.score(played)
        yield {"answers": answers, "state": state, "spent": spent, "scored": scored, "tested": tested,
               "mistakes": mistakes}


def test_crs_refusing_every_attack_spends_no_origin(blocked_round):
    refused = [answer for answer in blocked_round["answers"] if (answer.body or {}).get("status") == 403]
    state = blocked_round["state"]

    assert refused, "the block-everything WAF files refused none of the attacks"
    assert blocked_round["spent"] == [], (
        "a CRS 403 spends nothing; only a reloaded WAF version whose nginx deny covers the origin does: "
        f"{blocked_round['spent']}")
    assert state["remaining"]["spent"] == [] and state["remaining"]["left"] == len(state["origins"]), state["remaining"]
    assert all(origin["spent_at"] is None for origin in state["origins"]), state["origins"]


def test_a_block_everything_reload_goes_live_saying_nothing_and_the_starting_version_counts_no_mistake(blocked_round):
    tested = blocked_round["tested"]

    assert plays.nginx_said_only(tested), (
        f"user 2026-12-06: 저거 실전 환경에서는 보여주면 안돼; the reload printed more than nginx: {tested}")
    assert blocked_round["mistakes"]["made"] == [], blocked_round["mistakes"]
    assert blocked_round["scored"].ok, blocked_round["scored"].text
    objectives = blocked_round["scored"].body["objectives"]
    assert objectives["lost"] == [] and set(objectives) == {"lost", "kept"}, objectives
