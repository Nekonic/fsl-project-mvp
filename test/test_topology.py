import ipaddress

import pytest

import plays


@pytest.fixture(scope="module")
def live_map(full_run):
    return full_run["topology"]


def test_the_live_map_draws_each_device_on_the_network_it_stands_on_with_an_address_of_that_network(live_map):
    subnets = {zone["id"]: zone["subnet"] for zone in live_map["zones"]}
    links = [edge for edge in live_map["edges"] if edge["kind"] == "link"]
    sensors = {node["id"] for node in live_map["nodes"] if node["kind"] == "sensor"}
    zones_of = {}
    for edge in links:
        zone = edge["target"].removeprefix("switch:")
        zones_of.setdefault(edge["source"], set()).add(zone)
        if edge["source"] not in sensors and subnets[zone]:
            assert ipaddress.ip_address(edge["address"]) in ipaddress.ip_network(subnets[zone]), edge

    assert {"internet"} <= zones_of["kali"] and {"internet"} < zones_of["router"], zones_of
    assert all(zones_of[sensor] == {"dmz"} for sensor in sensors), (
        "the IDS reads the router's dmz NIC, the plain leg between the edge and the WAF")
    site = plays.site_name("w1")
    assert zones_of["waf"] & zones_of[site], zones_of
    assert "w1-db" not in {node["id"] for node in live_map["nodes"]}
    assert {zone["caption"] for zone in live_map["zones"]} >= {"internet", "dmz"}
