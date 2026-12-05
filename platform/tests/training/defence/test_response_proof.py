import json

from django.utils import timezone

from tests.training.defence.conftest import SEARCH_RULE
from training.defence import rules as service
from training.models import Action, Origin, RuleSet, RuleTest, ToolRun

BASE = "/api/rounds/{round}/defence/"
HTTP = "/etc/nginx/defence/http.conf"
DENY = "deny 203.0.113.9;\n"
FREE = {"method": "POST", "path": "/search/", "host": "board.com", "status": 200, "query": {"q": "' or 2=2--"},
        "headers": {"Content-Type": "text/plain"}, "body": "x=1"}
FREE_LINE = "/search/?q=%27+or+2%3D2--"


def url(found, tail):
    return BASE.format(round=found.pk) + tail


def sent(found, player, marker, kind, **fields):
    now = timezone.now()
    return Action.objects.create(round=found, player=player, kind=kind, marker=marker, correlation="marker",
                                 source_ip="198.51.100.7", started=now, ended=now, **fields)


def test_a_waf_test_replays_the_round_s_attack_requests_and_records_which_it_refused(as_defender, board_round,
                                                                                   defender, cyber_range):
    sent(board_round, defender, "m-case", "case", case_id="board-sqli-search", malicious=True)
    sent(board_round, defender, "m-free", "request", meta=FREE)
    sent(board_round, defender, "m-tool", "tool", meta={"tool": "sqlmap", "args": []})
    cyber_range.gateway.refused_paths = ("/search/?q=%27+or+2%3D2--",)

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: DENY}}, format="json").json()

    stored = RuleTest.objects.get(pk=shown["test"]).result
    assert stored["actions"] == [{"marker": "m-case", "refused": False}, {"marker": "m-free", "refused": True}]
    free = next(probe for probe in cyber_range.gateway.probes if probe.get("body") == "x=1")
    assert (free["method"], free["path"], free["body"]) == ("POST", "/search/?q=%27+or+2%3D2--", "x=1")
    assert "actions" not in shown and shown["failed_benign"] == []


def test_a_rule_keyed_on_the_live_request_id_refuses_no_replayed_attack(as_defender, board_round, defender,
                                                                       cyber_range):
    sent(board_round, defender, "m-free", "request", meta=FREE)
    cyber_range.gateway.blocks = {"m-free": "matched the logged request id"}

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: DENY}}, format="json").json()

    assert RuleTest.objects.get(pk=shown["test"]).result["actions"] == [{"marker": "m-free", "refused": False}]
    assert "m-free" not in {probe["marker"] for probe in cyber_range.gateway.probes}


def test_only_a_waf_version_whose_passed_test_replayed_attacks_is_a_response(board_round):
    waf = RuleTest.objects.create(round=board_round, engine="waf", sha="a", syntax_ok=True,
                                  result={"passed": True, "actions": [{"marker": "m-free", "refused": True},
                                                                      {"marker": "m-case", "refused": False}]})
    failed = RuleTest.objects.create(round=board_round, engine="waf", sha="b", syntax_ok=True,
                                     result={"passed": False, "actions": [{"marker": "m-free", "refused": True}]})
    ids = RuleTest.objects.create(round=board_round, engine="ids", sha="c", syntax_ok=True,
                                  result={"passed": True, "actions": []})
    for version, (engine, test) in enumerate((("waf", waf), ("waf", failed), ("ids", ids)), start=1):
        RuleSet.objects.create(round=board_round, engine=engine, version=version, sha=test.sha, source="console",
                               applied_at=timezone.now(), tested=test, same_as_tested=True)

    found = service.applied(board_round)

    assert [(one.replayed, one.refused) for one in found] == [(frozenset({"m-free", "m-case"}), frozenset({"m-free"}))]


def test_a_tunnelled_request_replayed_without_its_body_is_left_out_of_what_the_test_proves(
        as_defender, board_round, cyber_range, es, at):
    Origin.objects.create(round=board_round, origin_id="o1", ip="5.188.10.10", label="current")
    for doc_id, request in (("a1", "GET /search/?q=%27+or+1%3D1-- HTTP/1.1"), ("a2", "POST /accounts/login/ HTTP/1.1")):
        es.add(doc_id, {"@timestamp": at.isoformat(), "time": at.isoformat(), "event": {"module": "nginx_access"},
                        "client_ip": "5.188.10.10", "status": 200, "vhost": "board.com", "request": request})

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: DENY}}, format="json").json()

    assert [one["marker"] for one in RuleTest.objects.get(pk=shown["test"]).result["actions"]] == ["log:a1"]


def test_a_403_the_site_itself_answered_in_the_recording_is_no_refusal_by_the_waf(as_defender, board_round, defender,
                                                                                    source, cyber_range):
    recording = source / "wargames/board/probes/board-sqli-login-bypass.response.json"
    recording.write_text(json.dumps({"status": 403, "body": "CSRF verification failed"}))
    sent(board_round, defender, "m-login", "case", case_id="board-sqli-login-bypass", malicious=True)

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: DENY}}, format="json").json()

    assert RuleTest.objects.get(pk=shown["test"]).result["actions"] == [{"marker": "m-login", "refused": False}]
    assert next(row for row in shown["cases"] if row["case"] == "board-sqli-login-bypass")["refused"] is False


def test_the_waf_test_result_counts_the_attackers_own_requests_apart_from_the_case_runs_its_case_rows_count(
        as_defender, board_round, defender, cyber_range):
    sent(board_round, defender, "m-case", "case", case_id="board-sqli-search", malicious=True)
    sent(board_round, defender, "m-free", "request", meta=FREE)
    cyber_range.gateway.refused_paths = ("/search/?q=%27+or+2%3D2--",)

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: DENY}}, format="json").json()

    assert shown["attacker_requests"] == {"count": 1, "replayed": 1, "refused": 1, "origin_denied": 0, "passed": 0,
                                          "tool_runs": 0, "passed_requests": [], "rest": 0,
                                          "lines": [{"method": "POST", "host": "board.com", "path": FREE_LINE,
                                                     "outcome": "refused", "count": 1}]}
    assert {one["marker"] for one in RuleTest.objects.get(pk=shown["test"]).result["actions"]} == {"m-case", "m-free"}


def test_the_waf_test_result_marks_the_attacks_the_attacker_sent_apart_from_probes_and_counts_tool_runs_not_replayed(
        as_defender, board_round, defender, cyber_range):
    sent(board_round, defender, "m-case", "case", case_id="board-sqli-search", malicious=True)
    sent(board_round, defender, "m-tool", "tool", meta={"tool": "sqlmap", "args": []})

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: DENY}}, format="json").json()

    attacks = {row["case"]: row["sent"] for row in shown["cases"] if row["malicious"]}
    assert attacks.pop("board-sqli-search") is True
    assert attacks and not any(attacks.values()), "review r24 A6: probes the attacker never sent were listed as 공격"
    assert not any(row["sent"] for row in shown["cases"] if not row["malicious"])
    assert shown["attacker_requests"]["tool_runs"] == 1, (
        "review r24 A6: the note on tool runs not replayed stood beside numbers that held no tool run")


def test_the_learner_s_test_summary_counts_only_sent_attacks_names_no_unsent_case_and_lists_tool_runs_by_tool(
        as_defender, board_round, defender, cyber_range):
    sent(board_round, defender, "m-case", "case", case_id="board-sqli-search", malicious=True)
    tool = sent(board_round, defender, "m-tool", "tool", meta={"tool": "sqlmap", "args": []})
    ToolRun.objects.create(action=tool, tool="sqlmap", started=tool.started, output_path="out")
    cyber_range.gateway.refused_paths = ("/search/",)

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: DENY}}, format="json").json()

    malicious = [row for row in shown["cases"] if row["malicious"]]
    assert shown["attack_cases"] == {"count": 1, "refused": sum(1 for row in malicious if row["sent"] and row["refused"]),
                                     "alerted": sum(1 for row in malicious if row["sent"] and row["alerted"]),
                                     "denied": 0, "passed": 1 - shown["attack_cases"]["refused"]}
    assert shown["probe_cases"]["count"] == len(malicious) - 1, "review r25 A3: 차단한 공격 6/6 counted probes"
    assert RuleTest.objects.get(pk=shown["test"]).result["untested"]
    assert all(row["case"] == "board-sqli-search" for row in shown["untested"]), (
        "review r25 A3: 테스트하지 못한 항목 named cases the attacker never sent")
    assert shown["untested_tools"] == [{"tool": "sqlmap", "runs": 1, "denied": 0}]


def test_a_waf_test_whose_files_deny_a_tool_run_s_origin_counts_that_run_as_denied(
        as_defender, board_round, defender, cyber_range):
    tool = sent(board_round, defender, "m-tool", "tool", meta={"tool": "sqlmap", "args": []})
    ToolRun.objects.create(action=tool, tool="sqlmap", started=tool.started, output_path="out")
    other = sent(board_round, defender, "m-tool-2", "tool", meta={"tool": "sqlmap", "args": []})
    Action.objects.filter(pk=other.pk).update(source_ip="198.51.100.8")
    ToolRun.objects.create(action=other, tool="sqlmap", started=other.started, output_path="out")

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: "deny 198.51.100.7;\n"}},
                             format="json").json()

    assert shown["untested_tools"] == [{"tool": "sqlmap", "runs": 2, "denied": 1}], (
        "round 1007: after a deny of the tool's origin the test still listed sqlmap 1회 under 테스트하지 못함")
    assert shown["summary"]["tool_runs"] == {"count": 2, "denied": 1, "untested": 1}, (
        "review r41 B6: the summary lines left out the tool run deny refused")


def test_a_waf_test_leaves_the_requests_of_an_origin_its_files_deny_out_of_the_attacker_requests_count(
        as_defender, board_round, defender, cyber_range):
    sent(board_round, defender, "m-free", "request", meta=FREE)

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: "deny 198.51.100.7;\n"}},
                             format="json").json()

    assert {key: value for key, value in shown["attacker_requests"].items() if key != "lines"} == {
        "count": 1, "replayed": 0, "refused": 0, "origin_denied": 1, "passed": 0, "tool_runs": 0,
        "passed_requests": [], "rest": 0}, (
        "review r28 A2: the replay comes from the scratch instance, so a deny of the attacker's origin refused none "
        "of its replayed requests and the console showed 0/1")
    assert [line["outcome"] for line in shown["attacker_requests"]["lines"]] == ["denied"], (
        "review r49 F7: the summary read 공격자 요청 1건, deny로 막힘 1 with no row for that request")
    assert RuleTest.objects.get(pk=shown["test"]).result["actions"] == [{"marker": "m-free", "refused": False}]


def test_a_waf_test_marks_a_case_sent_only_from_an_origin_its_files_deny_as_refused_by_deny(
        as_defender, board_round, defender, cyber_range):
    sent(board_round, defender, "m-case", "case", case_id="board-sqli-search", malicious=True)

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: "deny 198.51.100.7;\n"}},
                             format="json").json()

    row = next(row for row in shown["cases"] if row["case"] == "board-sqli-search")
    assert (row["sent"], row["refused"], row["denied"]) == (True, False, True), (
        "review r29 A1: after a deny of the attacker's origin the case row said 막지 못함")
    assert shown["attack_cases"]["denied"] == 1
    assert shown["probe_cases"]["denied"] == 0
    assert not any(row["denied"] for row in shown["cases"] if row["case"] != "board-sqli-search")


def test_a_waf_test_does_not_mark_a_case_denied_while_one_of_its_sends_came_from_an_origin_the_files_let_through(
        as_defender, board_round, defender, cyber_range):
    sent(board_round, defender, "m-case", "case", case_id="board-sqli-search", malicious=True)
    later = sent(board_round, defender, "m-case-2", "case", case_id="board-sqli-search", malicious=True)
    Action.objects.filter(pk=later.pk).update(source_ip="198.51.100.8")

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: "deny 198.51.100.7;\n"}},
                             format="json").json()

    row = next(row for row in shown["cases"] if row["case"] == "board-sqli-search")
    assert row["denied"] is False
    assert shown["attack_cases"]["denied"] == 0


def test_a_case_refused_by_deny_is_counted_once_as_denied_not_also_as_refused_by_the_rules(
        as_defender, board_round, defender, cyber_range):
    sent(board_round, defender, "m-case", "case", case_id="board-sqli-search", malicious=True)
    cyber_range.gateway.refused_paths = ("/search/",)

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: "deny 198.51.100.7;\n"}},
                             format="json").json()

    assert shown["attack_cases"] == {"count": 1, "refused": 0, "alerted": shown["attack_cases"]["alerted"],
                                     "denied": 1, "passed": 0}, (
        "review r36 A1: round 1018 counted the deny row in 차단한 공격 1/1 and again in deny로 막힘")


def test_the_waf_test_counts_each_attacker_request_once_and_lists_the_ones_that_passed(
        as_defender, board_round, defender, cyber_range):
    sent(board_round, defender, "m-free", "request", meta=FREE)
    sent(board_round, defender, "m-pass", "request", meta={**FREE, "method": "GET", "path": "/board/", "query": {},
                                                           "body": None})
    sent(board_round, defender, "m-pass-2", "request", meta={**FREE, "method": "GET", "path": "/board/", "query": {},
                                                             "body": None})
    denied = sent(board_round, defender, "m-denied", "request", meta={**FREE, "path": "/other/"})
    Action.objects.filter(pk=denied.pk).update(source_ip="203.0.113.9")
    cyber_range.gateway.refused_paths = ("/search/?q=%27+or+2%3D2--",)

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: DENY}}, format="json").json()

    assert shown["attacker_requests"] == {"count": 4, "replayed": 3, "refused": 1, "origin_denied": 1, "passed": 2,
                                          "tool_runs": 0, "rest": 0,
                                          "passed_requests": [{"method": "GET", "host": "board.com", "path": "/board/",
                                                               "count": 2}],
                                          "lines": shown["attacker_requests"]["lines"]}, (
        "review r36 A1: round 1021 showed 차단한 공격자 요청 90/97 with no row for the 7 that passed")
    assert [(line["outcome"], line["path"], line["count"]) for line in shown["attacker_requests"]["lines"]] == [
        ("passed", "/board/", 2), ("denied", "/other/?q=%27+or+2%3D2--", 1), ("refused", FREE_LINE, 1)]


def recount(rows):
    rows = list(rows)
    denied = sum(1 for row in rows if row.get("denied"))
    refused = sum(1 for row in rows if row.get("refused") and not row.get("denied"))
    return {"count": len(rows), "refused": refused, "denied": denied, "passed": len(rows) - refused - denied,
            "alerted": sum(1 for row in rows if row.get("alerted"))}


def test_the_rule_test_sends_one_closed_summary_per_section_equal_to_the_sum_of_its_rows(
        as_defender, board_round, defender, cyber_range):
    sent(board_round, defender, "m-case", "case", case_id="board-sqli-search", malicious=True)
    sent(board_round, defender, "m-free", "request", meta=FREE)
    sent(board_round, defender, "m-pass", "request", meta={**FREE, "method": "GET", "path": "/board/", "query": {},
                                                           "body": None})
    denied = sent(board_round, defender, "m-denied", "request", meta={**FREE, "path": "/other/"})
    Action.objects.filter(pk=denied.pk).update(source_ip="203.0.113.9")
    cyber_range.gateway.refused_paths = ("/search/",)

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: "deny 198.51.100.7;\n" + DENY}},
                             format="json").json()
    summary, rows = shown["summary"], shown["cases"]

    for kind in ("attack", "tool", "probe", "benign"):
        assert summary[f"{kind}_cases"] == recount(row for row in rows if row["kind"] == kind), (
            "review r37 A1, r51 T2: every summary line counts exactly the rows of its group in the table")
    assert [row["case"] for row in rows if row["kind"] == "attack"] == ["board-sqli-search"]
    requests = summary["attacker_requests"]
    assert requests["count"] == requests["refused"] + requests["denied"] + requests["passed"]
    assert requests["passed"] == sum(line["count"] for line in shown["attacker_requests"]["passed_requests"])
    lines = shown["attacker_requests"]["lines"]
    for outcome in ("refused", "denied", "passed"):
        assert requests[outcome] == sum(line["count"] for line in lines if line["outcome"] == outcome), (
            "review r49 F7: every summary line of the attacker's requests has its rows")
    assert shown["attacker_requests"]["rest"] == 0
    assert requests["denied"] >= 1 and summary["attack_cases"]["denied"] == 1
    for section in ("attack_cases", "tool_cases", "probe_cases", "benign_cases"):
        one = summary[section]
        assert one["count"] == one["refused"] + one["denied"] + one["passed"]


def test_the_waf_test_lists_the_first_twenty_attacker_request_lines_and_counts_the_rest_in_requests(
        as_defender, board_round, defender, cyber_range):
    for n in range(23):
        for repeat in range(2):
            sent(board_round, defender, f"m-{n}-{repeat}", "request",
                 meta={**FREE, "method": "GET", "path": f"/p{n}/", "query": {}, "body": None})

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: DENY}}, format="json").json()

    requests = shown["attacker_requests"]
    assert len(requests["lines"]) == service.REQUEST_LINES_SHOWN, (
        "review r51 T1: the WAF test listed all 2,073 attacker request rows, 91,056 px")
    assert sum(line["count"] for line in requests["lines"]) + requests["rest"] == requests["count"] == 46


def test_a_benign_request_an_nginx_deny_refused_in_the_test_is_denied_not_refused_by_the_rules(
        as_defender, board_round, cyber_range):
    cyber_range.gateway.denied_paths = ("/",)

    shown = as_defender.post(url(board_round, "waf/test/"), {"files": {HTTP: "deny all;\n"}}, format="json").json()

    benign = [row for row in shown["cases"] if not row["malicious"]]
    assert benign and all(row["denied"] for row in benign), (
        "review r55 N6: under deny all; the benign rows read 룰로 차단 and the compare table 통과 → 룰로 차단")
    tally = shown["summary"]["benign_cases"]
    assert (tally["refused"], tally["denied"]) == (0, len(benign))


def test_an_ids_test_counts_the_attacker_requests_it_cannot_replay(as_defender, board_round, defender, cyber_range):
    sent(board_round, defender, "m-free", "request", meta=FREE)

    shown = as_defender.post(url(board_round, "ids/rules/test/"), {"text": SEARCH_RULE}, format="json").json()

    assert shown["summary"]["attacker_requests"]["untested"] == 1, (
        "review r55 N5: the IDS test listed nothing for the round's own curl and sqlmap requests the WAF test showed "
        "as 공격자 요청")
