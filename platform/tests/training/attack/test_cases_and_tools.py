import pytest

from telemetry import events as log
from telemetry.events import Viewer
from testing.fakerange import POST_PAGE, RU
from testing.fakes import FakeElastic
from tests.shape import refused
from training.attack import actions as service
from training.models import Action, ToolRun
from training.round import lifecycle

pytestmark = pytest.mark.django_db


def tool_events(found) -> list[tuple[str, dict]]:
    return [(event["kind"], event["body"]) for event in
            log.after(found.pk, 0, Viewer(sides=frozenset({"attack"}))).events if event["kind"].startswith("tool.")]


def listed(press) -> dict[str, dict]:
    return {case["case"]: case for case in press("cases/", method="get").json()}


def test_the_attacker_s_case_list_holds_the_attack_cases_and_how_each_last_went(press, other, cloud):
    service.fire_case(other.round, other, "board-sqli-search")
    before = listed(press)
    fired = press("cases/", {"case": "board-sqli-search"}).json()
    run = press("cases/", {"case": "board-sqli-orderby-sqlmap"}).json()["run"]
    going = listed(press)
    cloud.box.answer("tail -c ", "cr.exit=0\ncr.output=\ndone")
    press(f"tools/{run}/", method="get")

    assert not any(name.startswith("board-normal") for name in before)
    assert (before["board-sqli-search"], before["board-sqli-orderby-sqlmap"]["kind"]) == (
        {"case": "board-sqli-search", "kind": "http", "malicious": True, "title": "검색창 SQL 인젝션", "last": None}, "tool")
    went = going["board-sqli-search"]["last"]
    assert (went["status"], went["run"], fired["status"]) == (200, None, 200)
    assert [(shown["last"]["run"], shown["last"]["running"], shown["last"]["exit_code"]) for shown in
            (going["board-sqli-orderby-sqlmap"], listed(press)["board-sqli-orderby-sqlmap"])] == [
        (run, True, None), (run, False, 0)]


def test_an_http_case_fetches_its_form_and_posts_it_from_the_box_under_one_marker(press, cloud):
    cloud.box.answer("accounts/login/", "http_code=200\n")
    cloud.box.answer("curl -sS -i ", POST_PAGE)

    answer = press("cases/", {"case": "board-sqli-login-bypass"})

    body = answer.json()
    action = Action.objects.get(pk=body["action"])
    form, posted = cloud.box.matching("accounts/login/")
    assert all(f"X-Request-ID: {action.marker}" in one.argv for one in (form, posted))
    assert {"Host: w1.range.fsl.aps.or.kr", "Origin: https://w1.range.fsl.aps.or.kr",
            "Cookie: csrftoken=abc123"} <= set(posted.argv)
    assert "csrfmiddlewaretoken=tok456" in posted.text and cloud.launched == ["ru"]
    assert (answer.status_code, body["status"], body["run"], body["marker"]) == (202, 200, None, action.marker)
    assert (action.kind, action.case_id, action.malicious, action.expect, action.source_ip) == (
        "case", "board-sqli-login-bypass", True, "SQL", RU)


def test_a_case_sent_whose_answer_ran_out_of_time_is_kept_with_its_marker(press, cloud):
    cloud.box.answer("http_code=", "curl: (28) Operation timed out after 15002 milliseconds with 0 bytes received\n"
                                   "http_code=000 sent=412 seconds=15.002\n", exit_code=28)

    answer = press("cases/", {"case": "board-sqli-search"})

    action = Action.objects.get(pk=answer.json()["action"])
    assert (answer.status_code, answer.json()["status"], answer.json()["marker"]) == (202, None, action.marker)
    assert (action.meta["status"], action.meta["curl_exit"]) == (None, 28)


@pytest.mark.parametrize("name", ["board-normal-search", "no-such-case"])
def test_a_case_that_is_no_attack_case_of_the_round_is_unknown_and_never_sent(press, cloud, name):
    refused(press("cases/", {"case": name}), 404, "unknown_case")

    assert cloud.box.matching("http_code=") == []


NMAP = ("-p", "80", "w1.range.fsl.aps.or.kr")
SITE = "https://w1.range.fsl.aps.or.kr/"


@pytest.mark.parametrize("tool, args, marked, correlation", [
    ("curl", ("-s", SITE), ["-H", "X-Request-ID: {marker}"], "marker"),
    ("sqlmap", ("-u", SITE), ["--headers=X-Request-ID: {marker}"], "marker"),
    ("nmap", NMAP, [], "window"),
])
def test_a_tool_runs_on_the_box_with_a_marker_where_it_takes_one_and_its_event_shows_the_options_typed(
        press, attacker, cloud, tool, args, marked, correlation):
    answer = press("tools/", {"tool": tool, "args": list(args)})

    run, action = ToolRun.objects.get(pk=answer.json()["run"]), Action.objects.get(pk=answer.json()["action"])
    assert run.argv == [tool, *(one.format(marker=action.marker) for one in marked), *args]
    assert (answer.status_code, action.kind, action.correlation, action.malicious) == (202, "tool", correlation, None)
    [launched] = cloud.box.matching("setsid nohup")
    assert f"/var/lib/cr-runs/{run.pk}" in launched.text
    assert tool_events(attacker.round) == [("tool.started", {"run": run.pk, "tool": tool, "args": list(args)})]


def test_a_tool_case_is_a_run_whose_event_shows_its_options_without_the_marker_and_the_output_folder(press, attacker):
    body = press("cases/", {"case": "board-sqli-orderby-sqlmap"}).json()

    run, action = ToolRun.objects.get(pk=body["run"]), Action.objects.get(pk=body["action"])
    added = [f"--headers=X-Request-ID: {action.marker}", f"--output-dir=/tmp/sqlmap-runs/{action.marker}"]
    [(_, told)] = tool_events(attacker.round)
    assert run.argv == ["sqlmap", *told["args"], *added]
    assert told["args"][:2] == ["-u", "https://w1.range.fsl.aps.or.kr/?sort=posts_post.id*"]
    assert (action.kind, action.case_id, action.malicious, action.expect, body["marker"]) == (
        "case", "board-sqli-orderby-sqlmap", True, "SQL", action.marker)


def test_a_run_s_output_is_read_on_from_an_offset_and_its_end_is_kept_once(press, attacker, cloud):
    run = press("tools/", {"tool": "nmap", "args": list(NMAP)}).json()["run"]
    cloud.box.answer("tail -c +1 ", "cr.output=\nfirst part")
    first = press(f"tools/{run}/", method="get").json()
    cloud.box.answer("tail -c +11 ", "cr.exit=0\ncr.output=\n and the rest")
    second = press(f"tools/{run}/?after=10", method="get").json()
    press(f"tools/{run}/?after=10", method="get")

    assert [(page["output"], page["offset"], page["done"], page["exit_code"]) for page in (first, second)] == [
        ("first part", 10, False, None), (" and the rest", 23, True, 0)]
    assert tool_events(attacker.round)[1:] == [("tool.ended", {"run": run, "exit_code": 0, "stopped_by": None})]


def test_a_player_stops_its_run_on_the_box(press, attacker, cloud):
    run = press("tools/", {"tool": "nmap", "args": list(NMAP)}).json()["run"]

    assert press(f"tools/{run}/", method="delete").status_code == 204

    [stopped] = cloud.box.matching("kill -TERM")
    assert f"/var/lib/cr-runs/{run}" in stopped.text
    [shown] = press("tools/", method="get").json()["runs"]
    assert (shown["run"], shown["exit_code"], shown["stopped_by"]) == (run, 143, "player")
    assert tool_events(attacker.round)[-1] == ("tool.ended", {"run": run, "exit_code": 143, "stopped_by": "player"})


def test_a_round_read_ends_a_run_that_finished_though_the_attacker_never_reads_its_output(press, attacker, other,
                                                                                          cloud, monkeypatch):
    monkeypatch.setattr("telemetry.elastic.requests.post", FakeElastic().post)
    others = service.start_tool(other.round, other, "nmap", []).run
    ended, going = (press("tools/", {"tool": "nmap", "args": list(NMAP)}).json()["run"] for _ in range(2))
    for run in (others, ended):
        cloud.box.answer(f"/var/lib/cr-runs/{run}", "cr.exit=3\ncr.output=\n")
    cloud.box.answer(f"/var/lib/cr-runs/{going}", "cr.output=\n")

    lifecycle.read_logs(attacker.round)

    done = ToolRun.objects.get(pk=ended)
    assert (done.exit_code, done.action.ended) == (3, done.ended)
    assert set(ToolRun.objects.filter(ended=None).values_list("pk", flat=True)) == {others, going}


def test_an_unknown_tool_too_many_options_and_another_round_s_run_are_refused(press, other):
    foreign = service.start_tool(other.round, other, "nmap", list(NMAP)).run

    refused(press("tools/", {"tool": "telnet", "args": []}), 404, "unknown_tool")
    refused(press("tools/", {"tool": "nmap", "args": ["x"] * 65}), 400, "max_length", "args")
    refused(press(f"tools/{foreign}/", method="get"), 404, "unknown_run")
    refused(press(f"tools/{foreign}/", method="delete"), 404, "unknown_run")
    assert press("tools/", method="get").json()["runs"] == []
