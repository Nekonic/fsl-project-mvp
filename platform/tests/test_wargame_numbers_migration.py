import json
import os
import subprocess
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]

STORED_BEFORE_THE_NUMBERS = """
import json
import django
django.setup()
from datetime import datetime, timezone
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("training", "0016_mistake_kinds_and_fields_removed")]
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
apps = MigrationExecutor(connection).loader.project_state(BEFORE).apps
model = lambda name: apps.get_model("training", name).objects
now = datetime.now(timezone.utc)
author = apps.get_model("auth", "User").objects.create(username="staff")
site = lambda app: f"/etc/nginx/defence/{app}.conf"
former = "board." + "fsl.aps.or.kr"
files = {"/etc/nginx/defence/http.conf": "limit_req_zone $binary_remote_addr zone=one:1m rate=60r/m;\\n",
         site("board"): "deny 203.0.113.9;\\n", site("corp"): ""}
board = model("Wargame").create(id="board", title="Community board", image="cr-board",
                                 public_url=f"http://{former}", hosts=[former],
                                 objective_model="loot_verified", case_file="board.yaml", default_traffic="community")
posture = model("Posture").create(wargame=board, name="start", waf_files=files)
problem = model("Problem").create(wargame=board, side="both", title="One", author=author, start_posture=posture)
allocation = model("Allocation").create(wargame=board, purpose="round", slot=1, expires_at=now, opened_by=author)
snapshot = {"wargame": {"id": "board", "hosts": [former], "public_url": f"http://{former}"},
            "start_posture": {"name": "start", "waf_files": files}, "round": {"posture": {"waf_files": files}}}
played = model("Round").create(allocation=allocation, problem=problem, snapshot=snapshot)
model("RuleSet").create(round=played, engine="waf", version=1, files=files, applied_at=now)
model("RuleTest").create(round=played, engine="waf", files=files)
model("RoundRecord").create(round_number=played.pk, wargame=board)

def stored(state):
    apps = MigrationExecutor(connection).loader.project_state(state).apps
    model = lambda name: apps.get_model("training", name).objects
    played = model("Round").get()
    return {"wargames": sorted(model("Wargame").values_list("id", flat=True)),
            "posture": [model("Posture").get().wargame_id, model("Posture").get().waf_files],
            "problem": model("Problem").get().wargame_id, "allocation": model("Allocation").get().wargame_id,
            "record": model("RoundRecord").get().wargame_id, "snapshot": played.snapshot,
            "rule_set": model("RuleSet").get().files, "rule_test": model("RuleTest").get().files}

call_command("migrate", "training", "0017_wargame_numbers", verbosity=0)
after = stored([("training", "0017_wargame_numbers")])
call_command("migrate", "training", BEFORE[0][1], verbosity=0)
print(json.dumps({"after": after, "back": stored(BEFORE)}))
"""

HTTP = "/etc/nginx/defence/http.conf"
SERVER = "/etc/nginx/defence/server.conf"
OWN = "/etc/nginx/defence/" + "board.conf"
FORMER = "board." + "fsl.aps.or.kr"
ZONE = "limit_req_zone $binary_remote_addr zone=one:1m rate=60r/m;\n"


def test_the_board_s_rows_rounds_and_rule_files_move_to_w1_and_back(tmp_path):
    environ = {key: value for key, value in os.environ.items() if not key.startswith("CR_DB_")}
    store = {**environ, "DJANGO_DB_PATH": str(tmp_path / "store.sqlite3"), "DJANGO_SETTINGS_MODULE": "cr.settings"}

    done = subprocess.run([sys.executable, "-c", STORED_BEFORE_THE_NUMBERS], cwd=PLATFORM, env=store,
                          capture_output=True, text=True, timeout=240)

    assert done.returncode == 0, done.stderr[-2000:]
    said = json.loads(done.stdout.splitlines()[-1])
    after, back = said["after"], said["back"]
    moved = {HTTP: ZONE, SERVER: "deny 203.0.113.9;\n"}
    assert after["wargames"] == ["w1"]
    assert after["posture"] == ["w1", moved], "the board's own file is server.conf and corp's, never live there, goes"
    assert after["problem"] == after["allocation"] == after["record"] == "w1"
    assert after["rule_set"] == after["rule_test"] == moved
    assert after["snapshot"]["wargame"] == {"id": "w1", "app": "board", "hosts": [FORMER],
                                            "public_url": f"http://{FORMER}"}, "what the round carried stays"
    assert after["snapshot"]["start_posture"]["waf_files"] == after["snapshot"]["round"]["posture"]["waf_files"] == moved
    assert back["wargames"] == ["board"] and back["problem"] == back["allocation"] == back["record"] == "board"
    assert back["posture"] == ["board", {HTTP: ZONE, OWN: "deny 203.0.113.9;\n"}]
    assert back["snapshot"]["wargame"] == {"id": "board", "hosts": [FORMER], "public_url": f"http://{FORMER}"}
