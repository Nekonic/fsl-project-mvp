import json
from datetime import timedelta

import pytest
from django.utils import timezone

from cr import errors
from scoring import baseline as referee
from scoring import losses
from scoring.models import ObjectiveLoss
from tests import examples, rounds
from tests.scoring.targets import TRUTH, w1_target
from tests.shape import refused
from tests.training.attack.conftest import url
from training.attack import actions
from training.models import Action, ToolRun

pytestmark = pytest.mark.django_db

PARTIAL, ADMIN, FULL = "board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full"


@pytest.fixture
def found(attacker):
    referee.take_baseline(attacker.round, w1_target())
    return attacker.round


def submitted(press, names=("admin",)):
    return press("loot/", {"value": {name: TRUTH[name] for name in names}})


def objectives(press) -> dict[str, tuple]:
    return {one["key"]: (one["state"], one["penalty"]) for one in press("state/", method="get").json()["objectives"]}


def test_the_state_tells_the_attacker_the_brief_the_target_and_every_origin(press, found):
    state = press("state/", method="get").json()

    assert (state["round"], state["phase"], state["matchup"], state["takes_loot"]) == (
        found.pk, "running", "def_vs_bot", True)
    assert state["brief"] == {"title": "Placeholder round", "summary": "Placeholder summary",
                              "body": "Placeholder body"}
    assert state["target"] == {"public_url": "https://w1.range.fsl.aps.or.kr", "hosts": ["w1.range.fsl.aps.or.kr"]}
    assert [(one["id"], one["spent_at"], one["spent_by"]) for one in state["origins"]] == [
        ("ru", None, ""), ("br", None, ""), ("us", None, "")]
    examples.judged_by_changes_alone("w2")
    assert actions.state(rounds.opened(rounds.problem("w2"))).takes_loot is False


def test_before_the_start_the_state_answers_and_the_cases_say_the_round_has_not_started(browser, learner, cloud):
    waiting = rounds.opened(rounds.problem(), phase="created")
    waiting.snapshot, waiting.started = {}, None
    waiting.save(update_fields=["snapshot", "started"])
    browser.force_authenticate(rounds.playing(waiting, "attack", learner).user)

    state = browser.get(url(waiting, "state/"))

    assert (state.status_code, state.json()["phase"], state.json()["takes_loot"]) == (200, "created", False)
    refused(browser.get(url(waiting, "cases/")), 409, "round_not_started")


def test_loot_takes_every_objective_it_covers_and_the_answer_never_echoes_a_hash(press, found):
    assert press("loot/", {"value": [{"username": "admin", "hash": "nope"}]}).json()["lost"] is False
    refused(press("loot/", {"value": "nothing here"}), 400, "loot_format")
    assert objectives(press) == {key: ("kept", False) for key in (PARTIAL, ADMIN, FULL)}

    took = submitted(press).json()

    assert (took["lost"], took["objective"]["key"], [one["key"] for one in took["objectives"]]) == (
        True, PARTIAL, [PARTIAL, ADMIN])
    assert TRUTH["admin"] not in json.dumps(took)
    assert objectives(press) == {PARTIAL: ("lost", False), ADMIN: ("lost", False), FULL: ("kept", False)}


def test_an_objective_lost_to_the_defender_s_failure_is_shown_as_a_penalty(press, found):
    submitted(press)

    losses.penalise_kept(found, timezone.now())

    assert objectives(press) == {PARTIAL: ("lost", False), ADMIN: ("lost", False), FULL: ("lost", True)}


def timed(found) -> tuple:
    loss = ObjectiveLoss.objects.get(round=found, key=PARTIAL)
    return loss.achieved_at, loss.timed_by, loss.timed_marker


def sent_five_minutes_ago(press, tool="sqlmap") -> ToolRun:
    run = ToolRun.objects.get(pk=press("tools/", {"tool": tool, "args": ["-u", "x"]}).json()["run"])
    began = run.started - timedelta(minutes=5)
    ToolRun.objects.filter(pk=run.pk).update(started=began)
    Action.objects.filter(pk=run.action_id).update(started=began, ended=began)
    return ToolRun.objects.get(pk=run.pk)


def said_by(run_id: int, ended, output: str) -> str:
    return f"cr.run={run_id} {f'{ended.timestamp():.6f}' if ended else '-'} {len(output.encode())}\n{output}"


@pytest.mark.parametrize("rest, body, answered, answer", [
    ("requests/", {"method": "GET", "path": "/search/"}, "cr.status=", "HTTP/1.1 200 OK\r\n\r\n{0}\ncr.status=200\n"),
    ("cases/", {"case": "board-sqli-union-search"}, "http_code=", "<td>{0}</td>\nhttp_code=200 sent=120 seconds=0.2\n"),
])
def test_the_answer_that_showed_a_reset_value_times_the_loss_and_keeps_only_whose_it_was(press, found, cloud, rest,
                                                                                         body, answered, answer):
    press("requests/", {"method": "GET", "path": "/"})
    cloud.box.answer(answered, answer.format(TRUTH["admin"]))
    action = Action.objects.get(pk=press(rest, body).json()["action"])
    cloud.box.answer(answered, answer.format("nothing"))
    press(rest, body)

    submitted(press)

    assert timed(found) == (action.ended, "answer", action.marker)
    assert [one.meta.get("values_held") for one in Action.objects.filter(round=found)] == [None, ["admin"], None]
    assert TRUTH["admin"] not in str(action.meta)


def test_a_tool_run_that_printed_the_value_times_the_loss_when_it_exited_on_the_box(press, found, cloud):
    forged, run = sent_five_minutes_ago(press), sent_five_minutes_ago(press)
    exited = (run.started + timedelta(seconds=99)).replace(microsecond=250000)
    cloud.box.answer("cr.run=", said_by(forged.pk, run.started, said_by(run.pk, run.started, "faked"))
                     + said_by(run.pk, exited, f"| admin | {TRUTH['admin']} |\n"))

    submitted(press)

    assert timed(found) == (exited, "answer", run.action.marker)
    assert Action.objects.get(pk=run.action_id).meta["values_held"] == ["admin"]


def test_a_run_still_going_at_the_submission_brought_the_value_by_then(press, found, cloud):
    run = sent_five_minutes_ago(press)
    cloud.box.answer("cr.run=", said_by(run.pk, None, f"retrieved: '{TRUTH['admin']}'\n"))

    submitted(press)

    loss = ObjectiveLoss.objects.get(round=found, key=PARTIAL)
    assert timed(found) == (loss.submitted_at, "submission", run.action.marker)
    assert "values_held" not in Action.objects.get(pk=run.action_id).meta


def test_with_no_answer_read_back_the_round_s_own_last_action_times_the_loss(press, found, other, cloud):
    run = sent_five_minutes_ago(press)
    for started in (actions.send(other.round, other, "GET", "/"), actions.start_tool(other.round, other, "nmap", [])):
        Action.objects.filter(pk=started.action).update(
            meta={"values_held": ["admin"], "answered_at": run.started.isoformat()})
    cloud.box.fail("cr.run=", errors.Unavailable(code="range_unavailable"))

    assert submitted(press).json()["lost"] is True

    loss = ObjectiveLoss.objects.get(round=found, key=PARTIAL)
    assert timed(found) == (loss.submitted_at, "action", run.action.marker)
