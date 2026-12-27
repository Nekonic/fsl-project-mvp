import ipaddress
import json

import pytest

from sandbox import declaration, openstack, stack_plan

DECLARED = declaration.read()
LANS = {"cr-kali": {"internet"}, "cr-infra": {"internet", "dmz", "mgmt"}, "cr-waf": {"dmz", "web", "mgmt"},
        "cr-target": {"web"}}


def planned(wargame="w1", slot=3):
    return stack_plan.plan(DECLARED.definitions[wargame], slot, DECLARED.origins, DECLARED.default_origin, "10.31.0.2")


def rendered(wargame="w1", slot=3, zone=""):
    return openstack.template(planned(wargame, slot), zone)


def of_type(document, kind):
    return {name: resource["properties"] for name, resource in document["resources"].items() if resource["type"] == kind}


def tagged(port, key):
    return next((tag.split("=", 1)[1] for tag in port["tags"] if tag.startswith(f"{key}=")), None)


@pytest.fixture(params=["w1", "w2"])
def stack(request):
    return rendered(request.param)


@pytest.fixture
def ports(stack):
    return of_type(stack, "OS::Neutron::Port")


def test_a_slot_s_lans_lead_nowhere_outside_it(stack):
    assert {resource["type"] for resource in stack["resources"].values()} == {
        "OS::Neutron::Net", "OS::Neutron::Subnet", "OS::Neutron::Port", "OS::Nova::Server"}, (
        "no router, router interface or floating IP")
    assert {net["name"] for net in of_type(stack, "OS::Neutron::Net").values()} == {
        f"cr-slot-3-{lan}" for lan in ("internet", "dmz", "web", "mgmt")}
    for subnet in of_type(stack, "OS::Neutron::Subnet").values():
        assert (subnet["enable_dhcp"], subnet["gateway_ip"]) == (False, None)


def test_each_node_stands_on_its_own_lans_and_the_platform_s_control_network_alone(stack, ports):
    on = {node: {tagged(port, "cr.lan") for port in ports.values() if tagged(port, "cr.node") == node} for node in LANS}

    assert on == {node: lans | {"control"} for node, lans in LANS.items()}, (
        "the target is reached only through the WAF, and the WAF only through the router whose NIC the sensor reads")
    assert {name: tagged(port, "cr.sensor") for name, port in ports.items() if tagged(port, "cr.sensor")} == {
        "port_cr-infra_dmz": "cr-ids"}


def test_every_port_keeps_its_group_and_only_kali_and_the_router_may_send_from_addresses_not_their_own(ports):
    for name, port in ports.items():
        lan, control = tagged(port, "cr.lan"), tagged(port, "cr.lan") == "control"
        assert "port_security_enabled" not in port and "cr.slot=3" in port["tags"], name
        groups = {group["get_param"] for group in port["security_groups"]}
        extra = {"port_cr-infra_control": {"senders_group"}, "port_cr-kali_control": {"outside_group"}}
        assert groups == ({"control_group"} | extra.get(name, set())
                          if control else {f"group_{lan}"}), name
        assert not control or port["network"] == {"get_param": "control_network"}
    assert {name: port["allowed_address_pairs"] for name, port in ports.items() if "allowed_address_pairs" in port} == {
        name: [{"ip_address": "0.0.0.0/0"}] for name in ("port_cr-kali_internet", "port_cr-infra_dmz")}


def test_the_web_lan_admits_itself_and_mgmt_the_waf_s_logs_alone_in_groups_every_slot_shares():
    held = [openstack.lan_groups(planned(wargame, slot)) for wargame, slot in (("w1", 1), ("w1", 4), ("w2", 1))]

    assert held[0]["mgmt"][1] == [{"direction": "ingress", "protocol": "tcp", "port_range_min": 514,
                                   "port_range_max": 514, "remote_ip_prefix": "172.29.0.0/24"}]
    assert held[0]["web"][1] == [{"direction": "ingress", "remote_ip_prefix": "10.30.128.0/24"}]
    assert held[0] == held[1] == held[2] and len({name for name, _ in held[0].values()}) == 3, (
        "four groups a slot would pass the project's quota of 10")


def test_every_server_boots_its_role_s_image_and_flavor_with_its_control_port_first(stack, ports):
    servers = of_type(stack, "OS::Nova::Server")

    assert set(servers) == {f"server_{node}" for node in LANS}
    for name, server in servers.items():
        node = name.removeprefix("server_")
        role = planned().node(node).role
        assert (server["image"], server["flavor"]) == ({"get_param": f"image_{role}"}, {"get_param": f"flavor_{role}"})
        assert {f"image_{role}", f"flavor_{role}"} <= set(stack["parameters"])
        assert (server["config_drive"], server["user_data_format"], server["metadata"]["cr_slot"]) == (True, "RAW", "3")
        assert server["networks"][0]["port"] == {"get_resource": f"port_{node}_control"}
        assert [entry["network"] for entry in server["networks"]] == [
            ports[entry["port"]["get_resource"]]["network"] for entry in server["networks"]]


def references(value):
    if isinstance(value, dict):
        return {value["get_resource"]} if "get_resource" in value else set().union(*map(references, value.values()))
    return set().union(*map(references, value)) if isinstance(value, list) else set()


def waits_for(stack, name, counted):
    waited, pending = set(), [name]
    while pending:
        resource = stack["resources"][pending.pop()]
        found = references(resource["properties"]) | set(resource.get("depends_on") or ()) | counted(resource)
        pending += found - waited
        waited |= found
    return waited


def test_heat_builds_the_target_first_from_its_own_lan_alone_and_everything_else_after_it(stack):
    subnets = {name: subnet["network"] for name, subnet in of_type(stack, "OS::Neutron::Subnet").items()}

    def created_after(resource):
        given = resource["properties"]
        networks = ([given["network"]] if resource["type"] == "OS::Neutron::Port" else
                    [entry.get("network") for entry in given.get("networks", ())])
        return {subnet for subnet, network in subnets.items() if network in networks or None in networks}

    own = {name for name, network in subnets.items() if network == {"get_resource": "net_web"}} | {"net_web"}
    ports = {"port_cr-target_web", "port_cr-target_control"}
    assert waits_for(stack, "server_cr-target", created_after) == own | ports
    for lan in ("internet", "dmz", "mgmt"):
        assert own <= waits_for(stack, f"net_{lan}", created_after), lan
    for node in ("cr-kali", "cr-waf", "cr-infra"):
        assert own | {"port_cr-target_web"} <= waits_for(stack, f"server_{node}", created_after), node


def test_heat_s_own_validation_finds_no_cycle(stack):
    subnets = set(of_type(stack, "OS::Neutron::Subnet"))

    def validated_after(resource):
        port = resource["type"] == "OS::Neutron::Port" and "get_resource" in resource["properties"]["network"]
        return subnets if port or resource["type"] == "OS::Nova::Server" else set()

    assert [name for name in stack["resources"] if name in waits_for(stack, name, validated_after)] == []


def test_each_lan_port_holds_its_fixed_address_inside_its_own_lan(stack, ports):
    subnets = of_type(stack, "OS::Neutron::Subnet")

    for port in planned(stack["description"].split(": ")[1]).ports:
        [fixed] = ports[f"port_{port.node}_{port.lan}"]["fixed_ips"]
        assert fixed["ip_address"] == port.address
        assert ipaddress.ip_address(port.address) in ipaddress.ip_network(subnets[fixed["subnet"]["get_resource"]]["cidr"])


def test_a_stack_is_stale_only_when_what_it_was_made_from_changed():
    parameters = {"key_name": "cr-platform"}
    one = rendered(slot=2)

    def digest(document, given=None):
        return openstack.stack_digest(document, given or parameters)

    assert json.loads(json.dumps(one)) == one and digest(one) == digest(rendered(slot=2))
    assert len({digest(one), digest(rendered(slot=4)), digest(rendered("w2", 2)), digest(one, {"key_name": "x"})}) == 4
    body = openstack.stack_body(planned(slot=2), one, parameters, digest(one), 30)
    assert (body["stack_name"], body["disable_rollback"]) == ("cr-slot-2", True)
    assert body["tags"].split(",")[:3] == ["cr-range", "cr.slot=2", "cr.wargame=w1"]


def test_an_availability_zone_is_asked_for_only_when_one_is_set():
    def zones(document):
        return {server.get("availability_zone") for server in of_type(document, "OS::Nova::Server").values()}

    assert (zones(rendered()), zones(rendered(zone="nova"))) == ({None}, {"nova"})
