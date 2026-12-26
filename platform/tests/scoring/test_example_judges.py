import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

WARGAMES = Path(__file__).resolve().parents[3] / "wargames"
IMAGE = WARGAMES.parent / "deploy" / "image"
W1, W2 = (WARGAMES / name / "image" for name in ("w1", "w2"))
ITOA64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"

DOCKER = """#!/bin/sh
case "$*" in
  *SELECT*) printf 'admin\\thash-a\\njiwoo\\thash-j\\n'; exit "${DATABASE_EXIT:-0}" ;;
esac
"""
RAISED = '{"objective": "board_admin", "at": "2026-12-23T13:21:33.395200+00:00", "evidence": "mb_users: hyunwoo level 1 to 10"}'
MARIADB = f"""#!/bin/sh
given="$*$(cat)"
echo "$given" >> "$ASKED"
case "$given" in
  *judge.lost*JSON*|*JSON*judge.lost*) echo '{RAISED}' ;;
  *"SELECT user_login"*) printf 'hyunwoo\\njiwoo\\nwebadmin\\n' ;;
esac
exit "${{DATABASE_EXIT:-0}}"
"""


@pytest.fixture
def database(tmp_path, monkeypatch):
    for name, text in (("docker", DOCKER), ("mariadb", MARIADB), ("rsync", "#!/bin/sh\n")):
        (tmp_path / name).write_text(text)
        (tmp_path / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setenv("ASKED", str(tmp_path / "asked"))
    return tmp_path / "asked"


def judged(path):
    return subprocess.run([sys.executable, path], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)


def test_the_w1_reset_prints_every_account_s_hash(database):
    assert json.loads(judged(W1 / "range" / "reset").stdout) == {"values": {"admin": "hash-a", "jiwoo": "hash-j"}}


def test_the_w2_reset_restores_the_site_and_stores_the_hash_it_prints_for_every_member(database):
    values = json.loads(judged(W2 / "range" / "reset").stdout)["values"]
    asked = database.read_text()

    assert sorted(values) == ["hyunwoo", "jiwoo", "webadmin"] and len(set(values.values())) == 3
    assert asked.index("SOURCE /opt/range/first-state.sql; DELETE FROM judge.lost") < asked.index("UPDATE wp_users")
    for member, value in values.items():
        assert f"UPDATE wp_users SET user_pass='{value}' WHERE user_login='{member}'" in asked
        assert f"UPDATE mb_users SET passwd='{value}' WHERE user_id='{member}'" in asked


def test_the_w2_reset_writes_a_hash_wordpress_accepts(database):
    stored = json.loads(judged(W2 / "range" / "reset").stdout)["values"]["jiwoo"]
    salt, given = stored[4:12], b"jiwoo1234"
    digest = hashlib.md5(salt.encode() + given).digest()
    for _ in range(1 << ITOA64.index(stored[3])):
        digest = hashlib.md5(digest + given).digest()
    groups = [digest[at:at + 3] for at in range(0, 16, 3)]

    assert len(stored) == 34 and stored.startswith("$P$B")
    assert stored[12:] == "".join(ITOA64[int.from_bytes(one, "little") >> 6 * place & 63]
                                  for one in groups for place in range(len(one) + 1))


def test_the_w2_check_prints_what_the_database_s_triggers_wrote(database):
    assert json.loads(judged(W2 / "range" / "check").stdout) == {"lost": [json.loads(RAISED)]}


@pytest.mark.parametrize("judge", [W1 / "range" / "reset", W2 / "range" / "reset", W2 / "range" / "check"],
                         ids=lambda path: f"{path.parents[2].name} {path.name}")
def test_a_judge_file_prints_nothing_when_the_database_fails(database, monkeypatch, judge):
    monkeypatch.setenv("DATABASE_EXIT", "1")
    failed = judged(judge)

    assert failed.returncode == 1 and failed.stdout == ""


def test_the_w2_triggers_write_the_objectives_its_document_judges_by_a_change():
    document = json.loads((WARGAMES / "w2" / "wargame.json").read_text())["document"]
    written = set(re.findall(r"INSERT INTO judge\.lost VALUES \('(\w+)'", (W2 / "range" / "judge.sql").read_text()))

    assert written == {one["check"] for one in document["objectives"] if one["judge"] == "check"}


@pytest.mark.parametrize("unit, needs, command", [
    (IMAGE / "site.service", "docker.service", "docker compose up -d --pull never --no-build"),
    (IMAGE / "site-ready.service", "site.service", "curl -ksS --retry "),
    (W2 / "boot" / "site-ready.service", "mariadb.service php8.1-fpm.service nginx.service", "curl -fsS --retry "),
], ids=lambda given: given.name if isinstance(given, Path) else "")
def test_a_range_reports_ready_only_after_its_site_answers(unit, needs, command):
    said = unit.read_text()

    assert re.search(r"^Before=cloud-final\.service$", said, re.M) and re.search(r"^Type=oneshot$", said, re.M)
    assert re.search(rf"^After=.*{re.escape(needs)}", said, re.M) and command in said


def test_every_service_of_the_w1_site_answers_a_health_check():
    services = yaml.safe_load((W1 / "compose.yaml").read_text())["services"].values()

    assert all("healthcheck" in service for service in services)
