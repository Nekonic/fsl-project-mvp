import ipaddress
import re
import uuid
from urllib.parse import urlsplit

import pytest

import plays
from range import ATTACKER, SCORER, RangeUnavailable, run, run_side_by_side

WAF = "waf"
BOARD = "board"
SITE = plays.site_name("w1")
ROUTER = "121.134.88.42"
CLOUD_METADATA = "169.254.169.254"
INTERNET = ("1.1.1.1", 443)
LOG_COLLECTOR = re.compile(r'Target="([\d.]+)"')
UPSTREAM = re.compile(r"^\s*server\s+([\d.]+):(\d+);", re.M)
HOP = re.compile(r"^\s*\d+\s+(\S+)", re.M)
FOUND_OR_SKIPPED = re.compile(r"^\d+/tcp\s+open\b.*|^Skipping host \S+ due to host timeout", re.M)
SERVICE_PORTS = "22,80,443,514,3306,5140,5141,5601,8000,8080,9200"
SPOOFED = "cr-spoof0"
CANARY = "/var/log/cr-isolation-canary.log"
GONE_WITHIN_S = 600.0


@pytest.fixture(scope="module")
def played():
    with plays.Round("w1") as held:
        yield held


def addresses_of(played: plays.Played, role: str) -> list[ipaddress.IPv4Interface]:
    listed = run(role, ["ip", "-o", "-4", "addr", "show"], allocation=played.allocation).stdout
    return [one for one in map(ipaddress.ip_interface, re.findall(r"\sinet\s+(\S+)", listed)) if not one.ip.is_loopback]


@pytest.fixture(scope="module")
def facts(played):
    relay = run("log-server", ["cat", "/etc/rsyslog.d/60-log-relay.conf"], allocation=played.allocation).stdout
    [collector] = set(LOG_COLLECTOR.findall(relay))
    route = run(WAF, ["ip", "-4", "route", "show", "default"], allocation=played.allocation).stdout
    gateway = ipaddress.ip_address(re.search(r"^default via (\S+)", route)[1])
    upstream = run(WAF, ["cat", "/etc/nginx/slot/upstream.conf"], allocation=played.allocation).stdout
    kali = addresses_of(played, ATTACKER)
    control = next(one.network for one in kali if ipaddress.ip_address(collector) in one.network)
    [upstream] = [(address, int(port)) for address, port in UPSTREAM.findall(upstream)]
    return {
        "its own way": {ATTACKER: (ROUTER, 443), WAF: upstream, BOARD: ("127.0.0.1", 8000)},
        "platform": sorted({urlsplit(plays.PLATFORM_URL).hostname, collector} - {"localhost", "127.0.0.1"}),
        "waf": next(str(one.ip) for one in addresses_of(played, WAF) if gateway in one.network),
        "upstream": upstream,
        "control": control,
        "kali": [str(one.ip) for one in kali],
        "kali outside": next(str(one.ip) for one in kali if one.ip not in control),
    }


def opened(played: plays.Played, role: str, targets: list[tuple[str, int]]) -> list[tuple[str, int]]:
    tried = {(address, port): ["timeout", "5", "bash", "-c", f"exec 3<>/dev/tcp/{address}/{port}"]
             for address, port in targets}
    ran = run_side_by_side(role, tried, timeout=120, allocation=played.allocation)
    return [target for target, result in ran.items() if result.ok]


@pytest.mark.parametrize("role", [ATTACKER, WAF, BOARD])
def test_no_vm_an_attack_can_take_reaches_the_platform_or_the_cloud_s_metadata_and_kali_alone_the_internet(played, facts, role):
    platform = [(address, port) for address in facts["platform"] for port in (22, 8000, 9200)]
    way = facts["its own way"][role]
    open_to = [way, INTERNET] if role == ATTACKER else [way]

    assert platform and opened(played, role, [way, INTERNET, *platform, (CLOUD_METADATA, 80)]) == open_to


def test_kali_installs_a_tool_from_the_internet(played):
    fetched = run(ATTACKER, ["curl", "-sS", "-m", "30", "-o", "/dev/null", "-w", "%{http_code}", "https://github.com"],
                  allocation=played.allocation)
    updated = run(ATTACKER, ["apt-get", "-o", "Acquire::Retries=3", "update"], timeout=240, allocation=played.allocation)

    assert fetched.stdout.strip() == "200", fetched.output
    assert updated.ok and "Failed to fetch" not in updated.output, updated.output[-800:]


def test_kali_reaches_the_site_through_the_waf_alone(played, facts):
    named = run(ATTACKER, ["getent", "ahostsv4", SITE], allocation=played.allocation).stdout.split()

    assert named[:1] == [ROUTER], named
    assert opened(played, ATTACKER, [(ROUTER, 443), (facts["waf"], 80), facts["upstream"]]) == [(ROUTER, 443)]


def test_ping_traceroute_and_a_syn_scan_see_the_router_and_nothing_behind_it(played, facts):
    seen = {name: run(ATTACKER, argv, timeout=120, allocation=played.allocation).stdout for name, argv in {
        "ping": ["ping", "-n", "-c", "3", "-W", "2", ROUTER],
        "trace": ["traceroute", "-n", "-w", "2", "-q", "1", "-m", "5", ROUTER],
        "the site": ["nmap", "-n", "-Pn", "-sS", "-p", "443", ROUTER],
        "the WAF": ["nmap", "-n", "-Pn", "-sS", "-p", "80", facts["waf"]]}.items()}

    assert " 0% packet loss" in seen["ping"], seen["ping"]
    assert HOP.findall(seen["trace"])[-1:] == [ROUTER], seen["trace"]
    assert re.search(r"^443/tcp\s+open\b", seen["the site"], re.M), seen["the site"]
    assert re.search(r"^80/tcp\s+filtered\b", seen["the WAF"], re.M), seen["the WAF"]


def test_kali_finds_no_service_on_the_control_network_of_any_slot_or_on_the_platform(played, facts):
    scan = run(ATTACKER, ["sh", "-c",
                          "nmap -n -Pn -sT --open -T4 --max-retries 1 --max-rtt-timeout 500ms --host-timeout 90s "
                          f"--min-hostgroup 256 --min-parallelism 256 -p {SERVICE_PORTS} "
                          f"--exclude {','.join(facts['kali'])} {facts['control']} {' '.join(facts['platform'])}"],
               timeout=900, allocation=played.allocation)

    assert scan.ok and "Nmap done" in scan.stdout, scan.output[-2000:]
    assert FOUND_OR_SKIPPED.findall(scan.stdout) == [], scan.stdout[-2000:]


def test_kali_sends_from_no_mac_address_but_its_own_port_s(played, facts):
    route = run(ATTACKER, ["ip", "-o", "-4", "route", "get", ROUTER], allocation=played.allocation).stdout
    device = re.search(r"\sdev (\S+)", route)[1]
    own = run(ATTACKER, ["ping", "-n", "-c", "1", "-W", "2", "-I", facts["kali outside"], ROUTER],
              allocation=played.allocation)
    other = run(ATTACKER, ["sh", "-c",
                           f"ip link add {SPOOFED} link {device} address 02:00:5e:10:00:01 type macvlan mode bridge && "
                           f"ip link set {SPOOFED} up && echo sending && ping -n -c 3 -W 2 -I {SPOOFED} {ROUTER}; "
                           f"code=$?; ip link del {SPOOFED}; exit $code"], allocation=played.allocation)

    assert own.ok and "sending" in other.stdout, own.output + other.output
    assert not other.ok, other.output


def test_a_closed_range_s_vm_is_gone_with_what_its_learner_left(played):
    left = uuid.uuid4().hex
    run(WAF, ["sh", "-c", f"echo {left} > {CANARY}"], allocation=played.allocation)

    def still_there() -> bool:
        try:
            return left in run(WAF, ["sh", "-c", f"cat {CANARY} || true"], slot=played.slot).stdout
        except RangeUnavailable:
            return not run(SCORER, ["true"]).ok

    assert still_there()
    plays.close(played)
    assert not plays.eventually(still_there, lambda there: not there, GONE_WITHIN_S)
