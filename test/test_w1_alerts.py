import pytest

import plays
from shared_rounds import SQLI, UNION


def test_every_attack_case_draws_an_alert_that_names_its_mechanism(full_run):
    expected = {case["name"]: case["expect"].lower() for case in plays.example("w1")["attack_requests"]}
    drawn = {name: plays.signatures(full_run["alerts"], marker) for name, marker in full_run["markers"].items()}

    assert {name: sorted(signatures) for name, signatures in drawn.items()
            if not any(expected[name] in signature.lower() for signature in signatures)} == {}


@pytest.mark.parametrize("case", [SQLI, UNION])
def test_the_ids_and_the_waf_each_see_the_sql_injection(full_run, case):
    drawn = plays.drawn_by(full_run["alerts"], full_run["markers"][case])

    assert {alert["engine"] for alert in drawn} == {"ids", "waf"}


def test_neither_the_customers_nor_the_range_itself_draws_an_alert(full_run):
    attack = {full_run["first"], full_run["moved"]}
    markers = {*full_run["markers"].values(), *(sent for _, sent in full_run["sent"].values())}

    assert [alert for alert in full_run["alerts"]
            if alert["src_ip"] not in attack and alert["request_id"] not in markers][:5] == []
