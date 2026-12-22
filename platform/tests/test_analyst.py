import grp
import os
import re
from pathlib import Path

import pytest

from cr.config import SensorConfig, WafConfig
from tests.shimmed import Host

ROLES = Path(__file__).resolve().parents[2] / "deploy/roles"
WAF, SENSOR = WafConfig(), SensorConfig(name="cr-ids")
LOGGED = 'echo "$(basename "$0") $*" >> "$ROOT/log"'
WRITTEN = "# written by hand\n"
SETUP, BEFORE, AFTER, _, SERVER = WAF.files


@pytest.fixture
def given(tmp_path):
    before = os.umask(0o022)
    host = Host(tmp_path, **{name: LOGGED for name in ("useradd", "usermod", "chown", "visudo", "sshd", "nft", "systemctl",
                                                      "setfacl")},
                install='for word; do shift; case "$word" in -o|-g) owner=1;; *) [ -z "$owner" ] && set -- "$@" "$word"; '
                        'owner=;; esac; done; exec /usr/bin/install "$@"')
    account = grp.getgrgid(os.getgid()).gr_name

    def give(role, trees):
        for tree in (f"home/{account}", "etc/sudoers.d", "etc/ssh/sshd_config.d", "var/lib", *trees):
            host.at(tree).mkdir(parents=True, exist_ok=True)
        ran = host.run((ROLES / role / "analyst.sh").read_text().replace("ACCOUNT=analyst", f"ACCOUNT={account}"))
        assert ran.returncode == 0, ran.stderr
        return account

    yield host, give
    os.umask(before)


def writable(host, *trees):
    return {f"/{path.relative_to(host.root)}" for tree in trees for path in host.at(tree).rglob("*")
            if not path.is_symlink() and path.stat().st_mode & 0o022}


def sudo_of(host, account):
    line = host.at("etc/sudoers.d/analyst").read_text().replace(str(host.root), "")
    assert host.at("etc/sudoers.d/analyst").stat().st_mode & 0o777 == 0o440
    return set(line.removeprefix(f"{account} ALL=(root) NOPASSWD: ").strip().split(", "))


def test_the_waf_account_edits_the_five_defence_files_keeps_what_they_held_and_may_run_the_named_checks_alone(given):
    host, give = given
    held = {SETUP: WRITTEN, BEFORE: "# before\n", SERVER: "deny 203.0.113.9;\n"}
    for path, text in held.items():
        host.write(path, text)
    for path in ("/etc/nginx/nginx.conf", "/etc/nginx/modsecurity/crs/rules/REQUEST-942-SQLI.conf", "/etc/rsyslog.conf",
                 "/var/log/nginx/access.json", "/usr/local/share/slot/log-shipper.conf"):
        host.write(path).chmod(0o666)

    account = give("waf", ["etc/nginx/defence"])

    assert {path: host.at(path).read_text() for path in WAF.files} == {**dict.fromkeys(WAF.files, ""), **held}
    folders = {str(Path(path).parent) for path in WAF.files}
    assert writable(host, "etc", "var", "usr") == {*WAF.files, *folders}
    assert {oct(host.at(folder).stat().st_mode & 0o7777) for folder in folders} == {"0o1775"}
    assert sudo_of(host, account) == {*(f"/usr/local/sbin/nginx {check}" for check in ("-t", "-T", "-s reload")),
                                      "/usr/bin/systemctl reload nginx"}


def test_the_ids_account_edits_the_rule_file_alone_and_reaches_neither_the_customers_nor_the_scratch(given):
    host, give = given
    host.write(SENSOR.rules, WRITTEN).chmod(0o666)
    for path in ("/etc/suricata/suricata.yaml", "/var/log/suricata/eve.json", "/etc/rsyslog.d/10-relay.conf"):
        host.write(path).chmod(0o666)

    account = give("infra", ["usr/local/share/slot", "var/lib/cr-ruletest"])

    assert host.at(SENSOR.rules).read_text() == WRITTEN and writable(host, "etc", "var", "usr") == set()
    assert f"setfacl -m u:{account}:rw {host.at(SENSOR.rules)}" in host.log()
    assert {host.at(tree).stat().st_mode & 0o777 for tree in ("usr/local/share/slot", "var/lib/cr-ruletest")} == {0o700}
    assert sudo_of(host, account) == {"/usr/local/bin/suricata -T", "/usr/local/bin/suricata -r *",
                                      "/usr/local/bin/suricatasc -c reload-rules", "/usr/local/sbin/tcpdump"}


@pytest.mark.parametrize("role, trees", [("waf", ["etc/nginx/defence", "etc/nginx/modsecurity/crs/rules"]),
                                         ("infra", ["var/lib/suricata/rules"])])
def test_a_defence_account_forwards_nothing_reaches_no_other_host_and_cannot_read_the_snapshot(given, role, trees):
    host, give = given
    account = give(role, trees)

    match, *settings = host.at("etc/ssh/sshd_config.d/60-analyst.conf").read_text().splitlines()
    assert match == f"Match User {account}"
    assert {line.strip() for line in settings} == {f"{kind} no" for kind in (
        "AllowTcpForwarding", "AllowStreamLocalForwarding", "AllowAgentForwarding", "X11Forwarding", "PermitTunnel",
        "PermitUserRC")}
    about = [line.strip().removeprefix(f"meta skuid {account} ")
             for line in host.at("etc/nftables.conf").read_text().splitlines() if "skuid" in line]
    assert about[-1] == "drop" and all(line.startswith('oif "lo"') and line.endswith("accept") for line in about[:-1])
    assert "systemctl enable nftables.service" in host.log()
    assert host.at("var/lib/cr-reloaded").stat().st_mode & 0o777 == 0o700
    assert Path(WAF.snapshot).parent == Path(SENSOR.snapshot).parent == Path("/var/lib/cr-reloaded")


def test_a_file_the_waf_account_adds_beside_the_exclusions_is_never_loaded(tmp_path):
    host, install = Host(tmp_path), (ROLES / "waf/install.sh").read_text()
    named = re.search(r"^rules_included_by_name\(\) \{\n.*?^\}\n", install, re.M | re.S)[0]
    shipped = sorted([BEFORE, AFTER, "/etc/nginx/modsecurity/crs/rules/REQUEST-942-APPLICATION-ATTACK-SQLI.conf"])
    for rule in shipped:
        host.write(rule)
    loaded = host.write("/etc/nginx/modsecurity/modsecurity.conf",
                        (ROLES / "waf/modsecurity.conf").read_text().replace("/etc/nginx", f"{tmp_path}/etc/nginx"))

    ran = host.run(f"set -eu; MODSEC_DIR=/etc/nginx/modsecurity\n{named}rules_included_by_name")

    assert ran.returncode == 0, ran.stderr
    included = re.findall(r"^Include (\S+)$", loaded.read_text(), re.M)
    assert included == [str(host.at(path)) for path in (SETUP, *shipped)]


AS_ANALYST = 'echo "as $1" >> "$ROOT/log"; shift 3; exec "$@"'


@pytest.fixture
def ids(tmp_path):
    host = Host(tmp_path, setpriv=AS_ANALYST, id='echo "${UID_NOW:-0}"', docker="""echo "docker $*" >> "$ROOT/log"
case "$1" in
  inspect) echo ids-image;;
  run) for word; do case "$word" in *:/scratch) at=${word%:/scratch};; esac; done
    cat "$at/in.pcap" "$at/local.rules" > "$at/out/eve.json";;
esac""")
    host.command("usr/bin/tcpdump", 'echo "tcpdump $*" >> "$ROOT/log"; echo packets')
    host.write(SENSOR.rules, "alert rule\n")
    host.write("home/analyst/mine.pcap", "packets\n")
    host.at("var/lib/cr-ruletest").mkdir()
    return host


def test_the_ids_account_tests_its_rules_in_the_sensor_and_replays_a_capture_on_no_network(ids):
    wrapper = (ROLES / "infra/suricata").read_text()

    assert ids.run(wrapper, "-T").returncode == 0
    assert ids.log() == [f"docker exec sensor suricata -T -c {ids.at('etc/suricata/suricata.yaml')} -l /tmp"]

    replayed = ids.run(wrapper, "-r", str(ids.at("home/analyst/mine.pcap")))

    assert Path(replayed.stdout.strip()) == ids.at("home/analyst/replay/mine/eve.json")
    assert Path(replayed.stdout.strip()).read_text() == "packets\nalert rule\n"
    [ran] = [line for line in ids.log() if line.startswith("docker run")]
    assert "--network none" in ran and " ids-image sh /scratch/replay.sh" in ran
    assert ids.log().count("as --reuid=analyst") == 2, "the capture is read and the result written as the account"
    assert not list(ids.at("var/lib/cr-ruletest").iterdir())


@pytest.mark.parametrize("argv", [
    [], ["-c", "/tmp/mine.yaml"], ["-T", "-c", "/tmp/mine.yaml"], ["-r"], ["-r", "a.pcap", "-l", "/etc"]])
def test_the_ids_account_starts_suricata_as_root_in_no_other_way(ids, argv):
    assert ids.run((ROLES / "infra/suricata").read_text(), *argv).returncode == 2
    assert ids.log() == []


@pytest.mark.parametrize("argv", [
    ["-i", "ens3"], ["-i", "dmz", "-z", "/bin/sh"], ["-i", "dmz", "-r", "/etc/shadow"], ["-i", "dmz", "-F", "/etc/shadow"],
    ["-i", "dmz", "-c", "5;id"], ["-i", "dmz", "-w"], ["-i", "dmz", "-w", "/etc/cron.d/mine"],
    ["-i", "dmz", "-w", "home/analyst/../../etc/passwd"], ["-i", "dmz", "port", "80", "-z", "/bin/sh"],
])
def test_the_ids_account_captures_as_root_on_the_sensed_port_into_its_home_alone(ids, argv):
    wrapper = (ROLES / "infra/tcpdump").read_text()

    assert ids.run(wrapper, *argv, SUDO_USER="analyst").returncode == 2
    assert [line for line in ids.log() if line.startswith("tcpdump")] == []


def test_a_capture_the_ids_account_takes_is_written_as_that_account(ids):
    wrapper, kept = (ROLES / "infra/tcpdump").read_text(), ids.at("home/analyst/new.pcap")

    assert ids.run(wrapper, "-i", "dmz", "-c", "5", "-w", str(kept), "port", "80", SUDO_USER="analyst").returncode == 0
    assert kept.read_text() == "packets\n"
    assert sorted(ids.log()) == ["as --reuid=analyst"] * 2 + ["tcpdump -i dmz -U -s 0 -c 5 -w - -- port 80"]

    assert ids.run(wrapper, "-i", "any", UID_NOW="1000").returncode == 0
    assert ids.log()[-1] == "tcpdump -i any", "without sudo the account gets tcpdump itself"
