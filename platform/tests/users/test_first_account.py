import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from django.contrib.auth.hashers import check_password

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def migrated_store(tmp_path_factory):
    store = tmp_path_factory.mktemp("store") / "fresh.sqlite3"
    subprocess.run([sys.executable, "manage.py", "migrate", "--noinput"], cwd=ROOT / "platform", check=True,
                   capture_output=True, env={**os.environ, "CR_DB_HOST": "", "DJANGO_DB_PATH": str(store)})
    return store


def test_a_migrated_store_holds_admin_as_active_staff_who_signs_in_with_123456(migrated_store):
    with sqlite3.connect(migrated_store) as opened:
        staff, active, encoded = opened.execute(
            "select is_staff, is_active, password from auth_user where username = 'admin'").fetchone()

    assert staff and active
    assert check_password("123456", encoded)


def test_a_fresh_store_gets_the_first_account_from_migrate_alone(migrated_store):
    with sqlite3.connect(migrated_store) as opened:
        assert opened.execute("select username, is_staff, is_active from auth_user").fetchall() == [("admin", 1, 1)]
