import fcntl
import os
import pty
import shlex
import shutil
import subprocess
import termios
import time
from pathlib import Path

import pytest

from sandbox import terminals

SCRIPT = Path(__file__).resolve().parents[1] / "vm-terminal.sh"
GRANTS = {"attack 3": "10.31.0.180 cr-srv-1 kali", "defence 4": "10.31.0.181 cr-srv-2 analyst",
          "ids 4": "10.31.0.182 cr-srv-3 analyst", "attack 5": "10.31.0.183 cr-srv-4 kali;id"}


@pytest.fixture
def box(tmp_path):
    def shim(name, body):
        (tmp_path / name).write_text(f"#!/bin/sh\n{body}\n")
        (tmp_path / name).chmod(0o755)

    shim("sleep", '[ "$1" != 3 ] || exit 0; exec /bin/sleep "$@"')
    shim("python", f'[ "${{1##*/}}" = terminal_shell.py ] || exit 9; echo "$2 $3" >> {tmp_path}/asked\ncase "$2 $3" in\n'
         + "\n".join(f'  "{seat}") echo "{grant}";;' for seat, grant in GRANTS.items())
         + '\n  *) echo "round $3 gives no terminal: not_a_player" >&2; exit 1;;\nesac')
    shim("ssh", f'printf "%s\\n" "$@" > {tmp_path}/ssh-argv')
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "TERMINAL_LOG": str(tmp_path / "terminal.log"),
           "TMUX_TMPDIR": str(tmp_path)}
    for name in ("TERMINAL_KEEP", "TMUX"):
        env.pop(name, None)
    return tmp_path, shim, env


@pytest.mark.parametrize("given, target, alias, account", [
    (("cr-kali", "attack", "3"), "ubuntu@10.31.0.180", "cr-srv-1", "kali"),
    (("cr-waf", "defence", "4"), "ubuntu@10.31.0.181", "cr-srv-2", "analyst"),
    (("cr-infra", "ids", "4"), "ubuntu@10.31.0.182", "cr-srv-3", "analyst"),
])
def test_a_terminal_opens_on_the_vm_its_round_grants_as_that_account_with_the_clock_at_utc9(box, given, target, alias, account):
    folder, _, env = box

    ran = subprocess.run(["sh", SCRIPT, *given], capture_output=True, text=True, env=env)

    *options, reached, command, _ = (folder / "ssh-argv").read_text().split("\n")
    assert ran.returncode == 0 and (folder / "asked").read_text() == f"{given[1]} {given[2]}\n"
    assert reached == target and {f"HostKeyAlias={alias}", "UserKnownHostsFile=/data/ssh/known_hosts"} <= set(options)
    words = shlex.split(command)
    assert words[:4] == ["sudo", "-i", "-u", account] and words[-2:] == ["bash", "-l"], "a bare sudo -i is a root shell"
    [zone] = [word for word in words if word.startswith("TZ=")]
    clock = subprocess.run(["env", "-i", zone, f"TZDIR={folder}/none", "/bin/date", "+%z %Z"], capture_output=True, text=True)
    assert clock.stdout == "+0900 +09\n", "the WAF has no time zone database"


@pytest.mark.parametrize("given, cause", [
    (("cr-waf", "defence", "7"), "not_a_player"), (("cr-kali", "attack", "5"), "no account"),
    (("cr-kali", "attack"), "no round"), (("cr-kali", "attack", "3;id"), "no round"), (("cr-kali", "root", "3"), "no player side"),
    (("cr-kali", "attack", "3"), "Connection timed out"),
])
def test_a_terminal_that_cannot_open_says_so_in_one_line_and_leaves_the_cause_in_the_log(box, given, cause):
    folder, shim, env = box
    shim("ssh", f"touch {folder}/ssh-reached; echo 'ssh: connect to host 10.31.0.180: Connection timed out' >&2; exit 255")

    ran = subprocess.run(["sh", SCRIPT, *given], capture_output=True, text=True, env=env)

    assert ran.returncode == 1 and ran.stderr == ""
    [said] = ran.stdout.splitlines()
    assert "failed" in said and cause not in said and cause in (folder / "terminal.log").read_text()
    assert (folder / "ssh-reached").exists() is (cause == "Connection timed out")


def waited_for(done):
    until = time.monotonic() + 10
    while not done():
        assert time.monotonic() < until, "it never happened"
        time.sleep(0.05)


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is not installed here")
def test_a_kept_terminal_is_one_shell_over_reloads_with_no_tmux_key_and_ends_with_its_own_round_alone(box, monkeypatch):
    folder, shim, env = box
    monkeypatch.setenv("TMUX_TMPDIR", str(folder))
    shim("ssh", f'case "$*" in *10.31.0.180*) at={folder}/attack;; *) at={folder}/defence;; esac\n'
         'trap "echo ended >> $at; exit 255" HUP TERM; echo started >> $at; while :; do /bin/sleep 0.2; done')
    seats = {"attack-3": ("cr-kali", "attack", "3"), "defence-4": ("cr-waf", "defence", "4")}

    def tmux(seat, *asked):
        return subprocess.run(["tmux", "-L", seat, *asked], env=env, capture_output=True, text=True)

    def tab(seat):
        ours, theirs = pty.openpty()
        opened = subprocess.Popen(["sh", SCRIPT, *seats[seat]], stdin=theirs, stdout=theirs, stderr=theirs, close_fds=True,
                                  env={**env, "TERMINAL_KEEP": "1", "TERM": "xterm-256color"}, start_new_session=True,
                                  preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
        os.close(theirs)
        waited_for(lambda: tmux(seat, "list-clients").stdout)
        return ours, opened

    def held(name):
        return (folder / name).read_text().split() if (folder / name).exists() else []

    tabs = [tab("attack-3"), tab("defence-4")]
    try:
        waited_for(lambda: held("attack") and held("defence"))
        ours, opened = tabs[0]
        opened.kill()
        opened.wait()
        waited_for(lambda: not tmux("attack-3", "list-clients").stdout)
        tabs.append(tab("attack-3"))
        os.write(tabs[-1][0], b"\x02c\x02%\x1b[<0;1;1M")
        time.sleep(0.3)

        assert held("attack") == ["started"] and tmux("attack-3", "list-panes", "-s").stdout.count("\n") == 1
        assert tmux("attack-3", "list-keys").stdout == ""
        assert [tmux("attack-3", "show-options", "-gv", name).stdout.strip() for name in ("prefix", "prefix2", "mouse")] == [
            "None", "None", "off"]

        assert terminals.close(3, run=subprocess.run) == ["attack"]
        waited_for(lambda: held("attack") == ["started", "ended"])
        assert held("defence") == ["started"] and tmux("defence-4", "has-session").returncode == 0
    finally:
        for seat in seats:
            tmux(seat, "kill-server")
        for ours, opened in tabs:
            opened.kill()
            opened.wait()
            os.close(ours)
