import socket

import pytest

from cr.config import VpnConfig
from sandbox import vpn


@pytest.fixture
def udp():
    opened = []

    def bound(address="127.0.0.1", port=0):
        made = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        made.settimeout(5)
        made.bind((address, port))
        opened.append(made)
        return made

    yield bound
    for one in opened:
        one.close()


@pytest.fixture
def relay(tmp_path, udp):
    free = [udp("0.0.0.0") for _ in range(2)]
    first, last = sorted(one.getsockname()[1] for one in free)
    for one in free:
        one.close()
    held = vpn.Relay(VpnConfig(directory=str(tmp_path), first_port=first, last_port=last))
    held.open_control()
    yield held
    held.shut()


def test_each_learner_s_tunnel_is_carried_both_ways_to_the_kali_of_their_own_round_alone(relay, udp):
    first, last = relay.config.first_port, relay.config.last_port
    kali = {port: udp(address, vpn.KALI_PORT) for port, address in ((first, "127.0.0.2"), (last, "127.0.0.3"))}
    learner = {port: udp() for port in kali}
    vpn.write_port_map({port: one.getsockname()[0] for port, one in kali.items()}, relay.config)
    relay.step(5)

    for port, client in learner.items():
        client.sendto(b"hello %d" % port, ("127.0.0.1", port))
        relay.step(5)
        said, sender = kali[port].recvfrom(100)
        kali[port].sendto(b"answer %d" % port, sender)
        relay.step(5)
        assert (said, client.recvfrom(100)) == (b"hello %d" % port, (b"answer %d" % port, ("127.0.0.1", port)))

    vpn.write_port_map({last: "127.0.0.3"}, relay.config)
    relay.step(5)
    assert set(relay.legs) == {last}, "a round that ended leaves its learner no way in"
