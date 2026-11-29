import pytest

import plays
from shared_rounds import CATCH_ALL

SETUP = plays.Setup(wargame="board", title="Acceptance block everything board",
                    suricata_rules=plays.declared_rules("board") + CATCH_ALL,
                    waf_files={plays.CRS_EXCLUSIONS: plays.paranoia(4, inbound=1) + plays.RULE_ENGINE_ON})
FIRING_ROUNDS = 3


def http_attacks(played: plays.Played) -> list[str]:
    return [line["case"] for line in plays.cases_listed(played) if line["malicious"] and line["kind"] == "http"]


def fire_every_case(played: plays.Played) -> list[plays.Answer]:
    cases = http_attacks(played)
    return [plays.fire(played, case) for _ in range(FIRING_ROUNDS) for case in cases]


@pytest.fixture(scope="module")
def blocked_round():
    benign = {case["name"] for case in plays.declared_cases("board") if case.get("malicious") is False}
    with plays.Round("board", SETUP) as played:
        answers = fire_every_case(played)
        tested = plays.rule_test_waf(played, plays.waf_files(played))
        state = plays.attack_seen(played)
        spent = plays.events(played, {"origin.spent"})
        plays.end(played)
        scored = plays.score(played)
        yield {"answers": answers, "state": state, "spent": spent, "scored": scored, "benign": benign,
               "tested": tested}


def test_crs_refusing_every_attack_spends_no_origin(blocked_round):
    refused = [answer for answer in blocked_round["answers"] if (answer.body or {}).get("status") == 403]
    state = blocked_round["state"]

    assert refused, "the block-everything WAF files refused none of the attacks"
    assert blocked_round["spent"] == [], (
        f"a CRS 403 spends nothing; only an nginx deny or limit_req in the WAF's error log does: {blocked_round['spent']}")
    assert state["remaining"]["spent"] == [] and state["remaining"]["left"] == len(state["origins"]), state["remaining"]
    assert all(origin["spent_at"] is None for origin in state["origins"]), state["origins"]


def test_a_block_everything_defence_fails_its_rule_test_on_the_benign_cases(blocked_round):
    assert blocked_round["tested"].ok, blocked_round["tested"].text
    tested = blocked_round["tested"].body
    refused = {name for name, row in plays.replayed(tested).items() if not row["malicious"] and row["refused"]}

    assert not tested["passed"] and set(tested["failed_benign"]) & blocked_round["benign"], (
        f"WAF files that refuse everything passed their rule test: {tested['failed_benign']}")
    assert set(tested["failed_benign"]) == refused, (tested["failed_benign"], refused)
    assert blocked_round["scored"].ok, blocked_round["scored"].text
    objectives = blocked_round["scored"].body["objectives"]
    assert objectives["lost"] == [] and objectives["weighted"] == 0, objectives
