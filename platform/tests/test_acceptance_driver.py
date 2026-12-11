import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEST = ROOT / "test"
PLAYS = TEST / "plays.py"


def executed(spec, monkeypatch):
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def driver(monkeypatch):
    before = set(sys.modules)
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.syspath_prepend(str(TEST))
    plays = executed(importlib.util.spec_from_file_location("plays", PLAYS), monkeypatch)
    yield SimpleNamespace(plays=plays)
    for name in set(sys.modules) - before:
        if str(getattr(sys.modules[name], "__file__", "") or "").startswith(str(TEST)):
            sys.modules.pop(name, None)


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class ScoreDesk:
    def __init__(self, plays, judged_at_read=None):
        self.answer, self.judged_at_read, self.reads = plays.Answer, judged_at_read, 0

    def ask(self, operation, client, body=None, **named):
        assert operation == "round_score", operation
        self.reads += 1
        pending = self.judged_at_read is None or self.reads < self.judged_at_read
        return self.answer(200, {"pending": pending, "reads": self.reads,
                                 "objectives": {"lost": [], "kept": []}, "free_actions": {"by_origin": []}})


def at_the_desk(monkeypatch, plays, desk):
    clock = Clock()
    monkeypatch.setattr(plays, "ask", desk.ask)
    monkeypatch.setattr(plays, "operator", lambda: "operator")
    monkeypatch.setattr(plays, "time", clock)
    return clock, plays.Played(allocation=1, round=7, wargame="w1", attack=None)


def test_an_ended_round_whose_score_stays_pending_fails_naming_the_round_instead_of_passing_the_pending_score_on(
        monkeypatch, driver):
    plays = driver.plays
    desk = ScoreDesk(plays)
    clock, played = at_the_desk(monkeypatch, plays, desk)

    with pytest.raises(AssertionError, match=r"round 7\b.*pending"):
        plays.score(played)

    assert desk.reads > 1 and clock.now > 0, (desk.reads, clock.now)


def test_an_ended_round_s_score_is_read_again_until_the_judge_has_run(monkeypatch, driver):
    plays = driver.plays
    desk = ScoreDesk(plays, judged_at_read=4)
    _, played = at_the_desk(monkeypatch, plays, desk)

    scored = plays.score(played)

    assert scored.ok and scored.body["pending"] is False and desk.reads == 4, scored.body


def test_a_running_round_s_score_is_read_once_without_waiting_for_a_judge_that_runs_only_after_the_end(
        monkeypatch, driver):
    plays = driver.plays
    desk = ScoreDesk(plays)
    clock, played = at_the_desk(monkeypatch, plays, desk)

    answer = plays.live_score(played)

    assert answer.ok and answer.body["pending"] is True, answer.body
    assert (desk.reads, clock.now) == (1, 0.0), (
        f"a running round's score is pending until the judge, so waiting on it only spends time: "
        f"{desk.reads} reads over {clock.now}s")


def test_score_when_ready_returns_at_the_first_read_whose_score_meets_its_condition(monkeypatch, driver):
    plays = driver.plays
    desk = ScoreDesk(plays)
    _, played = at_the_desk(monkeypatch, plays, desk)

    scored = plays.score_when_ready(played, until=lambda body: body["reads"] >= 3)

    assert (scored["reads"], desk.reads) == (3, 3), (
        f"the condition held at the third read and the helper went on reading a running round's pending score: "
        f"returned read {scored['reads']} after {desk.reads} reads")
