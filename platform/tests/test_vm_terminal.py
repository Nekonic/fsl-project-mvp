import os
import pathlib
import shlex
import shutil
import subprocess
import time

import pytest

from sandbox import terminals

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "vm-terminal.sh"
KALI_SHELL = "10.31.0.180 cr-srv-1 kali"
WAF_SHELL = "10.31.0.181 cr-srv-2 analyst"


def fakes(tmp_path, **bodies):
    for name, body in {"sleep": '[ "$1" != 3 ] || exit 0; exec /bin/sleep "$@"', **bodies}.items():
        (tmp_path / name).write_text(f"#!/bin/sh\n{body}\n")
        (tmp_path / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "TERMINAL_LOG": str(tmp_path / "terminal.log")}
    env.pop("TERMINAL_KEEP", None)
    return env


def opened(tmp_path, *given, lookup=KALI_SHELL, **bodies):
    asked, seen = tmp_path / "python-argv", tmp_path / "ssh-argv"
    env = fakes(tmp_path, python=f'printf "%s\\n" "$@" > {asked}; echo "{lookup}"',
                ssh=f'printf "%s\\n" "$@" > {seen}', **bodies)
    ran = subprocess.run(["sh", str(SCRIPT), *given], capture_output=True, text=True, env=env)
    return ran, asked, seen


def remote_command(seen):
    return seen.read_text().split("\n")[-2]


def test_the_attack_player_gets_a_login_shell_as_the_kali_learner_account_on_the_address_its_grant_names(tmp_path):
    ran, asked, seen = opened(tmp_path, "cr-kali", "attack", "3")

    assert asked.read_text().split("\n")[1:3] == ["attack", "3"]
    argv = seen.read_text().split("\n")
    assert "ubuntu@10.31.0.180" in argv and "HostKeyAlias=cr-srv-1" in argv
    assert "UserKnownHostsFile=/data/ssh/known_hosts" in argv
    assert remote_command(seen).startswith("sudo -i -u kali ") and remote_command(seen).endswith(" bash -l")


def test_the_defence_player_gets_the_waf_as_analyst_and_never_as_root(tmp_path):
    ran, asked, seen = opened(tmp_path, "cr-waf", "defence", "3", lookup=WAF_SHELL)

    assert asked.read_text().split("\n")[1:3] == ["defence", "3"]
    assert "ubuntu@10.31.0.181" in seen.read_text().split("\n")
    shell = remote_command(seen)
    assert shell.startswith("sudo -i -u analyst ") and shell.endswith(" bash -l")
    assert not shell.startswith("sudo -i env"), "a plain sudo -i is a root shell on the WAF"


def test_the_defence_player_s_ids_terminal_looks_up_the_sensor_grant_and_opens_as_analyst(tmp_path):
    ran, asked, seen = opened(tmp_path, "cr-infra", "ids", "3", lookup="10.31.0.182 cr-srv-3 analyst")

    assert asked.read_text().split("\n")[1:3] == ["ids", "3"]
    assert "ubuntu@10.31.0.182" in seen.read_text().split("\n")
    assert remote_command(seen).startswith("sudo -i -u analyst ")


def test_the_lookup_asks_the_running_platform_through_the_script_beside_it_not_a_fresh_django(tmp_path):
    ran, asked, seen = opened(tmp_path, "cr-kali", "attack", "3")

    assert asked.read_text().split("\n")[0] == str(SCRIPT.parent / "terminal_shell.py")


def test_a_refused_lookup_ends_the_shell_without_ssh_and_tells_the_learner_one_plain_line(tmp_path):
    reached = tmp_path / "ssh-reached"
    env = fakes(tmp_path, python="echo 'round 7 gives the defence player no terminal: not_a_player' >&2; exit 1",
                ssh=f"touch {reached}")

    ran = subprocess.run(["sh", str(SCRIPT), "cr-waf", "defence", "7"], capture_output=True, text=True, env=env)

    assert ran.returncode != 0 and not reached.exists()
    assert len(ran.stdout.splitlines()) == 1 and ran.stdout.strip()
    assert "not_a_player" not in ran.stdout and ran.stderr == ""
    assert "not_a_player" in (tmp_path / "terminal.log").read_text(), "the cause went nowhere"


def test_a_terminal_without_a_player_side_or_a_round_opens_nothing(tmp_path):
    for given in (("cr-kali",), ("cr-kali", "attack"), ("cr-kali", "attack", "3;id"), ("cr-kali", "root", "3")):
        ran, asked, seen = opened(tmp_path, *given)

        assert ran.returncode == 1, given
        assert not asked.exists() and not seen.exists(), given


def test_an_account_the_lookup_did_not_name_cleanly_opens_nothing(tmp_path):
    ran, asked, seen = opened(tmp_path, "cr-waf", "defence", "3", lookup="10.31.0.181 cr-srv-2 analyst;id")

    assert ran.returncode == 1 and not seen.exists()


def test_an_ssh_that_cannot_connect_ends_in_one_plain_line_without_its_cause(tmp_path):
    env = fakes(tmp_path, python=f"echo '{KALI_SHELL}'",
                ssh="echo 'ssh: connect to host 10.31.0.180 port 22: Connection timed out' >&2; exit 255")

    ran = subprocess.run(["sh", str(SCRIPT), "cr-kali", "attack", "3"], capture_output=True, text=True, env=env)

    assert ran.returncode == 1
    assert len(ran.stdout.splitlines()) == 1 and ran.stdout.strip()
    assert "Connection timed out" not in ran.stdout + ran.stderr
    assert "Connection timed out" in (tmp_path / "terminal.log").read_text()


def test_a_kept_terminal_reattaches_to_one_tmux_session_per_player_so_a_reload_keeps_the_run(tmp_path):
    seen = tmp_path / "tmux-argv"
    env = {**fakes(tmp_path, tmux=f'printf "%s\\n" "$@" > {seen}', ssh="exit 0"), "TERMINAL_KEEP": "1"}
    env.pop("TMUX", None)

    subprocess.run(["sh", str(SCRIPT), "cr-waf", "defence", "3"], capture_output=True, text=True, env=env)

    assert seen.read_text().split("\n")[:-1] == [
        "-L", "defence-3", "-f", str(SCRIPT.parent / "tmux.conf"), "new-session", "-A", "-s", "defence-3",
        str(SCRIPT), "cr-waf", "defence", "3"]


def test_each_kept_terminal_runs_its_own_tmux_server_so_no_session_can_reach_another(tmp_path):
    seen = tmp_path / "tmux-argv"
    env = {**fakes(tmp_path, tmux=f'printf "%s\\n" "$@" >> {seen}', ssh="exit 0"), "TERMINAL_KEEP": "1"}
    env.pop("TMUX", None)

    subprocess.run(["sh", str(SCRIPT), "cr-waf", "defence", "3"], capture_output=True, text=True, env=env)
    subprocess.run(["sh", str(SCRIPT), "cr-kali", "attack", "4"], capture_output=True, text=True, env=env)

    argv = seen.read_text().split("\n")
    sockets = [argv[at + 1] for at, word in enumerate(argv) if word == "-L"]
    assert sockets == ["defence-3", "attack-4"]


def test_the_shell_s_clock_is_korean_time_even_in_a_box_without_a_time_zone_database(tmp_path):
    ran, asked, seen = opened(tmp_path, "cr-waf", "defence", "3", lookup=WAF_SHELL)
    zone = next(word.removeprefix("TZ=") for word in shlex.split(remote_command(seen)) if word.startswith("TZ="))
    offset = subprocess.run(["date", "+%z"], capture_output=True, text=True,
                            env={"TZ": zone, "TZDIR": str(tmp_path / "no-zoneinfo")}).stdout.strip()
    shown = subprocess.run(["date", "+%Z"], capture_output=True, text=True,
                           env={"TZ": zone, "TZDIR": str(tmp_path / "no-zoneinfo")}).stdout.strip()

    assert "/" not in zone and offset == "+0900" and shown == "+09", "the WAF image has no tzdata, so TZ=Asia/Seoul read as UTC"


def test_an_open_shell_is_never_asked_about_again_since_the_round_s_end_closes_it(tmp_path):
    checks = tmp_path / "checks"
    env = fakes(tmp_path, python=f'echo x >> {checks}; echo "{KALI_SHELL}"', ssh="/bin/sleep 1")

    ran = subprocess.run(["sh", str(SCRIPT), "cr-kali", "attack", "3"], capture_output=True, text=True, env=env,
                         timeout=10)

    assert ran.returncode == 0
    assert len(checks.read_text().splitlines()) == 1, "the open shell asked the platform again on a timer"
    assert "while sleep" not in SCRIPT.read_text() and "terminal_shell.py" not in SCRIPT.read_text().split("ssh $options")[1]


def test_the_seats_whose_terminals_the_platform_closes_are_the_seats_the_script_opens():
    script = SCRIPT.read_text()

    assert f"  {'|'.join(terminals.SIDES)}) ;;" in script
    assert '-L "${side}-${round}"' in script and terminals.server("defence", 3) == "defence-3"


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is not installed here")
def test_closing_a_round_s_terminals_ends_its_kept_shell_and_the_ssh_under_it(tmp_path, monkeypatch):
    started, ended = tmp_path / "ssh-started", tmp_path / "ssh-ended"
    env = {**fakes(tmp_path, python=f'echo "{KALI_SHELL}"',
                   ssh=f"trap 'touch {ended}; exit 255' HUP TERM; touch {started}; "
                       "while :; do /bin/sleep 1; done"),
           "TMUX_TMPDIR": str(tmp_path)}
    env.pop("TMUX", None)
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    subprocess.run(["tmux", "-L", "attack-12", "-f", "/dev/null", "new-session", "-d", "-s", "attack-12",
                    "sh", str(SCRIPT), "cr-kali", "attack", "12"], env=env, check=True)
    try:
        waited_for(started.exists)

        closed = terminals.close(12, run=subprocess.run)

        waited_for(ended.exists)
        assert closed == ["attack"]
        assert subprocess.run(["tmux", "-L", "attack-12", "has-session"], env=env,
                              capture_output=True).returncode != 0
    finally:
        subprocess.run(["tmux", "-L", "attack-12", "kill-server"], env=env, capture_output=True)


def waited_for(done, seconds: float = 10.0) -> None:
    until = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < until, "it never happened"
        time.sleep(0.05)
