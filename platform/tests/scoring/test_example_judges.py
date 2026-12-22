import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest
import yaml

from tests.scoring.targets import FIXTURES

WARGAMES = Path(__file__).resolve().parents[3] / "wargames"
W1, W2 = (WARGAMES / name / "image" for name in ("w1", "w2"))
ROGUE_ADMIN = ("rogue_admin", datetime(2026, 10, 4, 9, 42, 19, 489622, tzinfo=timezone.utc))
FLIP = ("option_flip", datetime(2026, 10, 4, 10, 27, 44, 344259, tzinfo=timezone.utc))
FLIP_AGAIN = ("option_flip", datetime(2026, 10, 4, 10, 27, 54, 859688, tzinfo=timezone.utc))
WRITTEN = ("content_write", datetime(2026, 10, 4, 11, 9, 19, 654792, tzinfo=timezone.utc))
CLOSED = {"users_can_register": "0", "default_role": "subscriber"}
OPEN = {"users_can_register": "1", "default_role": "administrator"}


def loaded(path):
    loader = SourceFileLoader(path.name.replace("-", "_"), str(path))
    module = module_from_spec(spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def check():
    return loaded(W2 / "range" / "check")


def binlog(*names):
    return "".join((FIXTURES / f"corp-{name}.binlog").read_text() for name in names)


DATABASE = {"wp_usermeta": "1\n", "wp_options": "users_can_register\t0\ndefault_role\tsubscriber\n", "wp_posts": "2\n3\n"}


def database(written="", asked=None, **changed):
    def run(argv):
        if asked is not None:
            asked.append(argv)
        return written if "mysqlbinlog" in argv[-1] else next(said for table, said in {**DATABASE, **changed}.items() if table in argv[-1])
    return run


@pytest.fixture
def found(check, tmp_path):
    def lost(written, options=CLOSED, since=datetime(2026, 1, 1, tzinfo=timezone.utc)):
        state = tmp_path / "corp-baseline.json"
        state.write_text(json.dumps({"since": since.isoformat(), "admins": [1], "options": options, "posts": [1]}))
        printed = json.loads(check.printed(check.lost(database(written), state, since)))["lost"]
        assert all(one["evidence"] for one in printed)
        return [(one["objective"], datetime.fromisoformat(one["at"])) for one in printed]
    return lost


@pytest.mark.parametrize("names, options, lost", [
    pytest.param(["content-write", "option-flip", "rogue-admin", "option-flip"], CLOSED, [ROGUE_ADMIN, FLIP, WRITTEN],
                 id="each once, at the microsecond its first change was committed"),
    pytest.param(["option-flip"], {}, [FLIP], id="an option the site never had"),
    pytest.param(["option-flip"], {**OPEN, "default_role": "subscriber"}, [FLIP_AGAIN], id="the role alone"),
    pytest.param(["option-flip"], OPEN, [], id="options open from the start"),
    pytest.param(["approved-comment"], CLOSED, [], id="a comment on a post"),
])
def test_the_w2_check_reads_each_loss_out_of_the_database_s_log(found, names, options, lost):
    assert found(binlog(*names), options) == lost


@pytest.mark.parametrize("registration, lost", [("0", ["option_flip"]), ("", ["option_flip"]), ("1", []), ("2", [])])
def test_users_can_register_2_opens_registration_as_1_does(found, registration, lost):
    assert [key for key, _ in found(binlog("register-flip-2"), {**CLOSED, "users_can_register": registration})] == lost


def post(verb, number, status, kind="post", was=None, comments=0, excerpt=""):
    def image(state, count, text):
        cells = {1: number, 7: f"'{text}'", 8: f"'{state}'", 21: f"'{kind}'", 23: count}
        return "\n".join(f"###   @{n}={cells.get(n, 0)}" for n in range(1, 24))
    before = f"### WHERE\n{image(was or status, 0, '')}\n" if verb == "UPDATE" else ""
    return f"SET TIMESTAMP=1791112159/*!*/;\n### {verb} `wordpress`.`wp_posts`\n{before}### SET\n{image(status, comments, excerpt)}\n"


@pytest.mark.parametrize("written, lost", [
    (post("INSERT INTO", 42, "publish"), True), (post("INSERT INTO", 43, "draft"), True),
    (post("INSERT INTO", 40, "inherit", "revision"), False), (post("INSERT INTO", 41, "auto-draft"), False),
    (post("UPDATE", 1, "publish", excerpt="defaced"), True), (post("UPDATE", 1, "draft", was="publish"), True),
    (post("UPDATE", 1, "publish"), False), (post("UPDATE", 1, "publish", comments=2), False),
    (post("UPDATE", 9, "publish", excerpt="written in the round"), False),
])
def test_a_post_written_or_changed_is_a_loss_dated_by_its_statement_when_the_log_holds_no_commit_time(found, written, lost):
    assert found(written) == ([("content_write", datetime.fromtimestamp(1791112159, timezone.utc))] if lost else [])


def test_the_w2_check_compares_with_what_its_first_run_found_and_counts_nothing_older(check, tmp_path):
    state, asked = tmp_path / "range" / "corp-baseline.json", []
    started = FLIP[1] + timedelta(microseconds=1)
    warning = "mysql: [Warning] Using a password on the command line interface can be insecure.\n"

    assert check.lost(database(wp_usermeta=warning + "1\n"), state, started) == []
    later = check.lost(database(binlog("option-flip"), asked, wp_options="default_role\tadministrator\n"), state,
                       started + timedelta(hours=3))

    assert [(one.objective, one.at) for one in later] == [FLIP_AGAIN]
    [[_, _, command]] = asked
    assert command.startswith("TZ=UTC ") and "--start-datetime='2026-10-04 10:26:44'" in command


@pytest.mark.parametrize("table", ["wp_usermeta", "wp_posts"])
def test_the_w2_check_keeps_no_baseline_from_an_answer_it_cannot_read(check, tmp_path, table):
    state = tmp_path / "corp-baseline.json"

    with pytest.raises(check.Unreadable):
        check.lost(database(**{table: "some diagnostic\n1\n"}), state, FLIP[1])

    assert not state.exists()


DOCKER = """#!/bin/sh
case "$*" in
  *SELECT*) printf 'admin\\thash-a\\njiwoo\\thash-j\\n'; exit "${DOCKER_EXIT:-0}" ;;
  *mysqlbinlog*) echo 'DELIMITER /*!*/;'; echo 'binlog not found' >&2; exit 1 ;;
esac
"""


@pytest.fixture
def docker(tmp_path, monkeypatch):
    stub = tmp_path / "docker"
    stub.write_text(DOCKER)
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")


def test_the_w1_reset_prints_every_account_s_hash_and_nothing_when_the_database_fails(docker, monkeypatch):
    def reset():
        return subprocess.run([sys.executable, W1 / "range" / "reset"], capture_output=True, text=True, timeout=60)

    assert json.loads(reset().stdout) == {"values": {"admin": "hash-a", "jiwoo": "hash-j"}}
    monkeypatch.setenv("DOCKER_EXIT", "1")
    failed = reset()
    assert failed.returncode == 1 and failed.stdout == ""


def test_a_database_log_that_cannot_be_read_is_no_answer_of_the_w2_check(check, docker, tmp_path):
    state = tmp_path / "corp-baseline.json"
    state.write_text(json.dumps({"since": FLIP[1].isoformat()}))

    with pytest.raises(check.Unreadable, match="(?s)exited 1: .*not found"):
        check.lost(check.inside, state, FLIP[1])


@pytest.mark.parametrize("answered, done", [(302, True), (200, False)])
def test_the_w2_site_is_warm_only_once_a_registration_was_redirected_not_when_its_form_came_back(monkeypatch, answered, done):
    warm_up = loaded(W2 / "boot" / "corp-warm-up")
    form, posted = '<input type="hidden" name="_wpnonce" value="0a1b2c3d4e" />', []
    monkeypatch.setattr(warm_up, "answered", lambda request: (posted.append(request), (answered, form))[1] if request.data else (200, form))
    monkeypatch.setattr(warm_up.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(warm_up, "DEADLINE_SECONDS", 0.05)

    if done:
        warm_up.main()
        assert len(posted) == 1
    else:
        with pytest.raises(SystemExit):
            warm_up.main()


@pytest.mark.parametrize("unit, needs, command", [
    (W1 / "boot" / "board-up.service", "docker.service", "docker compose up -d --wait "),
    (W2 / "boot" / "corp-up.service", "docker.service", "docker compose up -d --wait "),
    (W2 / "boot" / "corp-warm-up.service", "corp-up.service", "corp-warm-up"),
], ids=lambda given: given.name if isinstance(given, Path) else "")
def test_a_range_reports_ready_only_after_its_site_answers_healthy(unit, needs, command):
    said = unit.read_text()
    services = yaml.safe_load((unit.parents[1] / "compose.yaml").read_text())["services"].values()

    assert re.search(r"^Before=cloud-final\.service$", said, re.M) and re.search(r"^Type=oneshot$", said, re.M)
    assert re.search(rf"^After=.*{re.escape(needs)}", said, re.M) and command in said
    assert all("healthcheck" in service for service in services)
