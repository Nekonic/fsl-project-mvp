import json
import shutil
import subprocess
import sys
from pathlib import Path

ROUNDS = {"first": ["jiwoo", "minseo"], "second": ["jiwoo"]}
PLAYED = """import io, json, os, shutil, sys
import django
from django.conf import settings
from board import settings as board
settings.configure(**{**{name: getattr(board, name) for name in dir(board) if name.isupper()},
                      "DATABASES": {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "live.sqlite3",
                                                "OPTIONS": {"init_command": "PRAGMA synchronous=OFF"}}},
                      "PASSWORD_HASHERS": ["django.contrib.auth.hashers.MD5PasswordHasher"]})
django.setup()
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection

def accounts():
    words = ["", "password", "first-secret", "second-secret"]
    return {user.username: [user.password, [word for word in [user.username, user.username + "1234", *words]
                                            if user.check_password(word)]] for user in User.objects.all()}

call_command("migrate", "--noinput", stdout=io.StringIO())
call_command("seed", stdout=io.StringIO())
held = {"built": accounts()}
connection.close()
shutil.copyfile("live.sqlite3", "pristine.sqlite3")
for name, named in json.loads(sys.argv[1]).items():
    connection.close()
    shutil.copyfile("pristine.sqlite3", "live.sqlite3")
    sys.stdin = io.StringIO(json.dumps({account: name + "-secret" for account in named}))
    call_command("set_passwords", stdout=io.StringIO())
    held[name] = accounts()
print(json.dumps(held))
"""


def test_each_round_of_the_board_gives_its_accounts_that_round_s_passwords_and_hashes_no_other_round_had(tmp_path):
    app = tmp_path / "app"
    shutil.copytree(Path(__file__).resolve().parents[2] / "apps/board", app)

    ran = subprocess.run([sys.executable, "-c", PLAYED, json.dumps(ROUNDS)], cwd=app, capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin"}, timeout=120)

    assert ran.returncode == 0, ran.stderr
    rounds = json.loads(ran.stdout)
    assert {name: {account: words for account, (_, words) in held.items()} for name, held in rounds.items()} == {
        "built": {"admin": ["admin1234"], "jiwoo": ["jiwoo1234"], "minseo": ["minseo1234"]},
        "first": {"admin": [], "jiwoo": ["first-secret"], "minseo": ["first-secret"]},
        "second": {"admin": [], "jiwoo": ["second-secret"], "minseo": []}}
    hashes = [digest for held in rounds.values() for digest, _ in held.values()]
    assert len(set(hashes)) == 9, "a hash stolen in one round would count as stolen in the next"
