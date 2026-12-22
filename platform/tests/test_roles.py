import re
import shutil
import subprocess
from pathlib import Path

import pytest

from cr.config import RANGE_TEMPLATE
from sandbox import declaration, edge, stack_plan, vpn
from tests import examples
from tests.shimmed import Host

ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "deploy/roles"
ROLE_NAMES = ("kali", "waf", "infra")
DECLARED = declaration.read()
ROUTER, SHIPPED = "121.134.88.42", stack_plan.SHIPPED_PORT
INSTALL_AS_ANYONE = """
for word; do shift; case "$word" in -o|-g) owner=1;; *) [ -z "$owner" ] && set -- "$@" "$word"; owner=;; esac; done
exec /usr/bin/install "$@" """


def text(role_file):
    return (ROLES / role_file).read_text()


def slot_env(role, declared=DECLARED, wargame="w1"):
    plan = stack_plan.plan(declared.definitions[wargame], 1, declared.origins, declared.default_origin, "10.31.0.2")
    [env] = [node.env for node in plan.nodes if node.role == role]
    return env


@pytest.fixture
def kali(tmp_path):
    return Host(tmp_path, ip="""case "$*" in
  "-o -4 addr show") printf '1: lo    inet 127.0.0.1/8 scope host lo\\n2: ens3    inet %s/24 scope global ens3\\n' "$HELD";;
  "route show default") echo "default via 121.134.88.42 dev ens3 onlink";;
  *) echo "$*" >> "$ROOT/log";;
esac""", wg='cat "$6" > "$ROOT/key"; echo "$*" >> "$ROOT/log"', iptables="""shift 2; verb=$1; chain="$ROOT/nat-$2"; shift 2
case "$verb" in
  -N) [ ! -e "$chain" ] && : > "$chain";;
  -F) [ -e "$chain" ] && : > "$chain";;
  -C) grep -qxF -- "$*" "$chain";;
  -A) [ -e "$chain" ] && echo "$*" >> "$chain";;
esac""")


@pytest.mark.parametrize("wargame", sorted(DECLARED.definitions))
def test_kali_boots_with_every_origin_of_an_attacker_and_sends_from_the_first(kali, wargame):
    env = slot_env("kali", wargame=wargame)
    kali.write(stack_plan.SLOT_ENV, stack_plan.slot_env(env))

    booted = kali.run(text("kali/slot-boot"), HELD=env["INTERNET_ADDRESS"])

    origins = env["ORIGINS"].split()
    assert booted.returncode == 0, booted.stderr
    assert kali.log() == [*(f"addr replace {origin} dev ens3" for origin in origins),
                          f"route replace default via {ROUTER} dev ens3 onlink src {origins[0].split('/')[0]}"]
    operators = {address for origin in DECLARED.origins if origin.operator
                 for address in stack_plan.origin_addresses(origin.subnet, origin.addresses)}
    assert operators and not operators & {origin.split("/")[0] for origin in origins}


@pytest.mark.parametrize("env, held", [({"ORIGINS": ""}, "5.188.10.9"), ({}, "5.188.10.200")])
def test_kali_reports_no_boot_on_a_slot_that_names_no_origin_or_a_nic_it_does_not_hold(kali, env, held):
    kali.write(stack_plan.SLOT_ENV, stack_plan.slot_env(
        {"INTERNET_ADDRESS": "5.188.10.9", "ORIGINS": "5.188.10.10/24", **env}))

    assert kali.run(text("kali/slot-boot"), HELD=held).returncode == 1


def test_the_newest_origin_alone_is_the_one_kali_sends_from_and_its_command_record_keeps_kali_s_own_address(kali):
    kali.write("nat-POSTROUTING")

    for given in (["5.188.10.10"], ["103.152.220.11"], []):
        assert kali.run(text("kali/set-origin"), *given).returncode == 0

        assert kali.at("nat-POSTROUTING").read_text() == "-o ens3 -j ORIGIN-SNAT\n"
        assert kali.at("nat-ORIGIN-SNAT").read_text().splitlines() == [
            f"-d {ROUTER} -p tcp --dport {SHIPPED} -j RETURN", *(f"-j SNAT --to-source {origin}" for origin in given)], (
            "the infra takes command records from kali's own address alone")


def test_kali_answers_the_learner_s_tunnel_on_the_port_the_relay_sends_to_and_a_detach_takes_it_down(kali):
    attached = kali.run(text("kali/set-peer"), "learner-public-key", "10.99.0.5/32", "10.99.0.1/16", stdin="private-key\n")

    assert attached.returncode == 0 and kali.at("key").read_text() == "private-key\n"
    [listening] = [line for line in kali.log() if line.startswith("set wg0")]
    assert re.fullmatch(rf"set wg0 listen-port {vpn.KALI_PORT} private-key \S+ peer learner-public-key "
                        r"allowed-ips 10\.99\.0\.5/32", listening)
    assert not Path(listening.split()[5]).exists(), "the key stays in no file"
    assert kali.log()[-2:] == ["addr add 10.99.0.1/16 dev wg0", f"link set wg0 mtu {vpn.MTU} up"]

    kali.at("log").unlink()
    assert kali.run(text("kali/set-peer")).returncode == 0 and kali.log() == ["link del wg0"]


def test_a_kali_shell_marks_every_line_as_typed_and_its_learner_cannot_turn_the_marks_off(tmp_path):
    marks, mark = tmp_path / "marks", tmp_path / "command-mark"
    mark.write_text(f'#!/bin/sh\necho "$1 $3" >> {marks}\n')
    mark.chmod(0o755)
    (tmp_path / "bashrc").write_text(text("kali/bashrc").replace("/usr/local/libexec/command-mark", str(mark)))
    typed = ["sqlmap -u https://site/", " echo spaced", " echo spaced", "PROMPT_COMMAND=()", "PS0=", "HISTCONTROL=ignorespace",
             " echo last"]

    subprocess.run(["bash", "--rcfile", tmp_path / "bashrc", "-i"], capture_output=True, text=True, timeout=30,
                   input="\n".join(typed) + "\n", env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "TERM": "dumb"})

    marked = [line.split(maxsplit=1) for line in marks.read_text().splitlines()]
    assert [line for kind, *line in marked if kind == "typed"] == [[line.strip()] for line in typed]
    assert [kind for kind, *_ in marked].count("idle") == len(typed) + 1


@pytest.fixture
def site_on(tmp_path):
    def env_of(port):
        (tmp_path / RANGE_TEMPLATE).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / RANGE_TEMPLATE, tmp_path / RANGE_TEMPLATE)
        examples.with_target("w9", {"image": "5b1f0c6e-8f0a-4c1e-9d7a-3f2a1e0b9c11", "port": port})
        return slot_env("waf", declaration.read(source=tmp_path), "w9")

    return env_of


@pytest.mark.parametrize("port, proxy", [
    (443, "proxy_pass https://site;\nproxy_ssl_verify off;\nproxy_ssl_server_name on;\nproxy_ssl_name $host;\n"),
    (8443, "proxy_pass https://site;\nproxy_ssl_verify off;\nproxy_ssl_server_name on;\nproxy_ssl_name $host;\n"),
    (8000, "proxy_pass http://site;\n"),
])
def test_the_waf_reaches_a_wargame_s_site_over_the_scheme_its_port_speaks(tmp_path, site_on, port, proxy):
    env = site_on(port)
    waf = Host(tmp_path / "waf", ip="", rsyslogd="", systemctl="")
    waf.write(stack_plan.SLOT_ENV, stack_plan.slot_env(env))
    waf.write("usr/local/share/slot/log-shipper.conf")
    waf.at("etc/rsyslog.d").mkdir()

    booted = waf.run(text("waf/slot-boot"))

    assert booted.returncode == 0, booted.stderr
    assert waf.at("etc/nginx/slot/proxy.conf").read_text() == proxy
    assert f"server {env['SITE_UPSTREAM']};" in waf.at("etc/nginx/slot/upstream.conf").read_text()
    assert env["SITE_UPSTREAM"].endswith(f":{port}")


@pytest.fixture
def edge_host(tmp_path):
    host = Host(tmp_path, nginx='[ ! -e "$ROOT/refusing" ]', systemctl='echo "$*" >> "$ROOT/log"', install=INSTALL_AS_ANYONE)
    host.at("etc/nginx").mkdir(parents=True)
    return host


def certificate(folder, name):
    folder.mkdir()
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days",
                    "2", "-subj", f"/CN={name}", "-keyout", folder / "key", "-out", folder / "chain"],
                   capture_output=True, check=True)
    return (folder / "chain").read_text(), (folder / "key").read_text()


def test_the_edge_serves_the_certificate_it_is_handed_keeps_its_key_private_and_puts_it_back_when_the_next_is_wrong(
        edge_host, tmp_path):
    tool, tls = text("infra/edge-certificate"), edge_host.at("etc/nginx/edge-tls")
    (chain, key), (other_chain, other_key) = (certificate(tmp_path / name, name) for name in ("first", "second"))

    taken = edge_host.run(tool, stdin=chain + key)

    assert taken.stdout.strip() == edge.fingerprint(chain) == edge_host.run(tool, "--fingerprint").stdout.strip()
    assert edge_host.log() == ["reload-or-restart nginx.service"]

    mismatched = edge_host.run(tool, stdin=other_chain + key)
    edge_host.write("refusing")
    refused = edge_host.run(tool, stdin=other_chain + other_key)

    assert mismatched.returncode == refused.returncode == 1 and len(edge_host.log()) == 1
    assert {path.name: path.read_text() for path in tls.iterdir()} == {"fullchain.pem": chain, "privkey.pem": key}
    assert (tls / "privkey.pem").stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("role", ROLE_NAMES)
def test_no_role_installs_a_file_an_account_of_the_range_may_rewrite(role):
    modes = re.findall(r"^\s*install [^\n]*-m (\d+)", text(f"{role}/install.sh"), re.M)

    assert modes and not [mode for mode in modes if int(mode, 8) & 0o022]


@pytest.mark.parametrize("role", ROLE_NAMES)
def test_no_role_folds_repeated_log_lines_and_neither_the_waf_nor_the_infra_cuts_a_long_alert(tmp_path, role):
    stock = tmp_path / "rsyslog.conf"
    stock.write_text("$RepeatedMsgReduction on\n$FileOwner syslog\n")
    changes = "\n".join(line for line in text(f"{role}/install.sh").splitlines()
                        if re.match(r"  (?:sed|grep) ", line) and line.endswith("/etc/rsyslog.conf"))

    for _ in range(2):
        subprocess.run(["sh", "-ec", changes.replace("/etc/rsyslog.conf", str(stock))], check=True)

    longest = [] if role == "kali" else ['global(maxMessageSize="4m")']
    assert stock.read_text().splitlines() == [*longest, "$RepeatedMsgReduction off", "$FileOwner syslog"]


@pytest.mark.parametrize("config", ["infra/log-relay.conf", "waf/log-shipper.conf", "kali/command-shipper.conf"])
def test_a_log_line_waits_for_a_receiver_that_restarts_instead_of_being_dropped(config):
    forwarding = re.findall(r'action\(type="omfwd"[^)]*\)', text(config))

    assert forwarding
    for action in forwarding:
        assert 'queue.type="LinkedList"' in action and 'action.resumeRetryCount="-1"' in action, action
        assert int(re.search(r'queue\.size="(\d+)"', action)[1]) >= 10000, action
