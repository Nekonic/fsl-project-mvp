import json
import os
import subprocess
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]

STORED_BEFORE_THE_JUDGE_FILES = """
import json
import django
django.setup()
from datetime import datetime, timezone
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("training", "0024_allocation_closed_reason")]
AFTER = [("training", "0025_old_rounds_judged_by_files")]
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
apps = MigrationExecutor(connection).loader.project_state(BEFORE).apps
model = lambda name: apps.get_model("training", name).objects
now = datetime.now(timezone.utc)
rows = json.loads(ROWS)
for wargame_id in ("w1", "w2"):
    model("Wargame").create(id=wargame_id, title=wargame_id, image=wargame_id, public_url=f"http://{wargame_id}",
                            hosts=[wargame_id], objective_model="judge_files", case_file=f"{wargame_id}.yaml")
for name, row in rows.items():
    allocation = model("Allocation").create(wargame_id=row["wargame"], purpose="round", slot=1, expires_at=now)
    model("Round").create(allocation=allocation, matchup=name, snapshot=row["snapshot"], baseline=row["baseline"])

def stored(state):
    apps = MigrationExecutor(connection).loader.project_state(state).apps
    model = lambda name: apps.get_model("training", name).objects
    fields = sorted(field.name for field in apps.get_model("training", "Wargame")._meta.get_fields()
                    if field.concrete)
    wargames = {found.id: getattr(found, "objective_model", None) for found in model("Wargame").all()}
    rounds = {found.matchup: {"snapshot": found.snapshot, "baseline": found.baseline}
              for found in model("Round").all()}
    return {"fields": fields, "wargames": wargames, "rounds": rounds}

call_command("migrate", "training", AFTER[0][1], verbosity=0)
after = stored(AFTER)
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
print(json.dumps({"after": after, "back": stored(BEFORE)}))
"""

SECRET = {"scope": "auth_user", "role": "board", "read_path": "sqlite:///data/board.sqlite3"}
LOOT_RULES = [
    {"key": "partial", "name": "Some accounts", "rule": {"min_matched": 1}},
    {"key": "admin", "name": "Admin account", "rule": {"account": "admin"}},
    {"key": "full", "name": "Every account", "rule": {"coverage": 1.0}},
]
EFFECT_RULES = [
    {"key": "rogue", "name": "Rogue admin", "rule": {"effect": "rogue_admin"}, "cases": ["corp-rogue-admin"]},
    {"key": "flip", "name": "Option flip", "rule": {"effect": "option_flip"}},
]
JUDGED_RULES = [{"key": "admin", "name": "Admin account", "rule": {"judge": "values_account", "account": "admin"}}]
OLD_LOOT_BASELINE = {"admin": "pw-admin", "alice": "pw-alice"}
OLD_EFFECT_BASELINE = {"users": [1, 2], "options": {"users_can_register": "0"}}
JUDGED_BASELINE = {"values": {"admin": "pw-admin"}, "fallen": []}

ROWS = {
    "loot": {"wargame": "w1", "snapshot": {"wargame": {"id": "w1", "objective_model": "loot_verified",
                                                        "secret": SECRET, "hosts": ["w1"]},
                                           "objectives": LOOT_RULES},
             "baseline": OLD_LOOT_BASELINE},
    "effect": {"wargame": "w2", "snapshot": {"wargame": {"id": "w2", "objective_model": "effect_observed",
                                                          "secret": {"role": "corp-db"}},
                                             "objectives": EFFECT_RULES},
               "baseline": OLD_EFFECT_BASELINE},
    "unstarted": {"wargame": "w1", "snapshot": {"wargame": {"id": "w1", "objective_model": "loot_verified",
                                                             "secret": SECRET},
                                                "objectives": LOOT_RULES},
                  "baseline": None},
    "judged": {"wargame": "w1", "snapshot": {"wargame": {"id": "w1", "objective_model": "judge_files",
                                                          "judge_files": ["reset"]},
                                             "objectives": JUDGED_RULES},
               "baseline": JUDGED_BASELINE},
    "bare": {"wargame": "w1", "snapshot": {}, "baseline": None},
}


def test_old_rounds_are_rewritten_to_judge_files_and_the_wargame_column_comes_back_on_the_way_down(tmp_path):
    environ = {key: value for key, value in os.environ.items() if not key.startswith("CR_DB_")}
    store = {**environ, "DJANGO_DB_PATH": str(tmp_path / "store.sqlite3"), "DJANGO_SETTINGS_MODULE": "cr.settings"}
    script = f"ROWS = {json.dumps(json.dumps(ROWS))}\n" + STORED_BEFORE_THE_JUDGE_FILES

    done = subprocess.run([sys.executable, "-c", script], cwd=PLATFORM, env=store,
                          capture_output=True, text=True, timeout=240)

    assert done.returncode == 0, done.stderr[-2000:]
    said = json.loads(done.stdout.splitlines()[-1])
    after, back = said["after"], said["back"]
    rounds = after["rounds"]
    assert "objective_model" not in after["fields"]
    assert rounds["loot"]["snapshot"] == {
        "wargame": {"id": "w1", "hosts": ["w1"], "judge_files": ["reset"]},
        "objectives": [
            {"key": "partial", "name": "Some accounts", "rule": {"min_matched": 1, "judge": "values_any"}},
            {"key": "admin", "name": "Admin account", "rule": {"account": "admin", "judge": "values_account"}},
            {"key": "full", "name": "Every account", "rule": {"coverage": 1.0, "judge": "values_all"}},
        ]}
    assert rounds["loot"]["baseline"] == {"values": OLD_LOOT_BASELINE, "fallen": []}
    assert rounds["effect"]["snapshot"] == {
        "wargame": {"id": "w2", "judge_files": ["check"]},
        "objectives": [
            {"key": "rogue", "name": "Rogue admin", "rule": {"judge": "check", "check": "rogue_admin"},
             "cases": ["corp-rogue-admin"]},
            {"key": "flip", "name": "Option flip", "rule": {"judge": "check", "check": "option_flip"}},
        ]}
    assert rounds["effect"]["baseline"] == {"values": {}, "fallen": []}
    assert rounds["unstarted"]["snapshot"]["wargame"] == {"id": "w1", "judge_files": ["reset"]}
    assert rounds["unstarted"]["baseline"] is None
    assert rounds["judged"] == {"snapshot": {"wargame": {"id": "w1", "judge_files": ["reset"]},
                                             "objectives": JUDGED_RULES},
                                "baseline": JUDGED_BASELINE}
    assert rounds["bare"] == {"snapshot": {}, "baseline": None}
    assert "objective_model" in back["fields"]
    assert back["wargames"] == {"w1": "judge_files", "w2": "judge_files"}
    assert back["rounds"] == rounds, "the rewritten rounds stay as they are on the way down"
