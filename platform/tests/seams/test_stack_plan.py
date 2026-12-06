import ipaddress
import pathlib
import shlex
import subprocess

import pytest
import yaml

from cr.config import WafConfig
from sandbox import declaration
from sandbox import stack_plan

ROOT = pathlib.Path(__file__).resolve().parents[3]
DECLARED = declaration.read()
COLLECTOR = "10.31.0.2"


def planned(wargame="board", slot=2):
    return stack_plan.plan(stack_plan.read(ROOT, wargame), slot, DECLARED.origins, DECLARED.default_origin, COLLECTOR)


def written(node, path):
    assert node.user_data.startswith("#cloud-config\n")
    return next(entry["content"] for entry in yaml.safe_load(node.user_data)["write_files"] if entry["path"] == path)


def slot_env(node):
    return dict(line.split("=", 1) for line in shlex.split(written(node, stack_plan.SLOT_ENV), posix=True))


def test_every_wargame_has_a_topology_and_each_plans_four_nodes_on_its_own_lans():
    assert stack_plan.wargames(ROOT) == ("board", "corp")
    for wargame in stack_plan.wargames(ROOT):
        plan = planned(wargame)
        assert {node.role for node in plan.nodes} == set(stack_plan.ROLES)
        assert [lan.name for lan in plan.lans] == ["internet", "dmz", "web-outer", "web-inner", "mgmt"]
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


def test_the_ids_legs_have_port_security_off_and_dummy_addresses_in_the_web_lan():
    plan = planned()
    legs = [one for one in plan.ports if one.ids]

    assert {(one.node, one.lan) for one in legs} == {("cr-infra", "web-outer"), ("cr-infra", "web-inner")}
    assert [one for one in plan.ports if not one.secured] == legs, "port security is off on the two legs only"
    assert all(ipaddress.ip_address(one.address) in ipaddress.ip_network("10.30.128.0/24") for one in legs), (
        "Nova boots no port without a fixed IP")
    assert slot_env(plan.node("cr-infra"))["IDS_LEGS"].split() == [one.address for one in legs]


def test_the_infra_is_told_its_slot_the_waf_s_front_its_upstream_and_where_logs_go():
    env = slot_env(planned(slot=2).node("cr-infra"))

    customers = env.pop("CUSTOMERS")
    assert env == {"SLOT": "2", "WAF_FRONT": "10.30.0.247", "UPSTREAM": "5.188.10.10",
                   "IDS_LEGS": "10.30.128.251 10.30.128.252", "LOG_SERVER": "172.29.0.10", "COLLECTOR": COLLECTOR,
                   "SITES": "board.fsl.aps.or.kr corp.fsl.aps.or.kr"}
    assert customers
    assert planned().node("cr-infra").ports[0].address == "121.134.88.42", "the role finds the wan by this address"
    assert next(one for one in planned().ports if one.device == "cr-edge" and one.lan == "dmz").pairs == (
        "0.0.0.0/0",), "the router sends the origins' packets out of its DMZ port, which port security would drop"


@pytest.mark.parametrize("wargame", ["board", "corp"])
def test_the_waf_routes_through_the_router_and_reaches_both_upstreams_and_the_log_server(wargame):
    assert slot_env(planned(wargame).node("cr-waf")) == {
        "GATEWAY": "10.30.0.1", "LOG_SERVER": "172.29.0.10", "WARGAMES": wargame,
        "BOARD_ADDRESS": "10.30.128.59", "CORP_ADDRESS": "10.30.128.60"}, (
        "nginx resolves every upstream it names at start, so a board slot's WAF knows corp's address too")


@pytest.mark.parametrize("wargame", ["board", "corp"])
def test_the_target_runs_its_own_wargame_on_its_web_address(wargame):
    plan = planned(wargame)
    env = slot_env(plan.node("cr-target"))

    assert env["WARGAMES"] == wargame
    [port] = plan.node("cr-target").ports
    assert port.lan == "web-inner" and port.address == env[f"{wargame.upper()}_ADDRESS"]


def test_every_node_keeps_time_by_the_platform_and_fits_nova_s_user_data_limit():
    for node in planned().nodes:
        assert written(node, "/etc/systemd/timesyncd.conf.d/60-cr.conf") == f"[Time]\nNTP={COLLECTOR}\n"
        assert len(node.user_data.encode()) * 4 // 3 < stack_plan.USER_DATA_LIMIT


def test_every_node_restarts_timesyncd_after_cloud_init_wrote_its_drop_in_so_it_asks_the_platform():
    for node in planned().nodes:
        config = yaml.safe_load(node.user_data)
        assert config["runcmd"][0] == ["systemctl", "restart", "systemd-timesyncd"], (
            "review r10: timesyncd started 20 s before cloud-init wrote 60-cr.conf, kept ntp.ubuntu.com and never "
            "synced, so the slot clocks ran 0.5 s behind the platform")


def test_every_node_names_itself_by_its_role_so_each_learner_prompt_reads_kali_or_waf_not_the_stack():
    named = {node.name: yaml.safe_load(node.user_data)["hostname"] for node in planned(slot=3).nodes}

    assert named == {"cr-kali": "kali", "cr-waf": "waf", "cr-infra": "infra", "cr-target": "target"}, (
        "walk: the WAF prompt read root@cr-slot-1-waf while Kali's read kali")

def test_every_node_takes_the_platform_s_ssh_as_one_sudo_user_and_keeps_its_image_s_default_user():
    plan = stack_plan.plan(stack_plan.read(ROOT, "board"), 1, DECLARED.origins, DECLARED.default_origin, COLLECTOR,
                        ("ubuntu", "ssh-ed25519 AAAA cr-platform"))

    for node in plan.nodes:
        users = yaml.safe_load(node.user_data)["users"]
        assert users[0] == "default", f"{node.name}: Kali's learners ssh in as its default user kali"
        assert users[1] == {"name": "ubuntu", "shell": "/bin/bash", "sudo": "ALL=(ALL) NOPASSWD:ALL",
                            "lock_passwd": True, "ssh_authorized_keys": ["ssh-ed25519 AAAA cr-platform"]}
    assert "users" not in yaml.safe_load(planned().node("cr-kali").user_data), "no key, no user"


@pytest.mark.parametrize("role, units", [
    ("kali", "slot-boot.service"), ("waf", "slot-boot.service nginx.service"),
    ("infra", "slot-boot.service sensor.service"), ("target", "wargames.service"),
])
def test_each_node_marks_itself_ready_or_failed_once_its_role_s_boot_has_run(role, units):
    [node] = [one for one in planned().nodes if one.role == role]
    [_, [shell, flag, script]] = yaml.safe_load(node.user_data)["runcmd"]

    assert (shell, flag) == ("sh", "-c")
    assert script.startswith(f"install -d -m 0755 {stack_plan.STATE}; if systemctl start {units}")
    assert f"; then touch {stack_plan.READY}; " in script
    assert f"systemctl --no-pager --lines=20 status {units}; }} > {stack_plan.FAILED} 2>&1; touch {stack_plan.FAILED}; fi" \
        in script


@pytest.mark.parametrize("role", ["kali", "waf", "infra", "target"])
def test_every_node_drops_the_login_motd_so_the_platform_s_first_ssh_does_not_wait_on_landscape_sysinfo(role):
    [node] = [one for one in planned().nodes if one.role == role]

    assert yaml.safe_load(node.user_data)["bootcmd"][0] == ["sed", "-i", r"/pam_motd\.so/d", "/etc/pam.d/sshd"]


SITE_NAMES = ("board.fsl.aps.or.kr", "corp.fsl.aps.or.kr")
OLD_SITES_CONF = """server {
    include /etc/nginx/slot/board.listen;
    server_name board.com;
    include /etc/nginx/defence/board.com.conf;
}

server {
    include /etc/nginx/slot/corp.listen;
    server_name corp.com;
    include /etc/nginx/defence/corp.com.conf;
}
"""


def boot_commands(node):
    return [line for _, flag, line in yaml.safe_load(node.user_data)["bootcmd"][1:] if flag == "-c"]


def run_against(command, tmp_path, *moved):
    for path in moved:
        command = command.replace(path, str(tmp_path / path.lstrip("/")))
    subprocess.run(["sh", "-c", command], check=True)


@pytest.mark.parametrize("wargame", ["board", "corp"])
def test_kali_names_both_sites_at_the_router_s_internet_address_on_every_boot(wargame, tmp_path):
    [command] = boot_commands(planned(wargame).node("cr-kali"))
    hosts, template = tmp_path / "etc/hosts", tmp_path / "etc/cloud/templates/hosts.debian.tmpl"
    template.parent.mkdir(parents=True)
    hosts.write_text("127.0.0.1 localhost\n121.134.88.42 board.com\n121.134.88.42 board.fsl.aps.or.kr\n")
    template.write_text("127.0.0.1 {{fqdn}}\n")

    run_against(command, tmp_path, *stack_plan.HOSTS_FILES)
    run_against(command, tmp_path, *stack_plan.HOSTS_FILES)

    assert hosts.read_text().splitlines()[-2:] == [f"121.134.88.42 {name}" for name in SITE_NAMES]
    assert hosts.read_text().count("board.fsl.aps.or.kr") == 1, "a second boot replaces the lines, never adds"
    assert "board.com" not in hosts.read_text(), "the image's old name at the same address is no longer resolved"
    assert template.read_text().splitlines() == ["127.0.0.1 {{fqdn}}", *(f"121.134.88.42 {name}" for name in SITE_NAMES)]


@pytest.mark.parametrize("wargame", ["board", "corp"])
def test_the_waf_serves_each_site_name_in_its_own_server_live_and_in_the_rule_test_s_scratch(wargame, tmp_path):
    [_, command] = boot_commands(planned(wargame).node("cr-waf"))
    served, probe = "/etc/nginx/conf.d/sites.conf", "/usr/local/share/cr/probe.conf"
    for path, text in ((served, OLD_SITES_CONF), (probe, (ROOT / "deploy/roles/waf/probe.conf").read_text())):
        (tmp_path / path.lstrip("/")).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path.lstrip("/")).write_text(text)

    run_against(command, tmp_path, served, probe)
    run_against(command, tmp_path, served, probe)

    lines = [line.strip() for line in (tmp_path / served.lstrip("/")).read_text().splitlines()]
    assert "server_name board.com board.fsl.aps.or.kr;" in lines and "server_name corp.com corp.fsl.aps.or.kr;" in lines
    names = [line.strip() for line in (tmp_path / probe.lstrip("/")).read_text().splitlines() if "server_name" in line]
    assert names == ["server_name board.fsl.aps.or.kr;", "server_name corp.fsl.aps.or.kr;"], (
        "an image baked with the new names keeps one of each")


@pytest.mark.parametrize("wargame", ["board", "corp"])
def test_a_waf_baked_before_the_site_names_moves_its_defence_files_to_the_names_the_platform_reads(wargame, tmp_path):
    commands = boot_commands(planned(wargame).node("cr-waf"))
    defence, served = "/etc/nginx/defence", "/etc/nginx/conf.d/sites.conf"
    probe, wrapper = "/usr/local/share/cr/probe.conf", "/usr/local/sbin/nginx"
    (tmp_path / defence.lstrip("/")).mkdir(parents=True)
    (tmp_path / defence.lstrip("/") / "board.com.conf").write_text("deny 10.0.0.9;\n")
    (tmp_path / defence.lstrip("/") / "corp.com.conf").write_text("")
    for path, text in ((served, OLD_SITES_CONF), (probe, "include @prefix@/sites/board.com.conf;\n"),
                       (wrapper, 'SITE_FILES="/etc/nginx/defence/http.conf /etc/nginx/defence/board.com.conf '
                                 '/etc/nginx/defence/corp.com.conf"\n')):
        (tmp_path / path.lstrip("/")).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path.lstrip("/")).write_text(text)
    (tmp_path / wrapper.lstrip("/")).chmod(0o755)

    for _ in range(2):
        for command in commands:
            run_against(command, tmp_path, defence, served, probe, wrapper)

    assert sorted(path.name for path in (tmp_path / defence.lstrip("/")).iterdir()) == ["board.conf", "corp.conf"]
    assert (tmp_path / defence.lstrip("/") / "board.conf").read_text() == "deny 10.0.0.9;\n"
    for path in (served, probe, wrapper):
        assert ".com.conf" not in (tmp_path / path.lstrip("/")).read_text(), path
    assert "include /etc/nginx/defence/board.conf;" in (tmp_path / served.lstrip("/")).read_text()
    assert (tmp_path / wrapper.lstrip("/")).stat().st_mode & 0o777 == 0o755


def test_the_platform_reads_the_waf_site_files_by_the_names_the_waf_image_installs():
    installed = (ROOT / "deploy/roles/waf/install.sh").read_text()
    for path in WafConfig().files:
        if path.startswith("/etc/nginx/defence/"):
            assert path.rsplit("/", 1)[1] in installed, path


@pytest.mark.parametrize("role", ["infra", "target"])
def test_the_infra_and_the_target_take_no_site_names_from_boot_commands(role):
    [node] = [one for one in planned().nodes if one.role == role]

    assert boot_commands(node) == []
    assert "SITES" not in slot_env(node) or slot_env(node)["SITES"] == " ".join(SITE_NAMES)


def test_a_site_name_that_is_no_host_name_is_refused(tmp_path):
    topology = yaml.safe_load((ROOT / stack_plan.DEFINITION.format(wargame="board")).read_text())
    topology["devices"]["cr-waf"]["names"] = ["board.example'; reboot; '"]
    (tmp_path / "wargames/odd").mkdir(parents=True)
    (tmp_path / "wargames/odd/topology.yaml").write_text(yaml.safe_dump(topology))

    with pytest.raises(ValueError, match="no host names"):
        stack_plan.read(tmp_path, "odd")


def test_the_infra_is_ready_only_once_suricata_answers_on_its_command_socket():
    [_, [_, _, script]] = yaml.safe_load(planned().node("cr-infra").user_data)["runcmd"]

    assert ("systemctl start slot-boot.service sensor.service && for _ in $(seq 300); do suricatasc -c uptime "
            ">/dev/null 2>&1 && break; sleep 1; done && suricatasc -c uptime; then") in script, (
        "configure loads the baseline rules through that socket right after the slot is ready")


def test_the_target_is_ready_only_when_its_image_holds_the_wargame_images_at_the_tag_the_slot_asks_for():
    tag = "c" * 40
    plan = stack_plan.plan(stack_plan.read(ROOT, "board"), 1, DECLARED.origins, DECLARED.default_origin, COLLECTOR,
                        tag=tag)
    [_, [_, _, script]] = yaml.safe_load(plan.node("cr-target").user_data)["runcmd"]
    [_, [_, _, kali]] = yaml.safe_load(plan.node("cr-kali").user_data)["runcmd"]

    images = "grep -h ' image: ' /opt/wargames/*/compose.yaml"
    assert (f"if {images} >/dev/null && ! {images} | grep -v -e ':{tag}$' -e '@sha256:[0-9a-f]*$' && "
            f"systemctl start wargames.service;") in script
    assert f"echo 'the slot asks for wargame images at {tag}:'; {images};" in script
    assert tag not in kali


def test_the_tag_check_passes_the_baked_compose_files_and_their_digest_pinned_databases(tmp_path):
    tag = "c" * 40
    (tmp_path / "board").mkdir()
    (tmp_path / "board/compose.yaml").write_text(
        f"services:\n  board:\n    image: ghcr.io/nekonic/cr-board:{tag}\n"
        f"  board-db:\n    image: mysql@sha256:{'0' * 64}\n")
    check = stack_plan.booted("target", tag).split("if ", 1)[1].split(" systemctl start", 1)[0].removesuffix(" &&")
    check = check.replace("/opt/wargames/*/compose.yaml", str(tmp_path / "*/compose.yaml"))

    assert subprocess.run(["sh", "-c", check]).returncode == 0
    (tmp_path / "board/compose.yaml").write_text("services:\n  board:\n    image: ghcr.io/nekonic/cr-board:dev\n")
    assert subprocess.run(["sh", "-c", check], capture_output=True).returncode != 0


def test_a_definition_that_puts_a_port_outside_its_lan_or_without_an_address_is_refused(tmp_path):
    topology = yaml.safe_load((ROOT / stack_plan.DEFINITION.format(wargame="board")).read_text())
    (tmp_path / "wargames/odd").mkdir(parents=True)
    topology["nodes"]["cr-waf"]["ports"][0]["address"] = "10.99.0.1"
    (tmp_path / "wargames/odd/topology.yaml").write_text(yaml.safe_dump(topology))
    with pytest.raises(ValueError, match="outside dmz"):
        stack_plan.read(tmp_path, "odd")
    del topology["nodes"]["cr-waf"]["ports"][0]["address"]
    (tmp_path / "wargames/odd/topology.yaml").write_text(yaml.safe_dump(topology))
    with pytest.raises(ValueError, match="no fixed IP"):
        stack_plan.read(tmp_path, "odd")
