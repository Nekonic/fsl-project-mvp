import plays


def test_criterion_4_a_rule_that_alerts_on_a_benign_case_is_warned_at_reload(rules_round):
    live, posted = rules_round["noisy_rules"]
    assert live == posted, "the round's start posture did not reach the sensor"

    reloaded = rules_round["noisy_reload"]
    assert plays.benign_alerted(reloaded) and "/search/" in reloaded["stderr"], (
        f"a rule hitting the query 모니터 was reloaded and the benign search for '모니터 암' "
        f"drew no warning: {reloaded}"
    )


def test_invalid_rule_is_rejected_and_not_applied(rules_round):
    shell = rules_round["invalid"].shell
    assert not rules_round["invalid"].ok and shell["exit_code"] not in (0, None, 255), rules_round["invalid"].text
    assert "error" in (shell["stdout"] + shell["stderr"]).lower(), (
        f"sudo suricata -T refused the rule without saying why: {shell}")
    assert rules_round["rules_after_invalid"] == rules_round["rules_before_invalid"]
