import json
import os
import subprocess
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]

MISTAKES_BEFORE_THE_VERSION = """
import json
import django
django.setup()
from datetime import datetime, timedelta, timezone
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("training", "0031_allocation_tries")]
AFTER = [("training", "0032_mistake_per_version")]
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
apps = MigrationExecutor(connection).loader.project_state(BEFORE).apps
model = lambda name: apps.get_model("training", name).objects
now = datetime.now(timezone.utc)
minutes = lambda n: now - timedelta(minutes=n)
model("Wargame").create(id="w1")
for matchup, shas, made in (("back", "ABCB", [("B", 1)]), ("moved", "AB", [("B", 7)])):
    allocation = model("Allocation").create(wargame_id="w1", purpose="round", slot=1, expires_at=now)
    found = model("Round").create(allocation=allocation, matchup=matchup)
    for number, sha in enumerate(shas, start=1):
        model("RuleSet").create(round=found, engine="waf", version=number, sha=sha, applied_at=minutes(10 - 2 * number),
                                reloaded=minutes(5).timestamp() if matchup == "moved" and number == 2 else None)
    for sha, ago in made:
        model("Mistake").create(round=found, side="defence", kind="customer_refused", engine="waf", sha=sha,
                                at=minutes(ago))
call_command("migrate", "training", AFTER[0][1], verbosity=0)
apps = MigrationExecutor(connection).loader.project_state(AFTER).apps
print(json.dumps({found.round.matchup: found.version
                  for found in apps.get_model("training", "Mistake").objects.select_related("round")}))
"""


def test_a_kept_mistake_is_named_by_the_version_live_when_it_was_made(tmp_path):
    environ = {key: value for key, value in os.environ.items() if not key.startswith("CR_DB_")}
    store = {**environ, "DJANGO_DB_PATH": str(tmp_path / "store.sqlite3"), "DJANGO_SETTINGS_MODULE": "cr.settings"}

    done = subprocess.run([sys.executable, "-c", MISTAKES_BEFORE_THE_VERSION], cwd=PLATFORM, env=store,
                          capture_output=True, text=True, timeout=240)

    assert done.returncode == 0, done.stderr[-2000:]
    assert json.loads(done.stdout.splitlines()[-1]) == {"back": 4, "moved": 2}
