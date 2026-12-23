import ipaddress
import pathlib
import re
import shlex
import socket
import struct
import subprocess
import sys
import threading
import time

import pytest
import yaml

from cr.config import RANGE_TEMPLATE
from sandbox import declaration, stack_plan

ROOT = pathlib.Path(__file__).resolve().parents[3]
DECLARED = declaration.read()
COLLECTOR = "10.31.0.2"
NTP = f"[Time]\nNTP={COLLECTOR}\nPollIntervalMaxSec=32\n"


def planned(wargame="w1", slot=2, **given):
    return stack_plan.plan(DECLARED.definitions[wargame], slot, DECLARED.origins, DECLARED.default_origin, COLLECTOR, **given)


def booting(role, wargame="w1", **given):
    [node] = [one for one in planned(wargame, **given).nodes if one.role == role]
    assert node.user_data.startswith("#cloud-config\n")
    assert len(node.user_data.encode()) * 4 // 3 < stack_plan.USER_DATA_LIMIT
    return yaml.safe_load(node.user_data)


def env_of(role, wargame="w1", **given):
    written = {entry["path"]: entry["content"] for entry in booting(role, wargame, **given)["write_files"]}
    return dict(line.split("=", 1) for line in shlex.split(written[stack_plan.SLOT_ENV], posix=True))


@pytest.mark.parametrize("wargame, slot, given, site", [
    ("w1", 2, {}, "w1.range.fsl.aps.or.kr"), ("w2", 3, {}, "w2.range.fsl.aps.or.kr"),
    ("w1", 1, {"site": "w1.range.example.org"}, "w1.range.example.org")])
def test_each_node_is_told_its_own_slot_s_wargame_site_and_addresses(wargame, slot, given, site):
    envs = {role: env_of(role, wargame, slot=slot, **given) for role in stack_plan.ROLES}

    origins, customers = envs["kali"].pop("ORIGINS").split(), envs["infra"].pop("CUSTOMERS").split()
    assert envs["kali"]["INTERNET_ADDRESS"] == "5.188.10.10" and origins[0] == "5.188.10.10/24"
    assert envs["infra"] == {
        "SLOT": str(slot), "WAF_FRONT": "10.30.0.247", "UPSTREAM": "5.188.10.10", "SENSED": "10.30.0.1",
        "LOG_SERVER": "172.29.0.10", "COLLECTOR": COLLECTOR, "SITES": site}
    assert envs["waf"] == {"GATEWAY": "10.30.0.1", "LOG_SERVER": "172.29.0.10", "WARGAME": wargame, "SITE": site,
                           "SITE_UPSTREAM": "10.30.128.59:80", "SITE_SCHEME": "http"}
    assert envs["target"] == {"WARGAME": wargame, "SITE_ADDRESS": "10.30.128.59", "SITE_PORT": "80", "SITE_NAME": site}
    assert planned(wargame, slot).ports == planned(wargame, 7).ports, "slots differ by their networks alone"
    assert customers


def test_kali_holds_one_address_of_each_origin_and_the_customers_every_other_one_off_kali_s_default_network():
    kali = [one.partition("/")[0] for one in env_of("kali")["ORIGINS"].split()]
    customers = env_of("infra")["CUSTOMERS"].split()
    default = next(origin for origin in DECLARED.origins if origin.id == DECLARED.default_origin)

    assert len(kali) == len([origin for origin in DECLARED.origins if origin.attacker]) and "73.0.0.10" in kali
    assert len(customers) == sum(origin.addresses - origin.attacker for origin in DECLARED.origins if origin is not default)
    assert not set(kali) & set(customers) and "73.0.0.11" in customers
    assert not [one for one in customers if ipaddress.ip_address(one) in ipaddress.ip_network(default.subnet)]


def test_the_sensor_reads_the_router_s_dmz_nic():
    [read] = [one for one in planned().ports if one.sensor]

    assert (read.node, read.device, read.lan, read.sensor, read.address) == (
        "cr-infra", "cr-edge", "dmz", "cr-ids", "10.30.0.1")


def stubbed(folder, **bodies):
    folder.mkdir(parents=True)
    for name, body in bodies.items():
        (folder / name).write_text(f"#!/bin/sh\n{body}\n")
        (folder / name).chmod(0o755)
    return f"{folder}:/usr/bin:/bin"


UNITS = {"kali": "slot-boot.service", "waf": "slot-boot.service nginx.service",
         "infra": "slot-boot.service sensor.service nginx.service"}
CLOCK_OFF = "the clock did not come within 0.1 s of 10.31.0.2"


@pytest.mark.parametrize("role, failing, said", [
    *((role, None, None) for role in stack_plan.ROLES), *((role, "systemctl", "unit failed") for role in UNITS),
    *((role, "python3", CLOCK_OFF) for role in stack_plan.ROLES), ("waf", "timeout", "10.30.128.59:80 did not answer"),
    ("target", "timeout", "10.30.128.59:80 did not answer"), ("infra", "suricatasc", ""), ("infra", "curl", "")])
def test_a_node_says_ready_only_once_its_units_its_site_and_its_clock_are(role, failing, said, tmp_path):
    script = booting(role)["runcmd"][1][2]
    bodies = dict.fromkeys(("systemctl", "timeout", "suricatasc", "curl", "python3", "sleep"), "exit 0")
    bodies.update(logger=f'echo "$*" >> {tmp_path}/told', seq="echo 1 2 3 4 5")
    if failing:
        bodies[failing] = f"echo '{said}'; exit 1"
    bodies["systemctl"] = f'echo "$*" >> {tmp_path}/asked\n{bodies["systemctl"]}'
    path = stubbed(tmp_path / "stubs", **bodies)

    subprocess.run(["sh", "-c", script.replace(stack_plan.STATE, str(tmp_path / "cr"))], timeout=30, env={"PATH": path})

    marks = {one.name for one in (tmp_path / "cr").iterdir()} & {"ready", "failed"}
    assert marks == ({"failed"} if failing else {"ready"})
    assert not failing or said in (tmp_path / "cr/failed").read_text()
    assert not failing or ("did not answer" in (tmp_path / "cr/failed").read_text()) is (failing == "timeout"), (
        "a site nobody asked is not said to be silent")
    if role == "target":
        assert not (tmp_path / "told").exists(), "the target has no way to the infra"
    else:
        assert (tmp_path / "told").read_text() == f"-t cr_notice {'failed' if failing else 'ready'}\n"
        assert (tmp_path / "asked").read_text().splitlines()[0] == f"start {UNITS[role]}"


UNIT_STATUS = """\
\u25cf nginx.service - web
     Active: active (running) since Wed 2026-12-23 06:25:01 UTC; 3s ago
   Main PID: 912 (nginx)

Dec 23 06:25:02 cr-slot-1-waf nginx[912]: signal process started
{mark} slot-boot.service - The slot's own addresses
     Active: failed (Result: exit-code) since Wed 2026-12-23 06:25:01 UTC; 4s ago
Warning: The unit file changed on disk.

Dec 23 06:25:01 cr-slot-1-waf slot-boot[812]: writing the site
Dec 23 06:25:01 cr-slot-1-waf slot-boot[812]: nginx: [emerg] unexpected end of file, expecting ";" in /etc/x.conf:7
Dec 23 06:25:01 cr-slot-1-waf systemd[1]: slot-boot.service: Failed with result 'exit-code'.
"""


@pytest.mark.parametrize("failed, told", [
    *((UNIT_STATUS.format(mark=mark), 'slot-boot: writing the site; slot-boot: nginx: [emerg] unexpected end of file, '
                                      'expecting ";" in /etc/x.conf:7') for mark in stack_plan.UNIT_FAILED),
    (f"{CLOCK_OFF}\n{UNIT_STATUS.format(mark='x')}10.30.128.59:80 did not answer\n",
     f"{CLOCK_OFF}; 10.30.128.59:80 did not answer"),
    ("\x1b[31mred\n", "[31mred"), ("a" * 9000, "a" * stack_plan.TOLD_MOST), ("", "")], ids=[
        "the unit that failed", "in ASCII", "its own sentences first", "no control codes", "kept short", "nothing said"])
def test_a_failed_node_s_file_is_told_in_the_words_that_say_why(failed, told):
    assert stack_plan.told(failed) == told


@pytest.mark.parametrize("role, waits", [("kali", True), ("waf", True), ("infra", False)])
@pytest.mark.parametrize("refusals", [3, 10 ** 6])
def test_the_ready_notice_waits_for_the_infra_s_log_relay_but_not_for_ever(role, waits, refusals, tmp_path):
    script = booting(role)["runcmd"][1][2]
    relay = f"/{stack_plan.SHIPPED_PORT}'"
    assert (relay in script) is waits, "a refused rsyslog resumes 5 s later and the notice comes late and twice"
    (tmp_path / "tries").write_text("")
    path = stubbed(tmp_path / "stubs", **dict.fromkeys(("systemctl", "suricatasc", "curl", "python3"), "exit 0"),
                   timeout=(f'case "$*" in *{stack_plan.SHIPPED_PORT}*) echo x >> {tmp_path}/tries; '
                            f'[ $(wc -l < {tmp_path}/tries) -gt {refusals} ];; esac'),
                   logger=f'echo "$*" >> {tmp_path}/told')
    moved = script.replace(stack_plan.STATE, str(tmp_path / "cr")).replace(
        f"+ {stack_plan.RELAY_WAIT}))", f"+ {120 if refusals == 3 else 1}))").replace("sleep 1;", "sleep 0;")

    subprocess.run(["sh", "-c", moved], check=True, timeout=30, env={"PATH": path})

    assert (tmp_path / "told").read_text() == "-t cr_notice ready\n"
    if refusals == 3:
        assert len((tmp_path / "tries").read_text().split()) == (4 if waits else 0)


@pytest.mark.parametrize("role", stack_plan.ROLES)
def test_every_node_follows_the_platform_s_clock_from_its_first_boot_command_on(role, tmp_path):
    config = booting(role)
    drop_in = tmp_path / stack_plan.TIMESYNCD.lstrip("/")
    path = stubbed(tmp_path / "stubs", systemctl=f'echo "$*" >> {tmp_path}/asked')

    for _ in range(2):
        subprocess.run(["sh", "-c", config["bootcmd"][1][2].replace(stack_plan.TIMESYNCD, str(drop_in))], check=True,
                       env={"PATH": path})

    assert drop_in.read_text() == NTP and drop_in.stat().st_mode & 0o777 == 0o644
    assert (tmp_path / "asked").read_text() == "restart --no-block systemd-timesyncd\n" * 2
    written = {entry["path"]: entry for entry in config["write_files"]}
    assert written[stack_plan.TIMESYNCD]["content"] == NTP
    assert (written[stack_plan.CLOCK_CHECK]["content"], written[stack_plan.CLOCK_CHECK]["permissions"]) == (
        stack_plan.CLOCK_PROGRAM, "0755")
    assert f"python3 {stack_plan.CLOCK_CHECK} {COLLECTOR} {stack_plan.CLOCK_WAIT} 0.1 " in config["runcmd"][1][2]


class NtpServer:
    def __init__(self, ahead):
        self.ahead = ahead
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                asked, sender = self.socket.recvfrom(48)
            except OSError:
                return
            now = time.time() + self.ahead + 2208988800
            stamp = struct.pack("!II", int(now), int(now % 1 * 2 ** 32))
            self.socket.sendto(b"\x24\x02" + bytes(22) + asked[40:48] + stamp + stamp, sender)


@pytest.mark.parametrize("ahead, synchronized, passed, said", [
    (0.0, "yes", True, r"clock [+-]0\.0\d+ s off 127\.0\.0\.1\n"),
    (1.07, "yes", False, r"the clock did not come within 0\.1 s of 127\.0\.0\.1 .* synchronized yes, offset \+1\.0"),
    (0.0, "no", False, r"the clock did not come within .* synchronized no, offset [+-]0\.0"),
])
def test_a_clock_a_second_off_the_platform_s_or_not_yet_synchronized_is_not_ready(ahead, synchronized, passed, said, tmp_path):
    path = stubbed(tmp_path / "stubs", systemctl=f'echo "$*" >> {tmp_path}/asked',
                   timedatectl=f'case "$1" in show-timesync) echo 127.0.0.1;; *) echo {synchronized};; esac')
    server = NtpServer(ahead)
    program = stack_plan.CLOCK_PROGRAM.replace("PORT = 123", f"PORT = {server.port}")

    checked = subprocess.run([sys.executable, "-c", program, "127.0.0.1", "1", "0.1", "0"], capture_output=True,
                             text=True, timeout=30, env={"PATH": path})

    server.socket.close()
    assert (checked.returncode == 0) is passed and re.match(said, checked.stdout), checked.stdout
    if synchronized == "no":
        assert "restart systemd-timesyncd" in (tmp_path / "asked").read_text(), "a lost first request is asked again"


def test_every_node_is_named_by_its_role_and_takes_the_platform_s_ssh_beside_its_image_s_own_user():
    key = ("ubuntu", "ssh-ed25519 AAAA cr-platform")

    for role in stack_plan.ROLES:
        config = booting(role, manager=key)
        assert config["hostname"] == role
        assert config["users"] == ["default", {
            "name": "ubuntu", "shell": "/bin/bash", "sudo": "ALL=(ALL) NOPASSWD:ALL", "lock_passwd": True,
            "ssh_authorized_keys": [key[1]]}], "Kali's learners ssh in as its default user"


@pytest.mark.parametrize("wargame", ["w1", "w2"])
def test_kali_alone_names_its_one_site_at_the_router_on_every_boot(wargame, tmp_path):
    hosts, template = (tmp_path / path.lstrip("/") for path in stack_plan.HOSTS_FILES)
    template.parent.mkdir(parents=True)
    hosts.write_text("127.0.0.1 localhost\n121.134.88.42 w1.range.fsl.aps.or.kr\n121.134.88.42 w2.range.fsl.aps.or.kr\n")
    template.write_text("127.0.0.1 {{fqdn}}\n")
    commands = {role: booting(role, wargame)["bootcmd"][2:] for role in stack_plan.ROLES}
    [[_, _, command]] = commands.pop("kali")

    for path in stack_plan.HOSTS_FILES:
        command = command.replace(path, str(tmp_path / path.lstrip("/")))
    for _ in range(2):
        subprocess.run(["sh", "-c", command], check=True)

    named = f"121.134.88.42 {wargame}.range.fsl.aps.or.kr"
    assert hosts.read_text().splitlines() == ["127.0.0.1 localhost", named]
    assert template.read_text().splitlines() == ["127.0.0.1 {{fqdn}}", named]
    assert all(others == [] for others in commands.values())


def ports(topology, node):
    return topology["nodes"][node]["ports"]


@pytest.mark.parametrize("said, change", [
    *(("upstream", lambda topology, upstream=upstream: topology["devices"]["cr-waf"].update(upstream=upstream))
      for upstream in ("site:8000", "10.30.128.59", "10.99.0.5:80", "10.30.128.59:80; reboot")),
    ("its own node", lambda topology: (ports(topology, "cr-waf")[0].update(sensor="cr-ids"),
                                       ports(topology, "cr-infra")[1].pop("sensor"))),
    ("one NIC", lambda topology: ports(topology, "cr-infra")[2].update(sensor="cr-ids")),
    ("role 'sensor'", lambda topology: ports(topology, "cr-infra")[1].update(sensor="cr-edge")),
    ("outside dmz", lambda topology: ports(topology, "cr-waf")[0].update(address="10.99.0.1")),
    ("no fixed IP", lambda topology: ports(topology, "cr-waf")[0].pop("address")),
], ids=str)
def test_a_range_template_whose_parts_do_not_fit_is_refused(said, change):
    topology = yaml.safe_load((ROOT / RANGE_TEMPLATE).read_text())
    change(topology)

    with pytest.raises(ValueError, match=said):
        stack_plan._definition("odd", topology).check()
