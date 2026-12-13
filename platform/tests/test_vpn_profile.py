import json
import socket
from pathlib import Path

import pytest
import yaml

from cr.config import VpnConfig
from sandbox import vpn

ROOT = Path(__file__).resolve().parents[2]


def test_the_profile_text_names_the_accounts_port_address_and_every_wargames_target_address():
    config = VpnConfig(first_port=51820, last_port=51829, network="10.99.0.0/16")
    pc, server = vpn.key_pair(), vpn.key_pair()

    text = vpn.profile_text(vpn.profile_for(pc.private, 51823, server.public, "192.0.2.10", ROOT, config))

    assert f"PrivateKey = {pc.private}\n" in text and f"PublicKey = {server.public}\n" in text
    assert "Address = 10.99.0.5/32\n" in text and "Endpoint = 192.0.2.10:51823\n" in text
    assert "AllowedIPs = 121.134.88.42/32, 10.99.0.1/32\n" in text
    topology = yaml.safe_load((ROOT / "deploy/range/topology.yaml").read_text())
    wan = [port["address"] for node in topology["nodes"].values()
           for port in node["ports"] if port["lan"] == "internet" and port.get("address")]
    assert wan and all(f"{address}/32" in text for address in wan)


def test_the_relay_keeps_answering_the_learners_pc_while_it_is_heard_from_and_moves_only_once_it_falls_silent():
    relay = vpn.Relay(VpnConfig(first_port=51820, last_port=51829, network="10.99.0.0/16"))
    learner, stranger = ("198.51.100.7", 40000), ("203.0.113.9", 40001)

    relay.heard_from(51820, learner, 100.0)
    relay.heard_from(51820, stranger, 101.0)
    relay.heard_from(51820, learner, 120.0)
    relay.heard_from(51820, stranger, 120.0 + vpn.CLIENT_IDLE_SECONDS - 1)
    assert relay.clients[51820] == learner

    relay.heard_from(51820, stranger, 120.0 + vpn.CLIENT_IDLE_SECONDS + 1)
    assert relay.clients[51820] == stranger


def test_each_wargame_s_target_is_its_site_name_which_the_public_wildcard_points_into_the_tunnel():
    assert vpn.target_urls(ROOT, "range.fsl.aps.or.kr") == (
        ("w1", "https://w1.range.fsl.aps.or.kr/"), ("w2", "https://w2.range.fsl.aps.or.kr/"))
    assert vpn.target_urls(ROOT, "") == (("w1", "https://121.134.88.42/"), ("w2", "https://121.134.88.42/"))


def free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def listening(tmp_path):
    port = free_udp_port()
    config = VpnConfig(directory=str(tmp_path), first_port=port, last_port=port, network="10.99.0.0/16")
    relay = vpn.Relay(config)
    relay.open_control()
    yield relay, config, port
    relay.shut()


def test_attaching_a_tunnel_tells_the_relay_with_one_datagram_after_the_map_and_it_opens_the_port(listening):
    relay, config, port = listening

    vpn.write_port_map({port: "127.0.0.1"}, config)
    relay.step(1.0)

    assert port in relay.legs and relay.legs[port][2] == "127.0.0.1"
    vpn.write_port_map({}, config)
    relay.step(1.0)
    assert port not in relay.legs


def test_the_relay_reads_the_map_only_when_it_is_told(listening):
    relay, config, port = listening
    vpn.map_path(config).write_text(json.dumps({str(port): "127.0.0.1"}))

    relay.step(0.2)

    assert relay.legs == {}
    assert not hasattr(vpn, "MAP_POLL_SECONDS"), "spec #210 1.A: the relay read its map every second"


def test_a_map_written_while_no_relay_listens_is_still_written(tmp_path):
    config = VpnConfig(directory=str(tmp_path), first_port=51820, last_port=51829, network="10.99.0.0/16")

    vpn.write_port_map({51821: "10.20.0.5"}, config)

    assert vpn.read_port_map(config) == {51821: "10.20.0.5"}
