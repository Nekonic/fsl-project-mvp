import ipaddress
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def networks(listed):
    return [ipaddress.ip_network(one) for one in listed]


def test_the_sensor_s_home_is_every_lan_of_a_range_and_never_where_an_attacker_or_a_customer_sends_from():
    sensor, topology, declared = (yaml.safe_load((ROOT / path).read_text().removeprefix("%YAML 1.1\n---\n")) for path in (
        "deploy/suricata/suricata.yaml", "deploy/range/topology.yaml", "platform/sandbox/declaration.yaml"))
    home = networks(sensor["vars"]["address-groups"]["HOME_NET"].strip("[]").split(","))
    origin_lans = {port["lan"] for node in topology["nodes"].values() for port in node.get("ports") or []
                   if port.get("origins")}
    inside = networks(cidr for lan, cidrs in topology["lans"].items() if lan not in origin_lans for cidr in cidrs)
    outside = networks([*(cidr for lan in origin_lans for cidr in topology["lans"][lan]),
                        *(origin["subnet"] for segment in declared["segments"] for origin in segment.get("origins") or [])])

    assert inside and len(outside) > len(origin_lans)
    assert [net for net in inside if not any(net.subnet_of(one) for one in home)] == []
    assert [net for net in outside if any(net.overlaps(one) for one in home)] == []
