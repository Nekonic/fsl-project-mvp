import dataclasses

import pytest
from django.utils import timezone

from sandbox import slot_builds
from sandbox import service as sandbox
from testing import factories, fakerange
from testing.fakes import FakeElastic
from tests.conftest import uses_the_store
from training.models import Wargame
from training.content import problems as content
from training.round import allocation as allocations
from training.round import deadlines
from training.round import lifecycle as service
from training.round import site


def keep_ready(counts: dict[str, int]) -> None:
    Wargame.objects.update(ready_ranges=0)
    for wargame, count in counts.items():
        Wargame.objects.filter(pk=wargame).update(ready_ranges=count)


@pytest.fixture
def cloud(request, monkeypatch, tmp_path):
    made = fakerange.FakeCloud()
    store = uses_the_store(request)
    if store is not None:
        request.getfixturevalue(store)
        request.getfixturevalue("example_wargames")
        keep_ready({"w1": 1, "w2": 1})
    fakerange.HELD["range"] = made
    monkeypatch.setattr("cr.config.SUBSTRATE", "testing.fakerange.connect")
    monkeypatch.setenv("CR_SLOT_BUILD_DIR", str(tmp_path / "slot-builds"))
    monkeypatch.setenv("CR_JUMP_DIR", str(tmp_path / "jump"))
    monkeypatch.setattr("sandbox.kibana.session_view_ready", lambda *given, **named: True)
    monkeypatch.setattr("telemetry.elastic.requests.post", FakeElastic().post)
    yield made
    deadlines.pool_fills.running.clear()
    deadlines.pool_fills.queued.clear()
    deadlines.slot_steps.running.clear()
    deadlines.slot_steps.queued.clear()
    fakerange.HELD.clear()
    site.kept.clear()
    site.jars.clear()


@pytest.fixture
def problem(db):
    return content.save_document(factories.round_problem())


@pytest.fixture
def allocation(cloud, learner):
    return allocations.open_allocation(learner, "w1")


@pytest.fixture
def other(make_user):
    return make_user("opponent")


def build_failed(number: int, reason: str) -> None:
    kept = sandbox.store()
    kept.put(dataclasses.replace(slot_builds.standing(kept, number), state=slot_builds.FAILED, reason=reason))


def slot_build_timers_fired() -> None:
    timers = deadlines.timers
    armed = sorted((timers.armed_at(key), key) for key in timers.keys() if key[0] == deadlines.SLOT_BUILD)
    for _, key in armed:
        with timers.changed:
            entry = timers.armed.pop(key, None)
        if entry is not None:
            entry[2]()


def url(found, rest: str = "") -> str:
    return f"/api/rounds/{found.pk}/{rest}"


def pvp(allocation, attacker, defender):
    return service.create_round(allocation, None, "pvp", {
        "attack": {"username": attacker.username}, "defence": {"username": defender.username}}).round


@pytest.fixture
def running(allocation, learner, other):
    return service.start_round(pvp(allocation, other, learner))


@pytest.fixture
def beside(cloud, make_user):
    held = allocations.open_allocation(make_user("beside"), "w2")
    return service.start_round(pvp(held, make_user("beside-attacker"), held.opened_by))


@pytest.fixture
def moved_to(monkeypatch):
    def moved(when) -> None:
        monkeypatch.setattr(timezone, "now", lambda: when)
        monkeypatch.setattr(deadlines.timers, "now", lambda: when.timestamp())
        deadlines.timers.run_due()

    return moved


@pytest.fixture
def as_operator(as_learner):
    return as_learner


def driven(allocation, problem, defender):
    return service.create_round(allocation, problem.pk, "def_vs_bot",
                                {"attack": {"bot": {"name": "driven"}}, "defence": {"username": defender.username}}).round


@pytest.fixture
def bot_problem(db):
    return published(content.save_document(factories.round_problem(bot_steps=["1", "2"])))


def published(problem):
    problem.published = True
    problem.save(update_fields=["published"])
    return problem


def bot_round(client, allocation, problem, learner, bot, matchup="def_vs_bot"):
    bot_side, human_side = ("attack", "defence") if matchup == "def_vs_bot" else ("defence", "attack")
    return client.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "problem": problem.pk, "matchup": matchup,
        "players": {bot_side: {"bot": bot}, human_side: {"username": learner.username}}}, format="json")
