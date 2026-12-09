from __future__ import annotations

import shutil
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
NEW_PATH_KEYS = ("target_image", "port", "judge_files", "ids_rules")
OLD_PATH = {
    "w1": {
        "objective_model": "loot_verified",
        "secret": {"scope": "auth_user", "columns": ["username", "password"], "role": "board",
                   "read_path": "/internal/auth-users", "rotate": ["python", "manage.py", "set_passwords"]},
    },
    "w2": {
        "objective_model": "effect_observed",
        "secret": {"scope": "wp_state", "role": "corp-db", "read_path": "estate://corp-db"},
    },
}


def old_tier(tier: dict) -> dict:
    kept = {key: value for key, value in tier.items() if key not in ("judge", "check")}
    if tier.get("judge") == "check":
        kept["effect"] = tier["check"]
    return kept


def rewritten(folder: Path, wargame: str) -> None:
    held = OLD_PATH[wargame]
    declared_path = folder / "wargame.yaml"
    declared = yaml.safe_load(declared_path.read_text(encoding="utf-8"))
    declared = {key: value for key, value in declared.items() if key not in NEW_PATH_KEYS}
    declared["objective_model"] = held["objective_model"]
    declared_path.write_text(yaml.safe_dump(declared, allow_unicode=True, sort_keys=False), encoding="utf-8")
    objectives_path = folder / "objectives.yaml"
    objectives = yaml.safe_load(objectives_path.read_text(encoding="utf-8"))
    objectives = {"secret": held["secret"], "tiers": [old_tier(tier) for tier in objectives["tiers"]]}
    objectives_path.write_text(yaml.safe_dump(objectives, allow_unicode=True, sort_keys=False), encoding="utf-8")


def source(into: Path) -> Path:
    into.mkdir(parents=True, exist_ok=True)
    for entry in ROOT.iterdir():
        if entry.name not in ("wargames", ".git"):
            (into / entry.name).symlink_to(entry)
    shutil.copytree(ROOT / "wargames", into / "wargames", ignore=shutil.ignore_patterns("image", "__pycache__"))
    for wargame in OLD_PATH:
        rewritten(into / "wargames" / wargame, wargame)
    return into
