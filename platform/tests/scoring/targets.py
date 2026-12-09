import json
from datetime import datetime, timezone
from pathlib import Path

from testing.fakes import JUDGE_CHECK, FakeRunner, FakeTarget, board_runner, check_runner, corp_runner

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TRUTH = json.loads((FIXTURES / "board-auth-users.json").read_text())
ROGUE_ADMIN_AT = datetime(2026, 10, 4, 9, 42, 19, 489622, tzinfo=timezone.utc)
CORP_STATE = {"wp_usermeta": "1\n", "wp_options": "users_can_register\t0\ndefault_role\tsubscriber\n",
              "wp_posts": "1\n"}


def corp_state_runner(binlog: str = "") -> FakeRunner:
    return corp_runner(CORP_STATE, binlog)


def board_target(truth: dict = TRUTH) -> FakeTarget:
    runner = board_runner(truth)
    return FakeTarget({"site": runner, "board": runner})


def corp_target(binlog: str = "corp-rogue-admin.binlog") -> FakeTarget:
    return FakeTarget({"site": check_runner(), "corp-db": corp_state_runner((FIXTURES / binlog).read_text())})


def rogue_admin_lost(target: FakeTarget, at: datetime = ROGUE_ADMIN_AT) -> FakeTarget:
    target.runners["site"].answer(JUDGE_CHECK, json.dumps({"lost": [
        {"objective": "rogue_admin", "at": at.isoformat(), "evidence": "user 2 became administrator"}]}))
    return target
