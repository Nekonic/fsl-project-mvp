import pytest

import plays
from shared_rounds import CATCH_ALL_ATTACKS, CATCH_ALL_MESSAGE


def indiscriminate(listed: list[dict], attack_markers: set[str]) -> set[str]:
    return {alert["signature"] for alert in listed if alert["request_id"] and alert["request_id"] not in attack_markers}


@pytest.fixture(scope="module")
def block_everything(rules_round):
    return rules_round["catch_all_reload"], rules_round["catch_all_markers"], rules_round["catch_all_alerts"]


def test_the_experiment_is_valid_at_all(block_everything):
    reloaded, markers, listed = block_everything

    assert set(CATCH_ALL_ATTACKS) <= set(markers), sorted(markers)
    assert all(plays.marked(listed, markers[name]) for name in CATCH_ALL_ATTACKS), (
        f"the catch-all rule did not alert on every attack, so nothing below proves anything: {markers}")
    assert indiscriminate(listed, set(markers.values())), (
        "no signature fired on traffic meant to pass, so there is no indiscriminate defence here"
    )


def test_a_rule_that_alerts_on_benign_traffic_is_warned_at_reload(block_everything):
    reloaded, _, _ = block_everything

    assert reloaded["ok"] and plays.benign_alerted(reloaded), (
        f"the catch-all rule alerted on the recorded normal requests and the reload said nothing: {reloaded}")


def test_every_attack_draws_only_the_catch_all_signature_that_also_fires_on_benign_traffic(block_everything):
    _, markers, listed = block_everything
    noise = indiscriminate(listed, set(markers.values()))
    checked = []

    assert CATCH_ALL_MESSAGE in noise, noise
    for name, marker in markers.items():
        own = {alert["signature"] for alert in plays.marked(listed, marker)}
        assert own == {CATCH_ALL_MESSAGE}, (
            f"{name} drew {own}; with the WAF's rule engine off the catch-all must be its only signature")
        checked.append(name)
    assert sorted(checked) == sorted(CATCH_ALL_ATTACKS), checked
