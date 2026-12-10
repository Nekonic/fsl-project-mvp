import json
import os
import subprocess
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]

DELETED_BEFORE_THE_RULE = """
import json
import django
django.setup()
from datetime import datetime, timezone
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("training", "0029_allocation_checks")]
AFTER = [("training", "0030_unused_deleted_wargames_removed")]
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
apps = MigrationExecutor(connection).loader.project_state(BEFORE).apps
model = lambda name: apps.get_model("training", name).objects
now = datetime.now(timezone.utc)
for wargame in ("w1", "w2", "w3", "w4", "w5", "w6"):
    made = model("Wargame").create(id=wargame, deleted=None if wargame == "w5" else now)
    model("WargameVersion").create(wargame=made, number=1, document={})
model("Allocation").create(wargame_id="w1", purpose="check", slot=1, expires_at=now, closed=now, checked_version=1)
model("Posture").create(wargame_id="w1", name="start")
model("Allocation").create(wargame_id="w2", purpose="round", slot=1, expires_at=now, closed=now)
model("RoundRecord").create(round_number=1, wargame_id="w3", matchup="pvp")
model("Problem").create(wargame_id="w4", side="both", title="One")

def held(state):
    apps = MigrationExecutor(connection).loader.project_state(state).apps
    model = lambda name: apps.get_model("training", name).objects
    return {"wargames": sorted(model("Wargame").values_list("id", flat=True)),
            "versions": sorted(model("WargameVersion").values_list("wargame_id", flat=True)),
            "allocations": sorted(model("Allocation").values_list("wargame_id", flat=True)),
            "postures": sorted(model("Posture").values_list("wargame_id", flat=True))}

call_command("migrate", "training", AFTER[0][1], verbosity=0)
after = held(AFTER)
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
print(json.dumps({"after": after, "back": held(BEFORE)}))
"""


def test_a_deleted_wargame_never_used_is_removed_and_a_used_or_kept_one_stays(tmp_path):
    environ = {key: value for key, value in os.environ.items() if not key.startswith("CR_DB_")}
    store = {**environ, "DJANGO_DB_PATH": str(tmp_path / "store.sqlite3"), "DJANGO_SETTINGS_MODULE": "cr.settings"}

    done = subprocess.run([sys.executable, "-c", DELETED_BEFORE_THE_RULE], cwd=PLATFORM, env=store,
                          capture_output=True, text=True, timeout=240)

    assert done.returncode == 0, done.stderr[-2000:]
    said = json.loads(done.stdout.splitlines()[-1])
    kept = {"wargames": ["w2", "w3", "w4", "w5"], "versions": ["w2", "w3", "w4", "w5"], "allocations": ["w2"],
            "postures": []}
    assert said == {"after": kept, "back": kept}
