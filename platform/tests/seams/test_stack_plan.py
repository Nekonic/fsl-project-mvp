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

from cr.config import RANGE_TEMPLATE, WafConfig
from sandbox import declaration
from sandbox import notices
from sandbox import stack_plan

ROOT = pathlib.Path(__file__).resolve().parents[3]
DECLARED = declaration.read()
COLLECTOR = "10.31.0.2"


def planned(wargame="w1", slot=2):
    return stack_plan.plan(DECLARED.definitions[wargame], slot, DECLARED.origins, DECLARED.default_origin, COLLECTOR)


def refused_template(change):
    topology = yaml.safe_load((ROOT / RANGE_TEMPLATE).read_text())
    change(topology)
    stack_plan._definition("odd", topology).check()


def written(node, path):
    assert node.user_data.startswith("#cloud-config\n")
    return next(entry["content"] for entry in yaml.safe_load(node.user_data)["write_files"] if entry["path"] == path)


def slot_env(node):
    return dict(line.split("=", 1) for line in shlex.split(written(node, stack_plan.SLOT_ENV), posix=True))


def test_every_wargame_plans_four_nodes_on_its_own_lans():
    assert tuple(DECLARED.definitions) == ("w1", "w2")
    for wargame in DECLARED.definitions:
        plan = planned(wargame)
        assert {node.role for node in plan.nodes} == set(stack_plan.ROLES)
        assert [lan.name for lan in plan.lans] == ["internet", "dmz", "web", "mgmt"]
        assert plan.logged == "mgmt"


def test_every_slot_stands_on_the_same_addresses_and_differs_only_by_its_networks():
    assert planned(slot=1).ports == planned(slot=7).ports, (
        "slots are told apart by their Neutron networks, not by per-slot address arithmetic")


def test_kali_has_one_internet_port_on_the_default_origin_and_the_origins_default_first():
    plan = planned()
    [kali] = [one for one in plan.ports if one.node == "cr-kali"]
    default = next(origin for origin in DECLARED.origins if origin.id == DECLARED.default_origin)

    assert kali.address == stack_plan.origin_addresses(default.subnet, 1)[0] == "5.188.10.10"
    assert kali.pairs == ("0.0.0.0/0",), (
        "max_allowed_address_pair is 10 on this cloud and the origins are 30 /24s; the slot's internet has "
        "no router, so the one pair reaches nothing outside the slot")
    assert default.subnet in next(lan.cidrs for lan in plan.lans if lan.name == "internet")
    env = slot_env(plan.node("cr-kali"))
    origins = env["ORIGINS"].split()
    assert env["INTERNET_ADDRESS"] == "5.188.10.10" and origins[0] == "5.188.10.10/24", (
        "ip addr on Kali lists its default source first")
    assert len(origins) == len([origin for origin in DECLARED.origins if origin.attacker]) and "73.0.0.10/24" in origins, (
        "Kali holds one address per origin; the rest belong to the customers on the infra box")


def test_the_infra_holds_every_customer_address_and_none_is_kali_s_or_on_the_default_origin():
    plan = planned()
    kali = {one.partition("/")[0] for one in slot_env(plan.node("cr-kali"))["ORIGINS"].split()}
    customers = slot_env(plan.node("cr-infra"))["CUSTOMERS"].split()
    default = next(origin for origin in DECLARED.origins if origin.id == DECLARED.default_origin)

    assert len(customers) == sum(origin.addresses - (1 if origin.attacker else 0)
                                 for origin in DECLARED.origins if origin is not default)
    assert not kali & set(customers)
    assert not any(ipaddress.ip_address(one) in ipaddress.ip_network(default.subnet) for one in customers)
    assert "73.0.0.11" in customers and "73.0.0.10" not in customers


def test_the_sensor_reads_the_router_s_dmz_nic_and_the_infra_finds_it_by_its_address():
    plan = planned()
    [read] = [one for one in plan.ports if one.sensor]

    assert (read.node, read.device, read.lan, read.sensor) == ("cr-infra", "cr-edge", "dmz", "cr-ids")
    assert slot_env(plan.node("cr-infra"))["SENSED"] == read.address == "10.30.0.1"


def test_the_infra_is_told_its_slot_the_waf_s_front_its_upstream_and_where_logs_go():
    env = slot_env(planned(slot=2).node("cr-infra"))

    customers = env.pop("CUSTOMERS")
    assert env == {"SLOT": "2", "WAF_FRONT": "10.30.0.247", "UPSTREAM": "5.188.10.10",
                   "SENSED": "10.30.0.1", "LOG_SERVER": "172.29.0.10", "COLLECTOR": COLLECTOR,
                   "SITES": "w1.range.fsl.aps.or.kr"}
    assert customers
    assert planned().node("cr-infra").ports[0].address == "121.134.88.42", "the role finds the wan by this address"
    assert next(one for one in planned().ports if one.device == "cr-edge" and one.lan == "dmz").pairs == (
        "0.0.0.0/0",), ("the edge sends from its own address, but without the pair the dmz LAN's group differs from "
                        "the internet's and the four cr-lan groups fill the project's quota of 10 exactly")


@pytest.mark.parametrize("wargame", ["w1", "w2"])
def test_the_waf_routes_through_the_router_and_serves_its_one_site_from_its_one_upstream(wargame):
    upstream = "10.30.128.59:80"

    assert slot_env(planned(wargame).node("cr-waf")) == {
        "GATEWAY": "10.30.0.1", "LOG_SERVER": "172.29.0.10", "WARGAME": wargame,
        "SITE": f"{wargame}.range.fsl.aps.or.kr", "SITE_UPSTREAM": upstream, "SITE_SCHEME": "http"}


@pytest.mark.parametrize("wargame", ["w1", "w2"])
def test_the_target_runs_its_own_wargame_on_its_web_address(wargame):
    plan = planned(wargame)
    env = slot_env(plan.node("cr-target"))

    assert env["WARGAME"] == wargame and env["SITE_PORT"] == "80"
    [port] = plan.node("cr-target").ports
    assert port.lan == "web" and port.address == env["SITE_ADDRESS"]
    assert env["SITE_NAME"] == f"{wargame}.range.fsl.aps.or.kr"


def test_every_node_keeps_time_by_the_platform_and_fits_nova_s_user_data_limit():
    for node in planned().nodes:
        assert written(node, "/etc/systemd/timesyncd.conf.d/60-cr.conf") == f"[Time]\nNTP={COLLECTOR}\nPollIntervalMaxSec=32\n"
        assert len(node.user_data.encode()) * 4 // 3 < stack_plan.USER_DATA_LIMIT


def test_every_node_restarts_timesyncd_after_cloud_init_wrote_its_drop_in_so_it_asks_the_platform():
    for node in planned().nodes:
        config = yaml.safe_load(node.user_data)
        assert config["runcmd"][0] == ["systemctl", "restart", "systemd-timesyncd"], (
            "review r10: timesyncd started 20 s before cloud-init wrote 60-cr.conf, kept ntp.ubuntu.com and never "
            "synced, so the slot clocks ran 0.5 s behind the platform")


@pytest.mark.parametrize("role", ["kali", "waf", "infra", "target"])
def test_every_node_follows_the_platform_s_clock_from_a_boot_command_so_its_slew_is_over_before_its_last_stage(
        role, tmp_path):
    [node] = [one for one in planned().nodes if one.role == role]
    [_, [shell, flag, command], *_] = yaml.safe_load(node.user_data)["bootcmd"]
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    (stubs / "systemctl").write_text(f'#!/bin/sh\necho "$*" >> {tmp_path}/restarted\n')
    (stubs / "systemctl").chmod(0o755)
    drop_in = tmp_path / stack_plan.TIMESYNCD.lstrip("/")
    moved = command.replace(stack_plan.TIMESYNCD, str(drop_in))

    for _ in range(2):
        subprocess.run(["sh", "-c", moved], check=True, env={"PATH": f"{stubs}:/usr/bin:/bin"})

    assert (shell, flag) == ("sh", "-c")
    assert drop_in.read_text() == f"[Time]\nNTP={COLLECTOR}\nPollIntervalMaxSec=32\n" and drop_in.stat().st_mode & 0o777 == 0o644
    assert (tmp_path / "restarted").read_text() == "restart --no-block systemd-timesyncd\n" * 2, (
        "press-to-ready loop, 2026-12-20: on four presses the target's last stage waited 6.7-10.9 s for timesyncd "
        "to slew a clock it was told to follow only there; bootcmd runs before write_files and on every boot")


@pytest.mark.parametrize("role", ["kali", "waf", "infra", "target"])
def test_every_node_is_ready_only_once_its_clock_follows_the_platform_within_the_score_s_clock_slack(role):
    [node] = [one for one in planned("w2").nodes if one.role == role]
    config = yaml.safe_load(node.user_data)
    [program] = [entry for entry in config["write_files"] if entry["path"] == stack_plan.CLOCK_CHECK]
    script = config["runcmd"][1][2]
    ready = script.index(f"then touch {stack_plan.READY}")

    assert program["permissions"] == "0755" and program["content"] == stack_plan.CLOCK_PROGRAM
    assert stack_plan.clock_synced(COLLECTOR) == (
        f"python3 {stack_plan.CLOCK_CHECK} {COLLECTOR} {stack_plan.CLOCK_WAIT} 0.1 {stack_plan.CLOCK_RESTART} "
        f"> {stack_plan.CLOCK_SAID} 2>&1")
    assert script.index(f"&& {stack_plan.clock_synced(COLLECTOR)}; ") < ready, (
        "round 1873: the w2 target committed corp-rogue-admin 1.07 s before the infra saw the request that made it")
    assert f"cat {stack_plan.CLOCK_SAID} 2>/dev/null;" in script[ready:]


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


def clock_checked(tmp_path, ahead, synchronized="yes", wait=2):
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    (stubs / "timedatectl").write_text(f'#!/bin/sh\ncase "$1" in show-timesync) echo 127.0.0.1;; '
                                       f'*) echo {synchronized};; esac\n')
    (stubs / "systemctl").write_text(f'#!/bin/sh\necho "$*" >> {tmp_path}/restarted\n')
    for stub in stubs.iterdir():
        stub.chmod(0o755)
    server = NtpServer(ahead)
    try:
        program = stack_plan.CLOCK_PROGRAM.replace("PORT = 123", f"PORT = {server.port}")
        return subprocess.run([sys.executable, "-c", program, "127.0.0.1", str(wait), "0.1", "0"],
                              capture_output=True, text=True, timeout=30,
                              env={"PATH": f"{stubs}:/usr/bin:/bin"})
    finally:
        server.socket.close()


def test_the_clock_check_passes_a_clock_the_platform_s_server_agrees_with(tmp_path):
    checked = clock_checked(tmp_path, 0.0)

    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert re.fullmatch(r"clock [+-]0\.00\d s off 127\.0\.0\.1\n", checked.stdout), checked.stdout


def test_the_clock_check_refuses_a_clock_a_second_behind_the_platform_s_server_and_names_the_offset(tmp_path):
    checked = clock_checked(tmp_path, 1.07)

    assert checked.returncode == 1
    assert checked.stdout.startswith("the clock did not come within 0.1 s of 127.0.0.1 in 2 s: server 127.0.0.1, "
                                     "synchronized yes, offset +1.07"), checked.stdout


def test_the_clock_check_restarts_timesyncd_while_it_has_not_synchronized(tmp_path):
    checked = clock_checked(tmp_path, 0.0, synchronized="no")

    assert checked.returncode == 1 and re.search(r"synchronized no, offset [+-]0\.00\d s", checked.stdout), checked.stdout
    assert "restart systemd-timesyncd" in (tmp_path / "restarted").read_text(), (
        "a first NTP request lost while the box is busy booting leaves timesyncd waiting 30 s before it asks again")


def test_every_node_names_itself_by_its_role_so_each_learner_prompt_reads_kali_or_waf_not_the_stack():
    named = {node.name: yaml.safe_load(node.user_data)["hostname"] for node in planned(slot=3).nodes}

    assert named == {"cr-kali": "kali", "cr-waf": "waf", "cr-infra": "infra", "cr-target": "target"}, (
        "walk: the WAF prompt read root@cr-slot-1-waf while Kali's read kali")

def test_every_node_takes_the_platform_s_ssh_as_one_sudo_user_and_keeps_its_image_s_default_user():
    plan = stack_plan.plan(DECLARED.definitions["w1"], 1, DECLARED.origins, DECLARED.default_origin, COLLECTOR,
                           ("ubuntu", "ssh-ed25519 AAAA cr-platform"))

    for node in plan.nodes:
        users = yaml.safe_load(node.user_data)["users"]
        assert users[0] == "default", f"{node.name}: Kali's learners ssh in as its default user kali"
        assert users[1] == {"name": "ubuntu", "shell": "/bin/bash", "sudo": "ALL=(ALL) NOPASSWD:ALL",
                            "lock_passwd": True, "ssh_authorized_keys": ["ssh-ed25519 AAAA cr-platform"]}
    assert "users" not in yaml.safe_load(planned().node("cr-kali").user_data), "no key, no user"


@pytest.mark.parametrize("role, units", [
    ("kali", "slot-boot.service"), ("waf", "slot-boot.service nginx.service"),
    ("infra", "slot-boot.service sensor.service nginx.service"),
])
def test_each_node_marks_itself_ready_or_failed_once_its_role_s_boot_has_run(role, units):
    [node] = [one for one in planned().nodes if one.role == role]
    [_, [shell, flag, script]] = yaml.safe_load(node.user_data)["runcmd"]

    assert (shell, flag) == ("sh", "-c")
    assert script.startswith(f"install -d -m 0755 {stack_plan.STATE}; if systemctl start {units}")
    relay = stack_plan.relay_of(DECLARED.definitions["w1"], role)
    relayed = f"{stack_plan.relay_answered(*relay)}; " if relay else ""
    assert f"; then touch {stack_plan.READY}; {relayed}{notices.command(notices.READY)}; else " in script
    assert f"> {stack_plan.FAILED} 2>&1; touch {stack_plan.FAILED}; {notices.command(notices.FAILED)}; fi" in script
    assert f"systemctl --no-pager --lines=20 status {units};" in script.split("; else ", 1)[1]


def test_the_target_tells_nothing_since_it_has_no_way_to_the_infra():
    [_, [_, _, script]] = yaml.safe_load(planned().node("cr-target").user_data)["runcmd"]

    assert "logger" not in script and notices.TAG not in script


@pytest.mark.parametrize("wargame", ["w1", "w2"])
def test_the_waf_is_ready_only_once_its_upstream_site_answers_steadily_so_its_notice_vouches_for_the_target(
        wargame, tmp_path):
    [_, [_, _, script]] = yaml.safe_load(planned(wargame).node("cr-waf").user_data)["runcmd"]
    probe = stack_plan.answering("10.30.128.59", 80)

    assert (f"if systemctl start slot-boot.service nginx.service && {{ steady=0; for _ in $(seq {stack_plan.SITE_WAIT}); "
            f"do if {probe} >/dev/null 2>&1; then steady=$((steady + 1)); else steady=0; fi; "
            f"[ $steady -ge {stack_plan.SITE_STEADY} ] && break; sleep 1; done; "
            f"[ $steady -ge {stack_plan.SITE_STEADY} ]; }} && {stack_plan.clock_synced(COLLECTOR)}; then") in script
    assert "10.30.128.59:80 did not answer" in script.split("; else ", 1)[1]

    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name, body in (("systemctl", "exit 0"), ("timeout", "exit 0"), ("logger", 'echo "$*" >> "$TOLD"')):
        (stubs / name).write_text(f"#!/bin/sh\n{body}\n")
        (stubs / name).chmod(0o755)
    moved = script.replace(stack_plan.clock_synced(COLLECTOR), "true").replace(
        stack_plan.STATE, str(tmp_path / "cr")).replace("sleep 1;", "sleep 0;")
    subprocess.run(["sh", "-c", moved], check=True, env={"PATH": f"{stubs}:/usr/bin:/bin",
                                                          "TOLD": str(tmp_path / "told")})

    assert (tmp_path / "cr/ready").exists() and (tmp_path / "told").read_text() == "-t cr_notice ready\n"


def test_every_node_asks_the_platform_s_clock_every_32_s_so_its_clock_stays_where_the_boot_check_found_it():
    for node in planned().nodes:
        drop_in = written(node, stack_plan.TIMESYNCD)

        assert "\nPollIntervalMaxSec=32\n" in drop_in, (
            "user-orders #247, 2026-12-22: with timesyncd's poll grown to 34 min, slot 2's infra went from 86 ms "
            "behind at its boot check to 42 ms ahead an hour later, drifting 1.4 ms a minute")


@pytest.mark.parametrize("role, relay", [("kali", "121.134.88.42"), ("waf", "172.29.0.10")])
def test_kali_and_the_waf_wait_for_the_infra_s_relay_before_they_say_ready_so_rsyslog_does_not_hold_the_notice(
        role, relay):
    [node] = [one for one in planned().nodes if one.role == role]
    [_, [_, _, script]] = yaml.safe_load(node.user_data)["runcmd"]
    probe = stack_plan.answering(relay, stack_plan.SHIPPED_PORT)
    told = script.index(notices.command(notices.READY))

    assert script.index(f"then touch {stack_plan.READY}; ") < script.index(probe) < told, (
        "press-p2..p4, 2026-12-22: the WAF said ready before the infra's relay listened on 514, rsyslog was refused "
        "and resumed 5 s later, so the notice came late and twice")
    assert f"until {probe} >/dev/null 2>&1 || [ $(date +%s) -ge $end ]; do sleep {stack_plan.RELAY_STEP}; done" in script
    assert stack_plan.RELAY_STEP == 0.2 and stack_plan.RELAY_WAIT == 120


@pytest.mark.parametrize("role", ["infra", "target"])
def test_the_infra_and_the_target_probe_no_relay_before_they_are_ready(role):
    [node] = [one for one in planned().nodes if one.role == role]
    [_, [_, _, script]] = yaml.safe_load(node.user_data)["runcmd"]

    assert f"/{stack_plan.SHIPPED_PORT}'" not in script and "until " not in script


@pytest.mark.parametrize("refusals, bound", [(3, 120), (10 ** 6, 1)])
def test_the_ready_notice_goes_once_the_relay_answers_or_once_the_wait_is_over(refusals, bound, tmp_path):
    [_, [_, _, script]] = yaml.safe_load(planned().node("cr-kali").user_data)["runcmd"]
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    (tmp_path / "tries").write_text("")
    for name, body in (("systemctl", "exit 0"),
                       ("timeout", f'echo x >> "$TRIES"; [ $(wc -l < "$TRIES") -gt {refusals} ]'),
                       ("logger", 'echo "$(wc -l < "$TRIES") $*" >> "$TOLD"')):
        (stubs / name).write_text(f"#!/bin/sh\n{body}\n")
        (stubs / name).chmod(0o755)
    moved = script.replace(stack_plan.clock_synced(COLLECTOR), "true").replace(
        stack_plan.STATE, str(tmp_path / "cr")).replace(f"+ {stack_plan.RELAY_WAIT}))", f"+ {bound}))")
    subprocess.run(["sh", "-c", moved], check=True, timeout=30,
                   env={"PATH": f"{stubs}:/usr/bin:/bin", "TOLD": str(tmp_path / "told"),
                        "TRIES": str(tmp_path / "tries")})

    [line] = (tmp_path / "told").read_text().splitlines()
    tries, said = line.split(" ", 1)
    assert said == "-t cr_notice ready" and (tmp_path / "cr/ready").exists()
    if refusals < 10:
        assert int(tries) == refusals + 1


@pytest.mark.parametrize("role", ["kali", "waf", "infra", "target"])
def test_every_node_drops_the_login_motd_so_the_platform_s_first_ssh_does_not_wait_on_landscape_sysinfo(role):
    [node] = [one for one in planned().nodes if one.role == role]

    assert yaml.safe_load(node.user_data)["bootcmd"][0] == ["sed", "-i", r"/pam_motd\.so/d", "/etc/pam.d/sshd"]


def boot_commands(node):
    return [line for _, flag, line in yaml.safe_load(node.user_data)["bootcmd"][2:] if flag == "-c"]


def run_against(command, tmp_path, *moved):
    for path in moved:
        command = command.replace(path, str(tmp_path / path.lstrip("/")))
    subprocess.run(["sh", "-c", command], check=True)


@pytest.mark.parametrize("wargame", ["w1", "w2"])
def test_kali_names_its_one_site_at_the_router_s_internet_address_on_every_boot(wargame, tmp_path):
    site = f"{wargame}.range.fsl.aps.or.kr"
    [command] = boot_commands(planned(wargame).node("cr-kali"))
    hosts, template = tmp_path / "etc/hosts", tmp_path / "etc/cloud/templates/hosts.debian.tmpl"
    template.parent.mkdir(parents=True)
    hosts.write_text("127.0.0.1 localhost\n121.134.88.42 w1.range.fsl.aps.or.kr\n121.134.88.42 w2.range.fsl.aps.or.kr\n")
    template.write_text("127.0.0.1 {{fqdn}}\n")

    run_against(command, tmp_path, *stack_plan.HOSTS_FILES)
    run_against(command, tmp_path, *stack_plan.HOSTS_FILES)

    assert hosts.read_text().splitlines() == ["127.0.0.1 localhost", f"121.134.88.42 {site}"], (
        "a second boot replaces the line, and the image's old names at the same address are no longer resolved")
    assert template.read_text().splitlines() == ["127.0.0.1 {{fqdn}}", f"121.134.88.42 {site}"]


def test_the_platform_reads_the_waf_site_files_by_the_names_the_waf_image_installs():
    installed = (ROOT / "deploy/roles/waf/install.sh").read_text()
    for path in WafConfig().files:
        if path.startswith("/etc/nginx/defence/"):
            assert path.rsplit("/", 1)[1] in installed, path


@pytest.mark.parametrize("role", ["waf", "infra", "target"])
def test_only_kali_takes_the_site_name_from_a_boot_command(role):
    [node] = [one for one in planned().nodes if one.role == role]

    assert boot_commands(node) == []


def test_the_infra_names_the_one_site_at_the_waf():
    assert slot_env(planned("w2").node("cr-infra"))["SITES"] == "w2.range.fsl.aps.or.kr"


def test_a_slot_is_planned_for_the_site_name_it_is_handed():
    plan = stack_plan.plan(DECLARED.definitions["w1"], 1, DECLARED.origins, DECLARED.default_origin, COLLECTOR,
                           site="w1.range.example.org")

    assert slot_env(plan.node("cr-waf"))["SITE"] == "w1.range.example.org"
    assert "121.134.88.42 w1.range.example.org" in boot_commands(plan.node("cr-kali"))[0]


@pytest.mark.parametrize("upstream", ["site:8000", "10.30.128.59", "10.99.0.5:80", "10.30.128.59:80; reboot"])
def test_a_waf_upstream_that_is_no_address_and_port_inside_the_topology_is_refused(upstream):
    with pytest.raises(ValueError, match="upstream"):
        refused_template(lambda topology: topology["devices"]["cr-waf"].update(upstream=upstream))


def test_the_infra_is_ready_only_once_suricata_answers_on_its_command_socket_and_the_edge_serves_tls():
    [_, [_, _, script]] = yaml.safe_load(planned().node("cr-infra").user_data)["runcmd"]
    edge = "curl -fsk -o /dev/null --max-time 2 https://127.0.0.1:8443/healthz"

    assert (f"systemctl start slot-boot.service sensor.service nginx.service && for _ in $(seq 300); do "
            f"suricatasc -c uptime && {edge} >/dev/null 2>&1 && break; sleep 1; done && suricatasc -c uptime && "
            f"{edge} && {stack_plan.clock_synced(COLLECTOR)}; then") in script, (
        "configure loads the baseline rules through that socket and hands the edge its certificate right after "
        "the slot is ready; every site address of the range is the edge's https")


def test_a_sensed_port_must_be_a_nic_of_the_sensor_s_own_node_and_only_one_is_read():
    def elsewhere(topology):
        topology["nodes"]["cr-waf"]["ports"][0]["sensor"] = "cr-ids"
        topology["nodes"]["cr-infra"]["ports"][1].pop("sensor")

    def twice(topology):
        topology["nodes"]["cr-infra"]["ports"][2]["sensor"] = "cr-ids"

    def no_sensor(topology):
        topology["nodes"]["cr-infra"]["ports"][1]["sensor"] = "cr-edge"

    with pytest.raises(ValueError, match="its own node"):
        refused_template(elsewhere)
    with pytest.raises(ValueError, match="one NIC"):
        refused_template(twice)
    with pytest.raises(ValueError, match="role 'sensor'"):
        refused_template(no_sensor)


def test_a_definition_that_puts_a_port_outside_its_lan_or_without_an_address_is_refused():
    with pytest.raises(ValueError, match="outside dmz"):
        refused_template(lambda topology: topology["nodes"]["cr-waf"]["ports"][0].update(address="10.99.0.1"))
    with pytest.raises(ValueError, match="no fixed IP"):
        refused_template(lambda topology: topology["nodes"]["cr-waf"]["ports"][0].pop("address"))
