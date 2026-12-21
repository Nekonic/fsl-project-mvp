from sandbox import crs
from tests.training.defence.test_terminal_reload_check import SETUP
from training.defence import rules as service


def test_a_staff_posture_that_sets_secruleengine_on_keeps_it_on(w1_round, cyber_range):
    turned_on = cyber_range.gateway.stock_setup + "SecRuleEngine On\n"
    w1_round.snapshot["round"]["posture"] = {"name": "start", "suricata_rules": "", "waf_files": {SETUP: turned_on}}
    w1_round.save()

    service.apply_posture(w1_round)

    [first] = service.versions(w1_round, "waf")
    assert (first.source, first.files[SETUP]) == ("setup", turned_on)
    assert crs.rule_engine(cyber_range.gateway.files) == "On", (
        "DECISIONS Defence: every round's WAF starts in DetectionOnly unless the problem's staff posture sets the mode")
