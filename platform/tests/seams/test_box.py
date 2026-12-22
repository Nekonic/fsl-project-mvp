import os
import pathlib
import re
import subprocess
import time
from datetime import datetime, timezone

import pytest

from cr.config import BoxConfig
from cr.errors import NotFound
from sandbox import attacker as box
from sandbox.runner import Node, Ran, Segment, Shape
from testing.fakes import FakeRunner, ip_stubbed

ROOT = pathlib.Path(__file__).resolve().parents[3]
FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "fixtures"
CONFIG = BoxConfig(attacker="cr-kali", proxy="cr-kali", way_in="cr-edge", default_origin="ru")
MGMT = Segment(id="mgmt", name="Management", subnet="172.29.0.0/24", nodes=(Node("cr-waf", "172.29.0.12"),))
SHAPE = Shape(sensors=(), segments=(
    MGMT,
    Segment(id="hk", name="Internet", origin="Hong Kong", subnet="103.152.220.0/24", network="cr-internet",
            gateway="103.152.220.1", nodes=(Node("cr-edge", "103.152.220.1"), Node("cr-kali", "103.152.220.10"))),
    Segment(id="ru", name="Internet", origin="Russia", subnet="5.188.10.0/24", network="cr-internet",
            gateway="5.188.10.1", nodes=(Node("cr-edge", "5.188.10.1"), Node("cr-kali", "5.188.10.10")))))


def test_an_attack_leaves_from_an_origin_the_box_stands_on_or_the_declared_default():
    assert [(one["id"], one["source_ip"], one["address"], one["default"]) for one in box.origins(SHAPE, CONFIG)] == [
        ("hk", "103.152.220.10", "103.152.220.1", False), ("ru", "5.188.10.10", "5.188.10.1", True)]
    assert [box.find(SHAPE, asked, CONFIG)["id"] for asked in (None, "hk")] == ["ru", "hk"]
    with pytest.raises(NotFound, check=lambda refused: refused.code == "unknown_origin"):
        box.find(SHAPE, "zz", CONFIG)
    with pytest.raises(box.AttackerUnavailable):
        box.origins(Shape(segments=(MGMT,), sensors=()), CONFIG)


def test_wearing_an_origin_makes_it_the_source_kali_s_own_packets_leave_from():
    kali = FakeRunner()

    box.wear_origin(box.find(SHAPE, "hk", CONFIG), kali)

    [sent] = kali.sent
    assert sent.argv[:3] == ["sudo", "sh", "-c"] and sent.argv[4:] == ["wear-origin", "103.152.220.10"]
    assert sent.argv[3].index('/usr/local/sbin/set-origin "$1"') < sent.argv[3].index("ip route replace")
    with pytest.raises(box.AttackerUnavailable):
        box.wear_origin(box.find(SHAPE, "hk", CONFIG), FakeRunner().answer("set-origin", "no", 1))


@pytest.mark.parametrize("failing, held", [
    ("addr del 9.9.9.9/32 dev ens3", True), ("addr replace 103.152.220.201/32 dev ens3", False)])
def test_holding_the_round_s_origins_fails_only_when_one_of_them_could_not_be_added(tmp_path, failing, held):
    (tmp_path / "slot.env").write_text("INTERNET_ADDRESS=5.188.10.10\n")
    kali = ip_stubbed(tmp_path, failing=[failing], slot_env=tmp_path / "slot.env", listed=[
        f"2: ens3    inet {address} brd 5.188.10.255 scope global ens3" for address in ("5.188.10.10/24", "9.9.9.9/32")])

    if held:
        box.hold_origins(kali, ["103.152.220.201", "5.188.10.77"])
    else:
        with pytest.raises(box.AttackerUnavailable, match="Cannot assign requested address"):
            box.hold_origins(kali, ["103.152.220.201", "5.188.10.77"])


def test_an_attack_is_launched_on_the_one_image_the_launcher_takes():
    asked = []

    box.launch_with(lambda *given, **named: asked.append((given, named)), CONFIG)(["id"], timeout=5)

    assert asked == [((CONFIG.tool_image, ["id"]), {"timeout": 5})]


AT = 1795000000
SHELL = 100


class Audit:
    def __init__(self, session="3"):
        self.lines, self.serial, self.second, self.session = [], 0, 0, session

    def syscall(self, pid, exe, key, number=59, ppid=SHELL, comm="", **fields):
        self.serial += 1
        given = {"exit": 0, "a0": 0, "a1": 0, **fields}
        self.lines.append(
            f"type=SYSCALL msg=audit({AT + self.second}.123:{self.serial}): arch=c000003e syscall={number} success=yes "
            f"exit={given['exit']} a0={given['a0']:x} a1={given['a1']:x} ppid={ppid} pid={pid} auid=1000 uid=1000 "
            f'ses={self.session} comm="{comm or pathlib.PurePosixPath(exe).name}" exe="{exe}" key="{key}"')
        return self

    def execve(self, *arguments):
        shown = " ".join(f"a{index}={argument}" for index, argument in enumerate(arguments))
        self.lines.append(f"type=EXECVE msg=audit({AT + self.second}.123:{self.serial}): argc={len(arguments)} {shown}")
        return self

    def cut(self, count):
        self.lines[-1] = re.sub(r"argc=\d+", f"argc={count}", self.lines[-1])
        return self

    def mark(self, state, *line):
        self.second += state == "typed"
        return self.syscall(900 + self.serial, "/usr/bin/dash", "mark").execve(
            '"/bin/sh"', '"/usr/local/libexec/command-mark"', f'"{state}"', f'"{SHELL}"', *line)

    def idle(self):
        return self.mark("idle")

    def typed(self, line=""):
        return self.mark("typed", *([hexed(f"\t {line}\n")] if line else []))

    def fork(self, child, parent=SHELL, group=None):
        self.syscall(parent, "/usr/bin/bash", "forks", 56, ppid=1, exit=child)
        return self if group is None else self.syscall(parent, "/usr/bin/bash", "groups", 109, ppid=1, a0=child, a1=group)

    def ran(self, pid, exe, *argv, ppid=SHELL, comm=""):
        return self.syscall(pid, exe, "commands", ppid=ppid, comm=comm).execve(
            *(f'"{one}"' if one.isprintable() and " " not in one else hexed(one) for one in argv))


def hexed(text):
    return text.encode().hex().upper()


SQLMAP = ("/usr/bin/sqlmap", "sqlmap", "-u", "https://w1/?id=1")
GREP = ("/usr/bin/grep", "grep", "--color=auto", "-i", "dump")
SESSIONS = {
    "a pipeline whose first program starts before the shell forks the next": (
        Audit().idle().typed().fork(101, group=101).ran(101, "/usr/bin/clear", "clear").fork(102, group=102)
        .fork(103, group=102).ran(103, *GREP).fork(104, group=102).ran(102, "/usr/bin/curl", "curl", "-s", "https://w1/")
        .ran(104, "/usr/bin/head", "head", "-30").fork(105, group=105).ran(105, "/usr/bin/id", "id").idle(),
        ["clear; curl -s https://w1/ | grep --color=auto -i dump | head -30; id"]),
    "a line is shown as typed, not as its alias expanded": (
        Audit().idle().typed("sqlmap -u 'https://w1/?id=1' 2>&1 | grep -i dump").fork(101, group=101)
        .fork(102, group=101).ran(101, *SQLMAP).ran(102, *GREP),
        ["sqlmap -u 'https://w1/?id=1' 2>&1 | grep -i dump"]),
    "a list still running shows only what has started": (
        Audit().idle().typed("sleep 30; id").fork(101).ran(101, "/usr/bin/sleep", "sleep", "30"), ["sleep 30"]),
    "a background job in a subshell, and what the tool itself spawns": (
        Audit().idle().typed().fork(101).fork(102, 101).fork(103).ran(103, "/usr/bin/date", "date")
        .ran(102, *SQLMAP, ppid=101).fork(104, 102).ran(104, "/sbin/ldconfig", "/sbin/ldconfig", "-p", ppid=102)
        .fork(105, 102).ran(105, "/usr/bin/dash", "sh", "-c", "stty size", ppid=102).fork(106, 105)
        .ran(106, "/usr/bin/stty", "stty", "size", ppid=105).idle(),
        ["sqlmap -u 'https://w1/?id=1'; date"]),
    "a launcher's own program and a system script's helpers": (
        Audit().idle().typed().fork(101).ran(101, "/usr/bin/sudo", "sudo", "nmap", "x")
        .ran(102, "/usr/bin/nmap", "/usr/bin/env", "sh", "/usr/bin/nmap", "x", ppid=101)
        .ran(102, "/usr/bin/dash", "sh", "/usr/bin/nmap", "x", ppid=101).fork(103, 102)
        .ran(103, "/usr/bin/id", "id", "-u", ppid=102).ran(102, "/usr/lib/nmap/nmap", "/usr/lib/nmap/nmap", "x", ppid=101)
        .idle(), ["sudo nmap x"]),
    "a learner's own script": (
        Audit().idle().typed().fork(101).ran(101, "/usr/bin/dash", "sh", "/home/kali/scan.sh")
        .ran(102, "/usr/bin/nmap", "nmap", "w1", ppid=101).idle(), ["sh /home/kali/scan.sh", "nmap w1"]),
    "a login shell's start-up, its arguments lost or not": (
        Audit().ran(SHELL, "/usr/bin/bash", "-bash", ppid=99).fork(101).ran(101, "/usr/bin/id").cut(2)
        .fork(102).ran(102, "/usr/bin/locale", "locale").fork(103).ran(103, "/usr/bin/nmap", "nmap", "w1").idle().typed()
        .fork(104).ran(104, "/usr/bin/id", "id", "-u").idle(), ["nmap w1", "id -u"]),
    "the shell's own handler for a command it did not find": (
        Audit().idle().typed().fork(101).ran(101, "/usr/bin/python3.13", "/usr/bin/python3", "/usr/lib/command-not-found",
                                             "--", "q", comm="command-not-fou").idle(), []),
}


@pytest.mark.parametrize("audit, shown", SESSIONS.values(), ids=SESSIONS)
def test_the_commands_of_a_terminal_are_the_lines_the_learner_typed(audit, shown):
    assert [one.text for one in box.shipped(audit.lines).commands] == shown


def test_a_real_terminal_session_shows_every_program_typed_and_tells_of_the_shells_that_do_not_record():
    shipped = box.shipped((FIXTURES / "kali-terminal-audit.log").read_text().splitlines())

    assert [(one.session, one.text) for one in shipped.commands] == [
        ("35", "uname -r"), ("35", "ls --color=auto | head -1"), ("35", "bash -c 'id -u; whoami'"),
        ("35", "id -u"), ("35", "whoami"), ("35", "sleep 1"), ("35", "sudo -i"), ("35", "id -u"),
        ("35", "sudo su"), ("35", "whoami"), ("35", "zsh -f"), ("35", "hostname"), ("35", "env -i bash --norc"),
        ("35", "date +%Y"), ("35", "uname -m"), ("35", "sh"), ("35", "uname -s"),
        ("37", "nmap --version"), ("37", "uname -m"),
        ("39", "bash -c 'nmap --version | head -1; uname -n'"), ("39", "nmap --version"),
        ("39", "head -1"), ("39", "uname -n")]
    told = {one.text: one.at for one in shipped.commands if one.session == "35"}
    assert [(one.session, one.since) for one in shipped.unmarked] == [
        ("35", told["zsh -f"]), ("35", datetime.fromtimestamp(1796066166.116, timezone.utc)), ("35", told["sh"]),
        ("39", shipped.commands[19].at)]


def test_the_programs_of_one_line_carry_that_line_so_a_record_joins_them():
    looped = 'for i in 1 2; do curl -s "https://w1/?q=$i"; done'
    audit = (Audit().idle().typed().fork(101).ran(101, "/usr/bin/bash", "bash", "-c", looped)
             .fork(102, 101).ran(102, "/usr/bin/curl", "curl", "-s", "https://w1/?q=1", ppid=101)
             .fork(103, 101).ran(103, "/usr/bin/curl", "curl", "-s", "https://w1/?q=2", ppid=101).idle()
             .typed().fork(104).ran(104, "/usr/bin/bash", "bash", "-c", "curl -s https://w1/login/")
             .ran(104, "/usr/bin/curl", "curl", "-s", "https://w1/login/").idle()
             .typed("clear; id | tail").fork(105).ran(105, "/usr/bin/clear", "clear").fork(106, group=106)
             .fork(107, group=106).ran(106, "/usr/bin/id", "id").ran(107, "/usr/bin/tail", "tail"))

    commands = box.shipped(audit.lines).commands

    assert [one.text for one in commands] == [
        f"bash -c '{looped}'", "curl -s 'https://w1/?q=1'", "curl -s 'https://w1/?q=2'",
        "bash -c 'curl -s https://w1/login/'", "curl -s https://w1/login/", "clear", "id", "tail"]
    lines = [one.line for one in commands]
    assert lines == [lines[0]] * 3 + [lines[3]] * 2 + [lines[5]] * 3 and "" not in lines and len(set(lines)) == 3
    assert {one.whole for one in commands[:3]} == {f"bash -c '{looped}'"}
    assert {(one.typed, one.whole) for one in commands[5:]} == {("clear; id | tail", "clear; id | tail")}


def test_a_session_that_never_marks_is_recorded_in_full_and_told_once_and_the_user_manager_s_is_not_the_learner_s():
    learner, managed = Audit(session="7"), Audit(session="8")
    learner.ran(200, "/usr/bin/bash", "bash", "-c", "nmap w1", ppid=199).ran(200, "/usr/bin/nmap", "nmap", "w1", ppid=199)
    managed.serial, managed.second = 10, 1
    managed.ran(300, "/usr/lib/systemd/systemd", "/usr/lib/systemd/systemd", "--user", ppid=1).ran(
        301, "/usr/bin/dbus-daemon", "/usr/bin/dbus-daemon", "--session", ppid=300)
    learner.serial, learner.second = 20, 4
    learner.ran(201, "/usr/bin/uname", "uname", "-a", ppid=199)

    shipped = box.shipped(learner.lines + managed.lines)

    assert [(one.session, one.text) for one in shipped.commands] == [
        ("7", "bash -c 'nmap w1'"), ("7", "nmap w1"), ("7", "uname -a")]
    first, last = shipped.commands[0].at, shipped.commands[2].at
    assert shipped.unmarked == (box.Unmarked(session="7", since=first),)
    assert box.unmarked_within(shipped, last, None) == [box.Unmarked(session="7", since=last)]
    assert box.unmarked_within(shipped, last + box.HEARTBEAT_EVERY, None) == []
    assert box.unmarked_within(shipped, first - box.HEARTBEAT_EVERY, first - box.HEARTBEAT_EVERY / 2) == []


def test_a_record_cut_in_pieces_or_repeating_a_serial_after_a_reboot_is_read_whole():
    before, after = Audit(), Audit()
    before.serial = 400
    before.ran(400, "/usr/bin/echo", "echo").cut(2).lines[-1] += (
        f" a1_len=6 a1[0]={hexed('abc')} a1[1]={hexed('def')}" + '\x1dARCH=x86_64 AUID="kali"')
    before.ran(401, "/usr/bin/id", "id").ran(402, "/usr/bin/id", "id", "-u")
    after.second = 60
    after.ran(400, "/usr/bin/ls", "ls", "-la")

    assert [one.text for one in box.shipped(before.lines + after.lines).commands] == ["echo abcdef", "id", "id -u", "ls -la"]


def test_a_silence_longer_than_three_heartbeats_is_a_stop_in_the_record():
    audit = Audit()
    for audit.second in (30, 60, 200, 230):
        audit.syscall(500, "/usr/local/libexec/command-heartbeat", "heartbeat").execve('"command-heartbeat"')
    start = datetime.fromtimestamp(AT, timezone.utc)
    shipped = box.shipped(audit.lines)

    def at(second):
        return datetime.fromtimestamp(AT + second + 0.123, timezone.utc)

    assert shipped.commands == ()
    assert box.stops(shipped.heartbeats, start, at(240), closed=False) == [box.Stop(since=at(60), until=at(200))]
    assert box.stops(shipped.heartbeats, start, at(400), closed=True) == [
        box.Stop(since=at(60), until=at(200)), box.Stop(since=at(230), until=None)]
    assert box.stops((), start, start + box.STOPPED_AFTER * 2, closed=True) == [box.Stop(since=start, until=None)]


@pytest.fixture
def kali(tmp_path, monkeypatch):
    monkeypatch.setattr(box, "RUNS", str(tmp_path / "runs"))
    told = tmp_path / "bin"
    told.mkdir()
    (told / "logger").write_text(f'#!/bin/sh\ncat {tmp_path}/runs/*/exit > /dev/null && echo "$*" >> {tmp_path}/told\n')
    (told / "logger").chmod(0o755)

    def run(argv, stdin=None, timeout=60.0):
        done = subprocess.run(["dash", *argv[2:]], input=stdin, capture_output=True, timeout=timeout,
                              env={**os.environ, "PATH": f"{told}:{os.environ['PATH']}"})
        return Ran(exit_code=done.returncode, output=done.stdout.decode(errors="replace"), stdout=done.stdout)

    return run


def until(true):
    deadline = time.monotonic() + 10
    while not true():
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_a_run_is_read_beside_another_by_its_own_number_and_tells_the_platform_once_its_exit_code_is_written(
        kali, tmp_path):
    box.start_run(kali, 12, ["sh", "-c", "echo 'PORT 80 open'; exit 3"])
    until(lambda: (tmp_path / "told").exists())
    box.start_run(kali, 13, ["sh", "-c", "echo $$; exec sleep 60"])
    until(lambda: box.run_output(kali, 13).output)

    assert box.run_output(kali, 12) == box.RunOutput(output="PORT 80 open\n", offset=13, done=True, exit_code=3)
    assert box.run_output(kali, 12, offset=8).output == "open\n"
    assert (tmp_path / "told").read_text() == "-t cr_notice run-exited 12\n"
    going = box.run_output(kali, 13)
    assert (going.done, going.exit_code) == (False, None)

    box.stop_run(kali, 13)

    status = pathlib.Path(f"/proc/{int(going.output)}/status")
    until(lambda: not status.exists() or "State:\tZ" in status.read_text())
    assert box.run_output(kali, 13).exit_code == 143
    with pytest.raises(NotFound, check=lambda missing: missing.code == "unknown_run"):
        box.run_output(kali, 14)


@pytest.mark.parametrize("limit", [8, 10, box.OUTPUT_LIMIT])
def test_output_read_page_by_page_is_the_file_and_half_a_character_waits_for_its_other_half(kali, tmp_path, limit):
    written = b"head \xff\xfe binary " + "게시판".encode() + b" tail-of-output\n" + "판".encode()[:2]
    folder = tmp_path / "runs" / "12"
    folder.mkdir(parents=True)
    (folder / "output").write_bytes(written)

    def pages():
        read, offset = "", 0
        while (page := box.run_output(kali, 12, offset=offset, limit=limit)).offset > offset:
            read, offset = read + page.output, page.offset
        return read, offset

    assert pages() == (written[:-2].decode(errors="replace"), len(written) - 2)
    (folder / "exit").write_text("0\n")
    assert pages() == (written.decode(errors="replace"), len(written))


def test_the_terminal_s_prompt_ends_in_a_dollar_and_a_space_which_opening_it_waits_for():
    shell = subprocess.run(
        ["bash", "--noprofile", "--norc", "-ic", 'source "$1"; printf "%s" "$PS1"', "bash",
         str(ROOT / "deploy/roles/kali/bashrc")],
        capture_output=True, text=True, timeout=30, env={**os.environ, "TERM": "xterm-256color"})

    assert re.sub(r"\\\[.*?\\\]", "", shell.stdout).endswith("\\$ ")
