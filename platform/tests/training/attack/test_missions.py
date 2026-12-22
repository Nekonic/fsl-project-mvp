import pytest
from django.utils import timezone

from scoring import baseline as referee
from scoring import losses
from telemetry import edge_log
from telemetry import events as log
from tests import rounds
from tests.scoring.targets import TRUTH, w1_target
from training.attack import actions, missions
from training.models import Action, Round, ToolRun

pytestmark = pytest.mark.django_db

STEPS = ["visit", "scan", "search", "sqlmap", "loot"]
OBJECTIVES = ["board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full"]


@pytest.fixture
def logged(monkeypatch):
    held: list[str] = []

    def requests(found):
        return tuple(edge_log.OriginRequest(id=str(index), at=timezone.now(), ip="198.51.100.7", method="GET",
                                            host=None, path=path, status=403) for index, path in enumerate(held)), {}

    monkeypatch.setattr(missions.edge_log, "logged_requests", requests)
    return held


@pytest.fixture
def found(attacker):
    referee.take_baseline(attacker.round, w1_target())
    return attacker.round


@pytest.fixture
def sandbox(found):
    found.matchup = "sandbox"
    found.save(update_fields=["matchup"])
    return found


def shown(press) -> dict[str, bool]:
    return {line["key"]: line["done"] for line in press("state/", method="get").json()["missions"]}


def test_a_sandbox_round_ticks_each_step_the_attacker_s_own_trail_did_and_notes_it_once(press, sandbox, logged, make_user):
    for other in Round.objects.exclude(pk=sandbox.pk):
        log.append(other.pk, "command.run", {"command": "sqlmap -u x"}, player_side="attack")
        log.append(other.pk, "mission.done", {"key": "visit"}, player_side="attack")
        log.append(other.pk, "loot.refused", {"reason": "wrong", "matched": 0}, player_side="attack")
        actions.start_tool(other, rounds.playing(other, "attack", make_user(f"player-{other.pk}")), "nmap", ["-sV", "w1"])
        Action.objects.filter(round=other).update(meta={"path": "/search/?q=x"})
    assert actions.note_missions(sandbox) == 0 and shown(press) == dict.fromkeys(STEPS + OBJECTIVES, False)
    assert list(shown(press)) == STEPS + OBJECTIVES

    logged.append("/search/?q=x")
    log.append(sandbox.pk, "command.run", {"command": "sudo nmap -sV w1"}, player_side="attack")
    press("loot/", {"value": [{"username": "admin", "hash": "nope"}]})
    run = ToolRun.objects.filter(pk=actions.start_tool(sandbox, sandbox.players.get(side="attack"), "sqlmap", []).run)
    run.update(exit_code=127)

    assert (actions.note_missions(sandbox), actions.note_missions(sandbox)) == (4, 0)
    assert [key for key, done in shown(press).items() if done] == ["visit", "scan", "search", "loot"]
    run.update(exit_code=1)
    assert actions.note_missions(sandbox) == 1 and shown(press)["sqlmap"], "a tool that ran and failed did run"


def test_an_objective_is_done_when_the_target_says_it_fell_and_not_when_it_is_a_penalty(press, sandbox, logged):
    press("loot/", {"value": [{"username": "admin", "hash": TRUTH["admin"]}]})
    losses.penalise_kept(sandbox, timezone.now())

    assert [key for key, done in shown(press).items() if done] == ["loot", *OBJECTIVES[:2]]


def test_a_practice_round_shows_and_ticks_only_the_steps_the_problem_itself_gives(press, found, logged):
    logged.append("/admin/login/")
    assert actions.note_missions(found) == 0 and list(shown(press)) == OBJECTIVES

    steps = [{"key": "probe", "name": "probe", "check": "request /admin/"}]
    found.snapshot = {**found.snapshot, "missions": steps, "round": {**found.snapshot["round"], "missions": steps}}
    found.save(update_fields=["snapshot"])

    assert actions.note_missions(found) == 1
    assert shown(press) == {"probe": True, **dict.fromkeys(OBJECTIVES, False)}
