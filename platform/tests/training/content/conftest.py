import json
import shutil
from pathlib import Path

import pytest

from cr.config import RANGE_TEMPLATE

REPO = Path(__file__).resolve().parents[4]
RECORDED = ("board-sqli-search", "board-sqli-login-bypass")
IMAGE = "ghcr.io/nekonic/cr-board"


def copied_source(into: Path) -> Path:
    for folder in sorted((REPO / "wargames").iterdir()):
        if (folder / "wargame.yaml").is_file():
            (into / "wargames" / folder.name).mkdir(parents=True)
            for name in ("wargame.yaml", "topology.yaml", "objectives.yaml", "traffic.yaml", "missions.yaml"):
                if (folder / name).is_file():
                    shutil.copy(folder / name, into / "wargames" / folder.name / name)
    shutil.copytree(REPO / "cases", into / "cases")
    (into / RANGE_TEMPLATE).parent.mkdir(parents=True)
    shutil.copy(REPO / RANGE_TEMPLATE, into / RANGE_TEMPLATE)
    return into


def recorded(source: Path, wargame: str, cases: tuple[str, ...], image: str = IMAGE) -> None:
    probes = source / "wargames" / wargame / "probes"
    probes.mkdir(exist_ok=True)
    (probes / "manifest.json").write_text(json.dumps({
        "image": image, "recorded_at": "2026-11-20T00:00:00+00:00",
        "cases": {case: {"marker": case} for case in cases}}))


@pytest.fixture
def source(tmp_path, settings):
    made = copied_source(tmp_path / "source")
    recorded(made, "w1", RECORDED)
    settings.CR_SOURCE = made
    return made
