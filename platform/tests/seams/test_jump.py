import subprocess
from pathlib import Path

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


def test_a_key_may_forward_only_to_its_player_s_box_ssh_port_and_nothing_else():
    line = jump.authorized_keys_line(PUBLIC, KALI, 7)

    assert line == f'restrict,port-forwarding,permitopen="{KALI}:22" {PUBLIC} cr-session-7'


@pytest.mark.parametrize("address", ['10.0.0.1:22",permitopen="*:*', "", "kali", "fe80::1"])
def test_an_address_that_is_not_one_ipv4_address_never_reaches_the_keys_file(address):
    with pytest.raises(RangeUnavailable):
        jump.authorized_keys_line(PUBLIC, address, 7)


def test_a_public_key_that_is_not_one_ed25519_key_never_reaches_the_keys_file():
    with pytest.raises(ValueError):
        jump.authorized_keys_line(f'{PUBLIC} x\nrestrict,permitopen="*:*" {PUBLIC}', KALI, 7)


def test_the_jump_accepts_only_keys_from_the_platform_and_forwards_without_a_shell():
    sshd = dict(line.split(" ", 1) for line in jump.sshd_config(JumpConfig(directory="/data/jump", port=2222)).splitlines())

    assert sshd["Port"] == "2222"
    assert sshd["AuthorizedKeysFile"] == "none"
    assert sshd["AuthorizedKeysCommand"] == "/usr/bin/cat /data/jump/authorized_keys"
    assert sshd["AllowUsers"] == jump.JUMP_USER
    assert (sshd["AuthenticationMethods"], sshd["PasswordAuthentication"]) == ("publickey", "no")
    assert (sshd["AllowTcpForwarding"], sshd["PermitTTY"], sshd["ForceCommand"]) == ("local", "no", "/usr/sbin/nologin")


@pytest.mark.skipif(not Path("/usr/sbin/sshd").exists(), reason="no sshd here to read the config")
def test_sshd_reads_the_rendered_config(tmp_path):
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(tmp_path / "ssh_host_ed25519_key")],
                   check=True)
    (tmp_path / "sshd_config").write_text(jump.sshd_config(JumpConfig(directory=str(tmp_path), port=2222)))

    read = subprocess.run(["/usr/sbin/sshd", "-t", "-f", str(tmp_path / "sshd_config")], capture_output=True, text=True)

    assert "Bad configuration option" not in read.stderr and "unsupported option" not in read.stderr, read.stderr


def test_asking_again_for_the_same_box_hands_back_the_key_already_issued(config):
    first = jump.issue(7, KALI, config)
    again = jump.issue(7, KALI, config)

    assert again == first
    assert jump.grants(config) == [first.grant]
    assert oct(jump.private_key_file(first.grant.name, config).stat().st_mode & 0o777) == "0o600"


def test_a_key_for_a_player_s_new_box_address_replaces_its_first_and_leaves_other_players_alone(config):
    first = jump.issue(7, KALI, config)
    other = jump.issue(8, "10.20.1.5", config)
    second = jump.issue(7, "10.20.0.6", config)

    assert first.grant.public_key != second.grant.public_key
    assert jump.keys_file(config).read_text().splitlines() == [other.grant.line, second.grant.line]
    assert oct(jump.keys_file(config).stat().st_mode & 0o777) == "0o600"
    assert jump.granted(8, config) == other.grant
    assert jump.revoke(7, config) == second.grant
    assert jump.grants(config) == [other.grant]
    assert not jump.private_key_file(second.grant.name, config).exists()
    assert jump.revoke(7, config) is None


def test_a_player_s_grant_on_a_second_box_stands_beside_the_first_and_is_revoked_apart(config):
    waf = jump.issue(7, KALI, config)
    sensor = jump.issue(7, "10.20.1.9", config, "ids")

    assert sensor.grant.line.endswith(" cr-session-7-ids")
    assert jump.grants(config) == [waf.grant, sensor.grant]
    assert jump.granted(7, config) == waf.grant and jump.granted(7, config, "ids") == sensor.grant
    assert jump.revoke(7, config, "ids") == sensor.grant
    assert jump.grants(config) == [waf.grant]


def test_no_keys_file_is_no_grants(config):
    assert jump.grants(config) == []


def test_box_keys_are_named_and_a_bad_name_is_refused():
    box = FakeRunner()

    jump.authorize_key(box, "ssh-ed25519 AAAA", "cr-session-4", "analyst")

    assert box.sent[0].stdin == "ssh-ed25519 AAAA cr-session-4\n"
    assert "getent passwd analyst" in box.sent[0].argv[-1]
    with pytest.raises(ValueError):
        jump.drop_key(box, "x; rm -rf /", "analyst")


def test_a_box_that_refuses_the_key_is_range_unavailable():
    with pytest.raises(RangeUnavailable):
        jump.authorize_key(FakeRunner().answer("authorized_keys", "no such user", 1), "ssh-ed25519 AAAA",
                           "cr-session-4", "analyst")


def test_a_key_the_box_refuses_leaves_no_jump_grant_behind(config):
    with pytest.raises(RangeUnavailable):
        jump.open_access(3, KALI, FakeRunner().answer("authorized_keys", "no such user", 1), "analyst", config)

    assert jump.granted(3, config) is None


def test_access_grants_the_jump_and_the_box_account_and_closing_takes_both_back(config):
    box = FakeRunner()

    access = jump.open_access(3, KALI, box, "analyst", config)

    assert (access.host, access.port, access.user) == ("range.example", 2222, jump.JUMP_USER)
    assert (access.target_host, access.target_user) == (KALI, "analyst")
    assert "PRIVATE KEY" in access.private_key
    assert jump.granted(3, config).address == KALI
    assert jump.close_access(3, lambda: box, "analyst", config) is not None
    assert jump.granted(3, config) is None
    assert len(box.matching("authorized_keys")) == 2
    assert jump.close_access(3, lambda: box, "analyst", config) is None


FAKE_TOOLS = {
    "id": 'grep -qx "$2" "$STATE/accounts"',
    "crontab": 'echo "$*" >> "$STATE/crontab"',
    "atq": 'cat "$STATE/atq"',
    "atrm": 'echo "$*" >> "$STATE/atrm"',
    "loginctl": 'echo "$*" >> "$STATE/loginctl"',
    "pkill": ('grep -q "^$3 " "$STATE/processes" || exit 1\n'
              'grep -v "^$3 " "$STATE/processes" > "$STATE/left" || true\n'
              'cat "$STATE/respawn" >> "$STATE/left"; : > "$STATE/respawn"\n'
              'mv "$STATE/left" "$STATE/processes"; echo "$*" >> "$STATE/pkill"'),
    "pgrep": 'grep -q "^$2 " "$STATE/processes"',
    "sleep": ":",
}


@pytest.fixture
def waf_box(tmp_path):
    tools, state = tmp_path / "bin", tmp_path / "state"
    tools.mkdir()
    state.mkdir()
    for name, body in FAKE_TOOLS.items():
        tool = tools / name
        tool.write_text(f"#!/bin/sh\n{body}\n")
        tool.chmod(0o755)
    (state / "accounts").write_text("analyst\nkali\n")
    (state / "atq").write_text("7\tThu Nov 20 10:00:00 2026 a analyst\n8\tThu Nov 20 10:05:00 2026 a kali\n"
                               "9\tThu Nov 20 11:00:00 2026 b analyst\n")
    (state / "processes").write_text("analyst 4100 nohup tail -f\nanalyst 4101 sleep 9999\nkali 5100 bash\n")
    (state / "respawn").write_text("")

    def box(argv, stdin=None, timeout=60.0):
        assert argv[:3] == ["sudo", "sh", "-c"]
        done = subprocess.run(["sh", "-c", argv[3]], input=stdin, capture_output=True, text=True, timeout=timeout,
                              env={"PATH": f"{tools}:/usr/bin:/bin", "STATE": str(state)})
        return Ran(exit_code=done.returncode, output=done.stdout + done.stderr)

    return box, state, tools


def left(state, name):
    found = state / name
    return found.read_text() if found.exists() else ""


def test_ending_the_account_kills_what_it_left_and_clears_its_cron_at_and_user_manager(waf_box):
    box, state, _ = waf_box
    (state / "respawn").write_text("analyst 4200 forked child\n")

    jump.end_account(box, "analyst")

    assert left(state, "processes") == "kali 5100 bash\n"
    assert left(state, "crontab") == "-r -u analyst\n"
    assert left(state, "atrm").split() == ["7", "9"]
    assert left(state, "loginctl").splitlines() == ["disable-linger analyst", "terminate-user analyst"]
    assert left(state, "pkill").splitlines() == ["-KILL -u analyst", "-KILL -u analyst"]


def test_an_account_with_nothing_left_ends_quietly(waf_box):
    box, state, _ = waf_box
    (state / "processes").write_text("kali 5100 bash\n")
    (state / "atq").write_text("")

    jump.end_account(box, "analyst")

    assert left(state, "atrm") == "" and left(state, "pkill") == ""
    assert left(state, "processes") == "kali 5100 bash\n"


def test_a_process_that_outlives_every_kill_is_range_unavailable(waf_box):
    box, state, tools = waf_box
    (tools / "pkill").write_text('#!/bin/sh\necho "$*" >> "$STATE/pkill"\n')

    with pytest.raises(RangeUnavailable, match="end what analyst left running"):
        jump.end_account(box, "analyst")
    assert len(left(state, "pkill").splitlines()) == 3


def test_a_box_without_the_account_has_nothing_to_end(waf_box):
    box, state, _ = waf_box

    jump.end_account(box, "nobody")

    assert left(state, "crontab") == "" and left(state, "pkill") == ""


def test_an_account_name_reaches_the_box_quoted():
    assert "'a b'" in jump.account_ended("a b")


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
        tools / "install": 'for arg; do shift; case "$skip$arg" in -o|-g) skip=1;; 1*) skip=;; *) set -- "$@" "$arg";; esac; '
                           'done\nexec /usr/bin/install "$@"',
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
        modes = (oct(held.stat().st_mode & 0o777), oct((held / "shadow").stat().st_mode & 0o777))
        assert modes == (("0o755", "0o600") if as_root else ("0o555", "0o0")), f"a link led the script to {modes}"
        held.chmod(0o755)
        (held / "shadow").chmod(0o600)
        return Ran(exit_code=done.returncode, output=done.stdout + done.stderr)

    return box, home, held


@pytest.mark.parametrize("linked", [".ssh/authorized_keys.new", ".ssh/authorized_keys", ".ssh"])
@pytest.mark.parametrize("change", ["authorize", "drop"])
def test_a_link_the_account_plants_in_its_home_leads_the_key_edit_to_nothing_the_account_could_not_touch(
        keys_box, linked, change):
    box, home, held = keys_box
    (home / ".ssh").mkdir(mode=0o700, exist_ok=linked != ".ssh")
    if linked == ".ssh":
        (home / ".ssh").rmdir()
    (home / linked).symlink_to(held if linked == ".ssh" else held / "shadow")

    try:
        if change == "authorize":
            jump.authorize_key(box, PUBLIC, "cr-session-4", "analyst")
        else:
            jump.drop_key(box, "cr-session-4", "analyst")
    except RangeUnavailable:
        pass

    assert sorted(path.name for path in held.iterdir()) == ["shadow"]
    assert (held / "shadow").read_text() == SECRET
    leaked = [path for path in home.rglob("*") if path.is_file() and not path.is_symlink()
              and SECRET.strip() in path.read_text()]
    assert leaked == []


def test_the_account_takes_and_drops_its_key_with_no_more_than_its_own_rights(keys_box):
    box, home, _ = keys_box
    (home / ".ssh").mkdir(mode=0o700)
    (home / ".ssh" / "authorized_keys").write_text(f"{PUBLIC} cr-session-9\n")

    jump.authorize_key(box, PUBLIC, "cr-session-4", "analyst")

    keys = home / ".ssh" / "authorized_keys"
    assert keys.read_text() == f"{PUBLIC} cr-session-9\n{PUBLIC} cr-session-4\n"
    assert oct(keys.stat().st_mode & 0o777) == "0o600"
    jump.drop_key(box, "cr-session-4", "analyst")
    assert keys.read_text() == f"{PUBLIC} cr-session-9\n"
    assert not (home / ".ssh" / "authorized_keys.new").exists()


def test_a_first_key_makes_the_account_s_ssh_folder_closed_to_everyone_else(keys_box):
    box, home, _ = keys_box

    jump.authorize_key(box, PUBLIC, "cr-session-4", "analyst")

    assert oct((home / ".ssh").stat().st_mode & 0o777) == "0o700"
    assert (home / ".ssh" / "authorized_keys").read_text() == f"{PUBLIC} cr-session-4\n"
