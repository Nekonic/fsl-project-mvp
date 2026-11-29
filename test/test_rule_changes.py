import plays
from shared_rounds import BENIGN_SEARCH


def test_criterion_4_a_rule_that_alerts_on_a_benign_case_fails_its_rule_test(rules_round):
    live, posted = rules_round["noisy_rules"]
    assert live == posted, "the round's start posture did not reach the sensor"

    tested = rules_round["noisy_test"]
    assert not tested["passed"] and BENIGN_SEARCH in tested["failed_benign"], (
        f"a rule hitting 'release' was tested and the benign search for 'release notes' "
        f"did not fail it: {tested['failed_benign']}"
    )
    assert plays.replayed(tested)[BENIGN_SEARCH]["alerted"], plays.replayed(tested)[BENIGN_SEARCH]


def test_invalid_rule_is_rejected_and_not_applied(rules_round):
    shell = rules_round["invalid"].shell
    assert not rules_round["invalid"].ok and shell["exit_code"] not in (0, None, 255), rules_round["invalid"].text
    assert "error" in (shell["stdout"] + shell["stderr"]).lower(), (
        f"sudo suricata -T refused the rule without saying why: {shell}")
    assert rules_round["rules_after_invalid"] == rules_round["rules_before_invalid"]
