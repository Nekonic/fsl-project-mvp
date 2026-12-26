import dataclasses
import ipaddress
import pathlib

import pytest
import yaml

from cr.config import RANGE_TEMPLATE
from sandbox import cloud_config, declaration, stack_plan

ROOT = pathlib.Path(__file__).resolve().parents[3]
PUBLISHED = {"Google": "66.249.64.0/27", "Microsoft": "157.55.39.0/24", "Naver": "110.93.150.64/26",
             "Kakao": "211.249.246.98/31", "Censys": "162.142.125.0/24", "UptimeRobot": "3.12.251.153/32"}


PLATFORM_NETWORK = "10.20.0.0/24"


@pytest.mark.parametrize("default", ["mgmt", "google"])
def test_an_attack_starts_by_default_only_from_an_outside_origin_that_is_no_crawler_s(default):
    with pytest.raises(ValueError, match="default_origin"):
        dataclasses.replace(declaration.read(), default_origin=default).check()


def test_each_origin_is_its_own_network_away_from_every_network_the_platform_needs():
    origins = declaration.read().origins
    example = cloud_config.read(cloud_config.EXAMPLE)
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text())
    lans = yaml.safe_load((ROOT / RANGE_TEMPLATE).read_text())["lans"].values()
    inside = [ipaddress.ip_network(one) for one in (
        *(cidr for cidrs in lans for cidr in cidrs), PLATFORM_NETWORK, example.inside["mgmt"],
        compose["networks"]["mgmt"]["ipam"]["config"][0]["subnet"])]
    outside = [ipaddress.ip_network(origin.subnet) for origin in origins]

    assert {net.prefixlen for net, origin in zip(outside, origins) if origin.attacker} == {24}
    assert [(str(one), str(other)) for at, one in enumerate(outside) for other in outside[at + 1:] + inside
            if one.overlaps(other)] == []


def test_a_crawler_operator_s_addresses_lie_in_its_published_range_and_no_attack_comes_from_them():
    operators = {origin.operator: origin for origin in declaration.read().origins if origin.operator}
    held = {name: stack_plan.origin_addresses(origin.subnet, origin.addresses) for name, origin in operators.items()}

    assert set(operators) == set(PUBLISHED) and all(held.values())
    assert [(name, address) for name, addresses in held.items() for address in addresses
            if ipaddress.ip_address(address) not in ipaddress.ip_network(PUBLISHED[name])] == []
    assert [name for name, origin in operators.items() if origin.attacker] == []
