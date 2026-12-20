import json
import os
import subprocess
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]
REPO = PLATFORM.parent

STORED_BEFORE_THE_VERSIONS = """
import json
import django
django.setup()
from datetime import datetime, timezone
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("training", "0027_customer_request_action_holds_a_case_name")]
AFTER = [("training", "0028_wargame_versions")]
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
apps = MigrationExecutor(connection).loader.project_state(BEFORE).apps
model = lambda name: apps.get_model("training", name).objects
now = datetime.now(timezone.utc)
for wargame_id, title in (("w1", "Community board"), ("w2", "Corporate site")):
    model("Wargame").create(id=wargame_id, title=title, image="ghcr.io/nekonic/cr-x", public_url=f"http://{wargame_id}",
                            hosts=[wargame_id], case_file=f"{wargame_id}.yaml")
for name, snapshot in json.loads(ROWS).items():
    allocation = model("Allocation").create(wargame_id=snapshot.get("wargame", {}).get("id", "w1"), purpose="round",
                                            slot=1, expires_at=now, closed=now)
    model("Round").create(allocation=allocation, matchup=name, phase="ended", snapshot=snapshot, started=now,
                          ended=now)

def stored(state):
    apps = MigrationExecutor(connection).loader.project_state(state).apps
    fields = sorted(field.name for field in apps.get_model("training", "Wargame")._meta.get_fields()
                    if field.concrete)
    rounds = {found.matchup: found.snapshot for found in apps.get_model("training", "Round").objects.all()}
    return {"fields": fields, "rounds": rounds, "wargames": sorted(apps.get_model("training", "Wargame").objects
                                                                   .values_list("pk", flat=True))}

call_command("migrate", "training", AFTER[0][1], verbosity=0)
after = stored(AFTER)
call_command("migrate", verbosity=0)
from training.content import problems, wargames
from training.models import Round
from training.traffic import customers
from scoring import losses
for wargame_id in ("w1", "w2"):
    wargames.import_document(json.loads(open(f"{REPO}/wargames/{wargame_id}/wargame.json").read()), into=wargame_id)
from training.models import WargameVersion
WargameVersion.objects.update(check_state="passed")
wargames.forget()
read = {}
for found in Round.objects.all():
    read[found.matchup] = {"titles": {case["name"]: case.get("title") or case["name"] for case in problems.snapshot_cases(found.snapshot)},
                           "benign": customers.benign_cases(found),
                           "objectives": [one.key for one in losses.objectives(found)]}
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
print(json.dumps({"after": after, "read": read, "back": stored(BEFORE)}))
"""

OBJECTIVES = [{"key": "board-auth-user-admin", "name": "Admin account",
               "rule": {"judge": "values_account", "account": "admin"}}]
ROWS = {
    "w1": {"wargame": {"id": "w1", "app": "board", "title": "Community board", "image": "ghcr.io/nekonic/cr-board",
                       "public_url": "http://w1.range.fsl.aps.or.kr", "hosts": ["w1.range.fsl.aps.or.kr"],
                       "case_file": "board.yaml", "judge_files": ["reset"]},
           "objectives": OBJECTIVES, "round": {"benign_cases": ["board-normal-search"]}},
    "w2": {"wargame": {"id": "w2", "title": "Corporate site", "hosts": ["w2.range.fsl.aps.or.kr"],
                       "case_file": "corp.yaml", "judge_files": ["check"]}, "objectives": [], "round": {}},
    "bare": {},
}


def test_stored_rounds_keep_their_results_readable_across_the_versions_and_get_their_wargame_title_back_below(
        tmp_path):
    environ = {key: value for key, value in os.environ.items() if not key.startswith("CR_DB_")}
    store = {**environ, "DJANGO_DB_PATH": str(tmp_path / "store.sqlite3"), "DJANGO_SETTINGS_MODULE": "cr.settings"}
    script = f"ROWS = {json.dumps(json.dumps(ROWS))}\nREPO = {json.dumps(str(REPO))}\n" + STORED_BEFORE_THE_VERSIONS

    done = subprocess.run([sys.executable, "-c", script], cwd=PLATFORM, env=store,
                          capture_output=True, text=True, timeout=240)

    assert done.returncode == 0, done.stderr[-2000:]
    said = json.loads(done.stdout.splitlines()[-1])
    after, read, back = said["after"], said["read"], said["back"]
    assert after["fields"] == ["about", "deleted", "id", "lead", "name", "revision"]
    assert after["wargames"] == ["w1", "w2"], "rounds, problems and records keep the wargame they name"
    assert after["rounds"]["w1"]["wargame"]["name"] == "Community board"
    assert "title" not in after["rounds"]["w1"]["wargame"]
    assert after["rounds"]["bare"] == {}
    assert read["w1"]["titles"]["board-sqli-search"] and read["w1"]["benign"] == ["board-normal-search"]
    assert read["w1"]["objectives"] == ["board-auth-user-admin"]
    assert "corp-rogue-admin" in read["w2"]["titles"] and "corp-normal-home" in read["w2"]["benign"], (
        "a round from before the versions reads its requests from its wargame's stored version")
    assert read["bare"] == {"titles": {}, "benign": [], "objectives": []}
    assert {"title", "image", "public_url", "hosts", "case_file"} <= set(back["fields"])
    assert back["rounds"] == {name: snapshot for name, snapshot in ROWS.items()}
