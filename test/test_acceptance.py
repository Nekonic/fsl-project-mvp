import plays
from shared_rounds import SQLMAP, benign_names


def test_ground_truth_contains_both_labels(full_run):
    recorded = plays.recorded_cases("board")

    assert full_run["markers"], "no attack case was fired"
    assert benign_names() and benign_names() <= recorded, (
        f"without recorded benign cases, a rule that blocks everything passes its rule test: {sorted(recorded)}"
    )


def test_criterion_3_attack_cases_draw_alerts_that_name_their_mechanism(full_run):
    expecting = {case["name"]: case["expect"] for case in full_run["declared"]
                 if case.get("malicious") and case.get("expect") and case["name"] in full_run["markers"]}
    named = [name for name, expect in expecting.items()
             if plays.naming(full_run["alerts"], full_run["markers"][name], expect)]

    assert named, f"no attack case drew an alert that names its mechanism: {sorted(expecting)}"


def test_criterion_3_benign_traffic_draws_no_alert_from_the_round_s_own_rules(full_run):
    reloaded = full_run["ids_reload"]
    noisy = plays.benign_alerts(full_run["alerts"], set(full_run["markers"].values()))

    assert plays.said_nothing_more(reloaded), f"the IDS reload printed more than the sensor's own reply: {reloaded}"
    assert not noisy, f"the round's own rules alerted on traffic no attack sent: {sorted(noisy)}"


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
