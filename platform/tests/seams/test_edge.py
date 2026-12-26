import json
import subprocess
from pathlib import Path

import pytest

from sandbox import edge
from sandbox.runner import Ran, RangeUnavailable
from testing.fakes import FakeEdge, FakeRunner
from tests import host_box
from tests.conftest import site_certificate

ROLE = Path(__file__).resolve().parents[3] / "deploy/roles/infra"
ROUTER, KALI, ORIGIN, LEFT, OUTSIDE = (f"198.51.100.{host}" for host in (1, 9, 10, 11, 12))
MANAGED = "172.29.0.9"
START = f"""
unshare -n sleep 600 & kali=$!
unshare -n sleep 600 & managed=$!
for pid in $kali $managed; do
  while [ "$(readlink /proc/$pid/ns/net)" = "$(readlink /proc/$$/ns/net)" ]; do sleep 0.01; done
done
ip link add wan type veth peer name eth0 netns $kali
ip link add mgmt type veth peer name eth0 netns $managed
ip addr add {ROUTER}/24 dev wan
ip addr add 172.29.0.1/24 dev mgmt
ip link set wan up
ip link set mgmt up
nsenter -t $kali -n sh -ec 'for ip in {KALI} {ORIGIN} {LEFT} {OUTSIDE}; do ip addr add $ip/24 dev eth0; done
  ip link set eth0 up; ip route add default via {ROUTER}'
nsenter -t $managed -n sh -ec 'ip addr add {MANAGED}/24 dev eth0; ip link set eth0 up; ip route add default via 172.29.0.1'
serve.py router 443 514 &
nsenter -t $managed -n python3 /given/serve.py managed 443 &
echo $kali > /run/kali
until [ -e /run/router ] && [ -e /run/managed ]; do sleep 0.05; done"""
SERVE = """#!/usr/bin/python3
import pathlib, socketserver, sys, threading

class Echo(socketserver.BaseRequestHandler):
    def handle(self):
        while said := self.request.recv(1):
            self.request.sendall(said)

for port in sys.argv[2:]:
    threading.Thread(target=socketserver.ThreadingTCPServer(("", int(port)), Echo).serve_forever).start()
pathlib.Path("/run", sys.argv[1]).touch()
"""
ASK = """#!/usr/bin/python3 -u
import json, socket, sys

held = {}
for line in sys.stdin:
    source, address, port, patience = json.loads(line)
    key = source, address, port
    try:
        if key not in held:
            held[key] = socket.create_connection((address, port), patience, (source, 0))
        held[key].settimeout(patience)
        held[key].sendall(b"x")
        print(json.dumps(held[key].recv(1) == b"x"))
    except OSError:
        held.pop(key, None)
        print("false")
"""


@pytest.fixture
def router(tmp_path):
    files = {"serve.py": SERVE, "ask.py": ASK, "conntrack": "#!/bin/sh\nexit 1\n"}
    with host_box.running(tmp_path, files, START, ("nft", "ip", "nsenter", "unshare"), "--cap-add", "NET_ADMIN",
                          "--cap-add", "SYS_ADMIN", "--sysctl", "net.ipv4.ip_forward=1") as name:
        sent = []

        def run(argv, stdin=None, timeout=60.0):
            sent.append(argv)
            done = subprocess.run(["docker", "exec", "-i", name, *argv], input=stdin or "", capture_output=True, text=True)
            return Ran(done.returncode, done.stdout + done.stderr, done.stdout.encode())

        asking = subprocess.Popen(["docker", "exec", "-i", name, "sh", "-c", "nsenter -t $(cat /run/kali) -n ask.py"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

        def reaches(source, address=ROUTER, port=443, patience=0.5):
            asking.stdin.write(json.dumps([source, address, port, patience]) + "\n")
            asking.stdin.flush()
            return json.loads(asking.stdout.readline())

        rules = (ROLE / "edge.nft").read_text()
        for name_, value in {"wan": "wan", "mgmt": "mgmt", "router": ROUTER, "kali": KALI}.items():
            rules = rules.replace(f"@{name_}@", value)
        loaded = run(["nft", "-f", "-"], stdin=rules)
        assert loaded.ok, loaded.output
        yield run, reaches, sent
        asking.stdin.close()
        asking.wait(10)


def test_the_router_lets_only_the_round_s_unspent_origins_in_cuts_a_spent_one_s_open_connection_and_forwards_nothing(
        router):
    run, reaches, sent = router

    edge.refill(run, [ORIGIN, LEFT, ORIGIN], [])
    assert (reaches(ORIGIN, patience=5), reaches(LEFT, patience=5), reaches(OUTSIDE)) == (True, True, False)

    edge.spend(run, LEFT)
    assert (reaches(ORIGIN, patience=5), reaches(LEFT), reaches(LEFT)) == (True, False, False)
    assert (edge.listed(run, "pool"), edge.listed(run, "spent")) == ({ORIGIN, LEFT}, {LEFT})

    before = len(sent)
    edge.restart(run, [LEFT], [OUTSIDE])
    assert len(sent) == before + 1, "between two loads every origin would be refused"
    assert (reaches(LEFT, patience=5), reaches(ORIGIN), edge.listed(run, "spent")) == (True, False, {OUTSIDE})

    assert not reaches(LEFT, MANAGED)
    assert (reaches(KALI, port=514, patience=5), reaches(LEFT, port=514)) == (True, False), (
        "a command record is taken from kali's own address alone")


@pytest.mark.parametrize("command, said, exit_code", [
    ("add element", "Error: No such file or directory; set spent", 1), ("conntrack", "command not found", 127)])
def test_an_origin_the_router_could_not_spend_is_an_error(command, said, exit_code):
    with pytest.raises(RangeUnavailable):
        edge.spend(FakeRunner().answer(command, said, exit_code), "5.188.10.10")


@pytest.mark.parametrize("address", ["5.188.10.10 }; flush ruleset; {", "5.188.10.0/24", "::1", ""])
def test_only_a_single_ipv4_address_reaches_the_router(address):
    router = FakeRunner()

    for change in (lambda: edge.spend(router, address), lambda: edge.refill(router, [address], [])):
        with pytest.raises(ValueError):
            change()
    assert router.sent == []


@pytest.fixture
def held(tmp_path):
    found = site_certificate(tmp_path / "tls")
    printed = subprocess.run(["openssl", "x509", "-in", str(tmp_path / "tls" / edge.CHAIN), "-noout", "-fingerprint", "-sha256"],
                             capture_output=True, text=True, check=True).stdout.strip()
    assert printed.endswith(f"={found.fingerprint}")
    return found


def test_the_edge_is_handed_the_certificate_on_stdin_only_while_it_serves_another(held):
    router, attacker = FakeEdge(), FakeRunner()
    trusting = ["sh", "-c", edge.TRUST, "sh", held.fingerprint.replace(":", "")]

    assert [edge.certified(router, attacker, held), edge.certified(router, attacker, held)] == [True, False]
    assert [(sent.argv, sent.stdin) for sent in router.sent if sent.stdin] == [
        (trusting, held.ca), ([edge.CERTIFICATE_TOOL], f"{held.chain.strip()}\n{held.key.strip()}\n")], (
        "the key never travels in a command line ps shows")
    assert [(sent.argv, sent.stdin) for sent in attacker.sent] == [(trusting, held.ca)]


def test_a_box_told_to_trust_a_new_ca_still_trusts_the_one_its_edge_serves_until_it_takes_the_new(tmp_path):
    ours = [site_certificate(tmp_path / name, f"{name}.example.org") for name in ("old", "new")]
    with host_box.running(tmp_path, {}, "true", ("update-ca-certificates", "openssl"), "--tmpfs",
                          "/usr/local/share/ca-certificates") as name:
        def box(argv, stdin=None):
            done = subprocess.run(["docker", "exec", "-i", name, *argv], input=stdin, capture_output=True, text=True)
            return Ran(done.returncode, done.stdout + done.stderr)

        def accepted():
            return [box(["openssl", "verify", "-CApath", "/etc/ssl/certs", f"/given/{one}/{edge.CHAIN}"]).ok
                    for one in ("old", "new")]

        seen = [accepted()]
        for held in ours:
            edge.trust(box, held)
            seen.append(accepted())

    assert seen == [[False, False], [True, False], [True, True]]


def test_an_edge_serves_no_certificate_a_box_of_its_range_could_not_be_told_to_trust(held):
    router = FakeEdge()

    with pytest.raises(RangeUnavailable, match="No space left"):
        edge.certified(router, FakeRunner().answer("update-ca-certificates", "No space left", 1), held)
    assert router.served == "placeholder", "the next start would take the range for one that trusts it"


@pytest.mark.parametrize("answer, exit_code", [("CC:DD\n", 0), ("the key does not belong", 1)])
def test_an_edge_that_does_not_end_up_serving_the_handed_certificate_is_an_error(held, answer, exit_code):
    with pytest.raises(RangeUnavailable):
        edge.hand_certificate(FakeRunner().answer(edge.CERTIFICATE_TOOL, answer, exit_code), held)
