import plays
from shared_rounds import BENIGN_SEARCH, CONTROL, UNION


def test_an_attack_on_the_board_is_detected_and_a_benign_request_passes(full_run):
    expect = next(case["expect"] for case in full_run["declared"] if case["name"] == CONTROL)
    replayed = plays.replayed(full_run["rule_test"])

    assert plays.marked(full_run["alerts"], full_run["markers"][CONTROL]), "the board SQLi raised no alert"
    assert plays.naming(full_run["alerts"], full_run["markers"][CONTROL], expect), (
        f"the alert did not mention the attack's own mechanism {expect!r}"
    )
    assert BENIGN_SEARCH in replayed and not replayed[BENIGN_SEARCH]["alerted"], (
        f"an ordinary board search raised an alert in the rule test: {replayed.get(BENIGN_SEARCH)}"
    )


def test_each_engine_sees_the_board_sqli(full_run):
    seen = plays.engines(full_run["alerts"], full_run["markers"][CONTROL])

    assert seen == {"ids", "waf"}, f"only {sorted(seen)} saw the board SQLi"


def test_the_ids_sees_the_union_select_shape_not_only_the_control_one(full_run):
    seen = plays.engines(full_run["alerts"], full_run["markers"][UNION])

    assert "ids" in seen, (
        f"only {sorted(seen)} caught the union-select injection - the IDS rules match one SQLi shape rather than "
        f"the attack, and the WAF is covering for them"
    )
