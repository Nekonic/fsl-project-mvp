import pytest

from cr import errors
from sandbox.runner import Ran
from telemetry.models import Event
from tests.training.defence.conftest import BASELINE, LOGIN_RULE, RECORDED, SEARCH_RULE, rule_test
from training.models import RuleTest

SETUP = "/etc/nginx/modsecurity/crs/crs-setup.conf"
HTTP = "/etc/nginx/defence/http.conf"
BENIGN = ("board-normal-search", "board-normal-search-with-apostrophe", "board-normal-post-list", "board-normal-sort",
          "board-normal-search-korean", "board-normal-comment", "board-normal-comment-orm-order",
          "board-normal-comment-sql-join", "board-normal-comment-template", "board-normal-login-jiwoo",
          "board-normal-login-minseo", "board-normal-post-detail")


def ids_test(found, text, cases=None):
    return {**rule_test(found, "ids", text, None, cases), "test": RuleTest.objects.filter(round=found).latest("id").pk}


def waf_test(found, files):
    return {**rule_test(found, "waf", files), "test": RuleTest.objects.filter(round=found).latest("id").pk}


def alerted(result):
    return {row["case"]: row["alerted"] for row in result["cases"]}


def test_an_ids_test_replays_the_probe_set_offline_and_says_per_case_whether_it_alerted(board_round,
                                                                                  cyber_range):
    result = ids_test(board_round, SEARCH_RULE)

    assert result["ok"] is True and result["errors"] == []
    assert alerted(result) == {
        "board-sqli-search": True, "board-sqli-login-bypass": False, "board-sqli-orderby-sqlmap": True,
        "board-normal-search": False, "board-normal-search-with-apostrophe": True, "board-normal-post-list": False,
        "board-normal-sort": False, "board-normal-search-korean": False, "board-normal-comment": False,
        "board-normal-comment-orm-order": False, "board-normal-comment-sql-join": False,
        "board-normal-comment-template": False, "board-normal-login-jiwoo": False, "board-normal-login-minseo": False,
        "board-normal-post-detail": False}
    assert {row["refused"] for row in result["cases"]} == {None}
    assert "totals" not in result and not result["passed"]
    assert result["failed_benign"] == ["board-normal-search-with-apostrophe"]
    assert {row["reason"] for row in result["untested"]} == {"not_recorded"}
    assert not {row["case"] for row in result["untested"]} & set(RECORDED)
    search = next(row for row in result["cases"] if row["case"] == "board-sqli-search")
    assert search["alerts"] == [{"rule": "1001", "signature": "SQL injection in search"}]
    assert search["corroborated"] is False and search["recorded_run"] is False
    assert next(row for row in result["cases"] if row["case"] == "board-sqli-orderby-sqlmap")["recorded_run"] is True


def test_a_signature_that_names_the_mechanism_and_spares_the_benign_cases_corroborates(board_round):
    result = ids_test(board_round, LOGIN_RULE)

    login = next(row for row in result["cases"] if row["case"] == "board-sqli-login-bypass")
    assert login["alerted"] and login["corroborated"] is True


def test_the_ids_test_runs_on_the_sensor_node_in_a_scratch_and_never_touches_the_live_rules(board_round,
                                                                                           cyber_range):
    made = ids_test(board_round, SEARCH_RULE)["test"]

    node = cyber_range.nodes["sensor"].texts()
    assert any("docker run --rm" in text and f"/var/lib/cr-ruletest/test-{made}" in text for text in node)
    assert not any("-l /var/log/suricata" in text for text in node)
    assert node[-1] == f"rm -rf /var/lib/cr-ruletest/test-{made}"
    assert cyber_range.sensors["sensor"].rules == BASELINE
    assert not any("reload-rules" in text for text in cyber_range.sensors["sensor"].texts())


def test_the_probe_pcaps_go_to_the_sensor_node_once_and_every_case_replays_in_one_container(board_round,
                                                                                          cyber_range):
    for _ in range(2):
        ids_test(board_round, SEARCH_RULE)

    node = cyber_range.nodes["sensor"].texts()
    assert len([text for text in node if "tar -x" in text]) == 1
    assert len([text for text in node if "docker run --rm" in text]) == 2


def test_benign_cases_are_always_probed_even_when_the_caller_names_only_attacks(board_round):
    answer = ids_test(board_round, SEARCH_RULE, ["board-sqli-login-bypass"])

    tested = set(alerted(answer)) | {row["case"] for row in answer["untested"]}
    assert tested == {"board-sqli-login-bypass", *BENIGN}


def test_a_case_the_wargame_does_not_declare_is_not_found(board_round):
    with pytest.raises(errors.NotFound) as refused:
        ids_test(board_round, SEARCH_RULE, ["made-up"])

    assert refused.value.code == "unknown_case"


def test_a_waf_test_names_no_unsent_tool_case_to_a_learner_and_replays_http_probes_against_the_scratch_instance(
        board_round, cyber_range):
    cyber_range.gateway.blocks = {"probe-board-sqli-search": "SQL Injection Attack Detected via libinjection"}

    result = waf_test(board_round, {HTTP: "deny 203.0.113.9;\n"})

    assert result["ok"] is True
    cases = {row["case"]: row for row in result["cases"]}
    assert (cases["board-sqli-search"]["alerted"], cases["board-sqli-search"]["refused"]) == (True, True)
    assert (cases["board-sqli-login-bypass"]["alerted"], cases["board-sqli-login-bypass"]["refused"]) == (False, False)
    assert (cases["board-normal-search"]["alerted"], cases["board-normal-search"]["refused"]) == (False, False)
    replayed = {probe["marker"]: probe for probe in cyber_range.gateway.probes}
    assert "probe-board-sqli-orderby-sqlmap" not in replayed
    assert replayed["probe-board-sqli-login-bypass"]["body"] == RECORDED["board-sqli-login-bypass"]["body"]
    assert replayed["probe-board-sqli-search"]["response"] == {"status": 200, "body": "ok"}
    assert not any("nginx -s reload" in text for text in cyber_range.gateway.texts())
    assert cyber_range.gateway.files[HTTP] == ""
    stored = RuleTest.objects.filter(round=board_round, engine="waf").latest("id")
    assert stored.files[HTTP] == "deny 203.0.113.9;\n" and set(stored.files) == set(cyber_range.gateway.files), (
        "a test keeps the whole set it ran: the given files over the live ones")


def test_a_test_whose_rules_do_not_parse_returns_the_errors_and_no_cases(board_round, cyber_range):
    cyber_range.sensors["sensor"].syntax = {1: "unknown keyword"}

    result = ids_test(board_round, SEARCH_RULE)

    assert result["ok"] is False and result["cases"] == []
    assert result["errors"][0]["code"] == "suricata_syntax" and result["errors"][0]["line"] == 1
    assert not cyber_range.nodes.get("sensor") or not cyber_range.nodes["sensor"].sent


def test_a_waf_test_nginx_refuses_comes_back_as_errors(board_round, cyber_range):
    cyber_range.gateway.nginx_errors = "unknown directive"

    result = waf_test(board_round, {HTTP: "x;\n"})

    assert result["ok"] is False
    assert result["errors"] == [{"path": "/x.conf", "code": "crs_refused", "line": 3, "message": "unknown directive"}]


def test_a_second_test_while_one_runs_on_the_same_allocation_and_engine_is_busy(board_round, defender,
                                                                           cyber_range):
    seen = []

    def again():
        if seen:
            return
        with pytest.raises(errors.Conflict) as refused:
            rule_test(board_round, "ids", SEARCH_RULE, defender)
        seen.append(refused.value.code)
        seen.append(rule_test(board_round, "waf", {HTTP: "deny all;\n"}, defender)["ok"])

    cyber_range.node_runner("sensor").during = again

    ids_test(board_round, SEARCH_RULE)

    assert seen == ["conflict", True]
    assert ids_test(board_round, SEARCH_RULE)["ok"] is True


def test_a_test_records_no_event_a_player_could_read(board_round):
    ids_test(board_round, SEARCH_RULE)

    assert not Event.objects.filter(round_id=board_round.pk, kind="rule.tested").exists(), (
        "user 2026-12-06: 전부 다 안보여주게 하자")


def test_a_test_the_sensor_cannot_finish_leaves_no_test_behind(board_round, cyber_range):
    def unreachable(argv, stdin=None, timeout=60.0):
        return Ran(255, "ssh: connect to host refused")

    cyber_range.nodes["sensor"] = unreachable

    with pytest.raises(errors.Unavailable) as refused:
        ids_test(board_round, SEARCH_RULE)

    assert refused.value.code == "sensor_unavailable"
    assert not RuleTest.objects.filter(round=board_round, engine="ids").exists()
    assert not Event.objects.filter(round_id=board_round.pk, kind="rule.tested").exists()


def test_each_step_of_a_rule_test_logs_how_long_it_took(board_round, caplog):
    caplog.set_level("INFO", logger="training.defence.ruletest")

    ids_test(board_round, SEARCH_RULE)

    steps = [record.getMessage() for record in caplog.records if "rule test" in record.getMessage()]
    assert [line.split(": ")[2].split(" took")[0] for line in steps] == ["checking the syntax", "replaying the recordings"], (
        "review r19 timed one IDS test of round 930 at 61 s and nothing said where the time went")
