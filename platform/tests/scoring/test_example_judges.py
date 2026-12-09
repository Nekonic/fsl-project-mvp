import json
import subprocess
import sys
from datetime import timedelta
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest

from scoring import effect
from tests.scoring.targets import CORP_STATE, FIXTURES, ROGUE_ADMIN_AT

REPO = Path(__file__).resolve().parents[3]
CHECK = REPO / "wargames" / "w2" / "image" / "range" / "check"
RESET = REPO / "wargames" / "w1" / "image" / "range" / "reset"
EFFECT_TIERS = {"tiers": [{"key": name, "name": name, "effect": name}
                          for name in ("rogue_admin", "option_flip", "content_write")]}
BINLOGS = ("corp-rogue-admin.binlog", "corp-option-flip.binlog", "corp-content-write.binlog")


def loaded(path: Path):
    loader = SourceFileLoader(path.parent.parent.parent.name + "_" + path.name, str(path))
    module = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def check():
    return loaded(CHECK)


def effect_losses(text: str, baseline: dict, since=None) -> list[tuple[str, object]]:
    return [(tier["effect"], at) for tier, at in
            effect.credited(EFFECT_TIERS, baseline, effect.parse_binlog(text, since))]


def check_losses(check, text: str, baseline: dict, since=None) -> list[tuple[str, object]]:
    return [(one.objective, one.at) for one in check.credited(baseline, check.parse_binlog(text, since))]


@pytest.mark.parametrize("binlog", BINLOGS)
@pytest.mark.parametrize("options", [{}, {"users_can_register": "0", "default_role": "subscriber"},
                                     {"users_can_register": "1", "default_role": "administrator"}])
def test_the_w2_check_finds_each_change_at_the_microsecond_effect_py_finds_it(check, binlog, options):
    text = (FIXTURES / binlog).read_text()
    baseline = {"admins": [1], "options": options, "posts": [1]}

    found = check_losses(check, text, baseline)

    assert found == effect_losses(text, baseline)
    assert found or (binlog == "corp-option-flip.binlog" and options["users_can_register"] == "1")


def test_the_w2_check_drops_what_was_written_before_its_baseline_as_effect_py_does(check):
    text = (FIXTURES / "corp-option-flip.binlog").read_text()
    baseline = {"admins": [1], "options": {}, "posts": [1]}
    since = max(change.at for change in effect.parse_binlog(text)) - timedelta(microseconds=1)

    assert check_losses(check, text, baseline, since) == effect_losses(text, baseline, since)


def test_the_w2_check_reads_the_binary_log_with_the_command_effect_py_runs(check):
    assert check.binlog_command(ROGUE_ADMIN_AT) == effect.binlog_command(ROGUE_ADMIN_AT)
    assert check.ADMIN_IDS == effect.ADMIN_IDS and check.WATCHED_OPTIONS == effect.WATCHED_OPTIONS
    assert check.PUBLISHED_POSTS == effect.PUBLISHED_POSTS and check.MYSQL == effect.MYSQL


def corp_db(binlog: str):
    sent = []

    def run(argv, exit_ignored=False):
        sent.append(argv)
        said = " ".join(argv)
        if "mysqlbinlog" in said:
            return binlog
        return next(rows for table, rows in CORP_STATE.items() if table in said)
    return run, sent


def test_the_w2_check_keeps_its_first_baseline_and_prints_each_objective_once_at_its_first_time(check, tmp_path):
    text = "".join((FIXTURES / name).read_text() for name in BINLOGS)
    state = tmp_path / "range" / "corp-baseline.json"
    started = ROGUE_ADMIN_AT - timedelta(minutes=5)
    run, _ = corp_db("")
    assert json.loads(check.printed(check.lost(run, state, started))) == {"lost": []}

    run, sent = corp_db(text)
    printed = json.loads(check.printed(check.lost(run, state, started + timedelta(hours=3))))

    changes = effect.parse_binlog(text, started)
    expected = {}
    for tier, at in effect.credited(EFFECT_TIERS, {"admins": [1], "options": {
            "users_can_register": "0", "default_role": "subscriber"}, "posts": [1]}, changes):
        expected[tier["effect"]] = min(at, expected.get(tier["effect"], at))
    assert {entry["objective"]: entry["at"] for entry in printed["lost"]} == {
        name: at.isoformat() for name, at in expected.items()}
    assert ROGUE_ADMIN_AT.isoformat() == dict((entry["objective"], entry["at"]) for entry in printed["lost"])[
        "rogue_admin"]
    assert all(entry["evidence"] for entry in printed["lost"])
    assert ["sh", "-c", effect.binlog_command(started)] in sent
    assert json.loads(state.read_text())["since"] == started.isoformat()


BINLOG_DOCKER = """#!/bin/sh
printf '# End of log file\\n'
exit 1
"""


def test_the_w2_check_reads_the_binary_log_that_mysqlbinlog_printed_before_it_stopped_at_binlog_index(
        check, tmp_path, monkeypatch):
    docker = tmp_path / "docker"
    docker.write_text(BINLOG_DOCKER)
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")

    assert check.inside(["sh", "-c", "mysqlbinlog"], exit_ignored=True) == "# End of log file\n"
    with pytest.raises(check.Unreadable):
        check.inside(["sh", "-c", "mysqlbinlog"])


DOCKER = """#!{python}
import json, os, sys
log = os.path.join(os.path.dirname(__file__), "calls.jsonl")
given = sys.stdin.read() if "-i" in sys.argv else ""
with open(log, "a") as out:
    out.write(json.dumps({{"argv": sys.argv[1:], "stdin": given}}) + "\\n")
if "mysql" in sys.argv:
    sys.stdout.write("admin\\tpbkdf2_sha256$1$a$x\\njiwoo\\tpbkdf2_sha256$1$b$y\\nminseo\\tpbkdf2_sha256$1$c$z\\n")
sys.exit(int(os.environ.get("DOCKER_EXIT", "0")) if "mysql" in sys.argv else 0)
"""


def stub_docker(folder: Path) -> Path:
    docker = folder / "docker"
    docker.write_text(DOCKER.format(python=sys.executable))
    docker.chmod(0o755)
    return folder / "calls.jsonl"


def reset_run(folder: Path, **extra) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(RESET)], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          env={"PATH": f"{folder}:/usr/bin:/bin", **extra}, timeout=60)


def test_the_w1_reset_keeps_the_customers_seed_passwords_and_prints_every_account_s_hash(tmp_path):
    calls = stub_docker(tmp_path)

    ran = reset_run(tmp_path)

    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout) == {"values": {"admin": "pbkdf2_sha256$1$a$x", "jiwoo": "pbkdf2_sha256$1$b$y",
                                                 "minseo": "pbkdf2_sha256$1$c$z"}}
    made = [json.loads(line) for line in calls.read_text().splitlines()]
    assert made[0]["argv"] == ["exec", "-i", "board", "python", "manage.py", "set_passwords"]
    assert json.loads(made[0]["stdin"]) == {"jiwoo": "jiwoo1234", "minseo": "minseo1234"}
    assert made[1]["argv"][:4] == ["exec", "-e", "MYSQL_PWD=board", "board-db"]


def test_the_w1_reset_keeps_the_seed_passwords_of_the_accounts_the_customers_sign_in_with():
    traffic = (REPO / "wargames" / "w1" / "traffic.yaml").read_text()
    seed = (REPO / "apps" / "board" / "posts" / "management" / "commands" / "seed.py").read_text()
    kept = loaded(RESET).CUSTOMERS

    assert f"accounts: [{', '.join(kept)}]" in traffic
    assert all(f'("{name}", "{password}", False)' in seed for name, password in kept.items())


def test_the_w1_reset_fails_without_printing_values_when_the_database_cannot_be_read(tmp_path):
    stub_docker(tmp_path)

    ran = reset_run(tmp_path, DOCKER_EXIT="1")

    assert ran.returncode != 0 and ran.stdout == ""


def test_the_example_judge_files_are_executable_scripts():
    for path in (RESET, CHECK, REPO / "wargames" / "w2" / "image" / "boot" / "corp-warm-up"):
        assert path.stat().st_mode & 0o111 and path.read_text().startswith("#!/usr/bin/python3\n")
