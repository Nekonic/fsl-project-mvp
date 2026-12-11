import pytest

import plays

PROBED = "board-sqli-search"
CANDIDATE = (
    'alert http any any -> any any (msg:"candidate catch-all"; '
    'flow:established,to_server; http.uri; content:"/"; sid:9009981; rev:1;)\n'
)
REPLAYED_MARKERS = ("check-", "replay-")
SETUP = plays.Setup(wargame="w1", title="Acceptance rule test isolation board")


def ground_truth(played: plays.Played) -> list[tuple[str, str]]:
    return sorted((line["key"], line["state"]) for line in plays.defence_seen(played)["objectives"])


@pytest.fixture(scope="module")
def tested_round():
    with plays.Round("w1", SETUP) as played:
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


def test_both_reloads_go_live_and_print_nothing_of_the_normal_requests(tested_round):
    assert PROBED in plays.recorded_cases("w1"), (
        f"{PROBED} has no recorded probe; the passed check of w1 records every request it sends")
    assert plays.said_nothing_more(tested_round["ids"]), tested_round["ids"]
    assert tested_round["waf"].ok, tested_round["waf"].text


def test_a_rule_test_leaves_the_round_s_ground_truth_unchanged(tested_round):
    assert tested_round["after_truth"] == tested_round["before_truth"], (
        "an objective changed state while only the reload checks ran; the test must never reach the round's target")


def test_a_rule_test_adds_no_detection_to_the_round(tested_round):
    assert plays.marked(tested_round["after_alerts"], tested_round["live"]), (
        "a live case fired after the reloads drew no alert, so the round's ingest proves nothing about the probes")
    seen = {alert["id"] for alert in tested_round["before_alerts"]}
    new = [alert for alert in tested_round["after_alerts"] if alert["id"] not in seen]
    from_probes = [alert for alert in new
                   if (alert["request_id"] or "").startswith(REPLAYED_MARKERS) or alert["src_ip"] == "127.0.0.1"]

    assert from_probes == [], (
        f"the WAF reload's replayed requests reached the round's alerts: {from_probes[:5]}; the replay must read "
        f"its own scratch audit log")
