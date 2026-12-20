import pytest
from django.utils import timezone

from scoring import baseline as referee
from scoring import losses
from telemetry import events as log
from telemetry import edge_log
from tests.scoring.targets import TRUTH, w1_target
from tests.training.attack.conftest import url
from training.attack import actions
from training.attack import missions

pytestmark = pytest.mark.django_db

W1_STEPS = ["visit", "scan", "search", "sqlmap", "loot"]
W1_OBJECTIVES = ["board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full"]


@pytest.fixture
def logged(monkeypatch):
    held: list[str] = []

    def requests(found):
        return tuple(edge_log.OriginRequest(id=str(index), at=timezone.now(), ip="198.51.100.7", method="GET",
                                           host=None, path=path, status=403) for index, path in enumerate(held)), {}

    monkeypatch.setattr(missions.edge_log, "logged_requests", requests)
    return held


@pytest.fixture
def sandbox(attacker):
    found = attacker.round
    found.matchup = "sandbox"
    found.save(update_fields=["matchup"])
    referee.take_baseline(found, w1_target())
    return found


def shown(as_attacker, found):
    return as_attacker.get(url(found, "state/")).json()["missions"]


def test_a_sandbox_round_lists_the_wargame_steps_then_its_objectives(as_attacker, sandbox, logged):
    lines = shown(as_attacker, sandbox)

    assert [line["key"] for line in lines] == W1_STEPS + W1_OBJECTIVES
    assert [line["group"] for line in lines] == ["step"] * 5 + ["objective"] * 3
    assert not any(line["done"] for line in lines)
    assert set(lines[0]) == {"key", "name", "group", "done"}


def test_outside_a_sandbox_round_the_state_lists_only_objectives(as_attacker, attacker, logged):
    assert [line["key"] for line in shown(as_attacker, attacker.round)] == W1_OBJECTIVES
    assert actions.note_missions(attacker.round) == 0


def test_a_refused_request_a_command_and_a_refused_loot_each_do_their_step(as_attacker, sandbox, logged):
    logged.append("/search/?q=x")
    log.append(sandbox.pk, "command.run", {"command": "sudo nmap -sV w1"}, player_side="attack")
    as_attacker.post(url(sandbox, "loot/"), {"value": [{"username": "admin", "hash": "nope"}]}, format="json")

    assert actions.note_missions(sandbox) == 4
    done = {line["key"]: line["done"] for line in shown(as_attacker, sandbox)}

    assert [key for key in W1_STEPS if done[key]] == ["visit", "scan", "search", "loot"]
    assert not any(done[key] for key in W1_OBJECTIVES)


def test_a_step_is_noted_once(sandbox, logged):
    logged.append("/")

    assert actions.note_missions(sandbox) == 1
    assert actions.note_missions(sandbox) == 0
    assert [event["body"]["key"] for event in log.after(sandbox.pk, 0, log.Viewer(staff=True), kinds=frozenset({"mission.done"})).events] \
        == ["visit"]


def test_an_objective_is_done_only_when_the_target_says_it_fell(as_attacker, sandbox, logged):
    as_attacker.post(url(sandbox, "loot/"), {"value": [{"username": "admin", "hash": TRUTH["admin"]}]}, format="json")

    done = {line["key"]: line["done"] for line in shown(as_attacker, sandbox)}

    assert (done["board-auth-user-admin"], done["board-auth-user-partial"], done["board-auth-user-full"]) == \
        (True, True, False)


def test_a_penalty_loss_is_not_an_objective_done(as_attacker, sandbox, logged):
    losses.penalise_kept(sandbox, timezone.now())

    assert not any(line["done"] for line in shown(as_attacker, sandbox) if line["group"] == "objective")


def test_a_problem_s_own_steps_replace_the_wargame_s_and_an_empty_list_leaves_objectives(sandbox, logged):
    sandbox.snapshot["missions"] = [{"key": "probe", "name": "probe", "check": "request /admin/"}]
    sandbox.save(update_fields=["snapshot"])
    assert [line.key for line in missions.lines(sandbox) if line.group == "step"] == ["probe"]

    sandbox.snapshot["missions"] = []
    sandbox.save(update_fields=["snapshot"])
    assert [line.group for line in missions.lines(sandbox)] == ["objective"] * 3


def own(found, steps):
    found.snapshot["missions"] = steps
    found.snapshot["round"] = {**(found.snapshot.get("round") or {}), "missions": steps}
    found.save(update_fields=["snapshot"])
    return found


def test_a_problem_s_own_steps_show_and_tick_in_a_practice_round(as_attacker, attacker, logged):
    found = own(attacker.round, [{"key": "probe", "name": "probe", "check": "request /admin/"}])
    found.started = found.started or timezone.now()
    found.save(update_fields=["started"])
    logged.append("/admin/login/")

    assert actions.note_missions(found) == 1
    assert [(line["key"], line["done"]) for line in shown(as_attacker, found)][0] == ("probe", True)


def test_an_empty_list_of_steps_leaves_only_objectives_in_a_sandbox_round(sandbox, logged):
    own(sandbox, [])

    assert [line.group for line in missions.lines(sandbox)] == ["objective"] * 3
