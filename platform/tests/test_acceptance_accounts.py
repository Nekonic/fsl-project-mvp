import importlib.util
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


def loaded(monkeypatch, name, path):
    for place in (ROOT, ROOT / "test"):
        monkeypatch.syspath_prepend(str(place))
    loader = SourceFileLoader(name, str(ROOT / path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    sys.modules[name] = module
    loader.exec_module(module)
    yield module
    sys.modules.pop(name, None)


@pytest.fixture
def plays(monkeypatch):
    yield from loaded(monkeypatch, "acceptance_plays", "test/plays.py")


@pytest.fixture
def acceptance(monkeypatch):
    yield from loaded(monkeypatch, "acceptance_run", "bin/acceptance")


class Desk:
    def __init__(self, plays, failing=(), in_play=()):
        self.asked, self.failing, self.pending, self.deleted = [], set(failing), set(), set()
        self.in_play = set(in_play)
        self.answer = plays.Answer

    def ask(self, operation, client, body=None, **named):
        self.asked.append(operation)
        username = (body or {}).get("username") or named.get("username")
        if operation in self.failing:
            return self.answer(500, {"errors": [{"code": "boom"}]}, {})
        if operation == "auth_signup":
            self.pending.add(username)
            return self.answer(201, {}, {})
        if operation == "staff_user_approve":
            self.pending.discard(username)
        if operation == "staff_user_delete":
            if username in self.in_play:
                return self.answer(409, {"errors": [{"code": "account_in_play"}]}, {})
            self.pending.discard(username)
            self.deleted.add(username)
        return self.answer(200, {}, {})


def staffed(monkeypatch, plays, desk):
    monkeypatch.setattr(plays, "ask", desk.ask)
    monkeypatch.setattr(plays, "operator", lambda: "operator")
    monkeypatch.setattr(plays.signin, "anonymous", lambda url: "anonymous")


def test_an_account_whose_approval_failed_is_removed_and_not_left_pending(monkeypatch, plays):
    desk = Desk(plays, failing={"staff_user_approve"})
    staffed(monkeypatch, plays, desk)

    with pytest.raises(AssertionError):
        with plays.human_account():
            pass

    assert desk.pending == set() and "staff_user_delete" in desk.asked, (
        "review r35 A7: 11 acceptance-* sign-ups were left pending since 11-23")


def test_an_account_that_played_is_deleted_at_teardown_even_when_the_test_failed(monkeypatch, plays):
    desk = Desk(plays)
    staffed(monkeypatch, plays, desk)

    with pytest.raises(RuntimeError):
        with plays.human_account() as (username, _):
            raise RuntimeError("the round failed")

    assert username.startswith("acceptance-") and desk.asked[-1] == "staff_user_delete"
    assert desk.deleted == {username}, "user-orders #131: acceptance accounts piled up disabled in 계정 관리"


def test_an_account_still_seated_in_a_running_round_is_disabled_when_its_delete_is_refused(monkeypatch, plays):
    desk = Desk(plays)
    staffed(monkeypatch, plays, desk)
    monkeypatch.setattr(plays.secrets, "token_hex", lambda size: "seated00")
    desk.in_play.add("acceptance-seated00")

    with plays.human_account() as (username, _):
        pass

    assert desk.asked[-2:] == ["staff_user_delete", "staff_user_disable"] and desk.deleted == set()


def test_the_run_deletes_the_problems_it_played_once_their_rounds_are_pruned(monkeypatch, tmp_path, plays, acceptance):
    allocations, problems, asked = tmp_path / "allocations", tmp_path / "problems", []
    allocations.write_text("5\n")
    monkeypatch.setenv("CR_ACCEPTANCE_PROBLEMS", str(problems))
    monkeypatch.setattr(plays, "operator", lambda: "operator")
    standing = {"id": 8, "wargame": "w2", "title": "Acceptance w2"}
    answers = {"staff_problems": [standing, {**standing, "id": 9, "title": "Somebody's"}],
               "staff_problem_create": {"problem": {"id": 7}}, "staff_problem": {"problem": {"revision": 3}}}
    monkeypatch.setattr(plays, "ask", lambda operation, client, body=None, **named: plays.Answer(
        200, answers.get(operation, {}), {}))
    monkeypatch.setattr(acceptance.subprocess, "run", lambda argv, **options: asked.append(argv[1:]))
    monkeypatch.setattr(acceptance.signin, "signed_in", lambda url, timeout: "operator")
    monkeypatch.setattr(acceptance.rest, "request", lambda session, operation, **named: (
        asked.append((operation, named)) or SimpleNamespace(status_code=409 if named == {"problem_id": 8} else 204)))
    for wargame in ("w1", "w2", "w1"):
        plays.problem_of(plays.acceptance_setup(wargame))

    said = acceptance.tidied("http://platform", allocations, problems)

    assert asked == [[str(ROOT / "bin/prune"), "--ids", str(allocations), "--apply"],
                     ("staff_problem_delete", {"problem_id": 7}), ("staff_problem_delete", {"problem_id": 8})], (
        "a problem a round still points at is refused as in_use, so the run's rounds go first")
    assert said == "problems the tests played: 1 deleted, still there [8]"
