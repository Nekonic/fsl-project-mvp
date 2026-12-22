import json
import os
import subprocess
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]

STORED_WITH_NAMED_POSTURES = """
import json
import django
django.setup()
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("training", "0038_kept_scores_in_the_current_shape")]
AFTER = [("training", "0039_problem_holds_its_settings")]
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
apps = MigrationExecutor(connection).loader.project_state(BEFORE).apps
model = lambda name: apps.get_model("training", name).objects
model("Wargame").create(id="w1")
posture = lambda name, rules, files: model("Posture").create(wargame_id="w1", name=name, suricata_rules=rules,
                                                             waf_files=files)
own = posture("own", "alert own", {"http.conf": "own"})
of_round = posture("of the round", "alert round", {"http.conf": "round"})
posture("left by a deleted problem", "alert nobody", {})
rows = {"own with no round": (own, None), "own and a round naming none": (own, [None]),
        "own and another for the round": (own, [of_round]), "the same twice": (own, [own]),
        "only the round's": (None, [of_round]), "none": (None, [None]),
        "empty": (posture("empty", "", {}), None)}
for title, (start, setup) in rows.items():
    problem = model("Problem").create(wargame_id="w1", side="both", title=title, revision=4, start_posture=start)
    if setup:
        model("RoundSetup").create(problem=problem, posture=setup[0], time_limit_s=900, bot_steps=["1"])
updated = dict(model("Problem").values_list("title", "updated"))

def loaded(state):
    apps = MigrationExecutor(connection).loader.project_state(state).apps
    return lambda name: apps.get_model("training", name).objects

call_command("migrate", "training", AFTER[0][1], verbosity=0)
model = loaded(AFTER)
after = {"settings": dict(model("Problem").values_list("title", "start_posture")),
         "without": model("Problem").filter(start_posture__isnull=True).count(),
         "revisions": sorted(set(model("Problem").values_list("revision", flat=True))),
         "untouched": updated == dict(model("Problem").values_list("title", "updated")),
         "setups": sorted(set(model("RoundSetup").values_list("time_limit_s", flat=True))),
         "tables": [name for name in connection.introspection.table_names() if "posture" in name]}
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
back = {problem.title: [problem.start_posture.suricata_rules, problem.start_posture.waf_files]
        for problem in loaded(BEFORE)("Problem").exclude(start_posture=None).select_related("start_posture")}
call_command("migrate", verbosity=0)
print(json.dumps({"after": after, "back": back,
                  "again": dict(loaded(AFTER)("Problem").values_list("title", "start_posture"))}))
"""

OWN = {"suricata_rules": "alert own", "waf_files": {"http.conf": "own"}}
OF_ROUND = {"suricata_rules": "alert round", "waf_files": {"http.conf": "round"}}
KEPT = {"own with no round": OWN, "own and a round naming none": OWN, "own and another for the round": OF_ROUND,
        "the same twice": OWN, "only the round's": OF_ROUND, "none": None,
        "empty": {"suricata_rules": "", "waf_files": {}}}


def every_problem_keeps_the_settings_its_rounds_started_with(store: dict[str, str]) -> None:
    done = subprocess.run([sys.executable, "-c", STORED_WITH_NAMED_POSTURES], cwd=PLATFORM, env=store,
                          capture_output=True, text=True, timeout=240)

    assert done.returncode == 0, done.stderr[-2000:]
    said = json.loads(done.stdout.splitlines()[-1])
    assert said["after"] == {"settings": KEPT, "without": 1, "revisions": [4], "untouched": True, "setups": [900],
                             "tables": []}
    assert said["back"] == {title: [held["suricata_rules"], held["waf_files"]] for title, held in KEPT.items() if held}
    assert said["again"] == KEPT


def test_a_problem_holds_the_settings_its_rounds_started_with_and_no_posture_is_left(tmp_path):
    environ = {key: value for key, value in os.environ.items() if not key.startswith("CR_DB_")}

    every_problem_keeps_the_settings_its_rounds_started_with(
        {**environ, "DJANGO_DB_PATH": str(tmp_path / "store.sqlite3"), "DJANGO_SETTINGS_MODULE": "cr.settings"})
