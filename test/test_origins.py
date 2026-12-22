import ipaddress

import pytest

import plays


@pytest.mark.parametrize("what", ["a case", "the terminal", "a case after the move", "the terminal after the move",
                                  "a tool after the move"])
def test_an_attack_arrives_from_the_origin_the_box_wore_when_it_left(full_run, what):
    worn, sent = full_run["sent"][what]

    assert full_run["first"] != full_run["moved"]
    assert {alert["src_ip"] for alert in plays.drawn_by(full_run["alerts"], sent)} == {worn}


def test_the_score_counts_the_alerts_on_requests_no_case_sent_for_the_origin_they_left_by(full_run):
    counted = {origin["ip"]: origin["alerts"] for origin in full_run["score"]["free_actions"]["by_origin"]}

    assert set(counted) == {full_run["first"], full_run["moved"]} and all(counted.values()), counted


def test_the_feed_holds_the_commands_typed_on_kali_in_order_and_none_the_platform_ran(full_run):
    assert full_run["commands"] == ["uname -m", "ls / | grep -c etc"]


def test_the_map_draws_the_live_range_with_each_device_on_its_networks(full_run):
    drawn = full_run["topology"]
    subnets = {f"switch:{zone['id']}": zone["subnet"] for zone in drawn["zones"]}
    kinds = {node["id"]: node["kind"] for node in drawn["nodes"]}
    links = [edge for edge in drawn["edges"] if edge["kind"] == "link"]
    outside = [edge for edge in links if kinds[edge["source"]] != "sensor" and subnets[edge["target"]]
               and ipaddress.ip_address(edge["address"]) not in ipaddress.ip_network(subnets[edge["target"]])]
    networks = {device: {edge["target"].removeprefix("switch:") for edge in links if edge["source"] == device}
                for device in ("kali", "router", "waf", plays.site_name("w1"))}

    assert outside == []
    assert "internet" in networks["kali"] & networks["router"]
    assert networks["waf"] & networks[plays.site_name("w1")], networks
