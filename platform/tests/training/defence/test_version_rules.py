from sandbox import crs
from tests.training.defence.test_terminal_reload_check import SETUP
from training.defence import rules as service


def test_a_staff_posture_that_sets_secruleengine_on_keeps_it_on(board_round, cyber_range):
    turned_on = cyber_range.gateway.stock_setup + "SecRuleEngine On\n"
    board_round.snapshot["round"]["posture"] = {"name": "start", "suricata_rules": "", "waf_files": {SETUP: turned_on}}
    board_round.save()

    service.apply_posture(board_round)

    [first] = service.versions(board_round, "waf")
    assert (first.source, first.files[SETUP]) == ("setup", turned_on)
    assert crs.rule_engine(cyber_range.gateway.files) == "On", (
        "CLAUDE.md: every round's WAF starts in DetectionOnly, unless the staff posture sets SecRuleEngine itself")
