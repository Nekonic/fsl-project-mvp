import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from django.contrib.auth.hashers import check_password

PLATFORM = Path(__file__).resolve().parents[2]


def test_migrate_alone_gives_a_new_store_its_first_account_admin_as_staff_with_123456(tmp_path):
    store = tmp_path / "fresh.sqlite3"
    subprocess.run([sys.executable, "manage.py", "migrate", "--noinput"], cwd=PLATFORM, check=True, capture_output=True,
                   env={**os.environ, "CR_DB_HOST": "", "DJANGO_DB_PATH": str(store)})

    with sqlite3.connect(store) as opened:
        [(username, staff, active, encoded)] = opened.execute("select username, is_staff, is_active, password from auth_user").fetchall()

    assert (username, staff, active) == ("admin", 1, 1) and check_password("123456", encoded)
