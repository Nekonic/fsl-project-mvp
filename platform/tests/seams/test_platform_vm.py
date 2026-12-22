import dataclasses
import importlib.util
import pathlib
import re
import shlex
import subprocess
from importlib.machinery import SourceFileLoader

import pytest
import yaml

from cr.config import RANGE_TEMPLATE
from sandbox import cloud_config, declaration, targets
from sandbox.openstack import SETTINGS

ROOT = pathlib.Path(__file__).resolve().parents[3]
TEMPLATE = yaml.safe_load((ROOT / "deploy/openstack/platform.yaml").read_text())
SERVICES = yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]


def resources_of(kind):
    return [resource["properties"] for resource in TEMPLATE["resources"].values() if resource["type"] == kind]


@pytest.fixture
def boot():
    [server] = resources_of("OS::Nova::Server")
    text = server["user_data"]["str_replace"]["template"]
    assert text.startswith("#cloud-config\n")
    config = yaml.safe_load(text)
    return ({entry["path"]: entry for entry in config["write_files"]},
            [list(map(str, command)) for command in config["runcmd"]])


@pytest.fixture
def parameters():
    return dataclasses.replace(cloud_config.read(cloud_config.EXAMPLE), signed_in=cloud_config.Identity(
        cloud="fsl-range", file="clouds.yaml", keystone="http://10.10.10.10:5000", user="fsl-range", password="secret",
        project="fsl-range", user_domain="Default", project_domain="Default", region="RegionOne", interface="public",
    )).heat_parameters()


def test_the_template_takes_exactly_cloud_yaml_s_values_under_names_heat_accepts(parameters):
    assert set(TEMPLATE["parameters"]) == set(parameters), "Heat refuses a stack given a parameter it does not name"
    assert not [name for name, entry in TEMPLATE["parameters"].items() if "default" in entry]
    assert not set(TEMPLATE["parameters"]) & set(TEMPLATE["resources"])


def test_the_platform_s_ports_open_only_to_the_allowed_networks():
    [group] = resources_of("OS::Neutron::SecurityGroup")
    *repeated, fixed = group["rules"]["list_concat"]
    loops = [entry["repeat"] for entry in repeated]

    assert all(loop["for_each"]["<%cidr%>"] == {"get_param": "allowed"} for loop in loops)
    assert all(loop["template"]["remote_ip_prefix"] == "<%cidr%>" for loop in loops)
    opened = {(loop["template"]["protocol"], int(str(loop["template"]["port_range_min"]).replace("<%port%>", port)))
              for loop in loops for port in map(str, loop["for_each"].get("<%port%>", [""]))}
    assert opened == {("tcp", port) for port in (22, 80, 443, 2222, 8000)} | {("udp", 51820)}
    assert [rule["protocol"] for rule in fixed if rule.get("direction", "ingress") == "ingress"] == ["icmp"]


def test_the_cloud_s_password_is_in_no_user_data_and_its_file_is_private_and_read_as_written(boot):
    files, _ = boot
    [entry] = SERVICES["platform"]["env_file"]

    assert "password" not in TEMPLATE["parameters"] and SETTINGS["password"] not in str(files), (
        "Nova's metadata service serves the user data to whatever runs on the VM")
    [credentials] = [written for path, written in files.items() if path.endswith("/openstack.env")]
    assert credentials["permissions"] == "0600"
    assert subprocess.run(["git", "check-ignore", "-q", entry["path"]], cwd=ROOT).returncode == 0
    assert (entry["required"], entry["format"]) == (False, "raw"), "compose would change a password with $ or a quote"


def test_the_first_boot_writes_every_setting_the_platform_needs_to_reach_the_cloud(boot):
    [credentials] = [entry for path, entry in boot[0].items() if path.endswith("/openstack.env")]
    written = dict(line.split("=", 1) for line in credentials["content"].splitlines() if line)

    assert set(written) == {variable for name, variable in SETTINGS.items() if name not in (
        "password", "platform", "source", "image_tag", "sideloaded")} | {"DJANGO_ALLOWED_HOSTS", "CR_TOOL_IMAGE"}
    assert written["CR_TOOL_IMAGE"] == declaration.read().roles["attacker"], (
        "the launcher refuses any other image, so every attack case would be refused before it is sent")


def test_the_platform_s_container_mounts_the_range_template_and_every_wargame_s_probes():
    source = SERVICES["platform"]["environment"]["CR_SOURCE"]
    mounted = [pathlib.PurePosixPath(volume.split(":")[1]) for volume in SERVICES["platform"]["volumes"]
               if volume.startswith("./")]

    for path in (RANGE_TEMPLATE, *(f"wargames/{wargame}/probes" for wargame in targets.declared())):
        needed = pathlib.PurePosixPath(source) / path
        assert [one for one in mounted if one == needed or one in needed.parents], path


def test_two_platform_stacks_can_stand_at_once_on_one_reserved_floating_ip():
    conditions = TEMPLATE["conditions"]

    assert TEMPLATE["resources"]["floating_ip"]["condition"] == "allocated"
    assert conditions["allocated"] == {"equals": [{"get_param": "floating_ip_id"}, ""]}
    assert conditions["reserved"] == {"not": conditions["allocated"]}
    assert resources_of("OS::Neutron::FloatingIPAssociation") == [], (
        "a stack that associates the reserved address takes it from the platform that still serves")
    assert TEMPLATE["outputs"]["address"]["value"] == {"if": [
        "reserved", {"get_param": "floating_address"}, {"get_attr": ["floating_ip", "floating_ip_address"]}]}


def test_the_platform_is_the_range_s_clock_even_when_it_loses_its_own(boot):
    files, commands = boot
    [served] = [entry for path, entry in files.items() if re.fullmatch(r"/etc/chrony/conf\.d/[^/]+\.conf", path)]

    assert "chrony" in commands[0][-1]
    assert served["content"].splitlines() == ["allow %management%", "local stratum 10"]


def test_the_virtualenv_is_made_after_the_platform_is_up_with_the_hand_over_s_own_command_and_a_checked_uv(boot):
    _, commands = boot
    loader = SourceFileLoader("platform_rebuild_venv", str(ROOT / "bin/platform-rebuild"))
    rebuild = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(rebuild)
    started, fetched, made = (next(at for at, command in enumerate(commands) if part in " ".join(command)) for part in (
        "cr-platform.service", "astral-sh/uv/releases/download/", "systemd-run"))

    assert started < fetched < made and "--no-block" in commands[made]
    assert re.search(r"echo '[0-9a-f]{64}  /tmp/uv.tar.gz' \| sha256sum -c -", commands[fetched][-1])
    assert {"--uid=ubuntu", "--gid=ubuntu"} <= set(commands[made])
    assert commands[made][-3:] == ["sh", "-c", rebuild.VENV_COMMAND]
    assert rebuild.VENV_COMMAND.startswith("exec 9>/tmp/cr-venv.lock && flock 9 && ") and "--frozen" in rebuild.VENV_COMMAND


def calendar_of(timer):
    calendars = [line for line in timer if line.startswith("OnCalendar=") and line != "OnCalendar="]
    [calendar] = [re.fullmatch(r"OnCalendar=\*-\*-\* 0(\d):\d\d Asia/Seoul", line) for line in calendars]
    return int(calendar[1])


def test_packages_are_upgraded_only_in_one_nightly_window_after_the_backup_and_nothing_reboots(boot):
    files, commands = boot
    lines = {path: entry["content"].splitlines() for path, entry in files.items()}
    timer = lines["/etc/systemd/system/apt-daily-upgrade.timer.d/cr-window.conf"]
    service = lines["/etc/systemd/system/cr-backup.service"]
    reloaded = commands.index(["systemctl", "daemon-reload"])

    assert timer[:2] == ["[Timer]", "OnCalendar="], "an empty OnCalendar= drops the vendor's own 6:00 UTC"
    assert calendar_of(lines["/etc/systemd/system/cr-backup.timer"]) < calendar_of(timer) <= 5
    assert {"RandomizedDelaySec=0", "Persistent=false"} <= set(timer), "a missed window is not caught up by day"
    assert {"Wants=apt-daily.service", "After=apt-daily.service"} <= set(
        lines["/etc/systemd/system/apt-daily-upgrade.service.d/cr-window.conf"])
    assert ["systemctl", "mask", "--now", "apt-daily.timer"] in commands
    assert lines["/etc/apt/apt.conf.d/52cr-unattended-upgrades"] == ['Unattended-Upgrade::Automatic-Reboot "false";']

    [started] = [shlex.split(line.removeprefix("ExecStart=")) for line in service if line.startswith("ExecStart=")]
    assert started[:2] == ["/usr/bin/python3", "/opt/cr/bin/backup"]
    assert (started[started.index("--into") + 1], started[started.index("--keep") + 1]) == ("/var/backups/cr", "14")
    assert "UMask=0077" in service and not [line for line in service if line.startswith("User=")], (
        "root alone reads the password hashes and keys a backup holds, and /etc/letsencrypt")
    assert "Persistent=true" in lines["/etc/systemd/system/cr-backup.timer"]
    for command in (["systemctl", "restart", "apt-daily-upgrade.timer"], ["systemctl", "enable", "--now", "cr-backup.timer"]):
        assert commands.index(command) > reloaded


def test_every_compose_service_starts_again_by_itself_unless_it_was_stopped_by_hand():
    assert {name: service.get("restart") for name, service in SERVICES.items()} == dict.fromkeys(
        SERVICES, "unless-stopped"), "with always, a platform stopped before its backup would start again"
