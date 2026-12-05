import pytest
from django.utils import timezone

from cr import errors
from sandbox.runner import Ran
from telemetry.models import Event
from tests.training.defence.conftest import BASELINE, LOGIN_RULE, RECORDED, SEARCH_RULE
from training.defence import rules as service
from training.models import Action, RuleSet, RuleTest

BASE = "/api/rounds/{round}/defence/"
SETUP = "/etc/nginx/modsecurity/crs/crs-setup.conf"
HTTP = "/etc/nginx/defence/http.conf"
BENIGN = ("board-normal-search", "board-normal-search-with-apostrophe", "board-normal-post-list", "board-normal-sort",
          "board-normal-search-korean", "board-normal-comment", "board-normal-comment-orm-order",
          "board-normal-comment-sql-join", "board-normal-comment-template")


def url(found, tail):
    return BASE.format(round=found.pk) + tail


def alerted(result):
    return {row["case"]: row["alerted"] for row in result["cases"]}


def test_an_ids_test_replays_the_probe_set_offline_and_says_per_case_whether_it_alerted(as_defender, board_round,
                                                                                  cyber_range):
    answer = as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json")

    assert answer.status_code == 200
    result = answer.json()
    assert result["ok"] is True and result["errors"] == []
    assert alerted(result) == {
        "board-sqli-search": True, "board-sqli-login-bypass": False, "board-sqli-orderby-sqlmap": True,
        "board-normal-search": False, "board-normal-search-with-apostrophe": True, "board-normal-post-list": False,
        "board-normal-sort": False, "board-normal-search-korean": False, "board-normal-comment": False,
        "board-normal-comment-orm-order": False, "board-normal-comment-sql-join": False,
        "board-normal-comment-template": False}
    assert {row["refused"] for row in result["cases"]} == {None}
    assert "totals" not in result and not result["passed"]
    assert result["failed_benign"] == ["board-normal-search-with-apostrophe"]
    assert result["untested"] == []
    search = next(row for row in result["cases"] if row["case"] == "board-sqli-search")
    assert search["alerts"] == [{"rule": "1001", "signature": "SQL injection in search"}]
    assert search["corroborated"] is False and search["recorded_run"] is False
    assert next(row for row in result["cases"] if row["case"] == "board-sqli-orderby-sqlmap")["recorded_run"] is True


def test_a_signature_that_names_the_mechanism_and_spares_the_benign_cases_corroborates(as_defender, board_round):
    result = as_defender.post(url(board_round, "ids/rules/test/"), {"text": LOGIN_RULE}, format="json").json()

    login = next(row for row in result["cases"] if row["case"] == "board-sqli-login-bypass")
    assert login["alerted"] and login["corroborated"] is True


def test_the_ids_test_runs_on_the_sensor_node_in_a_scratch_and_never_touches_the_live_rules(as_defender, board_round,
                                                                                           cyber_range):
    made = as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json").json()["test"]

    node = cyber_range.nodes["sensor"].texts()
    assert any("docker run --rm" in text and f"/var/lib/cr-ruletest/test-{made}" in text for text in node)
    assert not any("-l /var/log/suricata" in text for text in node)
    assert node[-1] == f"rm -rf /var/lib/cr-ruletest/test-{made}"
    assert cyber_range.sensors["sensor"].rules == BASELINE
    assert not any("reload-rules" in text for text in cyber_range.sensors["sensor"].texts())


def test_the_probe_pcaps_go_to_the_sensor_node_once_and_every_case_replays_in_one_container(as_defender, board_round,
                                                                                          cyber_range):
    for _ in range(2):
        as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json")

    node = cyber_range.nodes["sensor"].texts()
    assert len([text for text in node if "tar -x" in text]) == 1
    assert len([text for text in node if "docker run --rm" in text]) == 2


def test_benign_cases_are_always_probed_even_when_the_caller_names_only_attacks(as_defender, board_round):
    answer = as_defender.post(url(board_round, "ids/rules/test/"),
                              {"text": SEARCH_RULE, "cases": ["board-sqli-login-bypass"]}, format="json")

    tested = set(alerted(answer.json())) | {row["case"] for row in answer.json()["untested"]}
    assert tested == {"board-sqli-login-bypass", *BENIGN}


def test_a_case_the_wargame_does_not_declare_is_not_found(as_defender, board_round):
    answer = as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE, "cases": ["made-up"]},
                              format="json")

    assert answer.status_code == 404
    assert answer.json()["errors"] == [{"path": "cases", "code": "unknown_case"}]


def test_a_waf_test_names_no_unsent_tool_case_to_a_learner_and_replays_http_probes_against_the_scratch_instance(
        as_defender, board_round, cyber_range):
    cyber_range.gateway.blocks = {"probe-board-sqli-search": "SQL Injection Attack Detected via libinjection"}

    answer = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: "deny 203.0.113.9;\n"}}, format="json")

    result = answer.json()
    assert result["ok"] is True
    assert "board-sqli-orderby-sqlmap" not in [row["case"] for row in result["untested"]]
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


def test_a_test_whose_rules_do_not_parse_returns_the_errors_and_no_cases(as_defender, board_round, cyber_range):
    cyber_range.sensors["sensor"].syntax = {1: "unknown keyword"}

    answer = as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json")

    result = answer.json()
    assert answer.status_code == 200 and result["ok"] is False and result["cases"] == []
    assert result["errors"][0]["code"] == "suricata_syntax" and result["errors"][0]["line"] == 1
    assert not cyber_range.nodes.get("sensor") or not cyber_range.nodes["sensor"].sent


def test_a_waf_test_nginx_refuses_comes_back_as_errors(as_defender, board_round, cyber_range):
    cyber_range.gateway.nginx_errors = "unknown directive"

    result = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: "x;\n"}}, format="json").json()

    assert result["ok"] is False
    assert result["errors"] == [{"path": "/x.conf", "code": "crs_refused", "line": 3, "message": "unknown directive"}]


def test_a_second_test_while_one_runs_on_the_same_allocation_and_engine_is_busy(as_defender, board_round, defender,
                                                                           cyber_range):
    seen = []

    def again():
        if seen:
            return
        with pytest.raises(errors.Conflict) as refused:
            service.test_rules(board_round, defender, "ids", SEARCH_RULE)
        seen.append(refused.value.code)
        seen.append(service.test_rules(board_round, defender, "waf", {HTTP: "deny all;\n"}).result["ok"])

    cyber_range.node_runner("sensor").during = again

    answer = as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json")

    assert answer.status_code == 200
    assert seen == ["test_busy", True]
    assert as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json").status_code == 200


def test_the_busy_refusal_reaches_the_api_as_409(as_defender, board_round, cyber_range):
    answers = []
    cyber_range.node_runner("sensor").during = lambda: answers.append(as_defender.post(
        url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json")) if not answers else None

    as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json")

    assert answers[0].status_code == 409
    assert answers[0].json() == {"errors": [{"path": "", "code": "test_busy"}]}


def test_a_stored_test_reads_back_and_records_the_event_for_the_defence_side_only(as_defender, board_round):
    made = as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json").json()

    again = as_defender.get(url(board_round, f"ids/rules/tests/{made['test']}/"))

    assert again.json() == made
    assert as_defender.get(url(board_round, f"waf/tests/{made['test']}/")).status_code == 404
    event = Event.objects.get(round_id=board_round.pk, kind="rule.tested")
    assert event.body == {"test": made["test"], "engine": "ids", "ok": True, "passed": False} and event.player_side == "defence"


def test_a_test_compares_what_it_caught_with_the_applied_version_s_test(as_defender, board_round):
    tested = as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json").json()
    made = RuleTest.objects.get(pk=tested["test"])
    RuleSet.objects.create(round=board_round, engine="ids", version=service.version_of(board_round, "ids") + 1,
                           files={"local.rules": SEARCH_RULE},
                           sha=made.sha, source="terminal", tested=made, same_as_tested=True, applied_at=timezone.now())

    candidate = as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE + LOGIN_RULE},
                                 format="json").json()

    assert candidate["against_applied"] == [{"case": "board-sqli-login-bypass", "title": "SQL 인젝션 로그인 우회",
                                             "was": False, "now": True, "was_denied": False, "now_denied": False}]
    assert all(row["title"] and row["title"] != row["case"] for row in candidate["cases"])


def test_the_probe_set_lists_the_round_s_cases_with_their_recordings(as_defender, board_round):
    listed = {row["case"]: row for row in as_defender.get(url(board_round, "probes/")).json()}

    assert set(listed) == {"board-sqli-search", "board-sqli-login-bypass", "board-sqli-orderby-sqlmap", *BENIGN}
    assert listed["board-sqli-orderby-sqlmap"] == {"case": "board-sqli-orderby-sqlmap", "malicious": True,
                                                   "recorded": True, "tool_case": True}
    assert listed["board-normal-comment"]["recorded"] is True


def test_the_waf_check_route_returns_errors_without_running_any_probe(as_defender, board_round, cyber_range):
    waf = as_defender.post(url(board_round, "waf/check/"), {"files": {HTTP: "access_log off;\n"}}, format="json")
    fine = as_defender.post(url(board_round, "waf/check/"), {"files": {HTTP: "deny all;\n"}}, format="json")

    assert waf.json()["ok"] is False and waf.json()["errors"][0]["code"] == "crs_refused"
    assert fine.json() == {"ok": True, "errors": []}
    assert any("nginx -t -p" in text for text in cyber_range.gateway.texts())
    assert not cyber_range.nodes.get("sensor") or not cyber_range.nodes["sensor"].sent
    assert not any(one.argv[0] == "curl" for one in cyber_range.gateway.sent)


def test_a_refused_file_is_named_by_its_path_and_line(as_defender, board_round, cyber_range):
    files = {HTTP: "deny all;\n", SETUP: "SecRuleEngine On\nSecAuditEngine Off\n"}

    checked = as_defender.post(url(board_round, "waf/check/"), {"files": files}, format="json").json()
    applied = as_defender.post(url(board_round, "waf/apply/"), {"files": files, "base_version": 0}, format="json")

    assert [(error["path"], error["line"], error["code"]) for error in checked["errors"]] == [(SETUP, 2, "crs_refused")]
    assert applied.status_code == 422
    assert [(error["path"], error["line"]) for error in applied.json()["errors"]] == [(SETUP, 2)]


def test_a_test_the_sensor_cannot_finish_leaves_no_test_behind(as_defender, board_round, cyber_range):
    def unreachable(argv, stdin=None, timeout=60.0):
        return Ran(255, "ssh: connect to host refused")

    cyber_range.nodes["sensor"] = unreachable

    answer = as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json")

    assert answer.status_code == 503
    assert answer.json()["errors"][0]["code"] == "sensor_unavailable"
    assert not RuleTest.objects.filter(round=board_round, engine="ids").exists()
    assert not Event.objects.filter(round_id=board_round.pk, kind="rule.tested").exists()


@pytest.mark.parametrize("engine,tail", [("ids", "ids/rules/tests/{test}/"), ("waf", "waf/tests/{test}/")])
def test_a_test_still_replaying_reads_back_as_running(as_defender, board_round, defender, engine, tail):
    running = RuleTest.objects.create(round=board_round, player=defender, engine=engine, sha="unfinished", files={})

    answer = as_defender.get(url(board_round, tail.format(test=running.pk)))

    assert answer.status_code == 200
    assert answer.json() == {"test": running.pk, "running": True, "ok": False, "passed": False, "failed_benign": [],
                             "untested_benign": [], "denied_customers": [], "mistake": None, "errors": [],
                             "cases": [], "untested": [], "against_applied": []}


def test_a_finished_test_is_not_running(as_defender, board_round):
    made = as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json").json()

    assert made["running"] is False


def test_each_step_of_a_rule_test_logs_how_long_it_took(as_defender, board_round, caplog):
    caplog.set_level("INFO", logger="training.defence.ruletest")

    as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json")

    steps = [record.getMessage() for record in caplog.records if "rule test" in record.getMessage()]
    assert [line.split(": ")[2].split(" took")[0] for line in steps] == ["checking the syntax", "replaying the recordings"], (
        "review r19 timed one IDS test of round 930 at 61 s and nothing said where the time went")


def test_an_ids_test_groups_a_sent_tool_case_under_tool_attacks_in_its_rows_and_its_summary(
        as_defender, board_round, defender, cyber_range):
    now = timezone.now()
    Action.objects.create(round=board_round, player=defender, kind="case", case_id="board-sqli-orderby-sqlmap",
                          malicious=True, marker="m-tool", correlation="marker", source_ip="198.51.100.7",
                          started=now, ended=now)

    result = as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json").json()

    kinds = {row["case"]: row["kind"] for row in result["cases"]}
    assert kinds["board-sqli-orderby-sqlmap"] == "tool" and kinds["board-sqli-search"] == "probe"
    assert (result["summary"]["attack_cases"]["count"], result["summary"]["tool_cases"]["count"]) == (0, 1), (
        "review r51 T2: the summary read 알림이 난 공격 3/3 over a table that held those runs under 도구 공격")
    for kind in ("attack", "tool", "probe", "benign"):
        assert result["summary"][f"{kind}_cases"]["count"] == sum(1 for row in result["cases"] if row["kind"] == kind)
