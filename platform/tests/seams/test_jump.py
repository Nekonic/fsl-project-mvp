import subprocess

import pytest

from cr.config import JumpConfig
from sandbox import jump
from sandbox.runner import Ran, RangeUnavailable
from testing.fakes import FakeRunner

KALI = "10.20.0.5"
PUBLIC = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"


@pytest.fixture
def config(tmp_path):
    return JumpConfig(directory=str(tmp_path / "jump"), port=2222, host="range.example")


def mode(path):
    return oct(path.stat().st_mode & 0o777)


def test_a_key_may_forward_only_to_its_player_s_box_ssh_port():
    assert jump.authorized_keys_line(PUBLIC, KALI, 7) == (
        f'restrict,port-forwarding,permitopen="{KALI}:22" {PUBLIC} cr-session-7')


@pytest.mark.parametrize("public, address, raised", [
    (PUBLIC, '10.0.0.1:22",permitopen="*:*', RangeUnavailable), (PUBLIC, "", RangeUnavailable),
    (PUBLIC, "fe80::1", RangeUnavailable), (f'{PUBLIC} x\nrestrict,permitopen="*:*" {PUBLIC}', KALI, ValueError)])
def test_a_key_or_an_address_that_is_not_exactly_one_never_reaches_the_keys_file(public, address, raised):
    with pytest.raises(raised):
        jump.authorized_keys_line(public, address, 7)


def test_the_jump_takes_only_the_platform_s_keys_and_gives_no_shell(config):
    sshd = dict(line.split(" ", 1) for line in jump.sshd_config(config).splitlines())

    assert sshd["Port"] == "2222" and sshd["AuthorizedKeysFile"] == "none"
    assert sshd["AuthorizedKeysCommand"] == f"/usr/bin/cat {jump.keys_file(config)}"
    assert (sshd["AllowUsers"], sshd["AuthenticationMethods"], sshd["PasswordAuthentication"]) == (
        jump.JUMP_USER, "publickey", "no")
    assert (sshd["AllowTcpForwarding"], sshd["PermitTTY"], sshd["ForceCommand"]) == ("local", "no", "/usr/sbin/nologin")


def test_each_player_holds_one_key_a_box_that_a_new_address_replaces_and_a_revoke_deletes(config):
    waf, other = jump.issue(7, KALI, config), jump.issue(8, "10.20.1.5", config)
    sensor = jump.issue(7, "10.20.1.9", config, "ids")
    assert jump.issue(7, KALI, config) == waf, "opening the page again keeps the key the player already saved"

    moved = jump.issue(7, "10.20.0.6", config)

    held = jump.private_key_file(moved.grant.name, config)
    assert moved.grant.public_key != waf.grant.public_key
    assert jump.keys_file(config).read_text().splitlines() == [other.grant.line, sensor.grant.line, moved.grant.line]
    assert (mode(jump.keys_file(config)), mode(held), mode(held.parent)) == ("0o600", "0o600", "0o700")
    assert [jump.granted(8, config), jump.granted(7, config), jump.granted(7, config, "ids")] == [
        other.grant, moved.grant, sensor.grant]
    assert jump.revoke(7, config) == moved.grant and not held.exists()
    assert jump.grants(config) == [other.grant, sensor.grant]
    assert jump.revoke(7, config) is None


def test_opening_access_grants_the_jump_and_the_box_account_and_closing_takes_both_back(config):
    box = FakeRunner()
    beside = jump.issue(4, "10.20.1.5", config)

    access = jump.open_access(3, KALI, box, "analyst", config)

    assert (access.host, access.port, access.user) == ("range.example", 2222, jump.JUMP_USER)
    assert (access.target_host, access.target_user) == (KALI, "analyst") and "PRIVATE KEY" in access.private_key
    assert box.sent[0].argv[:3] == ["sudo", "-u", "analyst"]
    assert box.sent[0].stdin == f"{jump.granted(3, config).public_key} cr-session-3\n"
    assert jump.close_access(3, lambda: box, "analyst", config) is not None
    assert jump.grants(config) == [beside.grant] and len(box.matching("authorized_keys")) == 2
    assert jump.close_access(3, lambda: box, "analyst", config) is None and len(box.sent) == 2


def test_a_key_the_box_refuses_leaves_no_jump_grant_behind(config):
    with pytest.raises(RangeUnavailable):
        jump.open_access(3, KALI, FakeRunner().answer("authorized_keys", "no such user", 1), "analyst", config)

    assert jump.grants(config) == []


FAKE_TOOLS = {
    "id": 'grep -qx "$2" "$STATE/accounts"',
    "crontab": 'echo "crontab $*" >> "$STATE/ran"',
    "atq": 'printf "7\\tThu Nov 20 10:00 2026 a analyst\\n8\\tThu Nov 20 10:05 2026 a kali\\n"',
    "atrm": 'echo "atrm $*" >> "$STATE/ran"',
    "loginctl": 'echo "loginctl $*" >> "$STATE/ran"',
    "pkill": ('echo "pkill $*" >> "$STATE/ran"; [ -s "$STATE/unkillable" ] && exit 0\n'
              'grep -q "^$3 " "$STATE/processes" || exit 1\n'
              'grep -v "^$3 " "$STATE/processes" > "$STATE/left"\n'
              'cat "$STATE/respawn" >> "$STATE/left"; : > "$STATE/respawn"; mv "$STATE/left" "$STATE/processes"'),
    "pgrep": 'grep -q "^$2 " "$STATE/processes"',
    "sleep": ":",
}


@pytest.fixture
def waf_box(tmp_path):
    tools, state = tmp_path / "bin", tmp_path / "state"
    tools.mkdir()
    state.mkdir()
    for name, body in FAKE_TOOLS.items():
        (tools / name).write_text(f"#!/bin/sh\n{body}\n")
        (tools / name).chmod(0o755)
    for name, text in {"accounts": "analyst\nkali\n", "processes": "analyst nohup\nkali bash\n",
                       "respawn": "analyst forked\n", "unkillable": "", "ran": ""}.items():
        (state / name).write_text(text)

    def box(argv, stdin=None, timeout=60.0):
        done = subprocess.run(argv[1:], capture_output=True, text=True, timeout=timeout,
                              env={"PATH": f"{tools}:/usr/bin:/bin", "STATE": str(state)})
        return Ran(exit_code=done.returncode, output=done.stdout + done.stderr)

    return box, state


def test_ending_an_account_kills_what_it_left_even_respawned_and_clears_its_jobs_beside_another_account_s(waf_box):
    box, state = waf_box

    jump.end_account(box, "analyst")

    assert (state / "processes").read_text() == "kali bash\n"
    assert {"crontab -r -u analyst", "atrm 7", "loginctl disable-linger analyst", "loginctl terminate-user analyst"} <= set(
        (state / "ran").read_text().splitlines())


def test_an_account_that_outlives_every_kill_is_an_error_and_one_that_is_not_there_is_none(waf_box):
    box, state = waf_box
    jump.end_account(box, "nobody")
    assert (state / "ran").read_text() == ""

    (state / "unkillable").write_text("1")
    with pytest.raises(RangeUnavailable, match="end what analyst left running"):
        jump.end_account(box, "analyst")


SECRET = "root:$6$hash:20000:0:99999:7:::\n"


@pytest.fixture
def keys_box(tmp_path):
    home, held = tmp_path / "home" / "analyst", tmp_path / "root-only"
    tools, account_tools = tmp_path / "keys-bin", tmp_path / "account-bin"
    for folder in (home, held, tools, account_tools):
        folder.mkdir(parents=True)
    (held / "shadow").write_text(SECRET)
    stubs = {
        tools / "getent": f'[ "$1 $2" = "passwd analyst" ] && echo "analyst:x:1001:1001::{home}:/bin/bash"',
        tools / "chown": "exit 0",
        account_tools / "chmod": f'for arg; do case "$(realpath -m -- "$arg")" in {held}|{held}/*) '
                                 'echo "chmod: $arg: Operation not permitted" >&2; exit 1;; esac; done\n'
                                 'exec /usr/bin/chmod "$@"',
    }
    for tool, body in stubs.items():
        tool.write_text(f"#!/bin/sh\n{body}\n")
        tool.chmod(0o755)

    def box(argv, stdin=None, timeout=60.0):
        as_root = argv[:3] != ["sudo", "-u", "analyst"]
        command = argv[1:] if as_root else argv[3:]
        assert argv[0] == "sudo" and command[:2] == ["sh", "-c"], argv
        held.chmod(0o755 if as_root else 0o555)
        (held / "shadow").chmod(0o600 if as_root else 0o000)
        done = subprocess.run(command, input=stdin, capture_output=True, text=True, timeout=timeout,
                              env={"PATH": f"{tools}:/usr/bin:/bin" if as_root else f"{account_tools}:{tools}:/usr/bin:/bin"})
        modes = (mode(held), mode(held / "shadow"))
        assert modes == (("0o755", "0o600") if as_root else ("0o555", "0o0")), f"a link led the script to {modes}"
        held.chmod(0o755)
        (held / "shadow").chmod(0o600)
        return Ran(exit_code=done.returncode, output=done.stdout + done.stderr)

    return box, home, held


@pytest.mark.parametrize("linked", [".ssh/authorized_keys.new", ".ssh/authorized_keys", ".ssh"])
@pytest.mark.parametrize("change", ["authorize", "drop"])
def test_a_link_the_account_plants_leads_the_key_edit_to_nothing_the_account_could_not_touch(keys_box, linked, change):
    box, home, held = keys_box
    if linked != ".ssh":
        (home / ".ssh").mkdir(mode=0o700)
    (home / linked).symlink_to(held if linked == ".ssh" else held / "shadow")

    try:
        if change == "authorize":
            jump.authorize_key(box, PUBLIC, "cr-session-4", "analyst")
        else:
            jump.drop_key(box, "cr-session-4", "analyst")
    except RangeUnavailable:
        pass

    assert [path.name for path in held.iterdir()] == ["shadow"] and (held / "shadow").read_text() == SECRET
    assert [path for path in home.rglob("*") if path.is_file() and not path.is_symlink()
            and SECRET.strip() in path.read_text()] == []


def test_a_key_is_added_beside_and_dropped_from_the_account_s_own_keys_closed_to_everyone_else(keys_box):
    box, home, _ = keys_box
    keys = home / ".ssh" / "authorized_keys"

    for name in ("cr-session-9", "cr-session-4"):
        jump.authorize_key(box, PUBLIC, name, "analyst")
    assert keys.read_text() == f"{PUBLIC} cr-session-9\n{PUBLIC} cr-session-4\n"
    assert (mode(keys), mode(keys.parent)) == ("0o600", "0o700")

    jump.drop_key(box, "cr-session-4", "analyst")
    assert keys.read_text() == f"{PUBLIC} cr-session-9\n"
