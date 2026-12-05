import json

import pytest

import plays

PROBED = "board-sqli-search"
CANDIDATE = (
    'alert http any any -> any any (msg:"candidate catch-all"; '
    'flow:established,to_server; http.uri; content:"/"; sid:9009981; rev:1;)\n'
)
MANIFEST = plays.WARGAMES / "board" / "probes" / "manifest.json"
SETUP = plays.Setup(wargame="board", title="Acceptance rule test isolation board", probe_cases=(PROBED,))


def probe_markers() -> set[str]:
    if not MANIFEST.is_file():
        return set()
    cases = json.loads(MANIFEST.read_text()).get("cases") or {}
    return {str(entry.get("marker") or case) if isinstance(entry, dict) else case
            for case, entry in cases.items() if entry is not None}


def ground_truth(played: plays.Played) -> list[tuple[str, str]]:
    return sorted((line["key"], line["state"]) for line in plays.defence_seen(played)["objectives"])


@pytest.fixture(scope="module")
def tested_round():
    with plays.Round("board", SETUP) as played:
        sent = plays.fired(played, PROBED)
        before_alerts = plays.alerts_until(played, lambda listed: bool(plays.marked(listed, sent["marker"])))
        before_truth = ground_truth(played)
        ids = plays.ids_reloaded(played, plays.declared_rules(played.wargame) + CANDIDATE)
        edited = {**plays.appended(played, plays.CRS_SETUP, plays.RULE_ENGINE_ON),
                  **plays.appended(played, plays.CRS_EXCLUSIONS, plays.STATIC_EXCLUDED)}
        waf = plays.tune_waf(played, edited)
        after_truth = ground_truth(played)
        live = plays.fired(played, PROBED)["marker"]
        after_alerts = plays.alerts_until(played, lambda listed: bool(plays.marked(listed, live)))
        yield {"ids": ids, "waf": waf, "before_truth": before_truth, "after_truth": after_truth,
               "before_alerts": before_alerts, "after_alerts": after_alerts, "live": live, "sent": sent}


def test_the_waf_starts_in_detection_only_and_crs_still_alerts_on_the_attack(tested_round):
    assert tested_round["sent"].get("status") != 403, (
        f"CRS refused {PROBED} although the round's WAF starts in DetectionOnly: {tested_round['sent']}")
    assert plays.marked(tested_round["before_alerts"], tested_round["sent"]["marker"]), (
        "CRS in DetectionOnly logged no alert for the attack, so detection does not work before blocking is on")


def test_both_reloads_replay_the_recorded_normal_requests(tested_round):
    assert PROBED in plays.recorded_cases("board"), (
        f"{PROBED} has no recorded probe; run bin/record-probes board and commit the manifest")
    assert tested_round["ids"].get("ok") and plays.benign_alerted(tested_round["ids"]), (
        f"the IDS reload did not warn that a catch-all rule alerted on the normal requests: {tested_round['ids']}")
    assert tested_round["waf"].ok, tested_round["waf"].text


def test_a_rule_test_leaves_the_round_s_ground_truth_unchanged(tested_round):
    assert tested_round["after_truth"] == tested_round["before_truth"], (
        "an objective changed state while only the reload checks ran; the test must never reach the round's target")


def test_a_rule_test_adds_no_detection_to_the_round(tested_round):
    assert plays.marked(tested_round["after_alerts"], tested_round["live"]), (
        "a live case fired after the reloads drew no alert, so the round's ingest proves nothing about the probes")
    seen = {alert["id"] for alert in tested_round["before_alerts"]}
    new = [alert for alert in tested_round["after_alerts"] if alert["id"] not in seen]
    from_probes = [alert for alert in new if alert["request_id"] in probe_markers() or alert["src_ip"] == "127.0.0.1"]

    assert from_probes == [], (
        f"the reload checks' probes reached the round's alerts: {from_probes[:5]}; the IDS check must read its own "
        f"scratch eve.json and the WAF check its own audit log")
