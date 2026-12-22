import socket
from pathlib import Path

import pytest
import yaml

from cr.config import VpnConfig
from sandbox import vpn

ROOT = Path(__file__).resolve().parents[2]


def test_a_tunnel_profile_gives_each_account_its_own_address_and_port_and_routes_only_the_ranges_target():
    config = VpnConfig(first_port=51820, last_port=51829, network="10.99.0.0/16")
    topology = yaml.safe_load((ROOT / "deploy/range/topology.yaml").read_text())
    [target] = {port["address"] for node in topology["nodes"].values() for port in node["ports"]
                if port["lan"] == "internet" and port.get("address")}
    server = vpn.key_pair()

    for port, address in ((51820, "10.99.0.2"), (51823, "10.99.0.5")):
        pc = vpn.key_pair()
        text = vpn.profile_text(vpn.profile_for(pc.private, port, server.public, "192.0.2.10", ROOT, config))

        assert {f"PrivateKey = {pc.private}", f"PublicKey = {server.public}", f"Address = {address}/32",
                f"Endpoint = 192.0.2.10:{port}", f"AllowedIPs = {target}/32, 10.99.0.1/32"} <= set(text.splitlines())


def bound(address, port=0):
    held = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    held.bind((address, port))
    held.settimeout(5)
    return held


@pytest.fixture
def tunnels(tmp_path, monkeypatch):
    kalis = [bound("127.0.0.1")]
    kalis.append(bound("127.0.0.2", kalis[0].getsockname()[1]))
    monkeypatch.setattr(vpn, "KALI_PORT", kalis[0].getsockname()[1])
    learners = [bound("127.0.0.1") for _ in range(3)]
    free = bound("0.0.0.0")
    first = free.getsockname()[1]
    free.close()
    config = VpnConfig(directory=str(tmp_path), first_port=first, last_port=first + 1, network="10.99.0.0/16")
    relay = vpn.Relay(config)
    relay.open_control()
    yield relay, config, kalis, learners
    relay.shut()
    for each in (*kalis, *learners):
        each.close()


def test_the_relay_carries_each_learner_s_datagrams_to_their_own_kali_and_back_until_the_tunnel_is_detached(tunnels):
    relay, config, kalis, learners = tunnels
    ports = [config.first_port, config.last_port]
    vpn.write_port_map({port: kali.getsockname()[0] for port, kali in zip(ports, kalis)}, config)
    relay.step(1.0)

    for number, (port, kali, learner) in enumerate(zip(ports, kalis, learners)):
        learner.sendto(b"to kali %d" % number, ("127.0.0.1", port))
        relay.step(1.0)
        said, sender = kali.recvfrom(100)
        kali.sendto(b"from kali %d" % number, sender)
        relay.step(1.0)
        assert (said, learner.recvfrom(100)) == (b"to kali %d" % number, (b"from kali %d" % number, ("127.0.0.1", port)))

    vpn.write_port_map({ports[1]: kalis[1].getsockname()[0]}, config)
    relay.step(1.0)
    assert set(relay.legs) == {ports[1]}


def test_kali_answers_the_learner_it_hears_and_a_stranger_only_once_that_learner_falls_silent(tunnels, monkeypatch):
    relay, config, (kali, _), (learner, stranger, _) = tunnels
    now, port = [100.0], config.first_port
    monkeypatch.setattr(vpn, "time", type("Clock", (), {"monotonic": staticmethod(lambda: now[0])}))
    vpn.write_port_map({port: "127.0.0.1"}, config)
    relay.step(1.0)

    def answered(sender, at):
        now[0] = at
        sender.sendto(b"hello", ("127.0.0.1", port))
        relay.step(1.0)
        kali.sendto(b"answer", kali.recvfrom(100)[1])
        relay.step(1.0)
        for one in (learner, stranger):
            one.settimeout(0.05)
        heard = []
        for one in (learner, stranger):
            try:
                heard += [one] if one.recv(100) == b"answer" else []
            except TimeoutError:
                continue
        return heard

    assert answered(learner, 100.0) == [learner] and answered(stranger, 101.0) == [learner]
    assert answered(learner, 120.0) == [learner]
    assert answered(stranger, 119.0 + vpn.CLIENT_IDLE_SECONDS) == [learner]
    assert answered(stranger, 121.0 + vpn.CLIENT_IDLE_SECONDS) == [stranger]
