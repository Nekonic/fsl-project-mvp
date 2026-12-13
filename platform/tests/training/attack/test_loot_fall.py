from datetime import datetime, timedelta, timezone

import pytest

from cr import errors
from scoring import baseline as referee
from scoring.models import ObjectiveLoss
from telemetry import edge_log
from tests.scoring.targets import TRUTH, board_target
from tests.training.attack.conftest import url
from training.attack import actions
from training.models import Action, ToolRun
from training.round import lifecycle

pytestmark = pytest.mark.django_db

PARTIAL = "board-auth-user-partial"


@pytest.fixture
def looted_round(attacker):
    referee.take_baseline(attacker.round, board_target())
    return attacker.round


def page_with(text: str) -> str:
    return f"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n<table>{text}</table>\ncr.status=200\n"


def submitted(browser, found, names=("admin",)):
    return browser.post(url(found, "loot/"), {"value": {name: TRUTH[name] for name in names}}, format="json")


def the_loss(found, key=PARTIAL) -> ObjectiveLoss:
    return ObjectiveLoss.objects.get(round=found, key=key)


def test_a_request_whose_answer_showed_a_reset_value_times_the_loss_at_its_end(as_attacker, looted_round, cloud):
    cloud.box.answer("/search/", page_with(f"<td>admin</td><td>{TRUTH['admin']}</td>"))
    sent = as_attacker.post(url(looted_round, "requests/"), {"method": "GET", "path": "/search/"}, format="json")
    action = Action.objects.get(pk=sent.json()["action"])

    submitted(as_attacker, looted_round)

    assert action.meta["values_held"] == ["admin"]
    assert TRUTH["admin"] not in str(action.meta)
    lost = the_loss(looted_round)
    assert (lost.achieved_at, lost.timed_by, lost.timed_marker) == (action.ended, "answer", action.marker)
    assert lost.submitted_at > action.ended


def test_a_request_whose_answer_showed_nothing_keeps_no_values(as_attacker, looted_round, cloud):
    sent = as_attacker.post(url(looted_round, "requests/"), {"method": "GET", "path": "/"}, format="json")

    assert "values_held" not in Action.objects.get(pk=sent.json()["action"]).meta


def test_an_http_case_keeps_its_answer_long_enough_to_see_the_values(as_attacker, looted_round, cloud):
    cloud.box.answer("http_code=", f"<td>{TRUTH['jiwoo']}</td>\nhttp_code=200 sent=120 seconds=0.2\n")
    fired = as_attacker.post(url(looted_round, "cases/"), {"case": "board-sqli-union-search"}, format="json")

    action = Action.objects.get(pk=fired.json()["action"])
    [sent] = cloud.box.matching("http_code=")
    assert "/dev/null" not in sent.argv
    assert (fired.json()["status"], action.meta["values_held"]) == (200, ["jiwoo"])


def tool_answer(run_id: int, ended: datetime | None, output: str) -> str:
    stamp = f"{ended.timestamp():.6f}" if ended else "-"
    return f"cr.run={run_id} {stamp} {len(output.encode())}\n{output}"


def test_a_tool_run_whose_output_held_the_values_times_the_loss_when_it_exited_on_the_box(as_attacker, looted_round,
                                                                                          cloud):
    started = as_attacker.post(url(looted_round, "tools/"), {"tool": "sqlmap", "args": ["-u", "x"]}, format="json")
    run = ToolRun.objects.get(pk=started.json()["run"])
    began = run.started - timedelta(minutes=5)
    ToolRun.objects.filter(pk=run.pk).update(started=began)
    Action.objects.filter(pk=run.action_id).update(started=began, ended=began)
    exited = (began + timedelta(seconds=99)).replace(microsecond=250000)
    dump = f"| username | password |\n| admin | {TRUTH['admin']} |\n"
    cloud.box.answer("cr.run=", tool_answer(run.pk, exited, f"[00:35:10] [INFO] fetching entries\n{dump}"))

    submitted(as_attacker, looted_round)

    lost = the_loss(looted_round)
    assert (lost.achieved_at, lost.timed_by, lost.timed_marker) == (exited, "answer", run.action.marker)
    kept = Action.objects.get(pk=run.action_id).meta
    assert (kept["values_held"], datetime.fromisoformat(kept["answered_at"])) == (["admin"], exited)


def test_a_run_still_running_at_the_submission_brought_its_values_by_then(as_attacker, looted_round, cloud):
    started = as_attacker.post(url(looted_round, "tools/"), {"tool": "sqlmap", "args": ["-u", "x"]}, format="json")
    run = ToolRun.objects.get(pk=started.json()["run"])
    cloud.box.answer("cr.run=", tool_answer(run.pk, None, f"retrieved: '{TRUTH['admin']}'\n"))

    submitted(as_attacker, looted_round)

    lost = the_loss(looted_round)
    assert (lost.achieved_at, lost.timed_by, lost.timed_marker) == (lost.submitted_at, "submission", run.action.marker)
    assert "values_held" not in Action.objects.get(pk=run.action_id).meta


def test_a_box_that_cannot_hand_over_its_runs_leaves_the_loss_to_the_credited_action(as_attacker, looted_round, cloud,
                                                                                      monkeypatch):
    as_attacker.post(url(looted_round, "tools/"), {"tool": "sqlmap", "args": ["-u", "x"]}, format="json")

    def unreachable(*given, **named):
        raise errors.Unavailable(code="range_unavailable")

    monkeypatch.setattr(actions.box, "run_answers", unreachable)
    answer = submitted(as_attacker, looted_round)

    assert answer.json()["lost"] is True
    assert the_loss(looted_round).timed_by == "action"


def test_the_run_answers_are_read_by_length_so_output_cannot_fake_another_run():
    from sandbox import attacker as box

    ended = datetime(2026, 12, 10, 15, 35, 12, 250000, tzinfo=timezone.utc)
    forged = "cr.run=9 - 4\nfake"
    raw = (f"cr.run=3 {ended.timestamp():.6f} {len(forged)}\n{forged}" + "cr.run=4 - 2\nok").encode()

    read = box.parsed_answers(raw)

    assert set(read) == {3, 4}
    assert (read[3].output, read[3].ended_at, read[4].output, read[4].ended_at) == (forged.encode(), ended, b"ok", None)


def test_a_case_the_waf_refused_after_a_request_it_answered_does_not_time_the_loss(as_attacker, looted_round, cloud):
    sent = as_attacker.post(url(looted_round, "requests/"), {"method": "GET", "path": "/"}, format="json")
    cloud.box.answer("http_code=", "<html>403 Forbidden</html>\nhttp_code=403 sent=120 seconds=0.2\n")
    fired = as_attacker.post(url(looted_round, "cases/"), {"case": "board-sqli-union-search"}, format="json")

    submitted(as_attacker, looted_round)

    assert fired.json()["status"] == 403
    request = Action.objects.get(pk=sent.json()["action"])
    lost = the_loss(looted_round)
    assert (lost.achieved_at, lost.timed_by, lost.timed_marker) == (request.ended, "action", request.marker)


def test_settling_keeps_a_loss_credited_to_a_run_still_going_at_the_submission_there(as_attacker, looted_round, cloud,
                                                                                     monkeypatch):
    started = as_attacker.post(url(looted_round, "tools/"), {"tool": "sqlmap", "args": ["-u", "x"]}, format="json")
    run = ToolRun.objects.get(pk=started.json()["run"])
    began = run.started - timedelta(minutes=5)
    ToolRun.objects.filter(pk=run.pk).update(started=began)
    Action.objects.filter(pk=run.action_id).update(started=began, ended=began)
    cloud.box.answer("cr.run=", tool_answer(run.pk, None, "[INFO] testing connection to the target URL\n"))
    submitted(as_attacker, looted_round)
    monkeypatch.setattr(lifecycle.alert_feed, "detections", lambda found: [])
    monkeypatch.setattr(lifecycle, "responses", lambda found: ())
    monkeypatch.setattr(edge_log, "marked_requests", lambda found: {})
    monkeypatch.setattr(edge_log, "origin_requests", lambda found: ())

    lifecycle.settle(looted_round)

    lost = the_loss(looted_round)
    assert (lost.achieved_at, lost.timed_by, lost.timed_marker) == (lost.submitted_at, "action", run.action.marker)
