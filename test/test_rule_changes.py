import pytest

import plays
from shared_rounds import SQLI, UNION

CUSTOMER_SEARCH = ('alert http any any -> any any (msg:"customer search caught"; http.uri.raw; '
                   'content:"q=%EB%AA%A8%EB%8B%88%ED%84%B0"; nocase; sid:9009999; rev:1;)\n')
PORTED = ('alert http $EXTERNAL_NET any -> $HOME_NET $HTTP_PORTS (msg:"ported SQLi probe"; '
          'flow:established,to_server; http.uri; pcre:"/\\x27[\\s+]*or[\\s+]/i"; sid:9009995; rev:1;)\n')
BUFFERLESS = ('alert http any any -> any any (msg:"UNION without a buffer"; flow:established,to_server; '
              'content:"UNION"; nocase; sid:9009996; rev:1;)\n')
STARTING_RULES = plays.declared_rules("w1") + CUSTOMER_SEARCH + PORTED
SETUP = plays.Setup(wargame="w1", title="Acceptance rule changes w1", side="attack", suricata_rules=STARTING_RULES)
CUSTOMER_WAIT = 480.0
BURST = 40
LIMIT_REFUSED = {"429", "503"}


def limited(rpm: int) -> dict[str, str]:
    return {plays.HTTP_CONF: f"limit_req_zone $binary_remote_addr zone=acceptance:1m rate={rpm}r/m;\n",
            plays.SITE_CONF: "limit_req zone=acceptance burst=8;\n"}


def burst(played: plays.Played) -> list[str]:
    ran = plays.in_shell(played, "attack", f"for i in $(seq {BURST}); do curl -s -o /dev/null -w '%{{http_code}}\\n' "
                                           f"--max-time 20 https://{plays.site_name('w1')}/ & done; wait")
    assert ran["ok"], ran
    return ran["stdout"].split()


def requests_recorded(played: plays.Played, ip: str) -> int:
    return next((line["requests"] for line in plays.done("defence_traffic", played.defence,
                                                         round_id=played.round)["by_origin"] if line["ip"] == ip), 0)


@pytest.fixture(scope="module")
def changed():
    with plays.Round("w1", SETUP, matchup="atk_vs_bot") as played:
        attack_ips = {origin["ip"] for origin in plays.attack_seen(played)["origins"]}
        base = plays.waf_files(played)
        seen = {"starting": (plays.ids_rules(played), plays.in_shell(played, "ids", "sudo suricata -T"))}
        seen["refused"] = {
            "a rule Suricata cannot read": plays.apply_ids(played, "this is not a rule"),
            "a file nginx cannot read": plays.tune_waf(played, base, {plays.SITE_CONF: "not_a_directive on;\n"}),
            "a rate limit below the customers' rate": plays.tune_waf(played, base, limited(30))}

        seen["ids"] = plays.apply_ids(played, STARTING_RULES + BUFFERLESS)
        seen["caught"] = {"ported SQLi probe": plays.fired(played, SQLI)["marker"],
                          "UNION without a buffer": plays.fired(played, UNION)["marker"]}
        plays.alerts_until(played, lambda listed: all(
            signature in plays.signatures(listed, marker) for signature, marker in seen["caught"].items()))

        seen["waf"] = plays.tune_waf(played, base, {plays.CRS_SETUP: plays.RULE_ENGINE_ON,
                                                    plays.CRS_EXCLUSIONS: plays.SQLI_IN_SEARCH_REFUSED, **limited(600)})
        seen["blocked"], seen["served"] = plays.fired(played, SQLI), plays.sent(played, "/")
        seen["burst"] = burst(played)
        seen["sent"] = len([*seen["caught"], seen["blocked"], seen["served"], *seen["burst"]])
        worn = plays.attack_seen(played)["remaining"]["origin"]["ip"]
        seen["recorded"] = plays.eventually(lambda: requests_recorded(played, worn),
                                            lambda count: count >= seen["sent"], plays.ALERT_WAIT)
        seen["alerts"] = plays.alerts_until(played, lambda listed: (
            plays.signatures(listed, seen["blocked"]["marker"]) >= {"SQL injection in search refused"}
            and any(alert["signature"] == "customer search caught" for alert in listed)), CUSTOMER_WAIT)
        seen["on_customers"] = [alert for alert in seen["alerts"] if alert["src_ip"] not in attack_ips]
        seen["versions"] = {engine: [version["source"] for version in plays.versions(played, engine)]
                            for engine in ("ids", "waf")}
        seen["spent"] = (plays.attack_seen(played)["remaining"]["spent"], plays.events(played, "origin.spent"))
        yield seen


def test_the_sensor_starts_on_the_rules_the_problem_holds_and_suricata_reads_them(changed):
    live, checked = changed["starting"]

    assert live == STARTING_RULES and checked["ok"], (live[:300], checked)


@pytest.mark.parametrize("change,said", [("a rule Suricata cannot read", 'error parsing signature "this is not a rule"'),
                                         ("a file nginx cannot read", "not_a_directive"),
                                         ("a rate limit below the customers' rate", "limit_req 하한보다 낮음")])
def test_a_change_the_range_refuses_goes_live_nowhere_and_says_why(changed, change, said):
    refused = changed["refused"][change]

    assert not refused.ok and said in refused.said.lower(), refused.text


def test_only_the_changes_that_went_live_are_recorded_as_the_defender_s_versions(changed):
    assert changed["ids"].ok and changed["waf"].ok, (changed["ids"].text, changed["waf"].text)
    assert changed["versions"] == {"ids": ["setup", "terminal"], "waf": ["setup", "terminal"]}


@pytest.mark.parametrize("signature", ["ported SQLi probe", "UNION without a buffer"])
def test_a_pasted_rule_alerts_under_the_very_request_it_caught(changed, signature):
    assert signature in plays.signatures(changed["alerts"], changed["caught"][signature])


def test_a_rule_that_also_fits_a_customer_s_search_alerts_on_the_customer_s_request(changed):
    assert {alert["signature"] for alert in changed["on_customers"]} == {"customer search caught"}


def test_the_defence_agent_s_waf_rule_refuses_the_attack_with_its_own_alert_and_serves_everyone_else(changed):
    marker = changed["blocked"]["marker"]

    assert (changed["blocked"]["status"], changed["served"]["status"]) == (403, 200)
    assert "SQL injection in search refused" in plays.signatures(changed["alerts"], marker)


def test_a_request_limit_refuses_part_of_a_burst_and_spends_no_origin(changed):
    assert len(changed["burst"]) == BURST and set(changed["burst"]) & LIMIT_REFUSED and "200" in changed["burst"], (
        changed["burst"])
    assert changed["recorded"] >= changed["sent"]
    assert changed["spent"] == ([], [])
