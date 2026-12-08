import json
import os
import subprocess
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]

STORED_BEFORE_THE_SEAT = """
import json
import django
django.setup()
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("training", "0022_objective_difficulty_removed")]
AFTER = [("training", "0023_round_setup_simplified")]
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
apps = MigrationExecutor(connection).loader.project_state(BEFORE).apps
model = lambda name: apps.get_model("training", name).objects
w1 = model("Wargame").create(id="w1", title="Community board", image="cr-board", public_url="http://w1",
                             hosts=["w1"], objective_model="loot_verified", case_file="board.yaml")
steps = [{"key": "visit", "name": "Visit", "check": "request /"}]
rows = {
    "both_defending": ("both", ["def_vs_bot"], steps),
    "both_attacking": ("both", ["atk_vs_bot"], steps),
    "both_both": ("both", ["def_vs_bot", "atk_vs_bot"], None),
    "defence": ("defence", ["def_vs_bot"], None),
    "attack": ("attack", ["atk_vs_bot"], steps),
}
for title, (side, matchups, missions) in rows.items():
    problem = model("Problem").create(wargame=w1, side=side, title=title)
    model("RoundSetup").create(problem=problem, matchups=matchups, missions=missions, bot_steps=["1"])

def stored(state):
    apps = MigrationExecutor(connection).loader.project_state(state).apps
    setups = apps.get_model("training", "RoundSetup").objects.select_related("problem")
    fields = {field.name for field in apps.get_model("training", "RoundSetup")._meta.get_fields()}
    return {"fields": sorted(fields), "rows": {setup.problem.title: [setup.problem.side, setup.missions,
            getattr(setup, "matchups", None)] for setup in setups}}

call_command("migrate", "training", AFTER[0][1], verbosity=0)
after = stored(AFTER)
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
print(json.dumps({"after": after, "back": stored(BEFORE)}))
"""

STEPS = [{"key": "visit", "name": "Visit", "check": "request /"}]


def test_a_both_problem_with_one_matchup_takes_that_seat_and_the_round_setup_loses_its_folded_fields(tmp_path):
    environ = {key: value for key, value in os.environ.items() if not key.startswith("CR_DB_")}
    store = {**environ, "DJANGO_DB_PATH": str(tmp_path / "store.sqlite3"), "DJANGO_SETTINGS_MODULE": "cr.settings"}

    done = subprocess.run([sys.executable, "-c", STORED_BEFORE_THE_SEAT], cwd=PLATFORM, env=store,
                          capture_output=True, text=True, timeout=240)

    assert done.returncode == 0, done.stderr[-2000:]
    said = json.loads(done.stdout.splitlines()[-1])
    after, back = said["after"], said["back"]
    assert after["fields"] == ["bot_steps", "id", "missions", "posture", "problem", "time_limit_s"]
    assert after["rows"] == {
        "both_defending": ["defence", None, None],
        "both_attacking": ["attack", STEPS, None],
        "both_both": ["both", None, None],
        "defence": ["defence", None, None],
        "attack": ["attack", STEPS, None],
    }
    assert {title: row[2] for title, row in back["rows"].items()} == {
        "both_defending": ["def_vs_bot"], "both_attacking": ["atk_vs_bot"],
        "both_both": ["def_vs_bot", "atk_vs_bot"], "defence": ["def_vs_bot"], "attack": ["atk_vs_bot"]}
