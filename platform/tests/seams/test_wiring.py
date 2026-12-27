import json
import re

import pytest

from sandbox import declaration, openstack, stack_plan, topology, wiring
from testing import fakecloud

DECLARED = declaration.read()
CHAR_WIDTH, LINE = 8, 21


@pytest.fixture(scope="module")
def slots():
    with pytest.MonkeyPatch.context() as patched:
        cloud, runner = fakecloud.Cloud(), fakecloud.Runner()
        server = fakecloud.serving(cloud)
        runner.answer(stack_plan.READY, "ready\n")
        patched.setattr(openstack, "execute", runner)
        openstack.forget()
        standing = {}
        for slot, wargame in ((1, "w1"), (2, "w2"), (3, "w1")):
            adapter = fakecloud.adapter(cloud, slots=3).in_slot(slot, wargame)
            adapter.ensure_slot()
            standing[slot] = (wargame, adapter.wiring())
        yield standing
        openstack.forget()
        server.shutdown()
        server.server_close()


def drawn(slots, slot=1, attacker=("5.188.10.10", 29)):
    wargame, wires = slots[slot]
    return topology.graph(DECLARED.definitions[wargame].drawing, f"{wargame}.range.fsl.aps.or.kr", wires, attacker)


def links(shown):
    return {(edge["source"], edge["target"]): edge.get("address", "") for edge in shown["edges"]}


def test_a_slot_s_wiring_is_what_neutron_says_its_own_ports_are(slots):
    wires = slots[1][1]
    found = {(one.host, one.name, one.address, one.segment) for one in wires.interfaces()}

    assert {("cr-kali", "internet", "5.188.10.10/24", "internet"), ("cr-kali", "internet", "73.0.0.10/24", "internet"),
            ("cr-edge", "internet", "121.134.88.42/29", "internet"), ("cr-edge", "dmz", "10.30.0.1/24", "dmz"),
            ("cr-waf", "dmz", "10.30.0.247/24", "dmz"), ("cr-waf", "web", "10.30.128.247/24", "web"),
            ("cr-waf", "mgmt", "172.29.0.12/24", "mgmt"), ("site", "web", "10.30.128.59/24", "web"),
            ("log-server", "mgmt", "172.29.0.10/24", "mgmt")} <= found
    held = {one.service: one for one in wires.containers}
    assert held["cr-ids"].sniffs and held["cr-ids"].addresses == () and wires.legs(held["cr-ids"]) == {"dmz": "dmz"}
    assert dict(held["cr-ids"].attached)["dmz"] == dict(held["cr-edge"].attached)["dmz"], "it reads the router's NIC"


@pytest.mark.parametrize("slot, site", [(1, "w1.range.fsl.aps.or.kr"), (2, "w2.range.fsl.aps.or.kr")])
def test_the_map_draws_one_line_for_each_nic_of_the_slot_s_own_wargame_and_nothing_else(slots, slot, site):
    shown = drawn(slots, slot)

    assert links(shown) == {
        ("kali", "switch:internet"): "5.188.10.10", ("router", "switch:internet"): "121.134.88.42",
        ("router", "switch:dmz"): "10.30.0.1", ("waf", "switch:dmz"): "10.30.0.247", ("waf", "switch:web"): "10.30.128.247",
        ("waf", "switch:mgmt"): "172.29.0.12", ("sensor:cr-ids", "switch:dmz"): "", (site, "switch:web"): "10.30.128.59",
        ("log-server", "switch:mgmt"): "172.29.0.10"}
    assert [(zone["id"], zone["subnet"]) for zone in shown["zones"]] == [
        ("internet", ""), ("dmz", "10.30.0.0/24"), ("web", "10.30.128.0/24"), ("mgmt", "172.29.0.0/24")]
    customers = {address for held in stack_plan.customer_addresses(DECLARED.origins, DECLARED.default_origin).values()
                 for address in held}
    text = repr(shown)
    assert "10.31." not in text and "cr-" not in text.replace("sensor:cr-ids", "").replace("cr-ids", "")
    assert not [address for address in customers if f"'{address}'" in text or f"'{address}/" in text]


def test_a_device_whose_ports_are_gone_is_not_drawn():
    cloud = fakecloud.Cloud()
    plan = stack_plan.plan(DECLARED.definitions["w1"], 1, DECLARED.origins, DECLARED.default_origin, "10.31.0.2")
    parameters = {"key_name": "k", "control_network": "net-mgmt", "control_group": "g", "senders_group": "s",
                  "outside_group": "o",
                  **{f"{kind}_{role}": "x" for kind in ("image", "flavor") for role in stack_plan.ROLES},
                  **{f"group_{lan.name}": "g" for lan in plan.lans}}
    cloud.create_stack(openstack.stack_body(plan, openstack.template(plan), parameters, "digest", 30))
    standing = [port for port in cloud.ports if "cr.slot=1" in port["tags"] and "cr.device=cr-waf" not in port["tags"]]
    wires = wiring.from_neutron([one for one in cloud.networks if "cr.slot=1" in one["tags"]], cloud.subnets, standing, {})

    assert {source for source, _ in links(drawn({1: ("w1", wires)}))} == {
        "kali", "router", "sensor:cr-ids", "w1.range.fsl.aps.or.kr", "log-server"}


def test_every_lan_and_every_device_of_the_range_has_its_place_on_the_map():
    definition = DECLARED.definitions["w1"]

    assert set(definition.drawing["lans"]) == set(definition.lans)
    assert set(definition.drawing["devices"]) == {
        name for port in definition.ports for name in (port.device, port.sensor) if name}


@pytest.mark.parametrize("attacker, more", [(("181.8.0.10", 29), 29), (("181.8.0.10", 0), None), (("", 0), None)])
def test_kali_s_line_names_the_address_it_leaves_from_and_how_many_more_it_holds_and_the_picture_neither(
        slots, attacker, more):
    shown = drawn(slots, attacker=attacker)

    lines = {edge["id"]: edge for edge in shown["edges"]}
    assert (lines["link:kali:switch:internet"]["address"], lines["link:kali:switch:internet"].get("more")) == (
        attacker[0], more)
    assert "more" not in lines["link:router:switch:internet"]
    assert "5.188.10.10" not in repr(shown), "the attacker's address is hidden from a defender who has not seen it"
    assert not [node["id"] for node in shown["nodes"] if node["kind"] == "address" and "internet" in node["id"]]


def test_the_attack_side_sees_no_sensor_no_log_server_and_no_monitoring_lan_and_the_defence_side_sees_all(slots):
    whole = drawn(slots)

    shown = topology.for_side(whole, topology.ATTACK)

    assert topology.for_side(whole, topology.DEFENCE) == whole
    assert links(shown) == {pair: address for pair, address in links(whole).items()
                            if "sensor:cr-ids" not in pair and "switch:mgmt" not in pair}
    assert [zone["id"] for zone in shown["zones"]] == ["internet", "dmz", "web"]
    assert {node["id"] for node in shown["nodes"]} == {
        node["id"] for node in whole["nodes"] if not re.search("cr-ids|log-server|mgmt", node["id"])}
    assert next(node["zones"] for node in shown["nodes"] if node["id"] == "waf") == ["dmz", "web"]
    assert not [hidden for hidden in ("172.29.", "mgmt", "cr-ids", "log-server") if hidden in json.dumps(shown)]
    with pytest.raises(ValueError):
        topology.for_side(whole, "staff")


def box(node):
    if node["kind"] == "address":
        width = len(node["text"]) * CHAR_WIDTH
        left = node["x"] - (width if node["label"] == "left" else 0)
        return [left, node["y"] - LINE // 2, left + width, node["y"] + LINE // 2]
    return [node["x"] - topology.ICON_HALF, node["y"] - topology.ICON_HALF,
            node["x"] + topology.ICON_HALF, node["y"] + topology.ICON_HALF]


def overlap(one, other):
    return one[0] < other[2] and other[0] < one[2] and one[1] < other[3] and other[1] < one[3]


def runs_of(edge, placed):
    ends = [(placed[edge[end]], edge.get(offset) or [0, 0]) for end, offset in (("source", "start"), ("target", "end"))]
    (start, end) = [(node["x"] + offset[0], node["y"] + offset[1]) for node, offset in ends]
    points = [start, *map(tuple, edge.get("route") or ()), end]
    return [[min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])] for a, b in zip(points, points[1:])]


@pytest.mark.parametrize("slot", [1, 2])
def test_nothing_on_the_map_covers_or_crosses_anything_it_does_not_belong_to(slots, slot):
    shown = drawn(slots, slot)
    placed = {node["id"]: node for node in shown["nodes"]}
    zones = {zone["id"]: zone["box"] for zone in shown["zones"]}
    lines = [(edge, run) for edge in shown["edges"] for run in runs_of(edge, placed)]
    shapes = [*((node["id"], box(node)) for node in shown["nodes"] if node["kind"] == "address"),
              *((node["id"], box(node)) for node in shown["nodes"] if node["kind"] != "address")]

    assert not [(a, b) for a in zones for b in zones if a < b and overlap(zones[a], zones[b])]
    assert not [(a, b) for at, (a, one) in enumerate(shapes) for b, other in shapes[at + 1:]
                if "address" in a and overlap(one, other)]
    for edge, run in lines:
        ends = {edge["source"], edge["target"]}
        own = {zone for end in ends for zone in (*(placed[end].get("zones") or ()), placed[end].get("zone"))}
        assert run[0] == run[2] or run[1] == run[3], (edge, "a line turns at right angles")
        assert not [name for name, one in shapes if "address" not in name and name not in ends and overlap(run, one)], edge
        assert not [zone for zone, one in zones.items() if zone not in own and overlap(run, one)], edge
        assert not [other["id"] for other, across in lines if other is not edge and run[0] == run[2]
                    and across[1] == across[3] and across[0] < run[0] < across[2] and run[1] < across[1] < run[3]], edge
    for name, zone in {"waf": "dmz", "sensor:cr-ids": "dmz", "log-server": "mgmt"}.items():
        assert overlap(box(placed[name]), zones[zone]), name


def test_the_same_wargame_is_laid_out_the_same_on_every_slot(slots):
    def where(shown):
        return {node["id"]: (node["x"], node["y"]) for node in shown["nodes"]}

    assert where(drawn(slots, 1)) == where(drawn(slots, 3))
