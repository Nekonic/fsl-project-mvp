import pytest

import plays
from shared_rounds import SQLI, UNION

CLOCKS_AGREE_WITHIN_S = 0.2
STAMPED_IN_STEPS_OF_S = {"ids": 0.0, "waf": 1.0}


def test_every_attack_case_draws_an_alert_that_names_its_mechanism(full_run):
    expected = {case["name"]: case["expect"].lower() for case in plays.example("w1")["attack_requests"]}
    drawn = {name: plays.signatures(full_run["alerts"], marker) for name, marker in full_run["markers"].items()}

    assert {name: sorted(signatures) for name, signatures in drawn.items()
            if not any(expected[name] in signature.lower() for signature in signatures)} == {}


@pytest.mark.parametrize("case", [SQLI, UNION])
def test_the_ids_and_the_waf_each_see_the_sql_injection(full_run, case):
    drawn = plays.drawn_by(full_run["alerts"], full_run["markers"][case])

    assert {alert["engine"] for alert in drawn} == {"ids", "waf"}


@pytest.mark.parametrize("engine", STAMPED_IN_STEPS_OF_S)
def test_an_alert_is_dated_between_its_request_s_leaving_kali_and_the_answer(full_run, engine):
    slack = CLOCKS_AGREE_WITHIN_S + STAMPED_IN_STEPS_OF_S[engine]

    for token, (left, answered) in full_run["typed"].items():
        dated = [plays.at(alert["time"]) for alert in plays.drawn_by(full_run["alerts"], token)
                 if alert["engine"] == engine]
        assert dated and left - slack <= min(dated) and max(dated) <= answered + CLOCKS_AGREE_WITHIN_S, (
            left, answered, dated)


def test_neither_the_customers_nor_the_range_itself_draws_an_alert(full_run):
    attack = {full_run["first"], full_run["moved"]}
    markers = {*full_run["markers"].values(), *(sent for _, sent in full_run["sent"].values())}

    assert [alert for alert in full_run["alerts"]
            if alert["src_ip"] not in attack and alert["request_id"] not in markers][:5] == []
