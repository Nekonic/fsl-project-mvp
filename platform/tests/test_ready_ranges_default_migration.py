import json
import os
import subprocess
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]

RAISED_TO_ONE = """
import json
import django
django.setup()
from datetime import datetime, timezone
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("training", "0036_wargame_ready_ranges")]
AFTER = [("training", "0037_ready_ranges_default_one")]
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
apps = MigrationExecutor(connection).loader.project_state(BEFORE).apps
wargames = apps.get_model("training", "Wargame").objects
now = datetime.now(timezone.utc)
wargames.create(id="w1", ready_ranges=0)
wargames.create(id="w2", ready_ranges=2)
wargames.create(id="w3", ready_ranges=0, deleted=now)

def held(state):
    apps = MigrationExecutor(connection).loader.project_state(state).apps
    return dict(apps.get_model("training", "Wargame").objects.order_by("id").values_list("id", "ready_ranges"))

call_command("migrate", "training", AFTER[0][1], verbosity=0)
after = held(AFTER)
apps = MigrationExecutor(connection).loader.project_state(AFTER).apps
made = apps.get_model("training", "Wargame").objects.create(id="w4")
after_new = made.ready_ranges
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
print(json.dumps({"after": after, "new": after_new, "back": held(BEFORE)}))
"""


def test_every_wargame_at_0_ready_ranges_keeps_1_and_one_set_higher_keeps_its_count(tmp_path):
    environ = {key: value for key, value in os.environ.items() if not key.startswith("CR_DB_")}
    store = {**environ, "DJANGO_DB_PATH": str(tmp_path / "store.sqlite3"), "DJANGO_SETTINGS_MODULE": "cr.settings"}

    done = subprocess.run([sys.executable, "-c", RAISED_TO_ONE], cwd=PLATFORM, env=store,
                          capture_output=True, text=True, timeout=240)

    assert done.returncode == 0, done.stderr[-2000:]
    said = json.loads(done.stdout.splitlines()[-1])
    assert said["after"] == {"w1": 1, "w2": 2, "w3": 1}
    assert said["new"] == 1
    assert said["back"] == {"w1": 1, "w2": 2, "w3": 1, "w4": 1}, "the way back keeps the counts it finds"
