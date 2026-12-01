import importlib.util
import ipaddress
import json
import re
import shlex
import subprocess
from pathlib import Path

import pytest
import yaml

from sandbox import declaration
from sandbox import fabric
from sandbox import stack_plan

WARGAMES = sorted(path.parent.name for path in (Path(__file__).resolve().parents[2] / "wargames").glob("*/compose.yaml"))

ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "deploy/roles"
SCRIPTS = ("kali/install.sh", "kali/slot-boot", "waf/install.sh", "waf/slot-boot", "waf/analyst.sh", "infra/install.sh",
           "infra/slot-boot", "infra/suricatasc", "infra/suricata", "infra/analyst.sh", "target/install.sh", "target/wargames")
FILEBEAT = ROOT / "deploy/filebeat/filebeat.yml"
DECLARED = declaration.read()
YAML_HEADER = "%YAML 1.1\n---\n"
SHA256 = re.compile(r"[0-9a-f]{64}")


def text(role_file: str) -> str:
    return (ROLES / role_file).read_text()


def assigned(role_file: str) -> dict[str, str]:
    return {name: value.strip('"') for name, value in
            re.findall(r'^([A-Z_0-9]+)=("[^"]*"|\S+)$', text(role_file), re.M)}


def definition(wargame: str = "board") -> stack_plan.Definition:
    return stack_plan.read(ROOT, wargame)


def planned(wargame: str = "board") -> stack_plan.Plan:
    return stack_plan.plan(definition(wargame), 1, DECLARED.origins, DECLARED.default_origin, "10.31.0.2")


def device(name: str, wargame: str = "board") -> stack_plan.Device:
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


def render_module():
    spec = importlib.util.spec_from_file_location("role_render", ROLES / "target/render.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rendered_wargames(tag="abc", mtu=1442) -> dict[str, dict]:
    render = render_module()
    settings = yaml.safe_load(text("target/wargames.yaml"))
    return {wargame: render.rendered(wargame, yaml.safe_load((ROLES / f"target/{wargame}.yaml").read_text()),
                                     settings, tag, mtu)
            for wargame in sorted(WARGAMES)}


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


@pytest.mark.parametrize("role", ("kali", "waf", "infra", "target"))
def test_each_install_script_stops_at_the_first_failure_and_installs_only_files_of_its_own_directory(role):
    script = text(f"{role}/install.sh")

    assert script.startswith('#!/bin/sh\nset -eu\ncd "$(dirname "$0")"\n'), (
        "the bake runs install.sh from anywhere; the role's files are found beside it"
    )
    for source in installed_sources(role):
        assert (ROLES / role / source).is_file(), f"{role}/install.sh installs {source}, which is not in its directory"


@pytest.mark.parametrize("role", ("kali", "waf", "infra", "target"))
def test_each_image_leaves_cloud_init_to_run_again_for_every_slot_booted_from_it(role):
    script = text(f"{role}/install.sh").rstrip().splitlines()

    assert script[-1] == "sealed_for_snapshot"
    assert "cloud-init clean --logs" in text(f"{role}/install.sh")
    assert ": > /etc/machine-id" in text(f"{role}/install.sh")


@pytest.mark.parametrize("role", stack_plan.ROLES)
def test_every_unit_a_node_waits_on_before_it_reports_ready_is_one_its_image_installs_and_enables(role):
    script = text(f"{role}/install.sh")

    for unit in stack_plan.BOOTS[role]:
        if unit == "nginx.service":
            assert "nginx.service" in text("waf/slot-boot.service") and "systemctl enable nginx" in script
            continue
        assert (ROLES / role / unit).is_file(), f"{role} reports ready after {unit}, which it does not carry"
        assert f"systemctl enable {unit}" in script or re.search(rf"systemctl enable [^\n]*\b{unit}\b", script), (
            f"{unit} has to start at boot for {role} to report ready")


@pytest.mark.parametrize("carried, source", [
    ("infra/suricata.yaml", "deploy/suricata/suricata.yaml"),
    ("infra/local.rules", "deploy/suricata/rules/board.rules"),
    ("target/board.yaml", "wargames/board/compose.yaml"),
    ("target/corp.yaml", "wargames/corp/compose.yaml"),
])
def test_a_role_carries_the_file_the_platform_and_its_tests_read_not_a_copy_that_could_drift(carried, source):
    assert (ROLES / carried).resolve() == (ROOT / source).resolve()


def test_kali_installs_the_headless_set_the_tools_the_cases_run_and_sshd():
    named = assigned("kali/install.sh")
    installed = re.search(r"^installed (.+)$", text("kali/install.sh"), re.M)[1].split()
    packages = {word for word in installed if not word.startswith("$")}
    packages |= {package for word in installed if word.startswith("$") for package in named[word[1:]].split()}
    tools = {case["tool"] for path in (ROOT / "cases").glob("*.yaml")
             for case in yaml.safe_load(path.read_text()) or () if isinstance(case, dict) and case.get("tool")}

    assert {"kali-linux-headless", "iputils-ping", "traceroute", "openssh-server", "sudo"} <= packages
    assert tools and tools <= packages, "every tool a case runs is installed on the attacker"


def test_the_learner_on_kali_may_run_only_apt_update_and_apt_install_of_package_names_as_root():
    script = text("kali/install.sh")
    named = assigned("kali/install.sh")
    package_names = re.search(r"^PACKAGE_NAMES='([^']+)'$", script, re.M)[1]
    allowed = re.compile(package_names.removeprefix("^").removesuffix("$"))

    assert "NOPASSWD:ALL" not in script and "NOPASSWD: ALL" not in script
    assert not {"sudo", "adm", "lxd", "netdev", "kali-trusted"} & set(named["LEARNER_GROUPS"].split(","))
    assert 'usermod -s /bin/bash -G "$LEARNER_GROUPS" "$1"' in script, "an existing kali leaves the sudo group"
    assert "printf '%s ALL=(root) NOPASSWD: %s update, %s %s%s\\n' \"$1\" \"$APT_CLI\" \"$APT_CLI\" \"$PACKAGE_NAMES\" \"$metasploit_db\"" in script
    assert '[ ! -x "$MSFDB" ] || metasploit_db=", $MSFDB init, $MSFDB start"' in script, (
        "of msfdb only init and start, and only where the image has it")
    assert named["APT_CLI"] == "/usr/bin/apt" and 'visudo -cf "$LEARNER_SUDOERS.new"' in script
    for args in ("install sl", "install -y sl nmap", "install python3.12 libc6-dev g++"):
        assert allowed.fullmatch(args), args
    for args in ("install -c /tmp/x sl", "install sl -o Dpkg::Pre-Invoke::=/bin/sh", "install ./x.deb",
                 "install /tmp/x.deb", "install sl;sh", "install sl --reinstall", "remove auditd",
                 "update -o APT::Update::Pre-Invoke::=/bin/sh", "install sl/kali-rolling"):
        assert not allowed.fullmatch(args), args
    assert "sudo: false" in script and "/etc/cloud/cloud.cfg.d/99-learner.cfg" in script, (
        "cloud-init gives the image's default user no sudo rule at a slot's boot")
    sealed = script.split("sealed_for_snapshot() {", 1)[1].split("}", 1)[0]
    assert "rm -f /etc/sudoers.d/90-cloud-init-users" in sealed, "the builder's own cloud-init rule leaves the image"
    assert '"--force-confdef"; "--force-confold"' in script, "dpkg asks about no conffile, whose Z opens a root shell"


def test_tools_that_open_raw_sockets_carry_the_capability_instead_of_sudo():
    script = text("kali/install.sh")

    assert {"tcpdump", "/usr/lib/nmap/nmap", "masscan", "hping3"} <= set(assigned("kali/install.sh")["RAW_SOCKET_TOOLS"].split())
    assert 'setcap cap_net_raw,cap_net_admin+eip "$real"' in script
    assert script.index("raw_sockets_without_sudo\n") > script.index("installed kali-linux-headless")
    assert "libcap2-bin" in assigned("kali/install.sh")["SYSTEM"].split()


def test_the_learner_on_kali_listens_on_low_ports_edits_hosts_and_installs_python_tools_without_root():
    script = text("kali/install.sh")
    boot = text("kali/slot-boot")

    assert "printf 'net.ipv4.ip_unprivileged_port_start = 0\\n' > \"$LOW_PORTS\"" in script
    assert assigned("kali/install.sh")["LOW_PORTS"].startswith("/etc/sysctl.d/")
    assert script.index("low_ports_and_hosts_for kali") < script.index("sysctl --system")
    assert 'chgrp "$LEARNER" /etc/hosts' in boot and "chmod 0664 /etc/hosts" in boot, (
        "cloud-init writes /etc/hosts again at every boot, so the boot gives it back to the learner's group")
    assert "pipx" in assigned("kali/install.sh")["TOOLS"].split()


def test_kali_keeps_the_files_the_platform_reads_and_writes_where_the_container_had_them():
    script = text("kali/install.sh")

    assert "install -m 0644 web-proxy.py /usr/local/lib/web-proxy.py" in script
    assert "install -m 0755 set-origin /usr/local/sbin/set-origin" in script
    assert "install -d -m 0711 /var/lib/session" in script
    assert "install -m 0600 /dev/null /var/lib/session/active" in script, (
        "the label file stays readable only by root"
    )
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
        "-w /usr/local/libexec/command-heartbeat -p x -k heartbeat"]
    assert 'key=\\"forks\\"' in text("kali/command-shipper.conf")
    assert "sed -i '/pam_motd\\.so/d' /etc/pam.d/sshd" in script.splitlines()
    assert "/var/log/commands.log" not in script.replace("rm -f /usr/local/lib/shell-hook.sh /var/log/commands.log", "")
    assert "OnUnitActiveSec=30s" in text("kali/command-heartbeat.timer")
    assert "ExecStart=/usr/local/libexec/command-heartbeat" in text("kali/command-heartbeat.service")


def test_every_kali_shell_marks_its_prompt_and_the_start_of_each_typed_line_and_root_s_shell_is_bash_too():
    script = text("kali/install.sh")
    bashrc = text("kali/bashrc")

    assert "install -m 0755 command-mark /usr/local/libexec/command-mark" in script
    assert text("kali/command-mark") == "#!/bin/sh\nexit 0\n"
    assert [line.strip() for line in bashrc.rstrip().splitlines()[-5:]] == [
        "PROMPT_COMMAND=(command_idle precmd)",
        "PS0='$(/usr/local/libexec/command-mark typed $$)'",
        "readonly -f command_idle",
        "readonly PROMPT_COMMAND PS0",
        "fi"]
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
    edge = filled("infra/edge.nft", wan="wan", mgmt="mgmt", router=router_address(), waf="10.30.0.247",
                  kali="5.188.10.10")
    entered = edge.split("chain input", 1)[1].split("}", 1)[0]
    filebeat = yaml.safe_load(FILEBEAT.read_text())

    assert 'programname == "audisp-syslog"' in shipper
    assert f'Target="{router_address()}" Port="{stack_plan.SHIPPED_PORT}" Protocol="tcp"' in shipper
    assert f'input(type="imtcp" address="{router_address()}" port="{stack_plan.SHIPPED_PORT}" ruleset="commands")' \
        in relay
    assert relay.split('ruleset(name="commands")', 1)[1].count('Template="kali-audit"') == 1
    assert filebeat_slot("kali-7") == "7"
    assert (f'iifname "wan" ip saddr 5.188.10.10 ip daddr {router_address()} tcp dport {stack_plan.SHIPPED_PORT} '
            f'accept') in entered
    assert entered.index("tcp dport 514 accept") < entered.index('iifname "wan" drop')
    assert '-d "$ROUTER" -p tcp --dport "$SHIPPED_PORT" -j RETURN' in text("kali/set-origin")
    assert assigned("kali/set-origin")["ROUTER"] == router_address()
    assert {"index": "commands-%{[cr_slot]}", "when.equals": {"event.module": "kali_audit"}} \
        == filebeat["output.elasticsearch"]["indices"][0]
    assert "log.syslog.appname: kali-audit" in yaml.safe_dump(filebeat)


def test_kali_s_web_proxy_listens_where_its_shell_sends_web_requests():
    unit = text("kali/web-proxy.service")
    port = assigned("kali/install.sh")["PROXY_PORT"]

    assert f"--listen-port {port} " in unit
    assert "-s /usr/local/lib/web-proxy.py" in unit and "--set block_global=false" in unit
    assert "http://127.0.0.1:%s" in text("kali/install.sh")


def test_kali_resolves_the_sites_to_the_router_s_public_address_and_routes_through_it():
    router = router_address()

    assert router == "121.134.88.42"
    assert assigned("kali/install.sh")["ROUTER"] == router
    assert assigned("kali/slot-boot")["ROUTER"] == router
    assert assigned("infra/slot-boot")["ROUTER"] == router
    assert sorted(device("cr-waf").names) == ["board.com", "corp.com"]
    assert "'%s board.com\\n%s corp.com\\n'" in text("kali/install.sh")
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
    for name in ("install.sh", "slot-boot", "slot-boot.service", "web-proxy.service"):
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
                         f"{sites}/http.conf", f"{sites}/board.com.conf", f"{sites}/corp.com.conf")
    assert waf.reload.split()[:2] == ["nginx", "-t"] and "nginx -s reload" in waf.reload
    assert '[ -f "$EXCLUSIONS" ] || install -m 0644 /dev/null "$EXCLUSIONS"' in script
    assert '[ -f "$AFTER_EXCLUSIONS" ] || install -m 0644 /dev/null "$AFTER_EXCLUSIONS"' in script
    assert '[ -f "$DEFENCE_DIR/$site" ] || install -m 0644 /dev/null "$DEFENCE_DIR/$site"' in script
    assert "nginx -t\n" in script
    assert "Before=nginx.service" in text("waf/slot-boot.service"), "nginx resolves board and corp-wp when it starts"


def test_the_waf_and_the_target_agree_on_the_names_of_the_wargames_addresses():
    render = render_module()
    boot = text("waf/slot-boot")

    for wargame in sorted(WARGAMES):
        assert f"${render.address_variable(wargame)}" in boot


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
    assert "--network host" in unit and "--af-packet=br0" in unit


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
    senders = re.findall(r"%TIMESTAMP:::date-rfc3339% (\S+) (\S+) ", relay)

    assert {tag for _, tag in senders} == {"modsecurity", "nginx-access", "nginx-error", "suricata", "kali-audit"}
    assert all(filebeat_slot(sender) == str(slot) for sender, _ in senders)
    assert relay.count(f'Target="10.31.0.2" Port="{fabric.COLLECTOR_PORT}" Protocol="udp"') == 5


@pytest.mark.parametrize("wargame", sorted(WARGAMES))
def test_the_infra_edge_forwards_the_web_port_to_the_waf_only_and_answers_ping_and_traceroute(wargame):
    env = next(node.env for node in planned(wargame).nodes if node.role == "infra")
    [(port, forwarded)] = device("cr-edge", wargame).forwards.items()
    edge = filled("infra/edge.nft", wan="wan", mgmt="mgmt", router=router_address(), waf=env["WAF_FRONT"])
    nat = edge.split("chain prerouting", 1)[1].split("}", 1)[0]
    forward = edge.split("chain forward", 1)[1].split("}", 1)[0]
    entered = edge.split("chain input", 1)[1].split("}", 1)[0]

    assert forwarded == "cr-waf" and env["WAF_FRONT"] == "10.30.0.247"
    assert [line.strip() for line in nat.splitlines() if "iifname" in line] == [
        f'iifname "wan" ip daddr {router_address()} tcp dport {port} dnat to 10.30.0.247']
    assert [line.strip() for line in forward.splitlines() if "iifname" in line] == [
        'iifname "wan" ip saddr @spent drop', 'iifname "wan" ip saddr != @pool drop',
        'iifname "wan" ct state established,related accept', 'iifname "wan" ct status dnat accept',
        'iifname "wan" drop'], "nothing from the internet reaches the slot but the DNAT'd web port and replies"
    assert 'iifname "wan" meta l4proto icmp accept' in entered
    assert 'iifname "wan" meta l4proto udp reject' in entered, "traceroute's last probe is answered port unreachable"
    assert entered.index('meta l4proto udp reject') < entered.index('iifname "wan" drop')
    assert "net.ipv4.ip_forward = 1" in text("infra/install.sh")


def test_the_infra_bridges_the_two_ids_legs_with_no_address_on_them():
    boot = text("infra/slot-boot")

    assert "Bridge=%s" in boot and "Kind=bridge" in boot
    assert 'ip addr flush dev "$leg"' in boot
    assert "tso off gso off gro off lro off" in boot, "the sensor sees the frames as they cross the wire"
    assert assigned("infra/slot-boot")["BRIDGE"] == "br0"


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


def test_the_infra_holds_the_customer_addresses_on_a_dummy_link_and_reaches_the_sites_at_the_waf_front():
    boot = text("infra/slot-boot")
    env = next(node.env for node in planned().nodes if node.role == "infra")

    assert "ip link add customers type dummy" in boot
    assert 'ip addr replace "$address/32" dev customers' in boot, (
        "a /24 on the dummy link would route the attackers' replies into it")
    assert "printf '%s %s\\n' \"$WAF_FRONT\" \"$site\" >> /etc/hosts" in boot
    assert env["SITES"].split() == list(device("cr-waf").names)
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


def test_the_target_runs_both_wargames_by_the_images_ci_builds_at_the_baked_tag():
    tag = "abc"
    rendered = rendered_wargames(tag)
    images = sorted({service["image"] for document in rendered.values() for service in document["services"].values()})
    declared_images = sorted({re.sub(r"\$\{CR_IMAGE_TAG(?::-[^}]*)?\}", tag, service["image"])
                              for wargame in WARGAMES
                              for service in yaml.safe_load((ROOT / f"wargames/{wargame}/compose.yaml").read_text())[
                                  "services"].values()})

    assert assigned("target/install.sh")["WARGAMES"].strip('"').split() == sorted(WARGAMES)
    assert images == declared_images
    for document in rendered.values():
        for name, service in document["services"].items():
            assert "build" not in service
            assert service["container_name"] == name


def test_the_target_publishes_each_front_on_the_port_the_waf_proxies_to_and_keeps_the_databases_inside():
    proxied = dict(re.findall(r"proxy_pass http://([a-z-]+):(\d+);", text("waf/sites.conf")))
    render = render_module()

    for wargame, document in rendered_wargames().items():
        networks = document["networks"]
        assert networks[render.BACKEND]["internal"] is True
        for name, service in document["services"].items():
            if name in proxied:
                port = proxied[name]
                assert service["ports"] == [f"${{{render.address_variable(wargame)}:?the slot names the "
                                            f"{wargame} address}}:{port}:{port}"]
                assert set(service["networks"]) == {render.BACKEND, render.FRONT}
            else:
                assert "ports" not in service and set(service["networks"]) == {render.BACKEND}


def test_the_target_limits_every_wargame_container_and_drops_its_capabilities():
    for wargame, document in rendered_wargames().items():
        for name, service in document["services"].items():
            assert service["cap_drop"] == ["ALL"] and "no-new-privileges:true" in service["security_opt"], name
            assert service["mem_limit"] and service["pids_limit"] == 256, name
            assert service["restart"] == "no", "a fresh stack is the pristine state; nothing restarts on its own"


def test_the_target_keeps_pristine_data_and_restores_it_into_empty_volumes_only():
    install = text("target/install.sh")
    boot = text("target/wargames")

    assert 'cp -a "$source/." "$KEPT/$service$path/"' in install
    assert 'compose "$1" down -v --timeout 1' in install
    assert '[ -z "$(ls -A "$source")" ] || continue' in boot
    assert 'cp -a "$KEPT/$service$path/." "$source/"' in boot
    assert boot.index("up --no-start --pull never") < boot.index("restored ") < boot.index("up -d --wait")


@pytest.mark.parametrize("wargame", WARGAMES)
def test_a_request_by_the_bare_address_reaches_the_slot_s_own_wargame(wargame, tmp_path):
    listeners = assigned("waf/slot-boot")["LISTENERS"]
    servers = re.findall(r"^server\s*\{.*?^\}", text("waf/sites.conf"), re.M | re.S)
    listened = {re.search(rf"include {listeners}/(\S+)\.listen;", server)[1]: server for server in servers}
    for site in listened:
        (tmp_path / f"{site}.listen").write_text("")
    loop = re.search(r'^for listening in "\$LISTENERS".*?^done$', text("waf/slot-boot"), re.M | re.S)[0]

    subprocess.run(["sh", "-ec", loop], check=True, env={"LISTENERS": str(tmp_path), "WARGAMES": wargame})

    defaults = [site for site in listened if "default_server" in (tmp_path / f"{site}.listen").read_text()]
    assert defaults == [wargame], "nginx hands a Host it has no name for to its default server"
    assert f"server_name {wargame}.com;" in listened[wargame]
    assert all((tmp_path / f"{site}.listen").read_text().startswith("listen 80") for site in listened)
