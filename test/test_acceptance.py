import plays
from shared_rounds import CATCH_ALL_BENIGN, CONTROL, SQLMAP, benign_names


def test_ground_truth_contains_both_labels(full_run):
    replayed = plays.replayed(full_run["rule_test"])

    assert {name for name, row in replayed.items() if row["malicious"]} & set(full_run["markers"])
    assert benign_names() and benign_names() <= set(replayed), (
        f"without benign cases, a rule that blocks everything passes its rule test: {sorted(replayed)}"
    )


def test_criterion_3_attack_cases_draw_alerts_that_name_their_mechanism(full_run):
    expecting = {case["name"]: case["expect"] for case in full_run["declared"]
                 if case.get("malicious") and case.get("expect") and case["name"] in full_run["markers"]}
    named = [name for name, expect in expecting.items()
             if plays.naming(full_run["alerts"], full_run["markers"][name], expect)]
    credited = [name for name, row in plays.replayed(full_run["rule_test"]).items()
                if row["malicious"] and row["corroborated"] is True]

    assert named, f"no attack case drew an alert that names its mechanism: {sorted(expecting)}"
    assert credited, (
        f"the round's own rules corroborate no attack case in their rule test, so detection O is out of reach: "
        f"{full_run['rule_test']['cases']}")


def test_criterion_3_benign_cases_pass_the_rule_test(full_run):
    tested = full_run["rule_test"]
    benign = {name: row for name, row in plays.replayed(tested).items() if not row["malicious"]}

    assert tested["passed"] and tested["failed_benign"] == [] and tested["untested_benign"] == [], tested
    assert benign and not [name for name, row in benign.items() if row["alerted"]], (
        f"the round's own rules alerted on benign traffic, so no change could go live: {benign}")


def test_one_sqlmap_run_draws_many_alerts_under_its_one_marker(full_run):
    drawn = plays.marked(full_run["alerts"], full_run["markers"][SQLMAP])

    assert len(drawn) > 1, f"{SQLMAP} sends many requests through the WAF and must draw many alerts: {len(drawn)}"


def test_detections_are_spread_across_cases(full_run):
    owners = [name for name, marker in full_run["markers"].items() if plays.marked(full_run["alerts"], marker)]

    assert len(owners) > 1, (
        f"only one case was detected; alerts may have collapsed onto one case: {owners}"
    )


def test_the_stack_does_not_attack_itself(full_run):
    own = sorted({(alert["src_ip"], alert["rule"], alert["signature"]) for alert in full_run["alerts"]
                  if alert["src_ip"] in full_run["own_sources"]})
    numeric_host = [line for line in own if line[1] == "920350"]

    assert own == [], (
        f"the stack raised alerts on traffic it sent from its own addresses {sorted(full_run['own_sources'])}: "
        f"{own}. Rule 920350 among them ({numeric_host}) means the WAF runs on an image without the 920350 removal, "
        f"filing a false positive against the defence it is scoring."
    )


def test_an_alert_that_does_not_name_the_mechanism_is_not_corroborated(rules_round):
    replayed = plays.replayed(rules_round["generic_test"])

    assert any(name in replayed for name in CATCH_ALL_BENIGN), "no benign case was replayed beside the generic rule"
    assert replayed[CONTROL]["alerted"] and replayed[CONTROL]["corroborated"] is False, (
        f"a rule whose message says 'generic probe' caught the SQL injection and was credited with naming it: "
        f"{replayed[CONTROL]}")


def test_benign_traffic_comes_from_the_infra_not_the_attacker(rules_round):
    attack_markers = set(rules_round["noisy_markers"].values())
    benign = [alert for alert in rules_round["noisy_alerts"]
              if alert["request_id"] and alert["request_id"] not in attack_markers]
    processes = rules_round["attacker_processes"].splitlines()

    assert benign, "no alert carried a benign marker, so nothing shows where benign traffic comes from"
    assert not [alert for alert in benign if alert["src_ip"] in rules_round["noisy_origins"]], (
        f"benign requests left from an attack origin: {[a for a in benign if a['src_ip'] in rules_round['noisy_origins']][:5]}")
    assert not [line for line in processes if "customers.py" in line or line.split(" ", 1)[0] == "cr-users"], (
        f"the attacker box runs the customers' program: {processes}")
