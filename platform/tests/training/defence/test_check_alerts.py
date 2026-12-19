from tests.training.defence.conftest import LOGIN_RULE
from training.defence import rules

LOGIN, LISTED = "board-sqli-login-bypass", "board-normal-post-list"
CASES = [{"case": LOGIN, "malicious": True, "tool_case": False, "expect": "SQL", "marker": f"probe-{LOGIN}"},
         {"case": LISTED, "malicious": False, "tool_case": False, "expect": None, "marker": f"probe-{LISTED}"}]


def test_a_check_replays_its_recordings_through_the_wargame_s_ids_rules_and_the_live_waf(w1_round, cyber_range,
                                                                                        settings):
    found = rules.check_alerts(w1_round.allocation, LOGIN_RULE, settings.CR_PROBES / "w1" / "v1", CASES)

    assert found[LOGIN]["survived"] is True and {"engine": "ids", "rule": "1002", "signature": "SQL login bypass"} in found[LOGIN]["alerts"]
    assert found[LISTED] == {"survived": False, "alerts": []}
    assert {probe["marker"] for probe in cyber_range.gateway.probes} == {f"probe-{LOGIN}", f"probe-{LISTED}"}


def test_an_attack_alert_that_names_none_of_its_expect_does_not_count(w1_round, cyber_range, settings):
    cases = [{**CASES[0], "expect": "traversal"}, CASES[1]]

    found = rules.check_alerts(w1_round.allocation, LOGIN_RULE, settings.CR_PROBES / "w1" / "v1", cases)

    assert found[LOGIN] == {"survived": False, "alerts": [{"engine": "ids", "rule": "1002", "signature": "SQL login bypass"}]}


def test_a_tool_attack_is_judged_on_the_waf_by_the_alerts_the_check_read_live_under_its_marker(w1_round, cyber_range,
                                                                                               settings):
    sqlmap = "board-sqli-orderby-sqlmap"
    cases = [{"case": sqlmap, "malicious": True, "tool_case": True, "expect": "libinjection", "marker": f"probe-{sqlmap}"},
             CASES[1]]
    live = {sqlmap: [{"rule": "942100", "signature": "SQL Injection Attack Detected via libinjection"}]}

    found = rules.check_alerts(w1_round.allocation, LOGIN_RULE, settings.CR_PROBES / "w1" / "v1", cases, live)

    assert found[sqlmap] == {"survived": True, "alerts": [
        {"engine": "waf", "rule": "942100", "signature": "SQL Injection Attack Detected via libinjection"}]}
    assert {probe["marker"] for probe in cyber_range.gateway.probes} == {f"probe-{LISTED}"}
