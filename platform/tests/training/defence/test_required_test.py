import json
import shutil

from sandbox import crs
from tests.training.defence.conftest import LOGIN_RULE, SEARCH_RULE, rule_test
from training.defence import rules as service
from training.models import RuleTest

HTTP = "/etc/nginx/defence/http.conf"
DENY = "deny 203.0.113.9;\n"


def waf_test(found, files):
    return {**rule_test(found, "waf", files), "test": RuleTest.objects.filter(round=found).latest("id").pk}


def permits(runner, path):
    return [one.argv[-1] for one in runner.sent if one.argv[:3] == ["sh", "-c", crs.PERMIT] and one.argv[4] == path]


def test_a_waf_test_that_refuses_a_benign_case_does_not_pass(board_round, cyber_range):
    cyber_range.gateway.blocks = {"probe-board-normal-search-with-apostrophe": "SQL Injection Attack"}

    result = waf_test(board_round, {HTTP: DENY})

    assert result["ok"] is True and result["passed"] is False
    assert result["failed_benign"] == ["board-normal-search-with-apostrophe"]
    assert permits(cyber_range.gateway, "/var/lib/cr-reloaded/waf.passed") == []


def test_a_waf_test_row_shows_the_refused_benign_request_as_recorded(board_round, cyber_range, source):
    cyber_range.gateway.blocks = {"probe-board-normal-search-with-apostrophe": "SQL Injection Attack"}
    recorded = json.loads((source / "wargames" / "w1" / "probes"
                           / "board-normal-search-with-apostrophe.request.json").read_text(encoding="utf-8"))

    result = waf_test(board_round, {HTTP: DENY})

    rows = {row["case"]: row for row in result["cases"]}
    assert rows["board-normal-search-with-apostrophe"]["request"] == {
        "method": recorded["method"], "host": recorded["host"], "path": recorded["path"], "body": recorded.get("body")}
    assert "request" not in rows["board-normal-search"]


def test_an_ids_test_that_alerts_on_a_benign_case_does_not_pass(board_round, cyber_range):
    result = rule_test(board_round, "ids", SEARCH_RULE)

    assert result["passed"] is False and result["failed_benign"] == ["board-normal-search-with-apostrophe"]


def test_a_test_with_a_benign_case_left_unrecorded_does_not_pass(board_round, cyber_range, source):
    shutil.rmtree(source / "wargames" / "w1" / "probes")

    waf = waf_test(board_round, {HTTP: DENY})
    ids = rule_test(board_round, "ids", LOGIN_RULE)

    assert waf["passed"] is False and ids["passed"] is False
    assert "board-normal-post-list" in waf["untested_benign"] and "board-normal-post-list" in ids["untested_benign"]
    assert permits(cyber_range.gateway, "/var/lib/cr-reloaded/waf.passed") == []


def test_a_waf_test_on_a_round_with_no_benign_requests_passes_with_none_to_refuse(board_round, cyber_range):
    snapshot = board_round.snapshot
    snapshot["round"]["benign_cases"] = []
    board_round.snapshot = snapshot
    board_round.save(update_fields=["snapshot"])

    result = waf_test(board_round, {HTTP: DENY})

    assert not [row for row in result["cases"] if not row.get("malicious", True)]
    assert result["ok"] is True and result["passed"] is True
    assert result["failed_benign"] == [] and result["untested_benign"] == []


def test_a_passing_test_lists_nothing_so_the_next_reload_of_the_same_files_is_checked_again(board_round,
                                                                                              cyber_range):
    waf = waf_test(board_round, {HTTP: DENY})
    ids = rule_test(board_round, "ids", LOGIN_RULE)

    assert waf["passed"] is True and ids["passed"] is True
    assert permits(cyber_range.gateway, "/var/lib/cr-reloaded/waf.passed") == [], (
        "an older test never replayed the attacks sent after it, so its pass is not reused")
    assert not any("cr-reloaded" in " ".join(one.argv) and "passed" in " ".join(one.argv)
                   for one in cyber_range.nodes["sensor"].sent), "user 2026-12-06: an IDS reload applies with no test"


def test_the_round_setup_clears_the_passed_tests_and_any_reload_left_asked(board_round, cyber_range):
    service.apply_posture(board_round)

    sent = [one.argv for one in cyber_range.gateway.sent]
    assert ["sh", "-c", crs.FORGET, "sh", "/var/lib/cr-reloaded/waf.passed"] in sent
    assert ["sh", "-c", crs.REMOVED, "sh", "/var/lib/cr-reloaded/waf.request", "/var/lib/cr-reloaded/waf.claimed",
            "/var/lib/cr-reloaded/waf.result"] in sent


def test_a_terminal_reload_is_recorded_with_its_own_replay_not_an_earlier_test_of_its_files(board_round,
                                                                                             cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    earlier = waf_test(board_round, {HTTP: DENY})

    cyber_range.gateway.edited(HTTP, DENY, reloaded=True)
    service.record_terminal_reload(board_round)

    head = service.versions(board_round, "waf")[-1]
    assert head.source == "terminal" and head.same_as_tested is True
    assert head.tested_id not in (None, earlier["test"])


def test_the_platform_s_own_waf_apply_leaves_no_untested_files_a_terminal_reload_could_load(board_round, cyber_range):
    service.apply_posture(board_round)

    assert cyber_range.gateway.passed == [], (
        "user 2026-12-03: a terminal reload of the starting WAF files went live with no rule test (테스트 안 함)")
