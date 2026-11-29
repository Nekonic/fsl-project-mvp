import pytest

import plays
from shared_rounds import CATCH_ALL_ATTACKS, CATCH_ALL_BENIGN, CATCH_ALL_MESSAGE


def indiscriminate(listed: list[dict], attack_markers: set[str]) -> set[str]:
    return {alert["signature"] for alert in listed if alert["request_id"] and alert["request_id"] not in attack_markers}


@pytest.fixture(scope="module")
def block_everything(rules_round):
    return plays.replayed(rules_round["catch_all_test"]), rules_round["catch_all_markers"], rules_round["catch_all_alerts"]


def test_the_experiment_is_valid_at_all(block_everything):
    replayed, markers, listed = block_everything

    assert set(CATCH_ALL_ATTACKS) <= set(replayed), sorted(replayed)
    assert all(replayed[name]["alerted"] for name in CATCH_ALL_ATTACKS), (
        f"the catch-all rule did not alert on every attack, so nothing below proves anything: {replayed}")
    assert any(replayed.get(name, {}).get("alerted") for name in CATCH_ALL_BENIGN), (
        f"the catch-all rule did not alert on benign traffic in its rule test: {replayed}")
    assert indiscriminate(listed, set(markers.values())), (
        "no signature fired on traffic meant to pass, so there is no indiscriminate defence here"
    )


def test_a_rule_that_alerts_on_benign_traffic_fails_its_rule_test(rules_round):
    tested = rules_round["catch_all_test"]

    assert not tested["passed"] and set(tested["failed_benign"]) & set(CATCH_ALL_BENIGN), tested["failed_benign"]


def test_nothing_is_credited_to_a_signature_that_also_fires_on_benign_traffic(block_everything):
    replayed, markers, listed = block_everything
    noise = indiscriminate(listed, set(markers.values()))
    checked = []

    assert CATCH_ALL_MESSAGE in noise, noise
    for name, marker in markers.items():
        own = {alert["signature"] for alert in plays.marked(listed, marker)}
        assert own == {CATCH_ALL_MESSAGE}, (
            f"{name} drew {own}; with the WAF's rule engine off the catch-all must be its only signature")
        assert replayed[name]["alerted"] and replayed[name]["corroborated"] is False, (
            f"{name} was credited with a real detection, and every signature it drew also fired on traffic "
            f"meant to pass: {replayed[name]}. The defence writes that text, so a block-everything rule set would "
            f"earn detection O on every objective"
        )
        checked.append(name)
    assert sorted(checked) == sorted(CATCH_ALL_ATTACKS), checked
