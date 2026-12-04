import importlib.util
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def plays(monkeypatch):
    for place in (ROOT, ROOT / "test"):
        monkeypatch.syspath_prepend(str(place))
    loader = SourceFileLoader("acceptance_plays", str(ROOT / "test/plays.py"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("acceptance_plays", loader))
    sys.modules["acceptance_plays"] = module
    loader.exec_module(module)
    yield module
    sys.modules.pop("acceptance_plays", None)


class Desk:
    def __init__(self, plays, failing=()):
        self.asked, self.failing, self.pending = [], set(failing), set()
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
        if operation == "staff_user_reject":
            if username not in self.pending:
                return self.answer(409, {"errors": [{"code": "not_pending"}]}, {})
            self.pending.discard(username)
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

    assert desk.pending == set() and "staff_user_reject" in desk.asked, (
        "review r35 A7: 11 acceptance-* sign-ups were left pending since 11-23")


def test_an_account_that_played_is_disabled_at_teardown_even_when_the_test_failed(monkeypatch, plays):
    desk = Desk(plays)
    staffed(monkeypatch, plays, desk)

    with pytest.raises(RuntimeError):
        with plays.human_account() as (username, _):
            raise RuntimeError("the round failed")

    assert username.startswith("acceptance-") and desk.asked[-1] == "staff_user_disable"
    assert desk.pending == set()
