from telemetry.models import Event
from tests.training.defence.conftest import HTTP, LOGIN_RULE
from training.defence import rules
from training.models import RuleTest

LOGIN, SEARCH, NORMAL, SQLMAP = ("board-sqli-login-bypass", "board-sqli-search", "board-normal-post-list",
                                 "board-sqli-orderby-sqlmap")


def test_a_replayed_attack_survives_only_on_an_alert_that_names_what_it_expects(w1_round, cyber_range, settings):
    found_live = {"rule": "942100", "signature": "Detected via libinjection"}
    waf_alert = {"engine": "waf", **found_live}
    cyber_range.node_runner("sensor").fires = {LOGIN: {"1002": "SQL login bypass"}, NORMAL: {"1001": "not loaded"}}
    cyber_range.gateway.blocks = {f"probe-{SEARCH}": "Detected via libinjection"}
    cases = [{"case": case, "malicious": case != NORMAL, "tool_case": case == SQLMAP, "expect": expect,
              "marker": f"probe-{case}"}
             for case, expect in ((LOGIN, "SQL"), (SEARCH, "traversal"), (SQLMAP, "libinjection"), (NORMAL, None))]

    found = rules.check_alerts(w1_round.allocation, LOGIN_RULE, settings.CR_PROBES / "w1" / "v1", cases,
                               {SQLMAP: [found_live]})

    assert found == {
        LOGIN: {"survived": True, "alerts": [{"engine": "ids", "rule": "1002", "signature": "SQL login bypass"}]},
        SEARCH: {"survived": False, "alerts": [waf_alert]}, SQLMAP: {"survived": True, "alerts": [waf_alert]},
        NORMAL: {"survived": False, "alerts": []}}


def test_a_terminal_version_is_replayed_on_a_scratch_as_the_requests_were_recorded_and_no_player_is_told(
        started, cyber_range, settings):
    unrecorded = "board-normal-login-jiwoo"
    (settings.CR_PROBES / "w1" / "v1" / f"{unrecorded}.request.json").unlink()
    gateway = cyber_range.gateway
    gateway.blocks = {f"probe-{SEARCH}": "SQL Injection Attack"}
    gateway.edited(HTTP, "deny 203.0.113.9;\n", reloaded=True)
    before = len(gateway.sent)

    rules.record_terminal_reload(started)

    version = rules.versions(started, "waf")[-1]
    shown = {row["case"]: row for row in version.tested.result["cases"]}
    replayed = {probe["marker"]: probe for probe in gateway.probes}
    assert version.same_as_tested and version.tested.files == version.files == gateway.files
    assert shown[SEARCH]["alerts"] == [{"rule": "942100", "signature": "SQL Injection Attack"}]
    assert shown[SEARCH]["request"]["path"] == "/search/?q=%27+or+1%3D1--" and shown[LOGIN]["alerts"] == []
    assert version.tested.result["failed_benign"] == []
    assert replayed[f"probe-{LOGIN}"]["body"] == "username=admin%27--"
    assert replayed[f"probe-{LOGIN}"]["response"] == {"status": 200, "body": "ok"}
    assert f"probe-{NORMAL}" in replayed and f"probe-{unrecorded}" not in replayed
    assert not [one for one in gateway.sent[before:] if "nginx -s reload" in one.text]
    assert RuleTest.objects.filter(round=started).count() == 1
    assert not Event.objects.filter(round_id=started.pk, kind="rule.tested").exists()
