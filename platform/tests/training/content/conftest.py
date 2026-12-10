import json
import shutil
from pathlib import Path

import pytest

from cr.config import RANGE_TEMPLATE

REPO = Path(__file__).resolve().parents[4]
IMAGE = "5323c2dc-dae9-4278-8110-af3c6d99d919"


def copied_source(into: Path) -> Path:
    (into / RANGE_TEMPLATE).parent.mkdir(parents=True)
    shutil.copy(REPO / RANGE_TEMPLATE, into / RANGE_TEMPLATE)
    return into


def example(wargame: str) -> dict:
    return json.loads((REPO / "wargames" / wargame / "wargame.json").read_text(encoding="utf-8"))


@pytest.fixture
def source(tmp_path, settings):
    made = copied_source(tmp_path / "source")
    settings.CR_SOURCE = made
    return made
