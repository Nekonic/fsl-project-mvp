import json
import shutil
from pathlib import Path

import pytest

from cr.config import RANGE_TEMPLATE

REPO = Path(__file__).resolve().parents[4]
RECORDED = ("board-sqli-search", "board-sqli-login-bypass")
IMAGE = "5323c2dc-dae9-4278-8110-af3c6d99d919"


def copied_source(into: Path) -> Path:
    (into / RANGE_TEMPLATE).parent.mkdir(parents=True)
    shutil.copy(REPO / RANGE_TEMPLATE, into / RANGE_TEMPLATE)
    return into


def recorded(source: Path, wargame: str, cases: tuple[str, ...], image: str = IMAGE) -> None:
    probes = source / "wargames" / wargame / "probes"
    probes.mkdir(parents=True, exist_ok=True)
    (probes / "manifest.json").write_text(json.dumps({
        "image": image, "recorded_at": "2026-11-20T00:00:00+00:00",
        "cases": {case: {"marker": case} for case in cases}}))


def example(wargame: str) -> dict:
    return json.loads((REPO / "wargames" / wargame / "wargame.json").read_text(encoding="utf-8"))


@pytest.fixture
def source(tmp_path, settings):
    made = copied_source(tmp_path / "source")
    recorded(made, "w1", RECORDED)
    settings.CR_SOURCE = made
    return made
