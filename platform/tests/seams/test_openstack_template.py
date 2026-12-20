import ipaddress
import json
import pathlib

import pytest

from sandbox import declaration
from sandbox import openstack, stack_plan

ROOT = pathlib.Path(__file__).resolve().parents[3]
DECLARED = declaration.read()


def planned(wargame="w1", slot=3):
    return stack_plan.plan(DECLARED.definitions[wargame], slot, DECLARED.origins, DECLARED.default_origin,
                           "10.31.0.2")


def rendered(wargame="w1", slot=3, zone=""):
    return openstack.template(planned(wargame, slot), zone)


def of_type(document, kind):
    return {name: resource["properties"] for name, resource in document["resources"].items()
            if resource["type"] == kind}


def ports_of(document, node):
    return {name: port for name, port in of_type(document, "OS::Neutron::Port").items()
            if f"cr.node={node}" in port["tags"]}


def lan_of(port):
    return next(tag.split("=", 1)[1] for tag in port["tags"] if tag.startswith("cr.lan="))


@pytest.fixture(params=["w1", "w2"])
def stack(request):
    return rendered(request.param)


def test_a_slot_is_one_net_per_lan_and_nothing_routes_or_floats(stack):
    kinds = {resource["type"] for resource in stack["resources"].values()}

    assert kinds == {"OS::Neutron::Net", "OS::Neutron::Subnet", "OS::Neutron::Port", "OS::Nova::Server"}, (
        "no Neutron router, router interface or floating IP: the slot's fake internet has no way out")
    assert sorted(net["name"] for net in of_type(stack, "OS::Neutron::Net").values()) == sorted(
        f"cr-slot-3-{lan}" for lan in ("internet", "dmz", "web", "mgmt"))
    for subnet in of_type(stack, "OS::Neutron::Subnet").values():
        assert subnet["enable_dhcp"] is False and subnet["gateway_ip"] is None, (
            "fixed IPs come from the config drive's network_data.json, and no subnet offers a gateway")


def test_every_port_keeps_port_security_and_its_lan_s_group(stack):
    for name, port in of_type(stack, "OS::Neutron::Port").items():
        assert "port_security_enabled" not in port, name
        if lan_of(port) != "control":
            assert port["security_groups"] == [{"get_param": f"group_{lan_of(port)}"}]


def test_only_the_router_s_dmz_port_is_tagged_as_the_one_the_sensor_reads(stack):
    tagged = {name: [tag for tag in port["tags"] if tag.startswith("cr.sensor=")]
              for name, port in of_type(stack, "OS::Neutron::Port").items()}

    assert {name: tags for name, tags in tagged.items() if tags} == {"port_cr-infra_dmz": ["cr.sensor=cr-ids"]}


def test_kali_stands_only_on_the_internet_and_the_platform_s_control_network(stack):
    kali = ports_of(stack, "cr-kali")

    assert sorted(lan_of(port) for port in kali.values()) == ["control", "internet"]
    assert kali["port_cr-kali_control"]["security_groups"] == [{"get_param": "control_group"}]
    assert kali["port_cr-kali_internet"]["allowed_address_pairs"] == [{"ip_address": "0.0.0.0/0"}]
    paired = {name for name, port in of_type(stack, "OS::Neutron::Port").items() if "allowed_address_pairs" in port}
    assert paired == {"port_cr-kali_internet", "port_cr-infra_dmz"}, (
        "only Kali, which speaks from every origin, and the router's DMZ port, which shares the internet's group, "
        "may send from addresses not their own")


def test_the_waf_and_the_target_have_no_way_to_the_internet_but_through_the_router(stack):
    assert sorted(lan_of(port) for port in ports_of(stack, "cr-waf").values()) == ["control", "dmz", "mgmt", "web"]
    assert sorted(lan_of(port) for port in ports_of(stack, "cr-target").values()) == ["control", "web"]
    nets = {lan_of(port) for node in ("cr-waf", "cr-target") for port in ports_of(stack, node).values()}
    assert "internet" not in nets


def test_the_waf_reaches_the_target_on_the_web_lan_and_nothing_else_stands_on_it(stack):
    web = {node for node in ("cr-waf", "cr-target", "cr-infra", "cr-kali")
           if any(lan_of(port) == "web" for port in ports_of(stack, node).values())}
    dmz = {node for node in ("cr-waf", "cr-target", "cr-infra", "cr-kali")
           if any(lan_of(port) == "dmz" for port in ports_of(stack, node).values())}

    assert web == {"cr-waf", "cr-target"}, "the WAF proxies to the target directly; no sensor stands between them"
    assert dmz == {"cr-waf", "cr-infra"}, "every request reaches the WAF across the router's dmz NIC the sensor reads"


@pytest.mark.parametrize("wargame", ["w1", "w2"])
def test_the_slot_s_mgmt_lan_admits_only_the_waf_s_logs_to_the_log_server(wargame):
    groups = openstack.lan_groups(planned(wargame))

    assert groups["mgmt"][1] == [{"direction": "ingress", "protocol": "tcp", "port_range_min": 514,
                                  "port_range_max": 514, "remote_ip_prefix": "172.29.0.0/24"}]
    assert groups["web"][1] == [{"direction": "ingress", "remote_ip_prefix": "10.30.128.0/24"}]


def test_every_slot_shares_one_security_group_per_rule_set_so_the_pool_fits_the_group_quota():
    named = {(wargame, slot): openstack.lan_groups(planned(wargame, slot))
             for wargame in ("w1", "w2") for slot in (1, 4)}

    names = {name for groups in named.values() for name, _ in groups.values()}
    assert len(names) == 3, "everywhere (internet, dmz), the web subnet, the logs on mgmt"
    assert all(name.startswith("cr-lan-") for name in names)
    assert named[("w1", 1)] == named[("w1", 4)] == named[("w2", 1)]


def test_every_control_port_is_on_the_platform_s_network_and_only_the_infra_may_send_it_logs(stack):
    control = {name: port for name, port in of_type(stack, "OS::Neutron::Port").items() if lan_of(port) == "control"}

    assert len(control) == 4
    assert all(port["network"] == {"get_param": "control_network"} for port in control.values())
    senders = {name for name, port in control.items() if {"get_param": "senders_group"} in port["security_groups"]}
    assert senders == {"port_cr-infra_control"}


def test_every_server_boots_its_role_s_image_and_flavor_from_parameters_with_a_config_drive(stack):
    servers = of_type(stack, "OS::Nova::Server")

    assert sorted(servers) == ["server_cr-infra", "server_cr-kali", "server_cr-target", "server_cr-waf"]
    for name, server in servers.items():
        role = planned().node(name.removeprefix("server_")).role
        assert server["image"] == {"get_param": f"image_{role}"} and server["flavor"] == {"get_param": f"flavor_{role}"}
        assert server["config_drive"] is True and server["user_data_format"] == "RAW"
        assert server["networks"][0] == {"network": {"get_param": "control_network"},
                                         "port": {"get_resource": f"port_{name.removeprefix('server_')}_control"}}
        assert server["metadata"]["cr_slot"] == "3"
    assert set(stack["parameters"]) >= {f"image_{role}" for role in stack_plan.ROLES}


def references(value):
    if isinstance(value, dict):
        if "get_resource" in value:
            yield value["get_resource"]
        for inner in value.values():
            yield from references(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from references(inner)


def closure(direct, name):
    waited, pending = set(), [name]
    while pending:
        for found in direct(pending.pop()) - waited:
            waited.add(found)
            pending.append(found)
    return waited


def named(resource):
    return set(references(resource["properties"])) | set(resource.get("depends_on") or ())


def heat_creates_after(stack, name):
    resources = stack["resources"]
    subnets = {subnet: properties["network"] for subnet, properties in of_type(stack, "OS::Neutron::Subnet").items()}

    def direct(held):
        resource = resources[held]
        found = named(resource)
        if resource["type"] == "OS::Nova::Server":
            for entry in resource["properties"]["networks"]:
                found |= {subnet for subnet, network in subnets.items() if entry.get("network") in (None, network)}
        if resource["type"] == "OS::Neutron::Port":
            found |= {subnet for subnet, network in subnets.items() if network == resource["properties"]["network"]}
        return found

    return closure(direct, name)


def heat_validates_after(stack, name):
    resources = stack["resources"]
    subnets = set(of_type(stack, "OS::Neutron::Subnet"))

    def direct(held):
        resource = resources[held]
        found = named(resource)
        if resource["type"] == "OS::Nova::Server" or (
                resource["type"] == "OS::Neutron::Port" and "get_resource" in resource["properties"]["network"]):
            found |= subnets
        return found

    return closure(direct, name)


def test_every_server_names_the_network_of_each_port_so_heat_holds_it_only_for_its_own_subnets(stack):
    ports = of_type(stack, "OS::Neutron::Port")
    for name, server in of_type(stack, "OS::Nova::Server").items():
        for entry in server["networks"]:
            assert entry["network"] == ports[entry["port"]["get_resource"]]["network"], name


def test_heat_builds_the_target_s_server_from_its_own_lan_alone_and_everything_else_after_it(stack):
    plan = planned(stack["description"].split(": ")[1])
    [target] = [node for node in plan.nodes if node.role == "target"]
    lans = {port.lan for port in target.ports}
    own_ports = {f"port_{target.name}_{lan}" for lan in lans}
    subnets = {name for name, subnet in of_type(stack, "OS::Neutron::Subnet").items()
               if subnet["network"]["get_resource"].removeprefix("net_") in lans}

    assert heat_creates_after(stack, f"server_{target.name}") == (
        own_ports | {f"port_{target.name}_control"} | {f"net_{lan}" for lan in lans} | subnets)
    for name in of_type(stack, "OS::Nova::Server"):
        if name != f"server_{target.name}":
            assert own_ports <= heat_creates_after(stack, name), name
    for lan in plan.lans:
        if lan.name not in lans:
            assert subnets <= heat_creates_after(stack, f"net_{lan.name}"), lan.name


def test_heat_s_validation_finds_no_cycle_where_it_counts_every_lan_port_and_server_as_needing_every_subnet(stack):
    for name in stack["resources"]:
        assert name not in heat_validates_after(stack, name), name


def test_every_port_and_network_carries_its_slot_and_each_lan_port_its_fixed_ip(stack):
    plan = planned(stack["description"].split(": ")[1])
    for resource in (*of_type(stack, "OS::Neutron::Port").values(), *of_type(stack, "OS::Neutron::Net").values()):
        assert "cr.slot=3" in resource["tags"]
    for port in plan.ports:
        held = of_type(stack, "OS::Neutron::Port")[f"port_{port.node}_{port.lan}"]
        [fixed] = held["fixed_ips"]
        subnet = of_type(stack, "OS::Neutron::Subnet")[fixed["subnet"]["get_resource"]]
        assert fixed["ip_address"] == port.address
        assert ipaddress.ip_address(port.address) in ipaddress.ip_network(subnet["cidr"])


def test_a_rendered_stack_is_the_same_for_the_same_inputs_and_another_for_another_slot():
    one, again, other = rendered(slot=2), rendered(slot=2), rendered(slot=4)
    parameters = {"key_name": "cr-platform"}

    assert json.loads(json.dumps(one)) == one
    assert openstack.stack_digest(one, parameters) == openstack.stack_digest(again, parameters)
    assert openstack.stack_digest(one, parameters) != openstack.stack_digest(other, parameters)
    body = openstack.stack_body(planned(slot=2), one, parameters, openstack.stack_digest(one, parameters), 30)
    assert body["stack_name"] == "cr-slot-2" and body["disable_rollback"] is True
    assert body["tags"].split(",")[:3] == ["cr-range", "cr.slot=2", "cr.wargame=w1"]


def test_an_availability_zone_is_rendered_only_when_one_is_set():
    assert not [server for server in of_type(rendered(), "OS::Nova::Server").values() if "availability_zone" in server]
    assert {server["availability_zone"] for server in of_type(rendered(zone="nova"), "OS::Nova::Server").values()} == {
        "nova"}
