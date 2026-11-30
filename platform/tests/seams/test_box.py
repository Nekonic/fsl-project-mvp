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
from testing.fakes import FakeLauncher, FakeRunner

DEPLOY = pathlib.Path(__file__).resolve().parents[3] / "deploy"
KALI = "cr-kali"
EDGE = "cr-edge"
CONFIG = BoxConfig(attacker=KALI, proxy=KALI, way_in=EDGE, target_url="http://board.com", default_origin="ru")

RU = Segment(id="ru", name="Internet", origin="Russia", subnet="5.188.10.0/24", network="cr-internet",
             gateway="5.188.10.1", nodes=(Node(EDGE, "5.188.10.1"), Node(KALI, "5.188.10.10")))
HK = Segment(id="hk", name="Internet", origin="Hong Kong", subnet="103.152.220.0/24", network="cr-internet",
             gateway="103.152.220.1", nodes=(Node(EDGE, "103.152.220.1"), Node(KALI, "103.152.220.10"),
                                             Node(KALI, "103.152.220.11"), Node(KALI, "103.152.220.12")))
MGMT = Segment(id="mgmt", name="Management", subnet="172.29.0.0/24", nodes=(Node("cr-waf", "172.29.0.12"),))
SHAPE = Shape(segments=(RU, HK, MGMT), sensors=())


def test_the_box_never_names_the_substrate():
    assert "docker" not in pathlib.Path(box.__file__).read_text().lower()


def test_nothing_in_the_set_origin_script_a_learner_can_list_carries_the_platform_s_name():
    script = (DEPLOY / "roles/kali/set-origin").read_text()

    assert not re.search(r"\bcr[-_.]", script), "ps and iptables on Kali print these names"
    assert "ORIGIN-SNAT" in script


def test_each_outside_segment_the_box_stands_on_is_an_origin_and_the_declared_default_is_marked():
    found = box.origins(SHAPE, CONFIG)

    assert [(one["id"], one["source_ip"], one["address"], one["default"]) for one in found] == [
        ("hk", "103.152.220.12", "103.152.220.1", False),
        ("ru", "5.188.10.10", "5.188.10.1", True),
    ]
    assert box.find(SHAPE, None, CONFIG)["id"] == "ru"
    assert box.find(SHAPE, "hk", CONFIG)["id"] == "hk"


def test_an_unknown_origin_is_a_not_found_error():
    with pytest.raises(box.UnknownOrigin) as refused:
        box.find(SHAPE, "zz", CONFIG)

    assert isinstance(refused.value, NotFound) and refused.value.code == "unknown_origin"


def test_a_box_on_no_network_is_unavailable():
    with pytest.raises(box.AttackerUnavailable) as refused:
        box.origins(Shape(segments=(MGMT,), sensors=()), CONFIG)

    assert refused.value.code == "attacker_unavailable"


def test_wearing_an_origin_runs_set_origin_with_its_address():
    kali = FakeRunner()

    box.wear_origin(box.find(SHAPE, "hk", CONFIG), kali)

    assert kali.sent[0].argv == ["sudo", "/usr/local/sbin/set-origin", "103.152.220.12"]
    with pytest.raises(box.AttackerUnavailable):
        box.wear_origin(box.find(SHAPE, "hk", CONFIG), FakeRunner().answer("set-origin", "no", 1))


def test_the_launch_runs_on_the_tool_image_the_config_names():
    launcher = FakeLauncher()

    box.launch_with(launcher, CONFIG)(["curl", "-s", "http://board.com/"], timeout=5)

    assert launcher.images == [CONFIG.tool_image]
    assert launcher.runner.sent[0].argv == ["curl", "-s", "http://board.com/"]


AT = 1795000000


def syscall(serial, pid, ppid, exe, key="commands", ses="3", second=0):
    return (f'type=SYSCALL msg=audit({AT + second}.123:{serial}): arch=c000003e syscall=59 success=yes exit=0 '
            f'ppid={ppid} pid={pid} auid=1000 uid=1000 ses={ses} comm="x" exe="{exe}" key="{key}"')


def execve(serial, *argv, second=0):
    shown = " ".join(f'a{index}={argument}' for index, argument in enumerate(argv))
    return f"type=EXECVE msg=audit({AT + second}.123:{serial}): argc={len(argv)} {shown}"


def hexed(text):
    return text.encode().hex().upper()


def test_the_shipped_exec_records_become_the_commands_typed_in_a_shell():
    records = [
        syscall(1, 100, 90, "/usr/bin/bash"), execve(1, '"-bash"'),
        syscall(2, 101, 100, "/usr/bin/curl", second=2), execve(2, '"curl"', hexed("http://board.com/?q=a b"),
                                                                 second=2),
        syscall(3, 102, 100, "/usr/bin/sudo", second=4), execve(3, '"sudo"', '"nmap"', '"-sV"', second=4),
        syscall(4, 103, 102, "/usr/bin/nmap", second=4), execve(4, '"nmap"', '"-sV"', second=4),
        syscall(5, 104, 100, "/usr/bin/sqlmap", second=6), execve(5, '"sqlmap"', '"-u"', '"x"', second=6),
        syscall(6, 105, 104, "/usr/bin/uname", second=6), execve(6, '"uname"', '"-m"', second=6),
        "garbage line",
    ]

    shipped = box.shipped(records)

    assert [(one.session, one.text) for one in shipped.commands] == [
        ("3", "curl 'http://board.com/?q=a b'"), ("3", "sudo nmap -sV"), ("3", "sqlmap -u x")]
    assert shipped.commands[0].at == datetime.fromtimestamp(AT + 2.123, timezone.utc)
    assert shipped.heartbeats == ()


def test_a_command_over_ssh_and_one_whose_shell_was_started_before_the_read_are_both_kept():
    records = [syscall(7, 200, 1, "/usr/bin/bash"), execve(7, '"bash"', '"-c"', '"id"'),
               syscall(8, 301, 300, "/usr/bin/ls"), execve(8, '"ls"', '"-la"')]

    assert [one.text for one in box.shipped(records).commands] == ["bash -c id", "ls -la"]


def test_a_long_argument_split_into_pieces_is_joined_and_an_enriched_tail_is_dropped():
    record = execve(9, '"echo"') + f" a1_len=6 a1[0]={hexed('abc')} a1[1]={hexed('def')}"
    record = record.replace("argc=1", "argc=2") + '\x1dARCH=x86_64 SYSCALL=execve AUID="kali"'

    assert [one.text for one in box.shipped([syscall(9, 400, 1, "/usr/bin/echo"), record]).commands] == [
        "echo abcdef"]


def test_heartbeats_are_read_apart_and_a_silence_longer_than_three_beats_is_a_stop():
    start = datetime.fromtimestamp(AT, timezone.utc)
    records = [line for second, serial in ((30, 20), (60, 21), (200, 22), (230, 23))
               for line in (syscall(serial, 500 + serial, 1, "/usr/local/libexec/command-heartbeat",
                                    key="heartbeat", second=second),
                            execve(serial, '"/usr/local/libexec/command-heartbeat"', second=second))]
    beats = box.shipped(records).heartbeats
    at = lambda second: datetime.fromtimestamp(AT + second + 0.123, timezone.utc)

    assert box.shipped(records).commands == ()
    assert box.stops(beats, start, at(240), closed=False) == [box.Stop(since=at(60), until=at(200))]
    assert box.stops(beats, start, at(400), closed=True) == [
        box.Stop(since=at(60), until=at(200)), box.Stop(since=at(230), until=None)]
    assert box.stops((), start, start + box.STOPPED_AFTER * 2, closed=True) == [box.Stop(since=start, until=None)]


def test_a_run_starts_detached_into_its_own_folder_and_is_read_from_an_offset():
    kali = FakeRunner()
    box.start_run(kali, 12, ["nmap", "-p", "80", "board.com"])

    script = kali.sent[0].argv[-1]
    assert "/var/lib/cr-runs/12" in script and "setsid nohup" in script and "nmap -p 80 board.com" in script

    reading = FakeRunner().answer("cr.output", "cr.exit=0\ncr.output=\nPORT 80 open\n")
    out = box.run_output(reading, 12, offset=3)
    assert out == box.RunOutput(output="PORT 80 open\n", offset=3 + len("PORT 80 open\n"), done=True, exit_code=0)
    assert "tail -c +4" in reading.sent[0].argv[-1]


def test_a_run_still_going_is_not_done_and_an_unknown_run_is_not_found():
    going = box.run_output(FakeRunner().answer("cr.output", "cr.output=\npartial"), 3)
    assert going.done is False and going.exit_code is None and going.output == "partial"

    with pytest.raises(NotFound) as missing:
        box.run_output(FakeRunner().answer("cr.output", "cr.run=missing\n"), 3)
    assert missing.value.code == "unknown_run"


def _dash_box(argv, stdin=None, timeout=60.0):
    script = argv[-1]
    done = subprocess.run(["dash", "-c", script], input=stdin, capture_output=True, text=True, timeout=timeout)
    return Ran(exit_code=done.returncode, output=done.stdout + done.stderr)


def _alive(pid: int) -> bool:
    status = pathlib.Path(f"/proc/{pid}/status")
    return status.exists() and "State:\tZ" not in status.read_text()


def test_stopping_a_run_under_dash_kills_the_tool_it_started_not_only_its_wrapper(tmp_path, monkeypatch):
    monkeypatch.setattr(box, "RUNS", str(tmp_path))
    box.start_run(_dash_box, 12, ["sh", "-c", f"echo $$ > {tmp_path}/tool; exec sleep 60"])
    tool_pid_file = tmp_path / "tool"
    for _ in range(50):
        if tool_pid_file.exists() and tool_pid_file.read_text().strip():
            break
        time.sleep(0.1)
    tool = int(tool_pid_file.read_text())

    box.stop_run(_dash_box, 12)

    for _ in range(50):
        if not _alive(tool):
            break
        time.sleep(0.1)
    assert not _alive(tool)
    assert (tmp_path / "12" / "exit").read_text().strip() == "143"


def test_the_shell_leaves_a_blank_line_before_every_prompt_but_the_first_as_kali_s_shell_does():
    shell = subprocess.run(
        ["bash", "--noprofile", "--norc", "-ic", 'source "$1"; precmd; precmd; precmd', "bash",
         str(DEPLOY / "roles/kali/bashrc")],
        capture_output=True, text=True, timeout=30, env={**os.environ, "TERM": "xterm-256color"},
    )

    assert shell.stdout == "\n\n"


def test_the_attacker_prompt_is_kali_s_two_line_prompt_and_ends_in_a_dollar_and_a_space():
    shell = subprocess.run(
        ["bash", "--noprofile", "--norc", "-ic", 'source "$1"; printf "%s" "$PS1"', "bash",
         str(DEPLOY / "roles/kali/bashrc")],
        capture_output=True, text=True, timeout=30, env={**os.environ, "TERM": "xterm-256color"},
    )
    prompt = re.sub(r"\\\[.*?\\\]", "", shell.stdout)

    assert "\\n" in prompt and prompt.endswith("\\$ "), "the terminal waits for the prompt with '[$#] $'"
