import importlib.util
import ipaddress
import json
import os
import re
import shlex
import subprocess
import sys
import threading
from itertools import takewhile
from pathlib import Path

import pytest
import yaml

from tests import examples

from cr.config import SensorConfig
from sandbox import declaration
from sandbox import fabric
from sandbox import notices
from sandbox import stack_plan

ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "deploy/roles"
SCRIPTS = ("kali/install.sh", "kali/slot-boot", "waf/install.sh", "waf/slot-boot", "waf/analyst.sh", "infra/install.sh",
           "infra/slot-boot", "infra/suricatasc", "infra/suricata", "infra/tcpdump", "infra/analyst.sh",
           "infra/edge-certificate")
FILEBEAT = ROOT / "deploy/filebeat/filebeat.yml"
DECLARED = declaration.read()
WARGAMES = sorted(DECLARED.definitions)
YAML_HEADER = "%YAML 1.1\n---\n"
SHA256 = re.compile(r"[0-9a-f]{64}")


def text(role_file: str) -> str:
    return (ROLES / role_file).read_text()


def assigned(role_file: str) -> dict[str, str]:
    return {name: value.strip('"') for name, value in
            re.findall(r'^([A-Z_0-9]+)=("[^"]*"|\S+)$', text(role_file), re.M)}


def definition(wargame: str = "w1") -> stack_plan.Definition:
    return DECLARED.definitions[wargame]


def planned(wargame: str = "w1") -> stack_plan.Plan:
    return stack_plan.plan(definition(wargame), 1, DECLARED.origins, DECLARED.default_origin, "10.31.0.2")


def device(name: str, wargame: str = "w1") -> stack_plan.Device:
    return definition(wargame).devices[name]


def router_address() -> str:
    found = definition()
    [port] = [one for one in found.ports if one.device == found.filling("edge").name and one.lan == "internet"]
    return port.address


def installed_sources(role: str) -> set[str]:
    sources = set()
    for line in text(f"{role}/install.sh").splitlines():
        words = shlex.split(line.strip()) if line.strip().startswith("install ") else []
        if not words or "-d" in words:
            continue
        operands, skipping = [], False
        for word in words[1:]:
            if skipping:
                skipping = False
            elif word in ("-m", "-o", "-g"):
                skipping = True
            elif not word.startswith("-"):
                operands.append(word)
        sources.update(word for word in operands[:-1] if not word.startswith("$") and "/" not in word)
    return sources


def filled(role_file: str, **values) -> str:
    rendered = text(role_file)
    for name, value in values.items():
        rendered = rendered.replace(f"@{name}@", str(value))
    return rendered


def relayed_as(relay: str) -> dict[str, tuple[str, str]]:
    return {name: (sender, tag.strip('"')) for name, sender, tag in re.findall(
        r'ruleset\(name="([a-z-]+)"\) \{(?:(?!ruleset\().)*?set \$!cr_sender = "([a-z]+)";\n\s*set \$!cr_tag = (\S+);\n\s*call collected',
        relay, re.S)}


def collected_line(relay: str) -> str:
    return re.search(r'template\(name="collected" type="string" string="([^"]+)"\)', relay)[1]


def filebeat_slot(hostname: str) -> str:
    pattern = re.search(r"var slot = /(.+?)/\.exec", FILEBEAT.read_text())[1]
    found = re.match(pattern, hostname)
    return found[1] if found else "1"


@pytest.mark.parametrize("script", SCRIPTS)
def test_every_role_script_is_posix_sh_that_parses(script):
    path = ROLES / script

    assert path.read_text().startswith("#!/bin/sh\n")
    assert path.stat().st_mode & 0o111, f"{script} is run by its path, so it is executable"
    assert subprocess.run(["sh", "-n", str(path)], capture_output=True).returncode == 0


@pytest.mark.parametrize("role", ("kali", "waf", "infra"))
def test_each_install_script_stops_at_the_first_failure_and_installs_only_files_of_its_own_directory(role):
    script = text(f"{role}/install.sh")

    assert script.startswith('#!/bin/sh\nset -eu\ncd "$(dirname "$0")"\n'), (
        "the bake runs install.sh from anywhere; the role's files are found beside it"
    )
    for source in installed_sources(role):
        assert (ROLES / role / source).is_file(), f"{role}/install.sh installs {source}, which is not in its directory"


@pytest.mark.parametrize("role", ("kali", "waf", "infra"))
def test_each_image_leaves_cloud_init_to_run_again_for_every_slot_booted_from_it(role):
    script = text(f"{role}/install.sh").rstrip().splitlines()

    assert script[-1] == "sealed_for_snapshot"
    assert "cloud-init clean --logs" in text(f"{role}/install.sh")
    assert ": > /etc/machine-id" in text(f"{role}/install.sh")


RAN_AT_A_SLOT_BOOT = {
    "kali": {"plocate-updatedb.timer", "phpsessionclean.timer", "dpkg-db-backup.timer", "e2scrub_all.timer",
             "logrotate.timer", "apt-daily.timer", "apt-daily-upgrade.timer"},
    "waf": {"apport.service", "udisks2.service", "multipathd.service", "multipathd.socket", "lvm2-monitor.service",
            "e2scrub_reap.service", "grub-initrd-fallback.service", "dpkg-db-backup.timer", "logrotate.timer",
            "apt-daily.timer", "apt-daily-upgrade.timer"},
    "infra": {"apport.service", "udisks2.service", "multipathd.service", "multipathd.socket", "lvm2-monitor.service",
              "ubuntu-fan.service", "e2scrub_reap.service", "grub-initrd-fallback.service", "dpkg-db-backup.timer",
              "logrotate.timer", "apt-daily.timer", "apt-daily-upgrade.timer"},
}


def function_body(script: str, name: str) -> str:
    return re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", script, re.M | re.S)[0]


@pytest.mark.parametrize("role", sorted(RAN_AT_A_SLOT_BOOT))
def test_each_image_masks_the_units_a_slot_boot_ran_for_no_one_beside_the_target(role, tmp_path):
    script = text(f"{role}/install.sh")
    idle = assigned(f"{role}/install.sh")["IDLE_AT_BOOT"].split()
    rooted = function_body(script, "idle_units_masked").replace(" /etc/", f" {tmp_path}/etc/")

    subprocess.run(["sh", "-euc", f"IDLE_AT_BOOT='{' '.join(idle)}'\n{rooted}idle_units_masked"], check=True)

    masked = {link.name for link in (tmp_path / "etc/systemd/system").iterdir()
              if link.is_symlink() and link.readlink() == Path("/dev/null")}
    assert RAN_AT_A_SLOT_BOOT[role] <= masked, (
        "each of these ran during a slot's boot (systemd-analyze blame, list-timers, 2026-12-20) while the target "
        "booted on the same compute host, and none of them serves the range")
    enabled = set(re.findall(r"[\w@.-]+\.(?:service|timer|socket|path)", " ".join(
        re.findall(r"^systemctl enable (.*)$", script, re.M))))
    assert not masked & (set(stack_plan.BOOTS.get(role, ())) | enabled)


@pytest.mark.parametrize("role", ("kali", "waf", "infra"))
def test_each_image_boots_with_the_first_boot_updates_already_done(role):
    script = text(f"{role}/install.sh")
    order = script.rstrip().splitlines()
    done = function_body(script, "first_boot_updates_done")

    assert order[-3:] == ["idle_units_masked", "first_boot_updates_done", "sealed_for_snapshot"], (
        "nothing may write under /usr after the stamp, or ConditionNeedsUpdate holds again at every slot's boot")
    for step in ("ldconfig", "systemd-sysusers", "journalctl --update-catalog", "/usr/lib/systemd/systemd-update-done"):
        assert step in done, (
            f"{step}: kali's first boot spent 44-48 s in ldconfig.service because /etc/.updated was older than /usr")


MODULE_OF_USER_DATA_KEY = {"users": "users_groups", "hostname": "set_hostname", "bootcmd": "bootcmd",
                           "write_files": "write_files", "runcmd": "runcmd"}


@pytest.mark.parametrize("role", ("kali", "waf", "infra"))
def test_each_image_runs_the_cloud_init_modules_its_slot_user_data_needs_and_no_mirror_lookup(role):
    trimmed = yaml.safe_load(text(f"{role}/cloud-init.cfg"))
    modules = set(trimmed["cloud_init_modules"] + trimmed["cloud_config_modules"] + trimmed["cloud_final_modules"])
    keys = {key for wargame in WARGAMES for node in planned(wargame).nodes if node.role == role
            for key in yaml.safe_load(node.user_data)}

    assert keys and keys <= set(MODULE_OF_USER_DATA_KEY), keys - set(MODULE_OF_USER_DATA_KEY)
    assert {MODULE_OF_USER_DATA_KEY[key] for key in keys} | {"scripts_user", "ssh"} <= modules
    assert "apt_configure" not in modules, (
        "apt_configure spent 29.7 s at every boot looking up Ubuntu mirrors by DNS a range LAN cannot reach "
        "(plain-min loop, 2026-12-20)")
    assert not {"growpart", "resizefs"} & modules, (
        "a role image's disk is its builder's 30 GB, the dba.small every role boots on, so there is nothing to grow")
    assert trimmed["datasource_list"][0] == "ConfigDrive"
    assert trimmed["manage_etc_hosts"] == "localhost", (
        "with the node's own name missing from /etc/hosts, looking it up took 6.2 s and rsyslog waited that long "
        "at every start (plain-min loop, 2026-12-20)")
    assert '"config_drive": True' in (ROOT / "platform/sandbox/openstack.py").read_text()
    assert "install -m 0644 cloud-init.cfg /etc/cloud/cloud.cfg.d/90-boot-time.cfg" in text(f"{role}/install.sh")


@pytest.mark.parametrize("role", ("waf", "infra"))
def test_each_ubuntu_image_boots_its_kernel_quietly_without_the_initramfs_and_with_no_fsck(role):
    script = text(f"{role}/install.sh")
    trimmed = function_body(script, "kernel_line_trimmed")
    order = script.rstrip().splitlines()

    assert 'GRUB_CMDLINE_LINUX_DEFAULT="console=ttyS0 quiet fsck.mode=skip"' in trimmed
    assert "GRUB_FORCE_PARTUUID=%s" in trimmed and 'findmnt -no SOURCE /' in trimmed
    assert "update-grub" in trimmed
    assert order.index("kernel_line_trimmed") < order.index("first_boot_updates_done")


def test_kali_boots_its_kernel_quietly_and_keeps_the_initramfs_its_root_disk_needs():
    script = text("kali/install.sh")
    quiet = function_body(script, "kernel_line_quiet")
    order = script.rstrip().splitlines()

    assert """printf 'GRUB_CMDLINE_LINUX_DEFAULT="quiet"\\n' > /etc/default/grub.d/60-boot-time.cfg""" in quiet
    assert "update-grub" in quiet
    assert "GRUB_FORCE_PARTUUID" not in script, (
        "Kali's cloud kernels 7.1.5 and 7.2.15+kali-cloud-amd64 have CONFIG_VIRTIO_BLK=m, so the root disk needs the initramfs, "
        "and Kali's GRUB 2.14-2+kali1 has no initrd-less fallback (builder of 2026-12-20)")
    assert order.index("kernel_line_quiet") < order.index("first_boot_updates_done")
    assert order.index("cloud_init_trimmed") < order.index("sealed_for_snapshot")


CLOUD_INIT_STAGES = {"cloud-init-local.service": "local", "cloud-init.service": "network",
                     "cloud-config.service": "config", "cloud-final.service": "final"}


@pytest.mark.parametrize("role", ("waf", "infra"))
def test_each_ubuntu_image_runs_cloud_init_in_one_process_behind_the_stage_units_the_slot_units_order_on(role):
    script = text(f"{role}/install.sh")
    body = function_body(script, "cloud_init_in_one_process")

    assert "ExecStart=/usr/bin/cloud-init --all-stages" in text(f"{role}/cloud-init-main.service")
    for unit, stage in CLOUD_INIT_STAGES.items():
        assert f"ExecStart=sh -c 'echo \"start\" | nc -U /run/cloud-init/share/{stage}.sock | sh'" in text(f"{role}/{unit}")
        assert unit in body
    assert "systemd-networkd-wait-online" not in text(f"{role}/cloud-init.service"), (
        "the network stage needs no network on a config drive; waiting for it cost 1.2-2.0 s on the ready path")
    assert "After=network-online.target" in text(f"{role}/cloud-final.service")
    assert "cloud-init.target.wants/cloud-init-main.service" in body
    assert re.search(r"^installed [^\n]*\bnetcat-openbsd\b", script, re.M)
    assert "After=network-online.target cloud-init.service" in text(f"{role}/slot-boot.service")


@pytest.mark.parametrize("role", sorted(stack_plan.BOOTS))
def test_every_unit_a_node_waits_on_before_it_reports_ready_is_one_its_image_installs_and_enables(role):
    script = text(f"{role}/install.sh")

    for unit in stack_plan.BOOTS[role]:
        if unit == "nginx.service":
            assert "Before=nginx.service" in text(f"{role}/slot-boot.service")
            assert re.search(r"systemctl enable [^\n]*\bnginx\.service\b", script) or "systemctl enable nginx" in script
            continue
        assert (ROLES / role / unit).is_file(), f"{role} reports ready after {unit}, which it does not carry"
        assert f"systemctl enable {unit}" in script or re.search(rf"systemctl enable [^\n]*\b{unit}\b", script), (
            f"{unit} has to start at boot for {role} to report ready")


@pytest.mark.parametrize("carried, source", [
    ("infra/suricata.yaml", "deploy/suricata/suricata.yaml"),
    ("infra/local.rules", "deploy/suricata/rules/board.rules"),
])
def test_a_role_carries_the_file_the_platform_and_its_tests_read_not_a_copy_that_could_drift(carried, source):
    assert (ROLES / carried).resolve() == (ROOT / source).resolve()


def test_kali_installs_the_headless_set_the_tools_the_cases_run_and_sshd():
    named = assigned("kali/install.sh")
    installed = re.search(r"^installed (.+)$", text("kali/install.sh"), re.M)[1].split()
    packages = {word for word in installed if not word.startswith("$")}
    packages |= {package for word in installed if word.startswith("$") for package in named[word[1:]].split()}
    tools = {case["tool"] for case in examples.every_case() if case.get("tool")}

    assert {"kali-linux-headless", "iputils-ping", "traceroute", "openssh-server", "sudo"} <= packages
    assert tools and tools <= packages, "every tool a case runs is installed on the attacker"


def test_kali_keeps_the_files_the_platform_reads_and_writes_where_the_container_had_them():
    script = text("kali/install.sh")

    assert "install -m 0755 set-origin /usr/local/sbin/set-origin" in script
    assert "install -m 0644 bashrc /root/.bashrc" in script
    assert "ln -sf /usr/share/zoneinfo/Asia/Seoul /etc/localtime" in script


def test_kali_audits_the_learner_s_execs_and_keeps_no_command_log_of_its_own():
    script = text("kali/install.sh")
    rules = filled("kali/command-audit.rules", learner_uid=1000)

    assert "commands_audited_for kali" in script
    assert {"auditd", "rsyslog"} <= set(assigned("kali/install.sh")["SYSTEM"].split())
    assert "auditd.service rsyslog.service command-heartbeat.timer" in script
    assert rules.splitlines() == [
        "-w /usr/local/libexec/command-mark -p x -k mark",
        "-a always,exit -F arch=b64 -S execve -F auid=1000 -k commands",
        "-a always,exit -F arch=b32 -S execve -F auid=1000 -k commands",
        "-a always,exit -F arch=b64 -S clone -F a0=0x1200011 -F auid=1000 -k forks",
        "-a always,exit -F arch=b64 -S setpgid -F auid=1000 -k groups",
        "-w /usr/local/libexec/command-heartbeat -p x -k heartbeat"]
    assert 'key=\\"forks\\"' in text("kali/command-shipper.conf")
    assert 'key=\\"groups\\"' in text("kali/command-shipper.conf")
    assert "sed -i '/pam_motd\\.so/d' /etc/pam.d/sshd" in script.splitlines()
    assert "/var/log/commands.log" not in script.replace("rm -f /usr/local/lib/shell-hook.sh /var/log/commands.log", "")
    assert "OnUnitActiveSec=30s" in text("kali/command-heartbeat.timer")
    assert "ExecStart=/usr/local/libexec/command-heartbeat" in text("kali/command-heartbeat.service")


def test_kali_ships_auditd_s_own_log_and_not_its_syslog_plugin_s_lines():
    script = text("kali/install.sh")
    shipper = text("kali/command-shipper.conf")
    sealed = script.split("sealed_for_snapshot() {", 1)[1].split("\n}", 1)[0]

    assert shipper.splitlines()[:2] == [
        'module(load="imfile")',
        'input(type="imfile" File="/var/log/audit/audit.log" Tag="audisp-syslog" Facility="user" Severity="info")'], (
        "user-orders #241: audisp-syslog 4.2.1 cuts a record that crosses its 16 KiB buffer's end in two, and the "
        "shipper's filter drops both halves, so 3 of 400 commands lost their SYSCALL; auditd's log keeps each whole")
    assert "freshStartTail" not in shipper, "a slot's first boot reads its new audit.log from the start"
    assert "printf 'active = no\\n" in script, "the plugin's lines would come again beside the log's, some cut"
    assert "rm -f /var/log/audit/audit.log /var/log/audit/audit.log.* /var/spool/rsyslog/imfile-state:*" in sealed, (
        "the image keeps neither the bake's audit log nor imfile's place in it")


def test_architecture_names_every_audit_key_kali_ships():
    lines = (ROOT / "docs/ARCHITECTURE.md").read_text(encoding="utf-8").splitlines()
    start = next(at for at, line in enumerate(lines) if line.startswith("- auditd가 남기는 키는"))
    bullet = " ".join([lines[start], *takewhile(lambda line: line.startswith("  "), lines[start + 1:])])
    keys = set(re.findall(r"-k (\w+)$", text("kali/command-audit.rules"), re.M))

    assert keys - set(re.findall(r"`(\w+)`", bullet)) == set()


def test_every_kali_shell_marks_its_prompt_and_the_start_of_each_typed_line_and_root_s_shell_is_bash_too():
    script = text("kali/install.sh")
    bashrc = text("kali/bashrc")

    assert "install -m 0755 command-mark /usr/local/libexec/command-mark" in script
    assert text("kali/command-mark") == "#!/bin/sh\nexit 0\n"
    assert [line.strip() for line in bashrc.rstrip().splitlines()[-5:]] == [
        "PROMPT_COMMAND=(command_idle precmd)",
        "PS0='$(/usr/local/libexec/command-mark typed $$ \"$(fc -ln -0 2>/dev/null)\")'",
        "readonly -f command_idle",
        "readonly PROMPT_COMMAND PS0 HISTCONTROL",
        "fi"]
    assert "HISTCONTROL=ignoredups" in bashrc and "ignoreboth" not in bashrc, (
        "review r21: the mark names the typed line from history, so a line led by a space must be kept there too")
    assert "basename" not in bashrc
    assert text("kali/bash_logout") == '/usr/local/libexec/command-mark idle "$$"\n'
    assert {"install -m 0644 bashrc /root/.bashrc", "install -m 0644 bash_logout /root/.bash_logout",
            "install -m 0644 bash_logout /etc/skel/.bash_logout", "usermod -s /bin/bash root"} \
        <= set(script.splitlines())
    assert 'bash_logout "$home/.bash_logout"' in script
    assert 'key=\\"mark\\"' in text("kali/command-shipper.conf")


def test_the_idle_mark_keeps_the_exit_status_the_prompt_reports():
    shell = subprocess.run(
        ["bash", "--noprofile", "--norc", "-ic", 'source "$1"; false; command_idle 2>/dev/null; echo "$?"', "bash",
         str(ROLES / "kali/bashrc")],
        capture_output=True, text=True, timeout=30)

    assert shell.stdout.strip() == "1"


def test_kali_ships_the_audit_records_to_the_router_at_once_and_the_infra_relays_them_as_the_slot_s_kali():
    shipper = filled("kali/command-shipper.conf", router=router_address())
    relay = filled("infra/log-relay.conf", slot=7, log_server="10.40.0.10", collector="10.31.0.2",
                   router=router_address())
    edge = filled("infra/edge.nft", wan="wan", mgmt="mgmt", router=router_address(), kali="5.188.10.10")
    entered = edge.split("chain input", 1)[1].split("\n  }", 1)[0]
    filebeat = yaml.safe_load(FILEBEAT.read_text())

    assert 'programname == "audisp-syslog"' in shipper
    assert f'Target="{router_address()}" Port="{stack_plan.SHIPPED_PORT}" Protocol="tcp"' in shipper
    assert f'input(type="imtcp" address="{router_address()}" port="{stack_plan.SHIPPED_PORT}" ruleset="commands")' \
        in relay
    assert relayed_as(relay)["commands"] == ("kali", "kali-audit")
    assert filebeat_slot("kali-7") == "7"
    assert (f'iifname "wan" ip saddr 5.188.10.10 ip daddr {router_address()} tcp dport {stack_plan.SHIPPED_PORT} '
            f'accept') in entered
    assert entered.index("tcp dport 514 accept") < entered.index('iifname "wan" drop')
    assert '-d "$ROUTER" -p tcp --dport "$SHIPPED_PORT" -j RETURN' in text("kali/set-origin")
    assert assigned("kali/set-origin")["ROUTER"] == router_address()
    assert {"index": "commands-%{[cr_slot]}", "when.equals": {"event.module": "kali_audit"}} \
        == filebeat["output.elasticsearch"]["indices"][0]
    assert "log.syslog.appname: kali-audit" in yaml.safe_dump(filebeat)


def test_kali_s_shell_sends_web_requests_straight_to_the_site_with_no_proxy_of_the_box_s_own():
    named_proxy = re.findall(r"[\w./-]*proxy[\w./-]*", text("kali/install.sh"), re.I)
    units = sorted(path.name for path in (ROLES / "kali").glob("*.service"))

    assert named_proxy == ["mitmproxy"], (
        "a terminal request reaches the WAF as the tool sent it and is the attacker's by its origin; "
        "mitmproxy stays only as a tool the learner may run"
    )
    assert units == ["command-heartbeat.service", "slot-boot.service"]
    assert not list((ROLES / "kali").glob("*.py"))


def test_kali_resolves_the_sites_to_the_router_s_public_address_and_routes_through_it():
    router = router_address()

    assert router == "121.134.88.42"
    assert assigned("kali/install.sh")["ROUTER"] == router
    assert assigned("kali/slot-boot")["ROUTER"] == router
    assert assigned("infra/slot-boot")["ROUTER"] == router
    assert "fsl.aps.or.kr" not in text("kali/install.sh"), "cloud-init names the slot's one site on every boot"
    assert 'ip route replace default via "$ROUTER" dev "$internet" onlink src "$source"' in text("kali/slot-boot")


def test_kali_boots_into_cloud_init_even_when_a_generator_dies(tmp_path):
    script = text("kali/install.sh")
    body = re.search(r"^cloud_init_on_every_boot\(\) \{\n.*?^\}\n", script, re.M | re.S)[0]
    rooted = body.replace(" /etc/", f" {tmp_path}/etc/").replace(" /usr/", f" {tmp_path}/usr/")

    subprocess.run(["sh", "-euc", f"{rooted}cloud_init_on_every_boot"], check=True)

    generators = tmp_path / "etc/systemd/system-generators"
    wanted = tmp_path / "etc/systemd/system/multi-user.target.wants/cloud-init.target"
    assert (generators / "systemd-sslh-generator").readlink() == Path("/dev/null"), (
        "sslh's generator, pulled in by kali-linux-headless, aborted on a slow boot and systemd stopped waiting "
        "for cloud-init's generator"
    )
    assert wanted.readlink() == tmp_path / "usr/lib/systemd/system/cloud-init.target"
    order = script.rstrip().splitlines()
    assert order.index("cloud_init_on_every_boot") < order.index("sealed_for_snapshot")


def test_nothing_kali_installs_that_a_learner_can_list_carries_the_platform_s_name():
    for name in ("install.sh", "slot-boot", "slot-boot.service"):
        assert not re.search(r"\bcr[-_.]", text(f"kali/{name}")), name


def test_the_waf_builds_pinned_versions_each_checked_by_its_sha256():
    built = assigned("waf/install.sh")
    script = text("waf/install.sh")

    assert {name: built[name] for name in ("NGINX", "MODSECURITY", "CONNECTOR", "CRS")} == {
        "NGINX": "1.24.0", "MODSECURITY": "3.0.16", "CONNECTOR": "1.0.4", "CRS": "4.25.1"}
    for name in ("NGINX", "MODSECURITY", "CONNECTOR", "CRS"):
        assert SHA256.fullmatch(built[f"{name}_SHA256"]), name
        assert f"${name}_SHA256" in script, f"{name}'s download is checked against its digest"
    assert built["RELEASES"].startswith("https://github.com/") and built["CRS_RELEASES"].startswith("https://github.com/")


def test_the_waf_ships_the_audit_access_and_error_logs_under_the_tags_filebeat_reads():
    audit = re.search(r"^SecAuditLog (\S+)$", text("waf/modsecurity.conf"), re.M)[1]
    access = re.search(r"^access_log (\S+) access;$", text("waf/sites.conf"), re.M)[1]
    error = re.search(r"^error_log (\S+) warn;$", text("waf/sites.conf"), re.M)[1]
    shipped = dict((tag, path) for path, tag in
                   re.findall(r'File="([^"]+)" Tag="([^"]+)"', text("waf/log-shipper.conf")))
    filebeat = yaml.safe_dump(yaml.safe_load(FILEBEAT.read_text()))

    assert shipped == {"modsecurity": audit, "nginx-access": access, "nginx-error": error}
    assert re.findall(r'programname == "([a-z-]+)"', text("infra/log-relay.conf")) == [
        "modsecurity", "nginx-access", "nginx-error", "audisp-syslog", "audispd"], (
        "the infra relays exactly the WAF's three logs and Kali's audit records")
    assert all(f"log.syslog.appname: {tag}" in filebeat for tag in shipped)
    assert assigned("waf/install.sh")["AUDIT_LOG"] == audit
    assert assigned("waf/install.sh")["ACCESS_LOG"] == access
    assert assigned("waf/install.sh")["ERROR_LOG"] == error


@pytest.mark.parametrize("role", ["waf", "infra", "kali"])
def test_every_role_that_ships_logs_keeps_each_identical_line_instead_of_folding_repeats(role, tmp_path):
    stock = tmp_path / "rsyslog.conf"
    stock.write_text("$RepeatedMsgReduction on\n$FileOwner syslog\n")
    folding = re.search(r"^  (sed -i 's/\^\\\$RepeatedMsgReduction[^\n]*) /etc/rsyslog\.conf$",
                        text(f"{role}/install.sh"), re.M)

    assert folding, f"{role}/install.sh leaves rsyslog folding identical log lines into one"
    subprocess.run(["sh", "-c", f"{folding[1]} {shlex.quote(str(stock))}"], check=True)
    assert stock.read_text() == "$RepeatedMsgReduction off\n$FileOwner syslog\n"


def test_the_waf_ships_to_the_slot_log_server_by_tcp_on_the_port_the_infra_listens_on():
    shipper = filled("waf/log-shipper.conf", log_server="10.40.0.10")

    assert f'Target="10.40.0.10" Port="{stack_plan.SHIPPED_PORT}" Protocol="tcp"' in shipper
    assert f'port="{stack_plan.SHIPPED_PORT}" ruleset="relayed"' in text("infra/log-relay.conf")
    assert f'tcp dport {stack_plan.SHIPPED_PORT} accept' in text("infra/edge.nft")


@pytest.mark.parametrize("wargame", sorted(WARGAMES))
def test_the_waf_validates_its_configuration_and_reloads_as_the_platform_asks(wargame):
    waf = device("cr-waf", wargame)
    script = text("waf/install.sh")

    modsec, sites = assigned("waf/install.sh")["MODSEC_DIR"], assigned("waf/install.sh")["DEFENCE_DIR"]
    assert waf.files == (f"{modsec}/crs/crs-setup.conf",
                         assigned("waf/install.sh")["EXCLUSIONS"].replace("$MODSEC_DIR", modsec),
                         assigned("waf/install.sh")["AFTER_EXCLUSIONS"].replace("$MODSEC_DIR", modsec),
                         f"{sites}/http.conf", f"{sites}/server.conf")
    assert waf.reload.split()[:2] == ["nginx", "-t"] and "nginx -s reload" in waf.reload
    assert '[ -f "$EXCLUSIONS" ] || install -m 0644 /dev/null "$EXCLUSIONS"' in script
    assert '[ -f "$AFTER_EXCLUSIONS" ] || install -m 0644 /dev/null "$AFTER_EXCLUSIONS"' in script
    assert '[ -f "$DEFENCE_DIR/$site" ] || install -m 0644 /dev/null "$DEFENCE_DIR/$site"' in script
    assert "nginx -t\n" in script
    assert "Before=nginx.service" in text("waf/slot-boot.service"), "nginx reads the slot's upstream when it starts"


def test_the_waf_and_the_target_take_the_site_s_address_from_the_same_device():
    for wargame in sorted(WARGAMES):
        nodes = {node.role: node.env for node in planned(wargame).nodes}
        assert nodes["waf"]["SITE_UPSTREAM"] == f"{nodes['target']['SITE_ADDRESS']}:{nodes['target']['SITE_PORT']}"
        assert nodes["waf"]["SITE"] == nodes["target"]["SITE_NAME"] == nodes["infra"]["SITES"]


def test_the_infra_runs_the_sensor_image_pinned_by_its_digest():
    image = assigned("infra/install.sh")["SENSOR_IMAGE"]

    name, _, digest = image.partition("@sha256:")
    assert name == "jasonish/suricata" and SHA256.fullmatch(digest)
    assert f"  {image} \\\n" in text("infra/sensor.service")


@pytest.mark.parametrize("wargame", sorted(WARGAMES))
def test_the_infra_sensor_reads_its_rules_where_the_platform_writes_them_and_reloads_by_suricatasc(wargame):
    sensor = definition(wargame).filling("sensor")
    unit = text("infra/sensor.service")
    rules = assigned("infra/install.sh")["RULES_DIR"]

    assert sensor.node == "cr-infra" and sensor.rules == f"{rules}/local.rules"
    assert sensor.reload.split()[0] == "suricatasc"
    assert "install -m 0755 suricatasc /usr/local/bin/suricatasc" in text("infra/install.sh")
    assert "docker exec -i sensor suricatasc" in text("infra/suricatasc")
    assert f"-v {rules}:{rules}" in unit and "--name sensor" in unit
    assert "--network host" in unit and f"--af-packet={SensorConfig.interface}" in unit


def test_the_infra_ships_the_eve_log_suricata_writes():
    config = yaml.safe_load(text("infra/suricata.yaml").removeprefix(YAML_HEADER))
    [eve] = [output["eve-log"] for output in config["outputs"] if "eve-log" in output]
    written = f"{config['default-log-dir'].rstrip('/')}/{eve['filename']}"
    relay = text("infra/log-relay.conf")

    assert f'File="{written}" Tag="suricata"' in relay
    assert f"-v {assigned('infra/install.sh')['EVE_DIR']}:{config['default-log-dir'].rstrip('/')}" \
        in text("infra/sensor.service")


@pytest.mark.parametrize("slot", (1, 7, 42))
def test_every_line_the_infra_relays_names_a_sender_filebeat_takes_the_slot_from(slot):
    relay = filled("infra/log-relay.conf", slot=slot, log_server="10.40.0.10", collector="10.31.0.2")
    senders = relayed_as(relay)

    assert senders == {"relayed": ("waf", "$programname"), "sensed": ("infra", "suricata"),
                       "commands": ("kali", "kali-audit"), "edge-access": ("edge", "nginx-access"),
                       "edge-error": ("edge", "nginx-error"), "edge-record": ("edge", "edge-record")}
    assert f"%$!cr_sender%-{slot} %$!cr_tag% " in collected_line(relay)
    assert all(filebeat_slot(f"{sender}-{slot}") == str(slot) for sender, _ in senders.values())
    assert relay.count(f'Target="10.31.0.2" Port="{fabric.COLLECTOR_PORT}" Protocol="tcp"') == 1
    assert 'Protocol="udp"' not in relay


def test_every_line_the_infra_relays_to_the_collector_waits_in_one_queue_so_it_arrives_in_the_order_it_came():
    relay = text("infra/log-relay.conf")
    [forwarding] = re.findall(r'action\(type="omfwd"[^)]*Port="5140"[^)]*\)', relay)
    calls = re.findall(r"^\s*call (\S+)$", relay, re.M)

    assert 'Template="collected"' in forwarding and 'queue.type="LinkedList"' in forwarding
    assert relay.index('ruleset(name="collected")') < relay.index('ruleset(name="relayed")')
    assert set(calls) == {"collected"} and len(calls) == len(relayed_as(relay)) == 6, (
        "a line of the slot that reached the collector after the round ended then means every line the infra "
        "took before it reached the collector too, so the judge can wait for one")


RELAYED_AT = {"%PRI%": "14", "%TIMESTAMP:::date-rfc3339%": "2026-12-13T11:20:01.123456+09:00", "%PROCID%": "-",
              "%MSGID%": "-", "%STRUCTURED-DATA%": "-"}


def relayed_line(relay: str, template: str, message: str) -> str:
    shape = re.search(rf'template\(name="{template}" type="string" string="([^"]+)"\)', relay)[1]
    for field, value in {**RELAYED_AT, "%msg%": message, "\\n": "\n"}.items():
        shape = shape.replace(field, value)
    return shape


def rule_of(block: str) -> str:
    return block.split(f'if $programname == "{notices.TAG}" then {{', 1)[1].split("}", 1)[0]


def test_the_infra_relays_each_role_s_notices_to_the_platform_s_notice_port_named_by_the_input_they_came_in_on():
    relay = filled("infra/log-relay.conf", slot=7, log_server="10.40.0.10", collector="10.31.0.2",
                   router=router_address())
    relayed = relay.split('ruleset(name="relayed")', 1)[1].split("\n}", 1)[0]
    commands = relay.split('ruleset(name="commands")', 1)[1].split("\n}", 1)[0]
    own = relay.split("ruleset(name=", 1)[0]

    for block, template, role, kind in ((relayed, "waf-notice", "waf", notices.WAF_RELOAD),
                                        (commands, "kali-notice", "kali", notices.RUN_EXITED),
                                        (own, "infra-notice", "infra", notices.REQUEST_DONE)):
        rule = rule_of(block)
        assert f'Target="10.31.0.2" Port="{notices.PORT}" Protocol="tcp" Template="{template}"' in rule
        assert 'queue.type="LinkedList"' in rule and 'action.resumeRetryCount="-1"' in rule, (
            "a platform restart holds the notices in their own queue and blocks no log line")
        assert notices.parsed(relayed_line(relay, template, f" {kind} 9")) == notices.Notice(role, 7, kind, "9")
    assert relayed.index(notices.TAG) < relayed.index('"modsecurity"') and commands.index(notices.TAG) < commands.index(
        "audisp-syslog"), "the sender's role is the input a notice came in on, never anything in the line"


def test_kali_and_the_waf_send_their_notices_to_the_infra_on_the_log_path_they_already_have():
    shipper = filled("kali/command-shipper.conf", router=router_address())
    waf = filled("waf/log-shipper.conf", log_server="172.29.0.10")

    for rule, target in ((rule_of(shipper), router_address()), (rule_of(waf), "172.29.0.10")):
        assert f'Target="{target}" Port="{stack_plan.SHIPPED_PORT}" Protocol="tcp"' in rule
        assert 'Template="RSYSLOG_SyslogProtocol23Format"' in rule and 'queue.type="LinkedList"' in rule
    assert waf.index(notices.TAG) < waf.index('ruleset(name="waf-logs")'), "the WAF's own logger lines take the default ruleset"


def test_every_line_a_role_forwards_waits_in_its_own_queue_and_is_sent_again_until_the_receiver_takes_it():
    for role_file in ("infra/log-relay.conf", "waf/log-shipper.conf", "kali/command-shipper.conf"):
        forwarding = re.findall(r'action\(type="omfwd"[^)]*\)', text(role_file))

        assert forwarding, role_file
        for action in forwarding:
            assert 'queue.type="LinkedList"' in action and 'action.resumeRetryCount="-1"' in action, (
                f"{role_file}: {action}; an action with no queue of its own and no endless retry drops what it is "
                "handed while the collector restarts, and a dropped alert line turns a detection O into X")
            assert 'action.resumeInterval="5"' in action, action
            assert int(re.search(r'queue\.size="(\d+)"', action)[1]) >= 10000, action
            assert "queue.filename" not in action, "the notices' queues are in memory, and so are the logs'"


def test_the_infra_tells_the_platform_its_edge_loaded_only_once_its_relay_runs():
    boot = text("infra/slot-boot")

    assert boot.rstrip().endswith("systemctl restart rsyslog.service\nlogger -t cr_notice edge-loaded || true")


def test_the_edge_tells_the_platform_of_every_request_done_but_a_customer_s():
    rendered = text("infra/edge.conf")
    served = edge_server(rendered, EDGE_FRONT)
    boot = text("infra/slot-boot")
    geo = re.search(r"^geo \$edge_notice \{\n(.*?)^\}", rendered, re.M | re.S)[1]

    assert "default 1;" in geo and f"include {assigned('infra/slot-boot')['EDGE_CUSTOMERS']};" in geo
    assert "log_format edge_notice 'request-done';" in rendered
    assert (f"access_log syslog:server=unix:/dev/log,tag={notices.TAG},nohostname edge_notice if=$edge_notice;"
            in served)
    assert notices.TAG not in edge_server(rendered, EDGE_REDIRECT)
    assert "for address in $CUSTOMERS; do printf '%s 0;\\n' \"$address\"; done > \"$EDGE_CUSTOMERS\"" in boot
    assert boot.index('> "$EDGE_CUSTOMERS"') < boot.index('> "$EDGE_CONF"'), "nginx reads the customers before it serves"


@pytest.mark.parametrize("wargame", sorted(WARGAMES))
def test_the_infra_edge_takes_the_web_ports_itself_from_the_round_s_unspent_origins_and_forwards_nothing(wargame):
    env = next(node.env for node in planned(wargame).nodes if node.role == "infra")
    [(_, upstream)] = device("cr-edge", wargame).forwards.items()
    edge = filled("infra/edge.nft", wan="wan", mgmt="mgmt", router=router_address(), kali="5.188.10.10")
    forward = edge.split("chain forward", 1)[1].split("}", 1)[0]
    entered = edge.split("chain input", 1)[1].split("\n  }", 1)[0]
    web = f'iifname "wan" ip daddr {router_address()} tcp dport {{ 80, 443 }}'
    lines = [line.strip() for line in entered.splitlines() if "iifname" in line]

    assert upstream == "cr-waf" and env["WAF_FRONT"] == "10.30.0.247"
    assert "prerouting" not in edge and "dnat" not in edge, "the edge proxies the sites; it translates no address"
    assert [line.strip() for line in forward.splitlines() if "iifname" in line] == ['iifname "wan" drop'], (
        "nothing from the internet crosses the router; every request ends at the edge's TLS front")
    assert lines[:4] == [f"{web} ip saddr @spent drop", f"{web} ip saddr != @pool drop",
                         'iifname "wan" ct state established,related accept', f"{web} accept"], (
        "an origin the round left is cut even on an open connection, and only the round's origins reach the sites")
    assert 'iifname "wan" meta l4proto icmp accept' in entered
    assert 'iifname "wan" meta l4proto udp reject' in entered, "traceroute's last probe is answered port unreachable"
    assert entered.index('meta l4proto udp reject') < entered.index('iifname "wan" drop')
    assert "net.ipv4.ip_forward = 1" in text("infra/install.sh")


def test_the_infra_names_the_nic_the_sensor_reads_by_the_address_the_slot_hands_it():
    boot = text("infra/slot-boot")
    named = assigned("infra/slot-boot")["SENSED_NAME"]

    assert named == SensorConfig.interface == assigned("infra/tcpdump")["INTERFACE"]
    assert 'sensed_named "$(held_by "$SENSED")"' in boot
    assert 'ip link property add dev "$1" altname "$SENSED_NAME"' in boot, (
        "the router's NIC keeps its own name and address; the sensor and the analyst's tcpdump read it as dmz")
    assert 'offloads_off "$1"' in boot and "tso off gso off gro off lro off" in boot, (
        "the sensor sees the frames as they cross the wire")
    assert "bridge" not in boot.lower() and "flush" not in boot


def test_the_infra_runs_the_customers_program_as_its_own_account_from_the_plan_the_platform_writes():
    from sandbox import customers

    unit = text(f"infra/{customers.SERVICE}")
    named = assigned("infra/install.sh")

    assert f"User={customers.ACCOUNT}" in unit and f"Group={customers.ACCOUNT}" in unit
    assert (f"ExecStart=/usr/bin/python3 {named['CUSTOMERS_PROGRAM_DIR']}/customers.py {customers.PLAN} "
            f"{customers.RECORDS}") in unit
    assert f"ConditionPathExists={customers.PLAN}" in unit
    assert named["CUSTOMERS_ACCOUNT"] == customers.ACCOUNT and named["CUSTOMERS_HOME"] == customers.HOME
    assert f"install -m 0644 {customers.SERVICE} /etc/systemd/system/" in text("infra/install.sh")
    assert f"systemctl enable {customers.SERVICE}" not in text("infra/install.sh"), (
        "the customers start with a round, not with the box")


GUIDE = ROOT / "docs/WARGAME-GUIDE.md"
CUSTOMER = {"id": "u01", "origin": "kr", "bind": "198.51.100.7", "target": "https://w2.range.fsl.aps.or.kr"}


def customers_program():
    spec = importlib.util.spec_from_file_location("infra_customers", ROLES / "infra/customers.py")
    program = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(program)
    return program


LOOKS_TWICE = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("infra_customers", sys.argv[1])
program = importlib.util.module_from_spec(spec)
spec.loader.exec_module(program)
def looked(self):
    print("looked", flush=True)
program.Customers.look = looked
program.main(sys.argv[2], sys.argv[3])
print("stopped", flush=True)
"""


def test_the_customers_program_rereads_its_plan_when_told_and_never_on_a_timer(tmp_path):
    import signal

    (tmp_path / "plan.json").write_text("{}")
    running = subprocess.Popen([sys.executable, "-c", LOOKS_TWICE, str(ROLES / "infra/customers.py"),
                                str(tmp_path / "plan.json"), str(tmp_path / "records.jsonl")],
                               stdout=subprocess.PIPE, text=True)
    try:
        assert running.stdout.readline() == "looked\n"
        running.send_signal(signal.SIGHUP)
        assert running.stdout.readline() == "looked\n"
        running.send_signal(signal.SIGTERM)
        assert running.stdout.readline() == "stopped\n"
        assert running.wait(10) == 0
    finally:
        running.kill()
    assert "LOOK_EVERY" not in text("infra/customers.py"), "Part 1 M4: the plan was reread every second"


def benign_section_opening() -> str:
    text = GUIDE.read_text(encoding="utf-8")
    start = text.index("### 7.3 ")
    return " ".join(text[start:text.index("\n\n", text.index("\n\n", start) + 2)].split())


def test_the_guide_says_a_customer_gets_the_before_page_and_the_redirect_from_its_address_and_a_refusal_is_a_mistake():
    from training.traffic import customers as traffic

    program = customers_program()
    held = program.Customers.__new__(program.Customers)
    held.stopping, held.pace, held.jars, held.pages = threading.Event(), program.Pace(1e9), {}, {}
    held.headers = lambda plan, flow, marker, given: {}
    held.record = lambda record: None
    sent = []

    def exchange(user, method, path, headers, body, timeout):
        answer = program.Answer(source=user["bind"])
        answer.status = 302 if method == "POST" else 200
        answer.head = "Location: https://w2.range.fsl.aps.or.kr/user/sujin.han/" if method == "POST" else ""
        answer.page = b'name="_wpnonce" value="abc123"'
        sent.append((method, path, answer.source))
        return answer

    held.exchange = exchange
    held.perform({"host": "w2.range.fsl.aps.or.kr", "users": [CUSTOMER]}, {"user": 0, "action": "registration", "steps": [
        {"step": traffic.PREFETCH, "method": "GET", "path": "/register/", "pattern": 'name="_wpnonce" value="([a-f0-9]+)"'},
        {"step": traffic.REQUEST, "method": "POST", "path": "/register/", "form": {"_wpnonce": "{nonce}"}}]})
    said = benign_section_opening()

    assert sent == [("GET", "/register/", CUSTOMER["bind"]), ("POST", "/register/", CUSTOMER["bind"]),
                    ("GET", "/user/sujin.han/", CUSTOMER["bind"])]
    assert "앞 페이지" in said and "리다이렉트" in said and "실수" in said, said


def test_the_infra_holds_the_customer_addresses_on_a_dummy_link_and_reaches_the_sites_at_the_edge_s_tls_front():
    boot = text("infra/slot-boot")
    env = next(node.env for node in planned().nodes if node.role == "infra")

    assert "ip link add customers type dummy" in boot
    assert 'ip addr replace "$address/32" dev customers' in boot, (
        "a /24 on the dummy link would route the attackers' replies into it")
    assert "printf '%s %s\\n' \"$ROUTER\" \"$site\" >> /etc/hosts" in boot, (
        "the customers reach the sites over https at the edge like everyone else, so the sensor sees them too")
    assert env["SITES"].split() == [f"{definition().wargame}.range.fsl.aps.or.kr"]
    assert not set(env["CUSTOMERS"].split()) & {row for origin in DECLARED.origins if origin.attacker
                                                  for row in stack_plan.origin_addresses(origin.subnet, 1)}


def test_a_crawler_operator_s_origin_is_held_whole_by_the_customers_and_never_by_kali():
    env = {node.role: node.env for node in planned().nodes}
    operators = [origin for origin in DECLARED.origins if origin.operator]
    held = {address for origin in operators for address in stack_plan.origin_addresses(origin.subnet, origin.addresses)}

    assert {origin.operator for origin in operators} == {"Google", "Microsoft", "Naver", "Kakao", "Censys", "UptimeRobot"}
    assert held <= set(env["infra"]["CUSTOMERS"].split())
    assert not held & {entry.split("/")[0] for entry in env["kali"]["ORIGINS"].split()}
    assert not any(ipaddress.ip_address(entry.split("/")[0]) in ipaddress.ip_network(origin.subnet)
                   for entry in env["kali"]["ORIGINS"].split() for origin in operators)


def test_kali_no_longer_carries_the_customers():
    assert "cr-users" not in text("kali/install.sh") and "customers.py" not in " ".join(
        path.name for path in (ROLES / "kali").iterdir())


def test_docker_on_the_infra_leaves_the_edge_s_forwarding_alone():
    daemon = json.loads(text("infra/daemon.json"))

    assert daemon["iptables"] is False and daemon["bridge"] == "none"


def edge_server(rendered: str, listen: str) -> str:
    return next(block for block in rendered.split("\nserver {")[1:] if f"listen {listen}" in block)


def test_the_edge_ends_tls_on_the_router_s_address_and_hands_plain_http_to_the_waf_with_the_client_appended():
    env = next(node.env for node in planned().nodes if node.role == "infra")
    rendered = filled("infra/edge.conf", router=router_address(), waf=env["WAF_FRONT"])
    served = edge_server(rendered, f"{router_address()}:443 ssl default_server")

    assert "ssl_certificate /etc/nginx/edge-tls/fullchain.pem;" in served
    assert "ssl_certificate_key /etc/nginx/edge-tls/privkey.pem;" in served
    assert f"proxy_pass http://{env['WAF_FRONT']}:80;" in served, "the sensor reads this plain leg on the dmz NIC"
    assert "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;" in served, (
        "the edge appends the address it took the connection from; the WAF and the sensor read only that last entry")
    assert "proxy_set_header X-Forwarded-Proto $scheme;" in served and "proxy_set_header Host $host;" in served
    assert "client_max_body_size 0;" in served, "the WAF's own limits decide what a body may be"
    assert "keepalive" not in rendered and "proxy_set_header Connection $edge_connection;" in served, (
        "one connection to the WAF per request, so the WAF and the sensor see each request on its own flow")
    assert "return 301 https://$host$request_uri;" in edge_server(rendered, f"{router_address()}:80 default_server")
    assert assigned("infra/slot-boot")["ROUTER"] == router_address()
    assert 'sed -e "s/@router@/$ROUTER/g" -e "s/@waf@/$WAF_FRONT/g" "$SHARE/edge.conf" > "$EDGE_CONF"' in text(
        "infra/slot-boot")


NGINX_MAP = re.compile(r'^map (?P<source>"[^"]*"|\S+) \$(?P<name>\w+) \{\n(?P<body>.*?)^\}', re.M | re.S)
NGINX_VARIABLE = re.compile(r"\$(\w+)")
EDGE_FRONT = "@router@:443 ssl default_server"
EDGE_REDIRECT = "@router@:80 default_server"


def nginx_maps(rendered: str) -> dict[str, tuple[str, list[tuple[str, ...]]]]:
    return {found["name"]: (found["source"].strip('"'),
                            [tuple(shlex.split(line.strip().rstrip(";"))) for line in found["body"].splitlines()
                             if line.strip()])
            for found in NGINX_MAP.finditer(rendered)}


def nginx_value(maps: dict, name: str, request: dict[str, str]) -> str:
    if name not in maps:
        return request.get(name, "")
    source, entries = maps[name]
    key = NGINX_VARIABLE.sub(lambda variable: nginx_value(maps, variable[1], request), source)
    exact = {match: value for match, value in entries if not match.startswith("~")}
    if key in exact and key != "default":
        return exact[key]
    return next((value for match, value in entries if match.startswith("~") and re.search(match[1:], key)),
                exact.get("default", ""))


def edge_logged(listen: str, upstream: str, status: int) -> tuple[bool, str]:
    rendered = text("infra/edge.conf")
    [condition] = re.findall(r"access_log /var/log/nginx/edge-access\.json edge if=\$(\w+);",
                             edge_server(rendered, listen))
    maps, request = nginx_maps(rendered), {"upstream_addr": upstream, "status": str(status)}
    return nginx_value(maps, condition, request) not in ("", "0"), nginx_value(maps, "edge_refused", request)


def test_the_edge_logs_every_request_it_answered_without_the_waf_in_the_waf_s_access_format():
    rendered = text("infra/edge.conf")
    edge_fields = re.findall(r'"(\w+)":', re.search(r"log_format edge escape=json '([^']+)';", rendered)[1])
    waf_fields = re.findall(r'"(\w+)":', re.search(r"log_format access escape=json '([^']+)';",
                                                    text("waf/sites.conf"))[1])
    waf = "10.30.0.247:80"

    assert edge_fields == waf_fields, "the platform reads the edge's own answers as WAF access records"
    assert edge_logged(EDGE_FRONT, "", 400) == (True, "true"), "a malformed request the edge refused, as the WAF's 400"
    assert edge_logged(EDGE_FRONT, "", 414) == (True, "false"), (
        "a URI past the edge's buffers never reaches the WAF; the WAF logged its own 414 as a plain access record")
    assert edge_logged(EDGE_FRONT, "", 494)[0] and edge_logged(EDGE_FRONT, "", 499)[0]
    assert edge_logged(EDGE_REDIRECT, "", 301) == (True, "false"), "a plain HTTP request is a request the origin sent"
    assert [edge_logged(EDGE_FRONT, waf, status)[0] for status in (200, 400, 403, 414)] == [False] * 4, (
        "a request the edge passed is the WAF's own record")
    assert assigned("infra/install.sh")["EDGE_ACCESS_LOG"] == "/var/log/nginx/edge-access.json"
    relay = filled("infra/log-relay.conf", slot=3, collector="10.31.0.2")
    assert 'File="/var/log/nginx/edge-access.json" Tag="nginx-access"' in relay
    assert relayed_as(relay)["edge-access"] == ("edge", "nginx-access")
    assert relayed_as(relay)["edge-error"] == ("edge", "nginx-error") and filebeat_slot("edge-3") == "3"


def test_the_edge_starts_after_slot_boot_restarts_on_failure_and_the_infra_is_ready_only_once_it_serves_tls():
    install = text("infra/install.sh")
    answers = next(node["answers"] for name, node in yaml.safe_load(
        (ROOT / "deploy/range/topology.yaml").read_text())["nodes"].items() if name == "cr-infra")
    loopback = edge_server(text("infra/edge.conf"), "127.0.0.1:8443 ssl")

    assert "Before=nginx.service" in text("infra/slot-boot.service")
    assert "Restart=on-failure" in install and "rm -f /etc/nginx/sites-enabled/default" in install
    assert "https://127.0.0.1:8443/healthz" in answers and 'return 200 "OK";' in loopback
    assert "nginx.service" in stack_plan.BOOTS["infra"]
    assert "edge_served" in text("infra/slot-boot").split("customers_addressed\n", 2)[-1]


def test_the_edge_boots_on_a_placeholder_root_alone_reads_until_the_platform_hands_the_site_certificate():
    boot = text("infra/slot-boot")

    assert assigned("infra/slot-boot")["TLS_DIR"] == "/etc/nginx/edge-tls"
    assert 'install -d -m 0700 -o root -g root "$TLS_DIR"' in boot
    assert "(umask 077 && openssl req -x509" in boot
    assert "install -d -m 0700 -o root -g root /etc/nginx/edge-tls" in text("infra/install.sh")
    sudoers = text("infra/analyst.sh")
    assert "edge-certificate" not in sudoers and "nginx" not in sudoers and "/etc/nginx" not in sudoers, (
        "the IDS seat's account reaches no tool that reads the key")


@pytest.fixture
def edge_tool(tmp_path):
    bin_dir, tls = tmp_path / "bin", tmp_path / "tls"
    bin_dir.mkdir()
    for name, body in (("nginx", 'exit "${NGINX_EXIT:-0}"'), ("systemctl", 'echo "$@" >> "$CALLS"'),
                       ("install", 'while [ "$#" -gt 1 ]; do case "$1" in -o|-g|-m) shift 2 ;; -d) shift ;; '
                                   '*) break ;; esac; done; mkdir -p "$@"')):
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_dir / name).chmod(0o755)
    script = tmp_path / "edge-certificate"
    script.write_text(text("infra/edge-certificate").replace("TLS_DIR=/etc/nginx/edge-tls", f"TLS_DIR={tls}"))
    script.chmod(0o755)

    def run(*argv, stdin="", nginx_exit=0):
        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "CALLS": str(tmp_path / "calls"),
               "NGINX_EXIT": str(nginx_exit)}
        return subprocess.run([str(script), *argv], input=stdin, capture_output=True, text=True, env=env, timeout=30)

    run.tls = tls
    run.calls = tmp_path / "calls"
    return run


def made_certificate(folder: Path, name: str) -> tuple[str, str]:
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", f"/CN={name}",
                    "-keyout", str(folder / "privkey.pem"), "-out", str(folder / "fullchain.pem")],
                   capture_output=True, check=True, timeout=60)
    return (folder / "fullchain.pem").read_text(), (folder / "privkey.pem").read_text()


def test_the_edge_takes_a_chain_and_its_key_from_stdin_keeps_them_root_only_and_answers_the_fingerprint(edge_tool,
                                                                                                    tmp_path):
    from sandbox import edge

    chain, key = made_certificate(tmp_path / "given", "w1.range.fsl.aps.or.kr")

    took = edge_tool(stdin=chain + key)

    assert took.returncode == 0, took.stderr
    assert took.stdout.strip() == edge.fingerprint(chain)
    assert (edge_tool.tls / "privkey.pem").read_text() == key and (edge_tool.tls / "fullchain.pem").read_text() == chain
    assert (edge_tool.tls / "privkey.pem").stat().st_mode & 0o077 == 0
    assert edge_tool.calls.read_text().split() == ["reload-or-restart", "nginx.service"]
    assert edge_tool("--fingerprint").stdout.strip() == edge.fingerprint(chain)
    assert not [path for path in edge_tool.tls.iterdir() if path.name.startswith(".incoming")]


def test_the_edge_refuses_a_key_of_another_certificate_and_keeps_what_it_served(edge_tool, tmp_path):
    held_chain, held_key = made_certificate(tmp_path / "held", "held")
    edge_tool(stdin=held_chain + held_key)
    other_chain, _ = made_certificate(tmp_path / "other", "other")

    refused = edge_tool(stdin=other_chain + held_key)
    broken = edge_tool(stdin=other_chain + made_certificate(tmp_path / "third", "third")[1], nginx_exit=1)

    assert refused.returncode == 1 and "does not belong" in refused.stderr
    assert broken.returncode == 1
    assert (edge_tool.tls / "fullchain.pem").read_text() == held_chain, "a configuration nginx refuses is put back"



def test_the_waf_takes_the_client_from_the_edge_s_x_forwarded_for_and_from_no_other_sender():
    from telemetry import elastic

    sites, boot, placeholder = text("waf/sites.conf"), text("waf/slot-boot"), text("waf/install.sh")
    env = next(node.env for node in planned().nodes if node.role == "waf")

    assert sites.index("include /etc/nginx/slot/edge.conf;") < sites.index("include /etc/nginx/defence/http.conf;")
    assert "set_real_ip_from %s;\\nreal_ip_header X-Forwarded-For;" in boot and '"$GATEWAY" "$GATEWAY" "$GATEWAY"' in boot
    assert "real_ip_recursive" not in boot, "only the last address, the one the edge appended, names the client"
    assert (env["GATEWAY"],) == elastic.PROXY_ADDRESSES, "the WAF and the alerts trust the same one proxy"
    assert "proxy_set_header X-Forwarded-For $forwarded_for;" in sites
    assert "proxy_set_header X-Forwarded-Proto $forwarded_proto;" in sites
    assert "$forwarded_proto" in placeholder and "$forwarded_for" in placeholder, "nginx -t passes in the bake"


def guide_commands() -> list[str]:
    blocks = re.findall(r"^```bash\n(.*?)^```", GUIDE.read_text(encoding="utf-8"), re.M | re.S)
    return [line for block in blocks for line in block.replace("\\\n", " ").splitlines()]


def test_the_guide_boots_a_target_with_the_waf_s_boot_files_checked_on_the_builder_s_reboot_before_the_seal():
    commands = guide_commands()
    grub = next(i for i, line in enumerate(commands) if line.endswith("| sudo tee /etc/default/grub.d/60-boot-time.cfg"))
    pinned = commands.index("sudo install -m 0644 /tmp/boot-time/cloud-init.cfg /etc/cloud/cloud.cfg.d/91-boot-time.cfg")
    one_process = commands.index("sudo ln -sfn /etc/systemd/system/cloud-init-main.service "
                                 "/etc/systemd/system/cloud-init.target.wants/cloud-init-main.service")
    updates = [commands.index(f"sudo {step}") for step in
               ("ldconfig", "systemd-sysusers", "journalctl --update-catalog", "/usr/lib/systemd/systemd-update-done")]
    kernel_line = re.search(r'GRUB_CMDLINE_LINUX_DEFAULT="[^"]*"', function_body(text("waf/install.sh"),
                                                                             "kernel_line_trimmed"))[0]

    assert 'scp -i "$KEY" deploy/roles/waf/cloud-init.cfg deploy/roles/waf/cloud-*.service ubuntu@$ADDR:/tmp/boot-time/' in commands
    assert kernel_line in commands[grub] and "GRUB_FORCE_PARTUUID=%s" in commands[grub]
    assert "sudo install -m 0644 /tmp/boot-time/cloud-*.service /etc/systemd/system/" in commands
    assert grub < pinned < one_process < commands.index("sudo reboot") < min(updates)
    assert updates == sorted(updates) and updates[-1] < commands.index("sudo cloud-init clean --logs")
    assert commands.index("sudo reboot") < commands.index("sudo sed -i '/^127\\.0\\.1\\.1[[:space:]]/d' /etc/hosts") < (
        commands.index("sudo cloud-init clean --logs")), (
        "manage_etc_hosts wrote the builder's own name on 127.0.1.1 at its reboot, and every range kept that line")
    assert "91-boot-time.cfg" > "90_dpkg.cfg", (
        "cloud-init lets the last file in cloud.cfg.d win; Ubuntu's 90_dpkg.cfg carries its own datasource_list")
