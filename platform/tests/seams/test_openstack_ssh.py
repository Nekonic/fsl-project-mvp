import os
import pathlib
import pwd
import shutil
import signal
import socket
import subprocess
import time
from dataclasses import replace

import pytest

from sandbox import declaration
from sandbox import fabric
from sandbox import openstack
from sandbox.runner import RangeUnavailable, Segment

pytestmark = pytest.mark.usefixtures("old_path_source")

SSHD = shutil.which("sshd") or "/usr/sbin/sshd"
TARGET = "wargames"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def keygen(path: pathlib.Path) -> pathlib.Path:
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)],
        check=True,
    )
    return path


def start_sshd(home: pathlib.Path, port: int, host_key: pathlib.Path):
    config = home / f"sshd_config-{host_key.name}"
    config.write_text(
        f"Port {port}\n"
        "ListenAddress 127.0.0.1\n"
        f"HostKey {host_key}\n"
        f"AuthorizedKeysFile {home / 'authorized_keys'}\n"
        "PasswordAuthentication no\n"
        "KbdInteractiveAuthentication no\n"
        "UsePAM no\n"
        "StrictModes no\n"
        "PermitUserRC no\n"
        f"SetEnv ZDOTDIR={home} PATH={home / 'bin'}:/usr/bin:/bin:/usr/sbin:/sbin\n"
        f"PidFile {home / 'sshd.pid'}\n"
    )
    said = home / f"sshd-{host_key.name}.log"
    with said.open("w") as log:
        daemon = subprocess.Popen(
            [SSHD, "-D", "-e", "-f", str(config)],
            stdout=subprocess.DEVNULL, stderr=log,
        )
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and daemon.poll() is None:
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return daemon
        time.sleep(0.05)
    daemon.kill()
    daemon.wait()
    pytest.fail(f"{SSHD} did not listen on {port}: {said.read_text()}")


def descendants(pid: int) -> list[int]:
    found = []
    listed = subprocess.run(
        ["pgrep", "-P", str(pid)], capture_output=True, text=True
    ).stdout.split()
    for child in map(int, listed):
        found += [child, *descendants(child)]
    return found


@pytest.fixture
def host(tmp_path):
    if not os.access(SSHD, os.X_OK):
        pytest.fail(
            f"these tests run the adapter against a real sshd and there is "
            f"none at {SSHD}"
        )
    client = keygen(tmp_path / "client")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "sudo").write_text('#!/bin/sh\nexec "$@"\n')
    (tmp_path / "bin" / "sudo").chmod(0o755)
    (tmp_path / "authorized_keys").write_text(
        (tmp_path / "client.pub").read_text()
    )
    port = free_port()
    daemon = start_sshd(tmp_path, port, keygen(tmp_path / "host-a"))
    (tmp_path / "ssh_config").write_text(
        f"Port {port}\n"
        f"UserKnownHostsFile {tmp_path / 'known_hosts'}\n"
        "ControlMaster no\n"
        "ControlPath none\n"
    )
    state = {"home": tmp_path, "port": port, "key": client, "daemon": daemon}
    yield state
    for pid in descendants(state["daemon"].pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    state["daemon"].kill()
    state["daemon"].wait()


FIRST_BOOT = "2026-09-23T10:00:00.000000"


def adapter(host, server_id="target-1", launched_at=FIRST_BOOT, **cloud) -> openstack.OpenStack:
    declared = replace(
        declaration.read(), origins=(), segments=(Segment(id="mgmt", name="Management"),)
    )
    network = fabric.network_name(fabric.MANAGEMENT)
    listed = {"networks": [{"id": "net-mgmt", "name": network, "tags": [f"{openstack.SEGMENT_TAG}=mgmt"]}]}
    servers = {
        "servers": [
            {
                "id": server_id,
                "name": "cr-slot-1-target",
                "metadata": {"cr_slot": "1", "cr_node": "cr-target"},
                openstack.LAUNCHED: launched_at,
                "addresses": {network: [{"addr": "127.0.0.1", openstack.FIXED: "fixed"}]},
            }
        ]
    }

    def get(call):
        if "/v2.0/networks" in call:
            return listed
        return servers

    reaching = openstack.Cloud(**{
        "keystone": "http://keystone.invalid",
        "neutron": "http://neutron.invalid",
        "nova": "http://nova.invalid",
        "project": "cr",
        "user": "cr",
        "ssh_user": pwd.getpwuid(os.getuid()).pw_name,
        "ssh_key": str(host["key"]),
        "ssh_config": str(host["home"] / "ssh_config"),
        **cloud,
    })
    return openstack.OpenStack(declared, reaching, get=get, wargame="w1")


def attacker(host):
    return adapter(host).runner(TARGET)


def test_an_argument_reaches_the_host_as_the_argument_it_was(host):
    ran = attacker(host)(["printf", "%s\\n", "a b", "c;d", "$HOME"])

    assert ran.output == "a b\nc;d\n$HOME\n", (
        "ssh appends the arguments to the command separated by spaces and "
        "hands the result to the remote shell, so without quoting 'a b' "
        "arrives as two arguments and 'c;d' runs d. An argv must "
        f"arrive exactly as it was passed: {ran.output!r}"
    )


def test_an_http_answer_comes_back_with_its_crlf_line_ends(host):
    ran = attacker(host)(["printf", "HTTP/1.1 200 OK\\r\\nSet-Cookie: a=b\\r\\n\\r\\n<p>\\352\\270\\200</p>"])

    assert ran.output == "HTTP/1.1 200 OK\r\nSet-Cookie: a=b\r\n\r\n<p>\uae00</p>", (
        "curl -i ends header lines with CRLF and the site pane splits the headers from the body at the "
        f"first blank CRLF line, so the runner must hand the bytes back as sent: {ran.output!r}"
    )


def test_an_argument_that_looks_like_an_option_stays_on_the_host(host):
    landed = host["home"] / "ran-on-the-platform"

    ran = attacker(host)(["-oProxyCommand=/usr/bin/touch", str(landed)])

    assert not landed.exists(), (
        "ssh reads options after the destination too, so a command starting "
        "with -o was taken as ProxyCommand and run on the platform itself"
    )
    assert ran.exit_code == 127, (
        f"on the host it is a command that does not exist, the way docker "
        f"exec would report it - not options for the shell that runs it: {ran}"
    )


@pytest.mark.parametrize("script, exit_code, output", [
    ("exit 3", 3, ""),
    ("echo tried >&2; exit 255", 255, "tried\n"),
    ("kill -9 $$", 128 + signal.SIGKILL, None),
])
def test_the_exit_code_is_the_command_s_as_docker_exec_reports_it(host, script, exit_code, output):
    ran = attacker(host)(["sh", "-c", script])

    assert (ran.exit_code, ran.output if output is not None else None) == (exit_code, output), (
        "ssh exits 255 both when it fails and when the command does; sqlmap "
        f"exits 255 on any unhandled exception, a tool that ran: {ran}"
    )


def test_a_host_met_for_the_first_time_takes_the_input_and_returns_only_the_command_s_output(host):
    ran = attacker(host)(["sh", "-c", "cat; printf 'a\\377b'"], stdin="alert http any\n")

    assert (ran.exit_code, ran.output) == (0, "alert http any\na\ufffdb"), (
        "every instance on a fresh cloud has a host key nobody has seen, what ssh "
        f"says about itself is not output, and bytes that are not UTF-8 must not raise: {ran}"
    )


def test_bytes_that_are_not_utf8_cross_the_runner_unchanged_both_ways(host):
    sent = b"\x89PNG\r\n\x1a\n\xff\x00\xfe"
    ran = attacker(host)(["sh", "-c", "cat; printf '\\377\\330\\377'"], stdin=sent)

    assert (ran.exit_code, ran.stdout) == (0, sent + b"\xff\xd8\xff"), (
        "the site pane proxies images and fonts, so a body must reach the box and come back "
        f"byte for byte, not decoded as UTF-8 with replacement: {ran.stdout!r}"
    )


def another_key_answers(host, name="host-b"):
    host["daemon"].kill()
    host["daemon"].wait()
    host["daemon"] = start_sshd(host["home"], host["port"], keygen(host["home"] / name))


def test_another_machine_at_an_instance_s_address_is_refused(host):
    assert attacker(host)(["true"]).exit_code == 0

    another_key_answers(host)

    with pytest.raises(RangeUnavailable, match="Host key verification failed"):
        adapter(host).runner(TARGET)(["true"])


@pytest.mark.parametrize("generation", [
    dict(launched_at="2026-09-23T11:30:00.000000"),
    dict(server_id="kali-2"),
])
def test_a_rebuilt_instance_or_a_new_one_on_an_old_address_is_reached_again(host, generation):
    assert attacker(host)(["true"]).exit_code == 0

    another_key_answers(host)

    assert adapter(host, **generation).runner(TARGET)(["true"]).exit_code == 0, (
        "a rebuild recreates the root disk and cloud-init makes new host keys, "
        "so every rebuild on a range that is rebuilt constantly locked the "
        "platform out of that role until someone edited known_hosts by hand"
    )


def test_host_keys_are_kept_beside_the_platform_s_key_so_they_outlive_the_container(tmp_path):
    (tmp_path / "ssh_config").write_text("")
    reached = adapter({"key": tmp_path / "ssh" / "id_ed25519", "home": tmp_path})

    written = reached._config(tmp_path / "written_config", "10.0.0.5").read_text()

    assert f'UserKnownHostsFile "{tmp_path / "ssh" / "known_hosts"}"' in written


def test_a_command_that_outlives_its_timeout_is_named_as_such(host):
    with pytest.raises(RangeUnavailable, match="did not finish within 1s"):
        attacker(host)(["sleep", "5"], timeout=1)
