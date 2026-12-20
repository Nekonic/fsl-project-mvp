import json
import re
import subprocess
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest
import yaml

from tests.scoring.targets import W2_STATE, FIXTURES, ROGUE_ADMIN_AT

REPO = Path(__file__).resolve().parents[3]
CHECK = REPO / "wargames" / "w2" / "image" / "range" / "check"
RESET = REPO / "wargames" / "w1" / "image" / "range" / "reset"
BINLOGS = ("corp-rogue-admin.binlog", "corp-option-flip.binlog", "corp-content-write.binlog")
FLIPPED_AT = datetime(2026, 10, 4, 10, 27, 44, 344259, tzinfo=timezone.utc)
FLIPPED_AGAIN_AT = datetime(2026, 10, 4, 10, 27, 54, 859688, tzinfo=timezone.utc)
WRITTEN_AT = datetime(2026, 10, 4, 11, 9, 19, 654792, tzinfo=timezone.utc)
FOUND = {"corp-rogue-admin.binlog": [("rogue_admin", ROGUE_ADMIN_AT)],
         "corp-option-flip.binlog": [("option_flip", FLIPPED_AT), ("option_flip", FLIPPED_AGAIN_AT)],
         "corp-content-write.binlog": [("content_write", WRITTEN_AT)]}


def loaded(path: Path):
    loader = SourceFileLoader(path.parent.parent.parent.name + "_" + path.name, str(path))
    module = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def check():
    return loaded(CHECK)


def check_losses(check, text: str, baseline: dict, since=None) -> list[tuple[str, object]]:
    return [(one.objective, one.at) for one in check.credited(baseline, check.parse_binlog(text, since))]


@pytest.mark.parametrize("binlog", BINLOGS)
@pytest.mark.parametrize("options", [{}, {"users_can_register": "0", "default_role": "subscriber"},
                                     {"users_can_register": "1", "default_role": "administrator"}])
def test_the_w2_check_finds_each_change_at_the_microsecond_of_its_commit(check, binlog, options):
    text = (FIXTURES / binlog).read_text()
    baseline = {"admins": [1], "options": options, "posts": [1]}

    found = check_losses(check, text, baseline)

    unchanged = binlog == "corp-option-flip.binlog" and options.get("users_can_register") == "1"
    assert found == ([] if unchanged else FOUND[binlog])


def test_the_w2_check_drops_what_was_written_before_its_baseline(check):
    text = (FIXTURES / "corp-option-flip.binlog").read_text()
    baseline = {"admins": [1], "options": {}, "posts": [1]}

    assert check_losses(check, text, baseline, FLIPPED_AGAIN_AT - timedelta(microseconds=1)) == [
        ("option_flip", FLIPPED_AGAIN_AT)]


def test_the_w2_check_reads_the_binary_log_in_utc_from_a_minute_before_its_baseline(check):
    assert check.binlog_command(ROGUE_ADMIN_AT) == (
        "TZ=UTC mysqlbinlog --base64-output=DECODE-ROWS --verbose --start-datetime='2026-10-04 09:41:19' "
        "/var/lib/mysql/binlog.[0-9]*")


def w2_db(binlog: str):
    sent = []

    def run(argv):
        sent.append(argv)
        said = " ".join(argv)
        if "mysqlbinlog" in said:
            return binlog
        return next(rows for table, rows in W2_STATE.items() if table in said)
    return run, sent


def test_the_w2_check_keeps_its_first_baseline_and_prints_each_objective_once_at_its_first_time(check, tmp_path):
    text = "".join((FIXTURES / name).read_text() for name in BINLOGS)
    state = tmp_path / "range" / "corp-baseline.json"
    started = ROGUE_ADMIN_AT - timedelta(minutes=5)
    run, _ = w2_db("")
    assert json.loads(check.printed(check.lost(run, state, started))) == {"lost": []}

    run, sent = w2_db(text)
    printed = json.loads(check.printed(check.lost(run, state, started + timedelta(hours=3))))

    assert [(entry["objective"], entry["at"]) for entry in printed["lost"]] == [
        ("rogue_admin", ROGUE_ADMIN_AT.isoformat()), ("option_flip", FLIPPED_AT.isoformat()),
        ("content_write", WRITTEN_AT.isoformat())]
    assert all(entry["evidence"] for entry in printed["lost"])
    assert ["sh", "-c", check.binlog_command(started)] in sent
    assert json.loads(state.read_text())["since"] == started.isoformat()


BINLOG_DOCKER = """#!/bin/sh
printf '/*!50530 SET @@SESSION.PSEUDO_SLAVE_MODE=1*/;\\nDELIMITER /*!*/;\\n'
echo "mysqlbinlog: File '/var/lib/mysql/binlog.[0-9]*' not found (OS errno 2 - No such file or directory)" >&2
exit 1
"""


def test_the_w2_check_fails_when_mysqlbinlog_prints_its_header_and_exits_1(check, tmp_path, monkeypatch):
    docker = tmp_path / "docker"
    docker.write_text(BINLOG_DOCKER)
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    state = tmp_path / "corp-baseline.json"
    state.write_text(json.dumps({"since": ROGUE_ADMIN_AT.isoformat(), "admins": [1], "options": {}, "posts": [1]}))

    with pytest.raises(check.Unreadable, match="(?s)exited 1: .*not found"):
        check.lost(check.inside, state, ROGUE_ADMIN_AT)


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


def test_the_w1_reset_keeps_the_seed_password_of_every_account_it_names():
    seed = (REPO / "apps" / "board" / "posts" / "management" / "commands" / "seed.py").read_text()
    kept = loaded(RESET).CUSTOMERS

    assert kept == {"jiwoo": "jiwoo1234", "minseo": "minseo1234"}
    assert all(f'("{name}", "{password}", False)' in seed for name, password in kept.items())


def test_the_w1_reset_fails_without_printing_values_when_the_database_cannot_be_read(tmp_path):
    stub_docker(tmp_path)

    ran = reset_run(tmp_path, DOCKER_EXIT="1")

    assert ran.returncode != 0 and ran.stdout == ""


def test_the_example_judge_files_are_executable_scripts():
    for path in (RESET, CHECK, REPO / "wargames" / "w2" / "image" / "boot" / "corp-warm-up"):
        assert path.stat().st_mode & 0o111 and path.read_text().startswith("#!/usr/bin/python3\n")


WARM_UP = REPO / "wargames" / "w2" / "image" / "boot" / "corp-warm-up"
FORM_PAGE = '<form><input type="hidden" name="_wpnonce" value="0a1b2c3d4e" /></form>'


def warm_up_answering(monkeypatch, posted_status):
    warm_up = loaded(WARM_UP)
    posted = []

    def answered(request):
        if request.data is None:
            return 200, FORM_PAGE
        posted.append(dict(item.split("=", 1) for item in request.data.decode().split("&")))
        return posted_status, FORM_PAGE if posted_status == 200 else ""

    monkeypatch.setattr(warm_up, "answered", answered)
    monkeypatch.setattr(warm_up, "site_name", lambda: "w2.range.example")
    monkeypatch.setattr(warm_up.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(warm_up, "DEADLINE_SECONDS", 0.05)
    return warm_up, posted


def test_the_w2_warm_up_is_done_only_when_ultimate_member_redirects_after_creating_the_account(monkeypatch):
    warm_up, posted = warm_up_answering(monkeypatch, 302)

    warm_up.main()

    assert len(posted) == 1


def test_the_w2_warm_up_does_not_take_the_registration_form_shown_again_with_its_error_for_a_registration(
        monkeypatch):
    warm_up, posted = warm_up_answering(monkeypatch, 200)

    with pytest.raises(SystemExit):
        warm_up.main()

    assert posted


def test_every_password_the_w2_warm_up_registers_with_passes_ultimate_member_s_strong_password_rule(monkeypatch):
    warm_up, posted = warm_up_answering(monkeypatch, 302)
    for _ in range(300):
        warm_up.main()

    for form in posted:
        password = urllib.parse.unquote_plus(form["user_password-5"])
        assert 8 <= len(password) <= 30 and form["confirm_user_password-5"] == form["user_password-5"]
        assert re.search(r"[A-Z]", password) and re.search(r"[a-z]", password) and re.search(r"[0-9]", password)
        assert len(urllib.parse.unquote_plus(form["user_login-5"])) <= 24


def unit_of(path: Path) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for line in path.read_text().splitlines():
        key, equals, value = line.partition("=")
        if equals:
            found.setdefault(key.strip(), []).extend(value.split())
    return found


@pytest.mark.parametrize("wargame, unit, web, database", [
    ("w1", "board-up.service", "board", "board-db"),
    ("w2", "corp-up.service", "corp-wp", "corp-db"),
])
def test_the_example_image_starts_its_site_once_from_a_unit_that_ends_before_cloud_final(
        wargame, unit, web, database):
    image = REPO / "wargames" / wargame / "image"
    services = yaml.safe_load((image / "compose.yaml").read_text())["services"]
    declared = unit_of(image / "boot" / unit)

    assert not any("restart" in service for service in services.values())
    assert services[web]["depends_on"] == {database: {"condition": "service_healthy"}}
    assert all("healthcheck" in service for service in services.values())
    assert declared["Type"] == ["oneshot"]
    assert "docker.service" in declared["After"] and declared["Before"] == ["cloud-final.service"]
    assert declared["WantedBy"] == ["multi-user.target"]


def test_the_w2_image_starts_its_site_with_compose_waiting_for_health():
    declared = unit_of(REPO / "wargames" / "w2" / "image" / "boot" / "corp-up.service")

    assert declared["WorkingDirectory"] == ["/opt/corp"]
    assert declared["ExecStart"][:6] == ["/usr/bin/docker", "compose", "up", "-d", "--wait", "--wait-timeout"]


BOARD_UP = REPO / "wargames" / "w1" / "image" / "boot" / "board-up"
FAKE_DOCKER = """#!/bin/sh
echo "$*" >> "$CALLS"
if [ "$1" = inspect ]; then
  for last; do :; done
  states="$STATES/$last"
  head -n1 "$states"
  [ "$(wc -l < "$states")" -gt 1 ] && sed -i 1d "$states"
fi
exit 0
"""


def board_up_with(tmp_path: Path, states: dict[str, list[str]]):
    (tmp_path / "bin").mkdir()
    (tmp_path / "states").mkdir()
    docker = tmp_path / "bin" / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    for container, seen in states.items():
        (tmp_path / "states" / container).write_text("".join(f"{state}\n" for state in seen))
    calls = tmp_path / "calls"
    calls.touch()
    environment = {"PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin", "CALLS": str(calls),
                   "STATES": str(tmp_path / "states")}
    done = subprocess.run(["sh", str(BOARD_UP)], env=environment, capture_output=True, text=True, timeout=60)
    return done, [line.split()[0] + " " + line.split()[-1] for line in calls.read_text().splitlines()]


def test_the_w1_unit_starts_the_baked_containers_from_its_own_script_with_no_compose():
    declared = unit_of(REPO / "wargames" / "w1" / "image" / "boot" / "board-up.service")

    assert declared["ExecStart"] == ["/usr/local/sbin/board-up"]
    assert BOARD_UP.read_text().startswith("#!/bin/sh\n") and "compose" not in BOARD_UP.read_text()


def test_the_w1_board_starts_only_once_board_db_answers_healthy_and_the_unit_ends_when_the_board_does(tmp_path):
    done, calls = board_up_with(tmp_path, {"board-db": ["running starting", "running starting", "running healthy"],
                                           "board": ["running starting", "running healthy"]})

    assert done.returncode == 0, done.stderr
    assert calls == ["start board-db", "inspect board-db", "inspect board-db", "inspect board-db",
                     "start board", "inspect board", "inspect board"]


@pytest.mark.parametrize("state", ["exited ", "running unhealthy", "dead "])
def test_the_w1_unit_fails_without_starting_the_board_when_board_db_stops_or_turns_unhealthy(tmp_path, state):
    done, calls = board_up_with(tmp_path, {"board-db": ["running starting", state], "board": ["running healthy"]})

    assert done.returncode != 0
    assert "start board" not in calls and state.split()[0] in done.stderr


def test_the_w2_warm_up_runs_after_the_w2_site_is_started():
    declared = unit_of(REPO / "wargames" / "w2" / "image" / "boot" / "corp-warm-up.service")

    assert "corp-up.service" in declared["Requires"] and "corp-up.service" in declared["After"]
