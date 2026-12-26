import dataclasses
import json
import pathlib
import re
import shlex
import shutil
import subprocess

import pytest
import yaml

from cr.config import RANGE_TEMPLATE, build
from sandbox import cloud_config, declaration, targets
from sandbox.openstack import SETTINGS
from tests.shimmed import INSTALL_AS_ANYONE, Host

ROOT = pathlib.Path(__file__).resolve().parents[3]
FILES = ROOT / "deploy/host"
SETUP = (FILES / "setup.sh").read_text()
SERVICES = yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]
PASSWORD = "openstack-password-placeholder"
SECRETS = {"openstack-password": "600", "bots-launcher-key": "600", "claude-oauth-token": "600", "store-password": "640"}


@pytest.fixture
def vm(tmp_path):
    logged = {name: f'echo "{name} $*" >> "$ROOT/log"' for name in ("usermod", "sysctl", "networkctl", "mkswap", "fallocate")}
    host = Host(tmp_path, **logged, install=INSTALL_AS_ANYONE, sleep="exit 0", chmod="exit 0",
                swapon='case "$1" in --show) cat "$ROOT/swap" 2>/dev/null; exit 0;; *) echo "$1" > "$ROOT/swap";; esac',
                dpkg="exit 0",
                **{"dpkg-query": 'if [ -e "$ROOT/installed" ]; then echo installed; elif [ -e "$ROOT/tried" ]; then echo unpacked; '
                                 "else exit 1; fi",
                   "systemctl": 'echo "systemctl $*" >> "$ROOT/log"; [ "$1" != is-active ] || [ -e "$ROOT/installed" ]',
                   "apt-get": """echo "apt-get $*" >> "$ROOT/log"
[ "$1" != update ] || { echo >> "$ROOT/tried"; exit 0; }
[ "$(wc -l < "$ROOT/tried")" = 1 ] || touch "$ROOT/installed"; false"""})
    host.write("etc/fstab")
    shutil.copytree(FILES, host.at("checkout/deploy/host"))
    host.write("checkout/deploy/elastic/ingest-geoip/README.md")

    def set_up(mtu="1442", password=PASSWORD):
        host.at("log").unlink(missing_ok=True)
        done = host.run(SETUP.replace("$0", f"{host.root}/checkout/deploy/host/setup.sh"), mtu, "10.31.0.0/24", stdin=password)
        assert done.returncode == 0, done.stderr
        return host.log()

    host.set_up = set_up
    return host


def held(host) -> dict[str, tuple[bytes, str]]:
    return {str(path.relative_to(host.root)): (path.read_bytes(), f"{path.stat().st_mode & 0o777:o}")
            for tree in ("etc", "usr", "checkout") for path in host.at(tree).rglob("*") if path.is_file()}


def test_the_host_script_makes_a_stock_vm_the_platform_s_and_a_second_run_changes_and_restarts_nothing(vm):
    first = vm.set_up()
    before = held(vm)
    second = vm.set_up()

    assert [line for line in first if line.startswith("apt-get update")][1:], "a lock another apt holds is waited out"
    assert json.loads(vm.at("etc/docker/daemon.json").read_text())["mtu"] == 1442
    assert {path.relative_to(FILES / "etc") for path in (FILES / "etc").rglob("*") if path.is_file()} <= {
        path.relative_to(vm.at("etc")) for path in vm.at("etc").rglob("*")}
    assert before["usr/local/sbin/cr-tls-install"][1] == "755" and "/var/swapfile" in vm.at("etc/fstab").read_text()
    assert "systemctl enable cr-platform.service" in first
    assert "systemctl enable --now cr-geoip.timer cr-certbot.timer cr-backup.timer" in first
    assert held(vm) == before and not [line for line in second if line.startswith(("apt-get", "mkswap"))]
    for log in (first, second):
        assert [line for line in log if line.startswith("systemctl restart")] == [
            "systemctl restart apt-daily-upgrade.timer"], "a restart of docker stops every container"


def test_a_setting_that_changed_restarts_the_one_service_that_reads_it(vm):
    vm.set_up()

    assert "systemctl restart docker.service" in vm.set_up(mtu="1450")


def test_a_secret_is_made_once_closed_to_the_vm_s_other_accounts_and_never_written_over(vm):
    vm.set_up()
    checkout = vm.at("checkout")
    named = {secret["file"].removeprefix("./") for secret in
             yaml.safe_load((ROOT / "compose.yaml").read_text())["secrets"].values()}
    made = {name: (checkout / name).read_text() for name in named}
    assert {name: f"{(checkout / name).stat().st_mode & 0o777:o}" for name in named} == SECRETS, (
        "the store reads its password through its own group")
    assert made["openstack-password"] == PASSWORD and made["claude-oauth-token"] == ""
    assert all(len(made[name]) > 40 for name in ("bots-launcher-key", "store-password"))

    (checkout / "claude-oauth-token").write_text("the operator's token\n")
    inodes = {name: (checkout / name).stat().st_ino for name in named}
    vm.set_up(password="a new password")

    assert {name: (checkout / name).read_text() for name in named} == {
        **made, "claude-oauth-token": "the operator's token\n", "openstack-password": "a new password"}
    assert {name: (checkout / name).stat().st_ino for name in named} == inodes, "a new file would lose its owner"


def test_the_secret_files_belong_to_the_container_s_uid_and_the_store_s_password_to_postgres_too():
    made = [shlex.split(line) for line in re.findall(r"install -m \d+ -o .*", SETUP)]

    assert {words[-1]: words[3:words.index("/dev/null")] for words in made} == {
        **dict.fromkeys(SECRETS, ["-o", "10001"]), "store-password": ["-o", "10001", "-g", "999"]}


@pytest.fixture
def written():
    signed_in = cloud_config.Identity(
        cloud="fsl-range", file="clouds.yaml", keystone="http://10.10.10.10:5000", user="fsl-range", password=PASSWORD,
        user_domain="Default", region="RegionOne", interface="public")
    cloud = dataclasses.replace(cloud_config.read(cloud_config.EXAMPLE), signed_in=signed_in)
    return cloud.platform_settings("srv-1", "p-1", "203.0.113.7")


def test_the_cloud_s_password_is_in_no_setting_and_the_settings_file_is_read_as_written(written):
    [entry] = SERVICES["platform"]["env_file"]

    assert PASSWORD not in str(written) and SETTINGS["password"] not in written
    assert subprocess.run(["git", "check-ignore", "-q", entry["path"]], cwd=ROOT).returncode == 0
    assert (entry["required"], entry["format"]) == (False, "raw"), "compose would change a value with $ or a quote"


def test_up_writes_every_setting_the_platform_needs_to_reach_the_cloud(written):
    assert set(written) == {variable for name, variable in SETTINGS.items() if name not in (
        "password", "source")} | {"DJANGO_ALLOWED_HOSTS", "CR_SITE_DOMAIN"}
    assert build(written, ROOT).box.tool_image == declaration.read().roles["attacker"], (
        "the launcher refuses any other image, so every attack case would be refused before it is sent")


def test_the_platform_vm_lets_no_one_in_as_root_over_ssh(tmp_path):
    [settings] = [path.read_text() for path in (FILES / "etc/ssh/sshd_config.d").iterdir()]
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", tmp_path / "key"], check=True)
    (tmp_path / "sshd_config").write_text(f"{settings}\nHostKey {tmp_path}/key\n")

    read = subprocess.run([shutil.which("sshd") or "/usr/sbin/sshd", "-T", "-f", tmp_path / "sshd_config"],
                          capture_output=True, text=True)

    assert "permitrootlogin no" in read.stdout.splitlines(), read.stderr


def test_the_platform_s_image_holds_the_range_template_and_every_wargame_s_probes_and_mounts_no_file_of_the_checkout():
    source = SERVICES["platform"]["environment"]["CR_SOURCE"]
    copied = {ROOT / given: pathlib.PurePosixPath(into) for given, into in re.findall(
        r"^COPY (\S+) (/\S+)$", (ROOT / "platform/Dockerfile").read_text(), re.M)}

    for path in (RANGE_TEMPLATE, *(f"wargames/{wargame}/probes" for wargame in targets.declared())):
        [given] = [one for one in copied if one in (ROOT / path).parents]
        assert copied[given] / (ROOT / path).relative_to(given) == pathlib.PurePosixPath(source) / path
    assert SERVICES["platform"]["volumes"] == ["platformdata:/data"], (
        "a git pull would change the code of a platform a learner is on")


def test_the_platform_is_the_range_s_clock_even_when_it_loses_its_own(vm):
    vm.set_up()
    [served] = vm.at("etc/chrony/conf.d").iterdir()
    directives = dict(line.split(maxsplit=1) for line in served.read_text().splitlines())

    assert directives["allow"] == "10.31.0.0/24" and "local" in directives


def calendar_of(timer):
    calendars = [line for line in timer if line.startswith("OnCalendar=") and line != "OnCalendar="]
    [calendar] = [re.fullmatch(r"OnCalendar=\*-\*-\* 0(\d):\d\d Asia/Seoul", line) for line in calendars]
    return int(calendar[1])


def test_packages_are_upgraded_only_in_one_nightly_window_after_the_backup_and_nothing_reboots():
    lines = {f"/{path.relative_to(FILES)}": path.read_text().splitlines()
             for path in (FILES / "etc").rglob("*") if path.is_file()}
    timer = lines["/etc/systemd/system/apt-daily-upgrade.timer.d/cr-window.conf"]
    service = lines["/etc/systemd/system/cr-backup.service"]

    assert timer[:2] == ["[Timer]", "OnCalendar="], "an empty OnCalendar= drops the vendor's own 6:00 UTC"
    assert calendar_of(lines["/etc/systemd/system/cr-backup.timer"]) < calendar_of(timer) <= 5
    assert {"RandomizedDelaySec=0", "Persistent=false"} <= set(timer), "a missed window is not caught up by day"
    assert {"Wants=apt-daily.service", "After=apt-daily.service"} <= set(
        lines["/etc/systemd/system/apt-daily-upgrade.service.d/cr-window.conf"])
    assert "systemctl mask --now apt-daily.timer" in SETUP
    assert 'Unattended-Upgrade::Automatic-Reboot "false";' in lines["/etc/apt/apt.conf.d/52cr-unattended-upgrades"]

    [started] = [shlex.split(line.removeprefix("ExecStart=")) for line in service if line.startswith("ExecStart=")]
    assert started[:2] == ["/usr/bin/python3", "/opt/cr/bin/backup"]
    assert (started[started.index("--into") + 1], started[started.index("--keep") + 1]) == ("/var/backups/cr", "14")
    assert "UMask=0077" in service and not [line for line in service if line.startswith("User=")], (
        "root alone reads the password hashes and keys a backup holds, and /etc/letsencrypt")
    assert "Persistent=true" in lines["/etc/systemd/system/cr-backup.timer"]
    assert SETUP.index("systemctl daemon-reload") < SETUP.index("systemctl restart apt-daily-upgrade.timer")


def test_every_compose_service_starts_again_by_itself_unless_it_was_stopped_by_hand():
    assert {name: service.get("restart") for name, service in SERVICES.items()} == dict.fromkeys(
        SERVICES, "unless-stopped"), "with always, a platform stopped before its backup would start again"
