import pytest

import plays

CONTROL = "board-sqli-search"
CANDIDATE = (
    'alert http any any -> any any (msg:"tested SQL injection in search"; '
    'flow:established,to_server; http.uri; content:"1=1"; sid:9009982; rev:1;)\n'
)
NOT_NGINX = "not_a_directive on;\n"
SETUP = plays.Setup(wargame="board", title="Acceptance terminal reload board", probe_cases=(CONTROL,))


@pytest.fixture(scope="module")
def played():
    with plays.Round("board", SETUP) as held:
        yield held


@pytest.fixture(scope="module")
def applied_round(played):
    ids_applied = plays.apply_ids(played, plays.declared_rules(played.wargame) + CANDIDATE)
    fired = plays.fired(played, CONTROL)
    listed = plays.alerts_until(played, lambda listed: any(
        alert["signature"].startswith("tested ") for alert in plays.marked(listed, fired["marker"])))
    return {"ids_applied": ids_applied, "ids_versions": plays.versions(played, "ids"),
            "marker": fired["marker"], "alerts": listed}


@pytest.fixture(scope="module")
def waf_round(played):
    blocking = plays.appended(played, plays.CRS_SETUP, plays.RULE_ENGINE_ON)
    waf_applied = plays.tune_waf(played, blocking)
    live = plays.waf_files(played)
    broken = plays.tune_waf(played, plays.appended(played, plays.SITE_CONF, NOT_NGINX))
    return {"waf_applied": waf_applied, "changed": blocking, "live": live, "broken": broken,
            "after_broken": plays.waf_files(played), "waf_versions": plays.versions(played, "waf")}


def test_ids_rules_reloaded_in_the_ids_terminal_are_recorded_as_a_terminal_version(applied_round):
    assert applied_round["ids_applied"].ok, applied_round["ids_applied"].text
    head = max(applied_round["ids_versions"], key=lambda line: line["version"])
    assert head == applied_round["ids_applied"].version and head["source"] == "terminal", head


def test_waf_files_that_can_refuse_are_recorded_at_reload_saying_nothing_of_a_test(waf_round):
    applied = waf_round["waf_applied"]
    assert applied.ok, applied.text
    assert waf_round["live"][plays.CRS_SETUP] == waf_round["changed"][plays.CRS_SETUP], (
        "the reloaded crs-setup.conf is not the one recorded after the reload")
    head = next(line for line in waf_round["waf_versions"] if line["version"] == applied.version["version"])
    assert head["source"] == "terminal" and "tested" not in head and "same_as_tested" not in head, head


def test_waf_files_nginx_refuses_never_go_live(waf_round):
    assert not waf_round["broken"].ok, waf_round["broken"].text
    assert NOT_NGINX not in waf_round["after_broken"][plays.SITE_CONF], "nginx refused the file and it was recorded"
    assert waf_round["after_broken"][plays.CRS_SETUP] == waf_round["changed"][plays.CRS_SETUP]
    assert max(line["version"] for line in waf_round["waf_versions"]) == waf_round["waf_applied"].version["version"], (
        "a refused WAF reload was recorded as a version")


def test_the_reloaded_rule_runs_on_the_live_sensor(applied_round):
    own = {alert["signature"] for alert in plays.marked(applied_round["alerts"], applied_round["marker"])}

    assert any(signature.startswith("tested ") for signature in own), (
        f"the rule reloaded in the terminal never fired on {CONTROL}; its alerts were {sorted(own)}")
