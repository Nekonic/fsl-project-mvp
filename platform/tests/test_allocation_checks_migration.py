import json
import os
import subprocess
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]

PROBES_BEFORE_THE_CHECKS = """
import json
import django
django.setup()
from datetime import datetime, timezone
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("training", "0028_wargame_versions")]
AFTER = [("training", "0029_allocation_checks")]
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
apps = MigrationExecutor(connection).loader.project_state(BEFORE).apps
model = lambda name: apps.get_model("training", name).objects
now = datetime.now(timezone.utc)
model("Wargame").create(id="w1")
for purpose in ("probe", "round"):
    model("Allocation").create(wargame_id="w1", purpose=purpose, slot=1, expires_at=now, closed=now)

def purposes(state):
    apps = MigrationExecutor(connection).loader.project_state(state).apps
    return sorted(apps.get_model("training", "Allocation").objects.values_list("purpose", flat=True))

call_command("migrate", "training", AFTER[0][1], verbosity=0)
after = purposes(AFTER)
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
print(json.dumps({"after": after, "back": purposes(BEFORE)}))
"""


def test_a_probe_allocation_is_kept_as_a_check_and_named_a_probe_again_on_the_way_back(tmp_path):
    environ = {key: value for key, value in os.environ.items() if not key.startswith("CR_DB_")}
    store = {**environ, "DJANGO_DB_PATH": str(tmp_path / "store.sqlite3"), "DJANGO_SETTINGS_MODULE": "cr.settings"}

    done = subprocess.run([sys.executable, "-c", PROBES_BEFORE_THE_CHECKS], cwd=PLATFORM, env=store,
                          capture_output=True, text=True, timeout=240)

    assert done.returncode == 0, done.stderr[-2000:]
    said = json.loads(done.stdout.splitlines()[-1])
    assert said == {"after": ["check", "round"], "back": ["probe", "round"]}
