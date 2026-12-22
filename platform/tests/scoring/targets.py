import json
from pathlib import Path

from testing.fakes import FakeTarget, w1_runner

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TRUTH = json.loads((FIXTURES / "w1-auth-users.json").read_text())


def w1_target(truth: dict = TRUTH) -> FakeTarget:
    return FakeTarget({"site": w1_runner(truth)})
