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

from sandbox import declaration, fabric, openstack
from sandbox.runner import RangeUnavailable, Segment

SSHD = shutil.which("sshd") or "/usr/sbin/sshd"
FIRST_BOOT = "2026-09-23T10:00:00.000000"


def keygen(path: pathlib.Path) -> pathlib.Path:
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)], check=True)
    return path


class OnThePort(openstack.OpenStack):
    def _config(self, written, address):
        super()._config(written, address)
        written.write_text(self.port_and_known_hosts + written.read_text())
        return written


class Host:
    def __init__(self, home: pathlib.Path):
        self.home, self.key, self.daemon = home, keygen(home / "client"), None
        (home / "bin").mkdir()
        (home / "bin" / "sudo").write_text('#!/bin/sh\nexec "$@"\n')
        (home / "bin" / "sudo").chmod(0o755)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]

    def answers_with(self, host_key: str) -> None:
        self.stop()
        config = self.home / f"sshd_config-{host_key}"
        config.write_text(
            f"Port {self.port}\nListenAddress 127.0.0.1\nHostKey {keygen(self.home / host_key)}\n"
            f"AuthorizedKeysFile {self.home / 'client.pub'}\nPasswordAuthentication no\nKbdInteractiveAuthentication no\n"
            f"UsePAM no\nStrictModes no\nPermitUserRC no\nPidFile {self.home / 'sshd.pid'}\n"
            f"SetEnv ZDOTDIR={self.home} PATH={self.home / 'bin'}:/usr/bin:/bin:/usr/sbin:/sbin\n")
        self.daemon = subprocess.Popen([SSHD, "-D", "-e", "-f", str(config)], stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and self.daemon.poll() is None:
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", self.port)) == 0:
                    return
            time.sleep(0.05)
        pytest.fail(f"{SSHD} did not listen on {self.port}")

    def stop(self) -> None:
        if self.daemon is None:
            return
        for pid in descendants(self.daemon.pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.daemon.kill()
        self.daemon.wait()

    def adapter(self, server_id="target-1", launched_at=FIRST_BOOT, **cloud) -> openstack.OpenStack:
        network = fabric.network_name(fabric.MANAGEMENT)
        networks = [{"id": "net-mgmt", "name": network, "tags": [f"{openstack.SEGMENT_TAG}=mgmt"]}]
        servers = [{"id": server_id, "name": "cr-slot-1-target", "metadata": {"cr_slot": "1", "cr_node": "cr-target"},
                    openstack.LAUNCHED: launched_at,
                    "addresses": {network: [{"addr": "127.0.0.1", openstack.FIXED: "fixed"}]}}]
        reach = openstack.Cloud(**{
            "keystone": "http://keystone.invalid", "neutron": "http://neutron.invalid", "nova": "http://nova.invalid",
            "project": "cr", "user": "cr", "ssh_user": pwd.getpwuid(os.getuid()).pw_name, "ssh_key": str(self.key),
            **cloud})
        reached = OnThePort(
            replace(declaration.read(), origins=(), segments=(Segment(id="mgmt", name="Management"),)), reach,
            get=lambda call: {"networks": networks} if "/v2.0/networks" in call else {"servers": servers}, wargame="w1")
        reached.port_and_known_hosts = (f"Port {self.port}\nUserKnownHostsFile {self.home / 'known_hosts'}\n"
                                        f"ControlMaster no\nControlPath none\n")
        return reached

    def run(self, argv, **given):
        return self.adapter().runner("site")(argv, **given)


def descendants(pid: int) -> list[int]:
    children = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
    return [found for child in map(int, children) for found in (child, *descendants(child))]


@pytest.fixture
def host(tmp_path):
    here = Host(tmp_path)
    here.answers_with("host-a")
    yield here
    here.stop()


def test_a_command_reaches_the_host_as_the_arguments_it_was_and_never_as_ssh_s_own_options(host):
    landed = host.home / "ran-on-the-platform"

    assert host.run(["printf", "%s\\n", "a b", "c;d", "$HOME"]).output == "a b\nc;d\n$HOME\n"
    assert host.run(["-oProxyCommand=/usr/bin/touch", str(landed)]).exit_code == 127 and not landed.exists(), (
        "ssh reads options after the destination too, and ran this one on the platform itself")


def test_bytes_cross_unchanged_both_ways_and_what_ssh_says_of_a_new_host_is_no_output(host):
    sent = b"\x89PNG\r\n\x1a\n\xff\x00\xfe"

    ran = host.run(["sh", "-c", "cat; printf '\\r\\n\\377'"], stdin=sent)

    assert (ran.exit_code, ran.stdout) == (0, sent + b"\r\n\xff")
    assert host.run(["printf", "\\352\\270\\200\\r\\n\\377"]).output == "\uae00\r\n\ufffd", (
        "the site pane splits an HTTP answer at its first blank CRLF line")


@pytest.mark.parametrize("script, exit_code, output", [
    ("exit 3", 3, ""), ("echo tried >&2; exit 255", 255, "tried\n"), ("kill -9 $$", 128 + signal.SIGKILL, None)])
def test_the_exit_code_is_the_command_s_though_ssh_fails_with_255_too(host, script, exit_code, output):
    ran = host.run(["sh", "-c", script])

    assert ran.exit_code == exit_code and output in (None, ran.output)


@pytest.mark.parametrize("instance, reached", [
    ({}, False), ({"launched_at": "2026-09-23T11:30:00.000000"}, True), ({"server_id": "kali-2"}, True)],
    ids=["the same one", "rebuilt", "a new one"])
def test_another_host_key_is_refused_unless_the_instance_was_rebuilt_or_is_a_new_one(host, instance, reached):
    assert host.run(["true"]).ok
    host.answers_with("host-b")

    runner = host.adapter(**instance).runner("site")

    if reached:
        assert runner(["true"]).ok, "a range is rebuilt constantly on the same addresses"
    else:
        with pytest.raises(RangeUnavailable, match="Host key verification failed"):
            runner(["true"])


def test_a_command_that_outlives_its_timeout_is_named_as_such(host):
    with pytest.raises(RangeUnavailable, match="did not finish within 1s"):
        host.run(["sleep", "5"], timeout=1)


def test_host_keys_are_kept_beside_the_platform_s_key_so_they_outlive_the_container(tmp_path):
    reached = Host(tmp_path).adapter(ssh_key=str(tmp_path / "ssh" / "id_ed25519"))

    written = reached._config(tmp_path / "written_config", "10.0.0.5").read_text()

    assert f'UserKnownHostsFile "{tmp_path / "ssh" / "known_hosts"}"' in written
