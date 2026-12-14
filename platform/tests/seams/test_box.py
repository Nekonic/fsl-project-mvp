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
from testing.fakes import FakeLauncher, FakeRunner, ip_stubbed

DEPLOY = pathlib.Path(__file__).resolve().parents[3] / "deploy"
FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "fixtures"
KALI = "cr-kali"
EDGE = "cr-edge"
CONFIG = BoxConfig(attacker=KALI, proxy=KALI, way_in=EDGE, default_origin="ru")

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


def test_wearing_an_origin_runs_set_origin_and_makes_it_the_source_kali_s_own_packets_leave_from():
    kali = FakeRunner()

    box.wear_origin(box.find(SHAPE, "hk", CONFIG), kali)

    [sent] = kali.sent
    assert sent.argv[:3] == ["sudo", "sh", "-c"] and sent.argv[4:] == ["wear-origin", "103.152.220.12"]
    assert sent.argv[3].index('/usr/local/sbin/set-origin "$1"') < sent.argv[3].index("ip route replace")
    with pytest.raises(box.AttackerUnavailable):
        box.wear_origin(box.find(SHAPE, "hk", CONFIG), FakeRunner().answer("set-origin", "no", 1))


def test_holding_the_round_s_origins_keeps_only_the_fixed_address_beside_them():
    kali = FakeRunner()

    box.hold_origins(kali, ["103.152.220.201", "5.188.10.77"])

    [sent] = kali.sent
    script = sent.argv[3]
    assert sent.argv[:3] == ["sudo", "sh", "-c"]
    assert '[ "${one%/*}" = "$INTERNET_ADDRESS" ] || ip addr del' in script
    assert script.index("ip addr del") < script.index("103.152.220.201/32") < script.index("5.188.10.77/32")
    assert script.index('leaving=$INTERNET_ADDRESS') < script.index("ip route replace") < script.index("ip addr del")
    with pytest.raises(box.AttackerUnavailable):
        box.hold_origins(FakeRunner().answer("ip addr", "no", 1), ["5.188.10.77"])


KALI_NIC = "2: ens3    inet {address} brd 5.188.10.255 scope global ens3"


def kali_stubbed(tmp_path, failing=(), held=("5.188.10.10/24",)):
    slot_env = tmp_path / "slot.env"
    slot_env.write_text("INTERNET_ADDRESS=5.188.10.10\n")
    return ip_stubbed(tmp_path, failing=failing, listed=[KALI_NIC.format(address=one) for one in held],
                      slot_env=slot_env)


def test_holding_the_round_s_origins_fails_when_any_origin_could_not_be_added(tmp_path):
    kali = kali_stubbed(tmp_path, failing=["addr replace 103.152.220.201/32 dev ens3"])

    with pytest.raises(box.AttackerUnavailable, match="Cannot assign requested address"):
        box.hold_origins(kali, ["103.152.220.201", "5.188.10.77"])


def test_an_old_origin_that_is_already_gone_does_not_fail_the_hold(tmp_path):
    kali = kali_stubbed(tmp_path, failing=["addr del 9.9.9.9/32 dev ens3"], held=("5.188.10.10/24", "9.9.9.9/32"))

    box.hold_origins(kali, ["103.152.220.201", "5.188.10.77"])


def test_the_launch_runs_on_the_tool_image_the_config_names():
    launcher = FakeLauncher()

    box.launch_with(launcher, CONFIG)(["curl", "-s", "https://w1.range.fsl.aps.or.kr/"], timeout=5)

    assert launcher.images == [CONFIG.tool_image]
    assert launcher.runner.sent[0].argv == ["curl", "-s", "https://w1.range.fsl.aps.or.kr/"]


AT = 1795000000


def syscall(serial, pid, ppid, exe, key="commands", ses="3", second=0):
    return (f'type=SYSCALL msg=audit({AT + second}.123:{serial}): arch=c000003e syscall=59 success=yes exit=0 '
            f'ppid={ppid} pid={pid} auid=1000 uid=1000 ses={ses} comm="{pathlib.PurePosixPath(exe).name}" '
            f'exe="{exe}" key="{key}"')


def execve(serial, *argv, second=0):
    shown = " ".join(f'a{index}={argument}' for index, argument in enumerate(argv))
    return f"type=EXECVE msg=audit({AT + second}.123:{serial}): argc={len(argv)} {shown}"


def hexed(text):
    return text.encode().hex().upper()


def mark(serial, pid, shell, state, ses="3", second=0):
    return [syscall(serial, pid, shell, "/usr/bin/dash", key="mark", ses=ses, second=second),
            execve(serial, '"/bin/sh"', '"/usr/local/libexec/command-mark"', f'"{state}"', f'"{shell}"', second=second)]


def forked(serial, parent, child, ses="3", second=0):
    return (f'type=SYSCALL msg=audit({AT + second}.123:{serial}): arch=c000003e syscall=56 success=yes '
            f'exit={child} a0=1200011 ppid=1 pid={parent} auid=1000 uid=1000 ses={ses} comm="bash" '
            f'exe="/usr/bin/bash" key="forks"')


def grouped(serial, caller, target, group, ses="3", second=0):
    return (f'type=SYSCALL msg=audit({AT + second}.123:{serial}): arch=c000003e syscall=109 success=yes exit=0 '
            f'a0={target:x} a1={group:x} a2=0 a3=0 items=0 ppid=1 pid={caller} auid=1000 uid=1000 ses={ses} '
            f'comm="bash" exe="/usr/bin/bash" key="groups"')


def ran(serial, pid, ppid, exe, *argv, ses="3", second=0):
    return [syscall(serial, pid, ppid, exe, ses=ses, second=second),
            execve(serial, *(f'"{argument}"' for argument in argv), second=second)]


def test_a_kali_terminal_session_yields_every_program_after_each_shell_s_start_up_and_tells_of_unmarked_shells():
    records = (FIXTURES / "kali-terminal-audit.log").read_text().splitlines()

    shipped = box.shipped(records)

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


def test_a_pipeline_typed_once_is_one_row_in_the_typed_order_and_a_list_keeps_its_semicolon():
    records = [
        *mark(1, 101, 100, "idle"), *mark(2, 102, 100, "typed", second=2),
        forked(3, 100, 103, second=2), forked(4, 100, 104, second=2),
        *ran(5, 104, 100, "/usr/bin/tail", "tail", "-4", second=2),
        *ran(6, 103, 100, "/usr/bin/nmap", "/usr/bin/env", "sh", "/usr/bin/nmap", "-p", "80", "w1.range.fsl.aps.or.kr", second=2),
        *ran(7, 103, 100, "/usr/lib/nmap/nmap", "/usr/lib/nmap/nmap", "--privileged", "-p", "80", "w1.range.fsl.aps.or.kr",
             second=2),
        *mark(8, 105, 100, "idle", second=3), *mark(9, 106, 100, "typed", second=4),
        forked(10, 100, 107, second=4), *ran(11, 107, 100, "/usr/bin/id", "id", second=4),
        forked(12, 100, 108, second=4), *ran(13, 108, 100, "/usr/bin/whoami", "whoami", second=4),
        *mark(14, 109, 100, "idle", second=5),
    ]

    shipped = box.shipped(records)

    assert [one.text for one in shipped.commands] == ["nmap -p 80 w1.range.fsl.aps.or.kr | tail -4", "id; whoami"]
    assert shipped.commands[0].at == datetime.fromtimestamp(AT + 2.123, timezone.utc)


def test_a_pipeline_whose_first_program_starts_before_the_shell_forks_the_next_is_still_one_pipeline():
    records = [
        *mark(787, 1939, 1845, "idle"), *mark(788, 1940, 1845, "typed", second=2),
        forked(789, 1845, 1941, second=2), grouped(790, 1845, 1941, 1941, second=2),
        *ran(791, 1941, 1845, "/usr/bin/clear", "clear", second=2),
        forked(792, 1845, 1942, second=2), grouped(793, 1845, 1942, 1942, second=2),
        forked(794, 1845, 1943, second=2), grouped(795, 1845, 1943, 1942, second=2),
        *ran(796, 1943, 1845, "/usr/bin/grep", "grep", "--color=auto", "-iE", "href|form|input", second=2),
        forked(797, 1845, 1944, second=2), grouped(798, 1845, 1944, 1942, second=2),
        *ran(799, 1942, 1845, "/usr/bin/curl", "curl", "-s", "https://w1.range.fsl.aps.or.kr/posts/1/", second=2),
        *ran(800, 1944, 1845, "/usr/bin/head", "head", "-30", second=2),
        forked(801, 1845, 1945, second=2), grouped(802, 1845, 1945, 1945, second=2),
        *ran(803, 1945, 1845, "/usr/bin/id", "id", second=2),
        *mark(804, 1946, 1845, "idle", second=3),
    ]

    assert [one.text for one in box.shipped(records).commands] == [
        "clear; curl -s https://w1.range.fsl.aps.or.kr/posts/1/ | grep --color=auto -iE 'href|form|input' | head -30; id"]


def test_a_line_typed_while_a_program_holds_the_terminal_is_no_row_unless_the_shell_runs_it():
    records = [
        *mark(1, 101, 100, "idle"), *mark(2, 102, 100, "typed", second=2), forked(3, 100, 103, second=2),
        *ran(4, 103, 100, "/usr/bin/sqlmap", "/usr/bin/python3", "/usr/bin/sqlmap", "-u", "https://w1.range.fsl.aps.or.kr/?id=1",
             second=2),
        *mark(5, 104, 100, "idle", second=60),
        *mark(6, 105, 100, "typed", second=60), forked(7, 100, 106, second=60),
        *ran(8, 106, 100, "/usr/bin/id", "id", second=60),
        *mark(9, 107, 100, "idle", second=61),
    ]

    shipped = box.shipped(records)

    assert [one.text for one in shipped.commands] == ["sqlmap -u 'https://w1.range.fsl.aps.or.kr/?id=1'", "id"]
    assert shipped.commands[1].at == datetime.fromtimestamp(AT + 60.123, timezone.utc)


def test_a_launcher_s_own_program_and_a_system_script_s_helpers_are_not_rows_of_their_own():
    records = [
        *mark(1, 101, 100, "idle"), *mark(2, 102, 100, "typed", second=2), forked(3, 100, 103, second=2),
        *ran(4, 103, 100, "/usr/bin/sudo", "sudo", "nmap", "-sV", "x", second=2),
        *ran(5, 104, 103, "/usr/bin/nmap", "/usr/bin/env", "sh", "/usr/bin/nmap", "-sV", "x", second=2),
        *ran(6, 104, 103, "/usr/bin/dash", "sh", "/usr/bin/nmap", "-sV", "x", second=2),
        forked(7, 104, 105, second=2), *ran(8, 105, 104, "/usr/bin/id", "id", "-u", second=2),
        *ran(9, 104, 103, "/usr/lib/nmap/nmap", "/usr/lib/nmap/nmap", "--privileged", "-sV", "x", second=2),
        *ran(10, 106, 103, "/usr/sbin/unix_chkpwd", "/usr/sbin/unix_chkpwd", "kali", "chkexpiry", second=2),
        *mark(11, 107, 100, "idle", second=3),
    ]

    shipped = box.shipped(records)

    assert [one.text for one in shipped.commands] == ["sudo nmap -sV x"]
    assert shipped.unmarked == ()


def test_a_learner_s_own_script_a_command_string_and_a_subshell_show_every_program_they_run():
    records = [
        *mark(1, 101, 100, "idle"), *mark(2, 102, 100, "typed", second=2), forked(3, 100, 103, second=2),
        *ran(4, 103, 100, "/usr/bin/dash", "sh", "/home/kali/scan.sh", second=2),
        *ran(5, 104, 103, "/usr/bin/nmap", "nmap", "-p", "80", "w1.range.fsl.aps.or.kr", second=2),
        *ran(6, 103, 100, "/usr/bin/curl", "curl", "https://w1.range.fsl.aps.or.kr/", second=2),
        *mark(15, 110, 100, "idle", second=2), *mark(16, 111, 100, "typed", second=2),
        forked(7, 100, 105, second=3), *ran(8, 105, 100, "/usr/bin/bash", "bash", "-c", "id; whoami", second=3),
        *ran(9, 106, 105, "/usr/bin/id", "id", second=3), *ran(10, 105, 100, "/usr/bin/whoami", "whoami", second=3),
        *mark(17, 112, 100, "idle", second=3), *mark(18, 113, 100, "typed", second=3),
        forked(11, 100, 107, second=4), forked(12, 107, 108, second=4),
        *ran(13, 108, 107, "/usr/bin/ls", "ls", "/tmp", second=4),
        *mark(14, 109, 100, "idle", second=5),
    ]

    assert [one.text for one in box.shipped(records).commands] == [
        "sh /home/kali/scan.sh", "nmap -p 80 w1.range.fsl.aps.or.kr", "curl https://w1.range.fsl.aps.or.kr/", "bash -c 'id; whoami'", "id",
        "whoami", "ls /tmp"]


def test_a_background_job_in_a_subshell_is_not_shown_piped_and_what_the_tool_spawns_is_not_typed():
    records = [
        *mark(1, 101, 100, "idle"), *mark(2, 102, 100, "typed", second=2),
        forked(3, 100, 103, second=2), forked(4, 103, 104, second=2), forked(5, 100, 105, second=2),
        *ran(6, 105, 100, "/usr/bin/date", "date", second=2),
        *ran(7, 104, 103, "/usr/bin/sqlmap", "sqlmap", "-u", "https://w1.range.fsl.aps.or.kr/?id=1", "--batch", second=2),
        forked(8, 104, 106, second=2), *ran(9, 106, 104, "/sbin/ldconfig", "/sbin/ldconfig", "-p", second=2),
        forked(10, 104, 107, second=2), *ran(11, 107, 104, "/usr/bin/dash", "sh", "-c", "stty size", second=2),
        forked(12, 107, 108, second=2), *ran(13, 108, 107, "/usr/bin/stty", "stty", "size", second=2),
        *mark(14, 109, 100, "idle", second=3),
    ]

    assert [one.text for one in box.shipped(records).commands] == [
        "sqlmap -u 'https://w1.range.fsl.aps.or.kr/?id=1' --batch; date"]


def test_a_shell_s_start_up_is_dropped_only_for_the_programs_kali_s_own_start_up_runs():
    records = [
        *ran(1, 100, 99, "/usr/bin/bash", "-bash", ses="5"),
        forked(2, 100, 101, ses="5"), *ran(3, 101, 100, "/usr/bin/id", "id", "-u", ses="5"),
        forked(4, 100, 102, ses="5"), forked(5, 102, 103, ses="5"),
        *ran(6, 103, 102, "/usr/bin/locale", "locale", ses="5"),
        forked(7, 100, 104, ses="5"), *ran(8, 104, 100, "/usr/bin/nmap", "nmap", "w1.range.fsl.aps.or.kr", ses="5"),
        *mark(9, 105, 100, "idle", ses="5", second=1),
        forked(10, 100, 106, ses="5", second=2), *ran(11, 106, 100, "/usr/bin/id", "id", "-u", ses="5", second=2),
        *mark(12, 107, 100, "idle", ses="5", second=3),
    ]

    shipped = box.shipped(records)

    assert [one.text for one in shipped.commands] == ["nmap w1.range.fsl.aps.or.kr", "id -u"]
    assert shipped.unmarked == ()


def test_a_start_up_program_whose_execve_record_lost_its_arguments_is_still_dropped():
    records = [
        *ran(1, 100, 99, "/usr/bin/bash", "-bash", ses="5"),
        forked(2, 100, 101, ses="5"), syscall(3, 101, 100, "/usr/bin/id", ses="5"),
        f"type=EXECVE msg=audit({AT}.123:3): argc=2 ",
        *ran(4, 102, 100, "/usr/bin/locale", "locale", ses="5"),
        *mark(5, 103, 100, "idle", ses="5", second=1),
        forked(6, 100, 104, ses="5", second=2), *ran(7, 104, 100, "/usr/bin/uname", "uname", "-m", ses="5", second=2),
        *mark(8, 105, 100, "idle", ses="5", second=3),
    ]

    shipped = box.shipped(records)

    assert [one.text for one in shipped.commands] == ["uname -m"], (
        "a login shell's id -u whose EXECVE record reached the platform cut after argc showed as a command of "
        "two empty words")


def test_a_session_that_never_marks_is_recorded_in_full_and_told_once_and_the_user_manager_s_is_not_the_learner_s():
    records = [
        *ran(1, 200, 199, "/usr/bin/bash", "bash", "-c", "nmap -sV w1.range.fsl.aps.or.kr", ses="7", second=1),
        *ran(2, 200, 199, "/usr/bin/nmap", "nmap", "-sV", "w1.range.fsl.aps.or.kr", ses="7", second=1),
        *ran(3, 300, 1, "/usr/lib/systemd/systemd", "/usr/lib/systemd/systemd", "--user", ses="8", second=1),
        *ran(4, 301, 300, "/usr/bin/dbus-daemon", "/usr/bin/dbus-daemon", "--session", ses="8", second=1),
        *ran(5, 201, 199, "/usr/bin/bash", "bash", "-c", "uname -a", ses="7", second=4),
        *ran(6, 201, 199, "/usr/bin/uname", "uname", "-a", ses="7", second=4),
    ]

    shipped = box.shipped(records)

    assert [(one.session, one.text) for one in shipped.commands] == [
        ("7", "bash -c 'nmap -sV w1.range.fsl.aps.or.kr'"), ("7", "nmap -sV w1.range.fsl.aps.or.kr"), ("7", "bash -c 'uname -a'"),
        ("7", "uname -a")]
    assert shipped.unmarked == (box.Unmarked(session="7", since=shipped.commands[0].at),)
    assert box.unmarked_within(shipped, shipped.commands[2].at, None) == [
        box.Unmarked(session="7", since=shipped.commands[2].at)]
    assert box.unmarked_within(shipped, shipped.commands[3].at + box.HEARTBEAT_EVERY, None) == []


def test_records_of_two_boots_that_share_a_serial_are_not_mixed():
    records = [*mark(7, 101, 100, "typed"),
               syscall(8, 102, 100, "/usr/bin/id"), execve(8, '"id"'),
               syscall(8, 900, 1, "/usr/bin/ls", second=60), execve(8, '"ls"', '"-la"', second=60)]

    assert [one.text for one in box.shipped(records).commands] == ["id", "ls -la"]


def test_a_long_argument_split_into_pieces_is_joined_and_an_enriched_tail_is_dropped():
    record = execve(9, '"echo"') + f" a1_len=6 a1[0]={hexed('abc')} a1[1]={hexed('def')}"
    record = record.replace("argc=1", "argc=2") + '\x1dARCH=x86_64 SYSCALL=execve AUID="kali"'

    assert [one.text for one in box.shipped(
        [*mark(8, 300, 1, "typed"), syscall(9, 400, 1, "/usr/bin/echo"), record]).commands] == ["echo abcdef"]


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
    box.start_run(kali, 12, ["nmap", "-p", "80", "w1.range.fsl.aps.or.kr"])

    script = kali.sent[0].argv[-1]
    assert "/var/lib/cr-runs/12" in script and "setsid nohup" in script and "nmap -p 80 w1.range.fsl.aps.or.kr" in script

    reading = FakeRunner().answer("cr.output", "cr.exit=0\ncr.output=\nPORT 80 open\n")
    out = box.run_output(reading, 12, offset=3)
    assert out == box.RunOutput(output="PORT 80 open\n", offset=3 + len("PORT 80 open\n"), done=True, exit_code=0)
    assert "tail -c +4" in reading.sent[0].argv[-1]


def test_a_run_tells_the_platform_it_exited_only_after_writing_its_exit_code():
    kali = FakeRunner()
    box.start_run(kali, 12, ["nmap", "w1.range.fsl.aps.or.kr"])

    script = kali.sent[0].argv[-1]
    assert "echo $? > /var/lib/cr-runs/12/exit; logger -t cr_notice run-exited 12'" in script


def test_a_run_still_going_is_not_done_and_an_unknown_run_is_not_found():
    going = box.run_output(FakeRunner().answer("cr.output", "cr.output=\npartial"), 3)
    assert going.done is False and going.exit_code is None and going.output == "partial"

    with pytest.raises(NotFound) as missing:
        box.run_output(FakeRunner().answer("cr.output", "cr.run=missing\n"), 3)
    assert missing.value.code == "unknown_run"


def _bytes_box(argv, stdin=None, timeout=60.0):
    done = subprocess.run(["dash", "-c", argv[-1]], input=stdin, capture_output=True, timeout=timeout)
    return Ran(exit_code=done.returncode, output=done.stdout.decode(errors="replace") + done.stderr.decode(),
               stdout=done.stdout)


WRITTEN = b"head \xff\xfe binary " + "게시판".encode() + b" tail-of-output\n" + "판".encode()[:2]


def run_folder(tmp_path, monkeypatch, output: bytes, exit_code: str | None):
    monkeypatch.setattr(box, "RUNS", str(tmp_path))
    (tmp_path / "12").mkdir()
    (tmp_path / "12" / "output").write_bytes(output)
    if exit_code is not None:
        (tmp_path / "12" / "exit").write_text(f"{exit_code}\n")
    return tmp_path / "12" / "output"


@pytest.mark.parametrize("limit", [8, 10, box.OUTPUT_LIMIT])
def test_a_finished_run_s_output_read_page_by_page_is_the_file_and_ends_at_its_size(tmp_path, monkeypatch, limit):
    run_folder(tmp_path, monkeypatch, WRITTEN, "0")

    stitched, offset = "", 0
    for _ in range(len(WRITTEN) + 1):
        page = box.run_output(_bytes_box, 12, offset=offset, limit=limit)
        stitched, offset = stitched + page.output, page.offset
        if offset >= len(WRITTEN):
            break

    assert offset == len(WRITTEN)
    assert stitched == WRITTEN.decode("utf-8", errors="replace")


def test_a_character_a_running_tool_has_written_half_of_waits_for_its_other_half(tmp_path, monkeypatch):
    output = run_folder(tmp_path, monkeypatch, "게시".encode() + "판".encode()[:2], None)

    first = box.run_output(_bytes_box, 12)
    with output.open("ab") as more:
        more.write("판".encode()[2:] + b"\n")
    second = box.run_output(_bytes_box, 12, offset=first.offset)

    assert (first.output, first.offset, first.done) == ("게시", 6, False)
    assert (second.output, second.offset) == ("판\n", 10)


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


def typed_mark(serial, pid, shell, line, second=0):
    return [syscall(serial, pid, shell, "/usr/bin/dash", key="mark", second=second),
            execve(serial, '"/bin/sh"', '"/usr/local/libexec/command-mark"', '"typed"', f'"{shell}"',
                   hexed(f"\t {line}\n"), second=second)]


def test_a_line_shows_as_it_was_typed_not_as_the_alias_expanded_and_without_its_redirections():
    typed = "curl -s https://w1.range.fsl.aps.or.kr/ 2>&1 | grep -i form"
    records = [
        *mark(1, 101, 100, "idle"), *typed_mark(2, 102, 100, typed, second=2),
        forked(3, 100, 103, second=2), grouped(4, 100, 103, 103, second=2),
        forked(5, 100, 104, second=2), grouped(6, 100, 104, 103, second=2),
        *ran(7, 103, 100, "/usr/bin/curl", "curl", "-s", "https://w1.range.fsl.aps.or.kr/", second=2),
        *ran(8, 104, 100, "/usr/bin/grep", "grep", "--color=auto", "-i", "form", second=2),
        *mark(9, 105, 100, "idle", second=3),
    ]

    assert [one.text for one in box.shipped(records).commands] == [typed], (
        "review r21: grep showed as grep --color=auto and 2>&1 was dropped")


def test_a_pipeline_still_running_shows_as_typed_but_a_list_still_running_keeps_its_programs_apart():
    pipeline = "sqlmap -u 'https://w1.range.fsl.aps.or.kr/?id=1' | grep -i dump"
    still_piping = [
        *mark(1, 101, 100, "idle"), *typed_mark(2, 102, 100, pipeline, second=2),
        forked(3, 100, 103, second=2), grouped(4, 100, 103, 103, second=2),
        forked(5, 100, 104, second=2), grouped(6, 100, 104, 103, second=2),
        *ran(7, 103, 100, "/usr/bin/sqlmap", "sqlmap", "-u", "https://w1.range.fsl.aps.or.kr/?id=1", second=2),
        *ran(8, 104, 100, "/usr/bin/grep", "grep", "--color=auto", "-i", "dump", second=2),
    ]
    still_listing = [
        *mark(1, 101, 100, "idle"), *typed_mark(2, 102, 100, "sleep 30; id", second=2),
        forked(3, 100, 103, second=2), *ran(4, 103, 100, "/usr/bin/sleep", "sleep", "30", second=2),
    ]

    assert [one.text for one in box.shipped(still_piping).commands] == [pipeline]
    assert [one.text for one in box.shipped(still_listing).commands] == ["sleep 30"]


def test_the_programs_of_a_list_still_running_carry_the_whole_line_when_the_mark_holds_no_text():
    whole = "clear; sqlmap -u 'https://w1.range.fsl.aps.or.kr/?id=1' --dump | tail -30"
    records = [
        *mark(1, 101, 100, "idle"), *mark(2, 102, 100, "typed", second=2),
        forked(3, 100, 103, second=2), *ran(4, 103, 100, "/usr/bin/clear", "clear", second=2),
        forked(5, 100, 104, second=3), grouped(6, 100, 104, 104, second=3),
        forked(7, 100, 105, second=3), grouped(8, 100, 105, 104, second=3),
        *ran(9, 104, 100, "/usr/bin/sqlmap", "sqlmap", "-u", "https://w1.range.fsl.aps.or.kr/?id=1", "--dump", second=3),
        *ran(10, 105, 100, "/usr/bin/tail", "tail", "-30", second=3),
    ]

    commands = box.shipped(records).commands

    assert [one.text for one in commands] == ["clear", "sqlmap -u 'https://w1.range.fsl.aps.or.kr/?id=1' --dump", "tail -30"]
    assert {(one.typed, one.whole) for one in commands} == {("", whole)}, (
        "review r35 A2: round 1013's second sqlmap line lost clear; and | tail -30 in the debrief")


def test_the_programs_of_a_list_still_running_carry_the_line_typed_and_one_mark_of_it():
    typed = "clear; sqlmap -u 'https://w1.range.fsl.aps.or.kr/?id=1' --dump | tail -30"
    records = [
        *mark(1, 101, 100, "idle"), *typed_mark(2, 102, 100, typed, second=2),
        forked(3, 100, 103, second=2), *ran(4, 103, 100, "/usr/bin/clear", "clear", second=2),
        forked(5, 100, 104, second=3), grouped(6, 100, 104, 104, second=3),
        forked(7, 100, 105, second=3), grouped(8, 100, 105, 104, second=3),
        *ran(9, 104, 100, "/usr/bin/sqlmap", "sqlmap", "-u", "https://w1.range.fsl.aps.or.kr/?id=1", "--dump", second=3),
        *ran(10, 105, 100, "/usr/bin/tail", "tail", "-30", second=3),
    ]

    commands = box.shipped(records).commands

    assert [one.text for one in commands] == ["clear", "sqlmap -u 'https://w1.range.fsl.aps.or.kr/?id=1' --dump", "tail -30"]
    assert {(one.typed, one.line) for one in commands} == {(typed, commands[0].line)} and commands[0].line, (
        "review r33 A1: round 1003's line came apart as clear, tail -30 and sqlmap, and the debrief could not "
        "join them")


def test_the_programs_a_command_string_runs_carry_the_line_of_the_command_string():
    looped = "bash -c 'for i in 1 2; do curl -s \"https://w1.range.fsl.aps.or.kr/?q=$i\"; done'"
    records = [
        *mark(1, 101, 100, "idle"), *mark(2, 102, 100, "typed", second=2),
        forked(3, 100, 103, second=2),
        syscall(4, 103, 100, "/usr/bin/bash", second=2),
        execve(4, '"bash"', '"-c"', hexed('for i in 1 2; do curl -s "https://w1.range.fsl.aps.or.kr/?q=$i"; done'), second=2),
        forked(5, 103, 104, second=2), *ran(6, 104, 103, "/usr/bin/curl", "curl", "-s", "https://w1.range.fsl.aps.or.kr/?q=1",
                                            second=2),
        forked(7, 103, 105, second=2), *ran(8, 105, 103, "/usr/bin/curl", "curl", "-s", "https://w1.range.fsl.aps.or.kr/?q=2",
                                            second=2),
        *mark(9, 106, 100, "idle", second=3),
        *mark(10, 107, 100, "typed", second=4), forked(11, 100, 108, second=4),
        *ran(12, 108, 100, "/usr/bin/bash", "bash", "-c", "curl -s https://w1.range.fsl.aps.or.kr/login/", second=4),
        *ran(13, 108, 100, "/usr/bin/curl", "curl", "-s", "https://w1.range.fsl.aps.or.kr/login/", second=4),
        *mark(14, 109, 100, "idle", second=5),
    ]

    commands = box.shipped(records).commands

    assert [one.text for one in commands] == [
        looped, "curl -s 'https://w1.range.fsl.aps.or.kr/?q=1'", "curl -s 'https://w1.range.fsl.aps.or.kr/?q=2'",
        "bash -c 'curl -s https://w1.range.fsl.aps.or.kr/login/'", "curl -s https://w1.range.fsl.aps.or.kr/login/"]
    assert len({one.line for one in commands[:3]}) == 1 and commands[0].line, (
        "review r41 B1: round 1033's bash -c loop split into an empty outer row and an inner curl row")
    assert {one.whole for one in commands[:3]} == {looped}
    assert len({one.line for one in commands[3:]}) == 1 and commands[3].line != commands[0].line


def test_the_shell_s_not_found_handler_is_no_row():
    records = [
        *mark(1, 101, 100, "idle"), *mark(2, 102, 100, "typed", second=2), forked(3, 100, 103, second=2),
        syscall(4, 103, 100, "/usr/bin/python3.13", second=2).replace('comm="python3.13"', 'comm="command-not-fou"'),
        execve(4, '"/usr/bin/python3"', '"/usr/lib/command-not-found"', '"--"', '"q"', second=2),
        *mark(5, 104, 100, "idle", second=3),
    ]

    assert box.shipped(records).commands == (), "review r41 B5: command-not-found -- q showed in round 1033's debrief"
