import json

import pytest
from django.utils import timezone

from testing.fakerange import RU
from tests.training.attack.conftest import codes, url
from training.models import Action, ToolRun

pytestmark = pytest.mark.django_db


def test_the_case_list_holds_the_declared_attack_cases_only(as_attacker, attacker):
    listed = as_attacker.get(url(attacker.round, "cases/")).json()

    names = {case["case"]: case for case in listed}
    assert "board-sqli-search" in names and names["board-sqli-search"]["kind"] == "http"
    assert names["board-sqli-orderby-sqlmap"]["kind"] == "tool"
    assert all(case["malicious"] is True for case in listed)
    assert not any(name.startswith("board-normal") for name in names)
    assert all(set(case) == {"case", "kind", "malicious", "title", "last"} for case in listed)
    assert all(case["last"] is None for case in listed)
    assert names["board-sqli-search"]["title"] == "검색창 SQL 인젝션"
    assert "expect" not in json.dumps(listed)


def test_an_http_case_fires_from_the_box_with_its_marker(as_attacker, attacker, cloud):
    answer = as_attacker.post(url(attacker.round, "cases/"), {"case": "board-sqli-search"}, format="json")

    assert answer.status_code == 202
    body = answer.json()
    action = Action.objects.get(pk=body["action"])
    assert (action.kind, action.case_id, action.malicious, action.expect) == ("case", "board-sqli-search", True, "SQL")
    assert (action.marker != action.case_id, action.source_ip) == (True, RU)
    [fired] = cloud.box.matching("http_code=")
    assert f"X-Request-ID: {action.marker}" in fired.argv and "Host: board.range.fsl.aps.or.kr" in fired.argv
    assert cloud.launched == ["ru"]
    assert (body["run"], body["status"], body["remaining"]["left"]) == (None, 200, 3)
    assert body["marker"] == action.marker, "the player ties the alerts its case drew to it by this marker"


def test_a_tool_case_becomes_a_tool_run_with_the_marker_in_its_argv(as_attacker, attacker):
    answer = as_attacker.post(url(attacker.round, "cases/"), {"case": "board-sqli-orderby-sqlmap"}, format="json")

    body = answer.json()
    run = ToolRun.objects.get(pk=body["run"])
    action = Action.objects.get(pk=body["action"])
    assert (answer.status_code, run.tool, action.kind) == (202, "sqlmap", "case")
    assert f"--headers=X-Request-ID: {action.marker}" in run.argv
    assert body["remaining"]["left"] == 3
    assert body["marker"] == action.marker


def test_the_case_list_keeps_each_case_s_last_outcome_and_the_tool_run_s_end(as_attacker, attacker, cloud):
    as_attacker.post(url(attacker.round, "cases/"), {"case": "board-sqli-search"}, format="json")
    run = as_attacker.post(url(attacker.round, "cases/"), {"case": "board-sqli-orderby-sqlmap"}, format="json").json()["run"]

    running = {case["case"]: case["last"] for case in as_attacker.get(url(attacker.round, "cases/")).json()}
    ToolRun.objects.filter(pk=run).update(ended=timezone.now(), exit_code=0)
    ended = {case["case"]: case["last"] for case in as_attacker.get(url(attacker.round, "cases/")).json()}

    assert (running["board-sqli-search"]["status"], running["board-sqli-search"]["run"]) == (200, None)
    assert (running["board-sqli-orderby-sqlmap"]["run"], running["board-sqli-orderby-sqlmap"]["running"]) == (run, True)
    assert (ended["board-sqli-orderby-sqlmap"]["running"], ended["board-sqli-orderby-sqlmap"]["exit_code"]) == (False, 0)


def test_a_benign_case_is_the_platform_s_to_fire_and_unknown_to_the_attacker(as_attacker, attacker, cloud):
    answer = as_attacker.post(url(attacker.round, "cases/"), {"case": "board-normal-search"}, format="json")

    assert (answer.status_code, codes(answer)) == (404, ["unknown_case"])
    assert cloud.box.matching("http_code=") == []


def test_a_case_sent_whose_answer_ran_out_of_time_is_still_recorded_with_its_marker(as_attacker, attacker, cloud):
    cloud.box.answer("http_code=", "curl: (28) Operation timed out after 15002 milliseconds with 0 bytes received\n"
                                   "http_code=000 sent=412 seconds=15.002\n", exit_code=28)

    answer = as_attacker.post(url(attacker.round, "cases/"), {"case": "board-sqli-search"}, format="json")

    assert answer.status_code == 202, answer.content
    body = answer.json()
    action = Action.objects.get(pk=body["action"])
    [fired] = cloud.box.matching("http_code=")
    assert f"X-Request-ID: {action.marker}" in fired.argv and body["marker"] == action.marker
    assert (action.case_id, body["status"], action.meta["status"], action.meta["curl_exit"]) == (
        "board-sqli-search", None, None, 28)
