import os
import subprocess
import sys
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[2]

PLAYED_BEFORE_NAMES_WERE_KEPT = """
import django
django.setup()
from datetime import datetime, timezone
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

call_command("migrate", "training", "0011_botrun_intents", verbosity=0)
apps = MigrationExecutor(connection).loader.project_state([("training", "0011_botrun_intents")]).apps
now = datetime.now(timezone.utc)
users = apps.get_model("auth", "User").objects
attacker, defender = users.create(username="mina"), users.create(username="joon")
wargame = apps.get_model("training", "Wargame").objects.create(
    id="board", title="Board", image="board", public_url="http://board.range.fsl.aps.or.kr", objective_model="loot",
    case_file="board.yaml")
apps.get_model("training", "Problem").objects.create(wargame=wargame, side="both", title="One", author=defender)
allocation = apps.get_model("training", "Allocation").objects.create(wargame=wargame, purpose="round", slot=1,
                                                                     expires_at=now, closed=now, opened_by=defender)
found = apps.get_model("training", "Round").objects.create(allocation=allocation, matchup="pvp", phase="ended",
                                                           started=now, ended=now)
apps.get_model("training", "Player").objects.create(round=found, side="attack", client="human", user=attacker)
apps.get_model("training", "Player").objects.create(round=found, side="defence", client="human", user=defender)
apps.get_model("training", "RoundRecord").objects.create(round_number=found.pk, matchup="pvp", attack_user=attacker,
                                                         defence_user=defender)
call_command("migrate", verbosity=0)
from django.contrib.auth import get_user_model
from training.models import Player, Problem, RoundRecord
get_user_model().objects.filter(username__in=["mina", "joon"]).delete()
kept = RoundRecord.objects.get()
print(sorted(Player.objects.values_list("side", "username", "user_id")), Problem.objects.get().author_name,
      kept.attack_player, kept.defence_player)
"""


def test_the_migration_keeps_the_names_of_rounds_played_before_it_so_the_accounts_can_be_deleted(tmp_path):
    environ = {key: value for key, value in os.environ.items() if not key.startswith("CR_DB_")}
    store = {**environ, "DJANGO_DB_PATH": str(tmp_path / "store.sqlite3"), "DJANGO_SETTINGS_MODULE": "cr.settings"}

    done = subprocess.run([sys.executable, "-c", PLAYED_BEFORE_NAMES_WERE_KEPT], cwd=PLATFORM, env=store,
                          capture_output=True, text=True, timeout=240)

    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.split("\n")[-2] == "[('attack', 'mina', None), ('defence', 'joon', None)] joon mina joon"
