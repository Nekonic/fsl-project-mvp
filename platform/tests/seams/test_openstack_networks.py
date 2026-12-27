import ipaddress
import itertools
import stat

import pytest

from sandbox import cloud_config, declaration, fabric, notices, openstack

INSIDE = cloud_config.read(cloud_config.EXAMPLE).inside


class Neutron:
    def __init__(self):
        self.networks, self.subnets, self.keypairs, self.ports = [], [], [], []
        self.groups, self.rules, self.routers = [], [], []
        self.calls = []
        self.ids = itertools.count(1)

    def __call__(self, call, body=None):
        verb, url = call.split(" ", 1)
        path = url.split("://", 1)[1].split("/", 1)[1]
        self.calls.append((verb, path))
        resource = path.split("?", 1)[0]
        if verb == "GET":
            if resource == "v2.0/networks":
                return {"networks": [{"id": "net-provider"}] if "router:external" in path else self.networks}
            if resource == "v2.0/routers":
                return {"routers": self.routers}
            if resource == "v2.0/subnets":
                return {"subnets": self.subnets}
            if resource == "v2.0/ports":
                network = path.rsplit("=", 1)[1]
                return {"ports": [p for p in self.ports if p["network_id"] == network]}
            if resource == "os-keypairs":
                return {"keypairs": [{"keypair": k} for k in self.keypairs]}
            if resource == "v2.0/security-groups":
                return {"security_groups": [
                    dict(group, security_group_rules=[
                        rule for rule in self.rules if rule["security_group_id"] == group["id"]])
                    for group in self.groups
                ]}
        if verb == "POST" and resource == "v2.0/networks":
            created = dict(body["network"], id=f"net-{next(self.ids)}", tags=[])
            self.networks.append(created)
            return {"network": created}
        if verb == "PUT" and resource.endswith("/tags"):
            network = next(n for n in self.networks if n["id"] == resource.split("/")[2])
            network["tags"] = list(body["tags"])
            return {"tags": network["tags"]}
        if verb == "POST" and resource == "v2.0/routers":
            self.routers.append(dict(body["router"], id=f"router-{next(self.ids)}"))
            return {"router": self.routers[-1]}
        if verb == "PUT" and resource.endswith("_router_interface"):
            port = next(p for p in self.ports if p["id"] == body["port_id"])
            if resource.endswith("remove_router_interface"):
                self.ports.remove(port)
            else:
                port.update(device_id=resource.split("/")[2], device_owner="network:router_interface")
            return {}
        if verb == "POST" and resource == "v2.0/subnets":
            made = [dict(s, id=f"sub-{next(self.ids)}") for s in body["subnets"]]
            for subnet in made:
                subnet.setdefault("gateway_ip", subnet["cidr"].replace("0/24", "1"))
            self.subnets += made
            return {"subnets": made}
        if verb == "POST" and resource == "v2.0/security-groups":
            made = dict(body["security_group"], id=f"sg-{next(self.ids)}")
            self.groups.append(made)
            opened = [{"id": f"rule-{next(self.ids)}", "security_group_id": made["id"], "direction": "egress",
                       "ethertype": ethertype, "protocol": None, "port_range_min": None, "port_range_max": None,
                       "remote_group_id": None, "remote_ip_prefix": None} for ethertype in ("IPv4", "IPv6")]
            self.rules += opened
            return {"security_group": dict(made, security_group_rules=opened)}
        if verb == "POST" and resource == "v2.0/security-group-rules":
            self.rules.append(dict(body["security_group_rule"], id=f"rule-{next(self.ids)}"))
            return {"security_group_rule": self.rules[-1]}
        if verb == "POST" and resource == "v2.0/ports":
            made = dict(body["port"], id=f"port-{next(self.ids)}", device_id="", device_owner="")
            self.ports.append(made)
            return {"port": made}
        if verb == "POST" and resource.endswith("/os-interface"):
            port = next(p for p in self.ports if p["id"] == body["interfaceAttachment"]["port_id"])
            port.update(device_id=resource.split("/")[1], device_owner="compute:nova")
            return {"interfaceAttachment": body["interfaceAttachment"]}
        if verb == "POST" and resource == "os-keypairs":
            self.keypairs.append(dict(body["keypair"]))
            return {"keypair": body["keypair"]}
        if verb == "DELETE":
            kind, ident = resource.rsplit("/", 2)[-2:]
            pool = {"networks": self.networks, "subnets": self.subnets,
                    "os-keypairs": self.keypairs, "ports": self.ports,
                    "security-groups": self.groups, "security-group-rules": self.rules, "routers": self.routers}[kind]
            pool[:] = [r for r in pool if r.get("id", r.get("name")) != ident]
            return {}
        raise AssertionError(call)

    def writes(self):
        return [call for call in self.calls if call[0] != "GET"]

    def group(self, name):
        return next(group["id"] for group in self.groups if group["name"] == name)

    def held(self, direction, name):
        return sorted((tuple(sorted((key, value) for key, value in rule.items()
                                    if key not in ("id", "security_group_id", "direction") and value is not None))
                       for rule in self.rules
                       if rule["direction"] == direction and rule["security_group_id"] == self.group(name)))


@pytest.fixture
def cloud():
    return Neutron()


@pytest.fixture
def platform(cloud, tmp_path):
    def instance(server):
        return openstack.OpenStack(
            declaration.read(), openstack.Cloud(
                keystone="http://keystone:5000", neutron="http://neutron:9696", nova="http://nova:8774", project="cr",
                user="cr", ssh_user="ubuntu", ssh_key=str(tmp_path / "ssh" / "id_ed25519")),
            get=cloud, build=openstack.Build(platform=server, inside=INSIDE))

    return instance


def admits(protocol, port, remote):
    return tuple(sorted({"ethertype": "IPv4", "protocol": protocol, "port_range_min": port, "port_range_max": port,
                         "remote_group_id": remote}.items()))


def test_a_slot_s_control_ports_reach_the_platform_alone_and_the_platform_admits_clocks_logs_and_notices(cloud, platform):
    platform("srv-platform").ensure_fabric()

    reach, management, senders = map(cloud.group, (fabric.REACH_GROUP, fabric.MANAGEMENT_GROUP, fabric.SENDERS_GROUP))
    from_the_platform = (("ethertype", "IPv4"), ("remote_group_id", reach))
    assert cloud.held("ingress", fabric.REACH_GROUP) == sorted([
        admits("udp", 123, management), admits("tcp", 5140, senders), admits("tcp", notices.PORT, senders)])
    assert cloud.held("ingress", fabric.MANAGEMENT_GROUP) == [from_the_platform]
    assert cloud.held("ingress", fabric.SENDERS_GROUP) == []
    for group in (fabric.MANAGEMENT_GROUP, fabric.SENDERS_GROUP):
        assert cloud.held("egress", group) == sorted([from_the_platform, (
            ("ethertype", "IPv4"), ("port_range_max", 67), ("port_range_min", 67), ("protocol", "udp"))]), (
            "open egress lets a learner's shell reach the cloud's metadata service through the control port")
    [port] = [port for port in cloud.ports if port["name"] != fabric.ROUTER]
    assert (port["security_groups"], port["device_id"]) == ([reach], "srv-platform")


def test_kali_s_group_reaches_the_internet_and_no_private_network_or_the_metadata_address(cloud, platform):
    platform("srv-platform").ensure_fabric()

    [router], [port] = cloud.routers, [port for port in cloud.ports if port["name"] == fabric.ROUTER]
    open_to = [ipaddress.ip_network(dict(rule)["remote_ip_prefix"]) for rule in cloud.held("egress", fabric.OUTSIDE_GROUP)]
    reached = lambda address: any(ipaddress.ip_address(address) in network for network in open_to)
    assert router["external_gateway_info"] == {"network_id": "net-provider"}
    assert (port["device_id"], port["fixed_ips"]) == (router["id"], [{"ip_address": "10.31.0.254"}])
    assert cloud.held("ingress", fabric.OUTSIDE_GROUP) == []
    assert all(map(reached, ("1.1.1.1", "8.8.8.8", "140.82.112.3", "203.0.113.9", "11.0.0.1", "172.32.0.1", "192.167.255.255")))
    assert not any(map(reached, ("10.0.0.10", "10.20.0.143", "10.31.0.2", "172.16.0.1", "172.31.255.255", "192.168.2.247",
                                 "169.254.169.254")))


def test_the_way_outside_takes_the_external_network_the_project_s_own_router_uses(cloud, platform):
    cloud.routers.append({"id": "router-own", "name": "dba", "external_gateway_info": {"network_id": "net-used"}})
    platform("srv-platform").ensure_fabric()

    assert cloud.routers[-1]["external_gateway_info"] == {"network_id": "net-used"}


@pytest.mark.parametrize("older", ["open egress", "no notice port"])
def test_a_fabric_an_older_version_made_is_brought_to_the_same_rules(cloud, platform, older):
    platform("srv-platform").ensure_fabric()
    made = {name: (cloud.held("ingress", name), cloud.held("egress", name)) for name in fabric.GROUPS}
    if older == "open egress":
        confined = [cloud.group(name) for name in fabric.CONFINED_GROUPS]
        cloud.rules = [rule for rule in cloud.rules
                       if rule["direction"] == "ingress" or rule["security_group_id"] not in confined]
        cloud.rules += [{"id": f"open-{group}", "security_group_id": group, "direction": "egress", "ethertype": "IPv4",
                         "remote_ip_prefix": "0.0.0.0/0"} for group in confined]
    else:
        cloud.rules = [rule for rule in cloud.rules if rule.get("port_range_min") != notices.PORT]
    assert not platform("srv-platform").plan_fabric().clean

    platform("srv-platform").ensure_fabric()

    assert {name: (cloud.held("ingress", name), cloud.held("egress", name)) for name in fabric.GROUPS} == made


def test_management_is_one_network_with_no_gateway_and_no_resolver_and_the_platform_keeps_its_key_private(
        cloud, platform, tmp_path):
    platform("srv-platform").ensure_fabric()

    [network], [subnet], [keypair] = cloud.networks, cloud.subnets, cloud.keypairs
    private = tmp_path / "ssh" / "id_ed25519"
    assert network["tags"] == [f"{fabric.TAG}=mgmt"] and subnet["cidr"] == INSIDE["mgmt"]
    assert (subnet["gateway_ip"], subnet["enable_dhcp"], subnet["dns_nameservers"]) == (None, True, ["0.0.0.0"])
    assert stat.S_IMODE(private.stat().st_mode) == 0o600
    assert keypair["public_key"].split()[:2] == private.with_name("id_ed25519.pub").read_text().split()[:2]


def test_a_plan_and_a_second_run_only_read(cloud, platform):
    assert not platform("srv-platform").plan_fabric().clean and cloud.writes() == []

    platform("srv-platform").ensure_fabric()
    written = len(cloud.writes())

    assert platform("srv-platform").ensure_fabric().clean and len(cloud.writes()) == written


def test_a_replaced_platform_takes_over_the_port_its_predecessors_left_and_so_the_address_the_slots_log_to(
        cloud, platform):
    for server in ("srv-older", "srv-old"):
        platform(server).ensure_fabric()
        for port in cloud.ports:
            if port["name"] != fabric.ROUTER:
                port.update(device_id="", device_owner="")
    cloud.ports.append(dict(cloud.ports[0], id="port-extra"))
    first = cloud.ports[0]["id"]

    platform("srv-platform").ensure_fabric()

    assert [(port["id"], port["device_id"]) for port in cloud.ports if port["name"] != fabric.ROUTER] == [(first, "srv-platform")], (
        "a port left per replace kept the management subnet in use, and bin/cloud down failed")


def test_taking_the_fabric_down_removes_all_it_owns_and_nothing_else(cloud, platform):
    cloud.networks.append({"id": "net-scratch", "name": "tenant-scratch", "tags": []})
    platform("srv-platform").ensure_fabric()
    management = next(network["id"] for network in cloud.networks if network["tags"])
    cloud.ports.append({"id": "port-left", "name": "x", "network_id": management, "device_id": "", "device_owner": ""})
    slot = {"id": "port-slot", "name": "y", "network_id": management, "device_id": "srv-kali",
            "device_owner": "compute:nova"}

    cloud.ports.append(slot)
    with pytest.raises(openstack.RangeUnavailable, match="delete those servers first"):
        platform("srv-platform").teardown_fabric()
    cloud.ports.remove(slot)
    platform("srv-platform").teardown_fabric()

    assert [network["id"] for network in cloud.networks] == ["net-scratch"]
    assert (cloud.ports, cloud.subnets, cloud.keypairs, cloud.groups, cloud.routers) == ([], [], [], [], [])
