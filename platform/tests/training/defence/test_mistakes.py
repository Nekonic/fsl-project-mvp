from scoring.models import ObjectiveLoss
from tests import rounds
from tests.training.defence.conftest import SEARCH_RULE
from training.models import Mistake, Round
from training.round import lifecycle
from training.round.player_tokens import issue_token

BASE = "/api/rounds/{round}/defence/"
HTTP = "/etc/nginx/defence/http.conf"
CUSTOMER, OTHER_CUSTOMER, THIRD_CUSTOMER = "73.0.0.11", "73.0.0.12", "177.54.144.11"
CRAWLER = "66.249.66.1"


def url(found, tail):
    return BASE.format(round=found.pk) + tail


def waf_test(client, found, text, **headers):
    return client.post(url(found, "waf/test/"), {"files": {HTTP: text}}, format="json", **headers).json()


def ids_test(client, found, text, **headers):
    return client.post(url(found, "ids/rules/test/"), {"text": text}, format="json", **headers).json()


def test_a_waf_change_that_refuses_a_benign_case_counts_one_mistake_once(as_defender, board_round, cyber_range):
    cyber_range.gateway.blocks = {"probe-board-normal-search": "Inbound Anomaly Score Exceeded"}

    first = waf_test(as_defender, board_round, "limit_req_zone $binary_remote_addr zone=one:10m rate=60r/m;\n")
    again = waf_test(as_defender, board_round, "limit_req_zone $binary_remote_addr zone=one:10m rate=60r/m;\n")

    assert first["passed"] is False and first["failed_benign"] == ["board-normal-search"]
    assert first["mistake"] == {"kinds": ["benign_refused"], "counted": True, "left": 2}
    assert again["mistake"] == {"kinds": ["benign_refused"], "counted": False, "left": 2}
    assert Mistake.objects.filter(round=board_round).count() == 1


def test_an_ids_change_that_alerts_on_a_benign_case_counts_one_mistake_once(as_defender, board_round):
    first = ids_test(as_defender, board_round, SEARCH_RULE)
    again = ids_test(as_defender, board_round, SEARCH_RULE)

    assert first["passed"] is False and first["failed_benign"] == ["board-normal-search-with-apostrophe"]
    assert first["mistake"] == {"kinds": ["benign_refused"], "counted": True, "left": 2}
    assert again["mistake"] == {"kinds": ["benign_refused"], "counted": False, "left": 2}
    [made] = Mistake.objects.filter(round=board_round)
    assert made.engine == "ids"


def test_a_test_that_finishes_after_the_round_ended_says_so_and_counts_no_mistake(as_defender, board_round,
                                                                                    cyber_range):
    cyber_range.node_runner("sensor").during = lambda: Round.objects.filter(pk=board_round.pk).update(
        phase=lifecycle.ENDED)

    result = ids_test(as_defender, board_round, SEARCH_RULE)

    assert result["passed"] is False and result["failed_benign"] == ["board-normal-search-with-apostrophe"]
    assert result["after_end"] is True and result["mistake"] is None
    assert not Mistake.objects.filter(round=board_round).exists()


def test_a_bot_defender_s_ids_change_that_alerts_on_a_benign_case_is_refused_and_never_counted(browser,
                                                                                              board_round):
    token = issue_token(rounds.playing(board_round, "defence", bot_name="defender-bot"))

    result = ids_test(browser, board_round, SEARCH_RULE, HTTP_AUTHORIZATION=f"Bearer {token}")

    assert result["passed"] is False and result["failed_benign"] == ["board-normal-search-with-apostrophe"]
    assert result["mistake"] is None
    assert not Mistake.objects.filter(round=board_round).exists()


def test_a_waf_change_that_denies_a_normal_customer_is_refused_and_counts_one_mistake(as_defender, board_round):
    result = waf_test(as_defender, board_round, f"deny {CUSTOMER};\n")

    assert result["passed"] is False and result["denied_customers"] == [CUSTOMER]
    assert result["mistake"] == {"kinds": ["customer_denied"], "counted": True, "left": 2}
    [made] = Mistake.objects.filter(round=board_round)
    assert (made.kind, made.addresses) == ("customer_denied", [CUSTOMER])


def test_a_waf_change_that_refuses_a_benign_case_and_denies_a_customer_names_both_and_counts_once(
        as_defender, board_round, cyber_range):
    cyber_range.gateway.blocks = {"probe-board-normal-search": "Inbound Anomaly Score Exceeded"}

    result = waf_test(as_defender, board_round, f"deny {CUSTOMER};\n")
    state = as_defender.get(url(board_round, "state/")).json()

    assert result["failed_benign"] == ["board-normal-search"] and result["denied_customers"] == [CUSTOMER]
    assert result["mistake"] == {"kinds": ["benign_refused", "customer_denied"], "counted": True, "left": 2}
    [made] = state["mistakes"]["made"]
    assert made["kinds"] == ["benign_refused", "customer_denied"] and made["addresses"] == [CUSTOMER]
    assert [case["case"] for case in made["cases"]] == ["board-normal-search"]
    assert Mistake.objects.filter(round=board_round).count() == 1


def test_denying_an_address_that_is_no_human_customer_s_counts_nothing(as_defender, board_round):
    result = waf_test(as_defender, board_round, f"deny {CRAWLER};\n")

    assert result["passed"] is True and result["denied_customers"] == [] and result["mistake"] is None
    assert not Mistake.objects.filter(round=board_round).exists()


def test_the_third_mistake_ends_the_round_and_records_every_kept_objective_lost_as_a_penalty(as_defender, board_round,
                                                                                         es):
    for address in (CUSTOMER, OTHER_CUSTOMER, THIRD_CUSTOMER):
        waf_test(as_defender, board_round, f"deny {address};\n")

    ended = Round.objects.get(pk=board_round.pk)
    assert (ended.phase, ended.end_reason) == ("ended", "defender_failed")
    [lost] = ObjectiveLoss.objects.filter(round=board_round)
    assert (lost.key, lost.penalty) == ("board-auth-user-admin", True)
    [scored] = lifecycle.score(ended).lost
    assert (scored.penalty, scored.detected, scored.responded) == (True, False, False)
    assert lifecycle.score(ended).weighted == scored.difficulty
    shown = as_defender.get(f"/api/rounds/{board_round.pk}/score/").json()
    assert [(one["kinds"], one["addresses"]) for one in shown["mistakes"]] == [
        (["customer_denied"], [address]) for address in (CUSTOMER, OTHER_CUSTOMER, THIRD_CUSTOMER)]


def test_a_bot_defender_gets_the_refusal_with_its_reason_and_is_never_counted(browser, board_round):
    token = issue_token(rounds.playing(board_round, "defence", bot_name="defender-bot"))

    for address in (CUSTOMER, OTHER_CUSTOMER, THIRD_CUSTOMER):
        result = waf_test(browser, board_round, f"deny {address};\n", HTTP_AUTHORIZATION=f"Bearer {token}")
        assert result["passed"] is False and result["denied_customers"] == [address]
        assert result["mistake"] is None

    assert not Mistake.objects.filter(round=board_round).exists()
    assert Round.objects.get(pk=board_round.pk).phase == "running"
