from __future__ import annotations

from dataclasses import dataclass

from sandbox.declaration import Declaration
from sandbox.notices import PORT as NOTICE_PORT
from sandbox.runner import RangeUnavailable

TAG = "cr.segment.id"
SLOT_TAG = "cr.slot"
KEYPAIR = "cr-platform"
MANAGEMENT = "mgmt"
CARRIED = (MANAGEMENT,)
REACH_GROUP = "cr-reach"
MANAGEMENT_GROUP = "cr-mgmt"
EGRESS_GROUP = "cr-egress"
SENDERS_GROUP = "cr-senders"
GROUPS = (REACH_GROUP, MANAGEMENT_GROUP, EGRESS_GROUP, SENDERS_GROUP)
RETIRED_GROUPS = ("cr-range", "cr-build")
LAN_GROUP_PREFIX = "cr-lan-"
CONFINED_GROUPS = (MANAGEMENT_GROUP, SENDERS_GROUP)
COLLECTOR_PORT = 5140
NTP_PORT = 123
DHCP_SERVER_PORT = 67
EGRESS_KEYS = ("ethertype", "protocol", "port_range_min", "port_range_max", "remote_group_id", "remote_ip_prefix")
ANYWHERE = ("0.0.0.0/0", "::/0")


@dataclass(frozen=True)
class Subnet:
    segment: str
    name: str
    cidr: str
    dhcp: bool
    gateway: bool


@dataclass(frozen=True)
class Plan:
    networks: tuple[str, ...] = ()
    subnets: tuple[Subnet, ...] = ()
    keypair: bool = False
    groups: tuple[str, ...] = ()
    reach: bool = False
    ntp: bool = False
    collector: bool = False
    notice: bool = False
    confine: tuple[str, ...] = ()
    present: tuple[str, ...] = ()
    drifted: tuple[str, ...] = ()
    leftovers: tuple[str, ...] = ()

    @property
    def made(self) -> tuple[str, ...]:
        return (*self.networks, *(subnet.name for subnet in self.subnets), *((KEYPAIR,) if self.keypair else ()),
                *self.groups)

    @property
    def clean(self) -> bool:
        return not (self.networks or self.subnets or self.keypair or self.groups
                    or self.reach or self.ntp or self.collector or self.notice or self.confine or self.drifted)


def network_name(segment: str) -> str:
    return f"cr-{segment}"


def network_tags(segment: str) -> list[str]:
    return [f"{TAG}={segment}"]


def slot_of(network: dict) -> int:
    for tag in network.get("tags") or []:
        if tag.startswith(f"{SLOT_TAG}="):
            value = tag.split("=", 1)[1]
            return int(value) if value.isdigit() else 0
    return 1


def segment_of(network: dict) -> str | None:
    for tag in network.get("tags") or []:
        if tag.startswith(f"{TAG}="):
            return tag.split("=", 1)[1]
    return None


def carried(declaration: Declaration) -> list[str]:
    declared = {segment.id for segment in declaration.segments}
    return [segment for segment in CARRIED if segment in declared]


def wanted(declaration: Declaration, inside: dict[str, str]) -> tuple[Subnet, ...]:
    unplaced = [segment for segment in carried(declaration) if segment not in inside]
    if unplaced:
        raise RangeUnavailable(
            f"the declaration names {unplaced} and the fabric has no subnet for them; "
            f"set network.{', network.'.join(unplaced)} in cloud.yaml"
        )
    return tuple(Subnet(segment, f"cr-{segment}", inside[segment], dhcp=True, gateway=False)
                 for segment in carried(declaration))


def retired(network: dict) -> bool:
    segment = segment_of(network)
    return segment is not None and (segment not in CARRIED or slot_of(network) != 1)


def bound(declaration: Declaration, networks: list) -> dict[str, dict]:
    segments = carried(declaration)
    return {segment_of(network): network for network in networks
            if segment_of(network) in segments and slot_of(network) == 1}


def _differs(found: dict, subnet: Subnet) -> list[str]:
    differences = []
    if bool(found.get("enable_dhcp")) != subnet.dhcp:
        differences.append(
            f"dhcp is {'on' if found.get('enable_dhcp') else 'off'}, declared "
            f"{'on' if subnet.dhcp else 'off'}"
        )
    if (found.get("gateway_ip") is not None) != subnet.gateway:
        differences.append(
            f"gateway is {found.get('gateway_ip')}, declared "
            f"{'one' if subnet.gateway else 'none'}"
        )
    return differences


def _same_key(one: str, other: str) -> bool:
    return one.split()[:2] == other.split()[:2]


def plan(declaration: Declaration, networks: list, subnets: list, keypairs: list,
         public_key: str, groups: list = (), reached: bool = True,
         inside: dict[str, str] | None = None) -> Plan:
    want = wanted(declaration, inside or {})
    segments = carried(declaration)
    drifted, leftovers, held = [], [], {}
    for network in networks:
        segment = segment_of(network)
        if segment is None:
            if network["name"] in {network_name(s) for s in segments}:
                leftovers.append(f"network {network['name']} carries no {TAG}")
        elif retired(network):
            leftovers.append(f"network {network['name']} carries {TAG}={segment}, which the "
                             f"slot stacks replaced")
        elif segment in held:
            drifted.append(f"networks {held[segment]['name']} and {network['name']} both "
                           f"carry {TAG}={segment}")
        else:
            held[segment] = network
    missing = [segment for segment in segments if segment not in held]
    create, present = [], []
    for subnet in want:
        network = held.get(subnet.segment)
        found = network and next(
            (s for s in subnets if s["network_id"] == network["id"] and s["cidr"] == subnet.cidr), None)
        if not found:
            create.append(subnet)
            continue
        differences = _differs(found, subnet)
        if differences:
            drifted.append(f"subnet {subnet.name} {subnet.cidr}: {', '.join(differences)}")
        else:
            present.append(subnet.name)
    declared_cidrs = {(held[s.segment]["id"], s.cidr) for s in want if s.segment in held}
    for network in held.values():
        for found in subnets:
            if found["network_id"] == network["id"] and (network["id"], found["cidr"]) not in declared_cidrs:
                leftovers.append(f"subnet {found.get('name') or found['id']} {found['cidr']} on "
                                 f"{network['name']} is declared by nothing")
    key = next((k for k in keypairs if k["name"] == KEYPAIR), None)
    if key and not _same_key(key["public_key"], public_key):
        drifted.append(f"keypair {KEYPAIR} holds another public key")
    named = {name: [g for g in groups if g["name"] == name] for name in GROUPS}
    drifted += [f"{len(found)} security groups are called {name}"
                for name, found in named.items() if len(found) > 1]
    return Plan(
        networks=tuple(missing),
        subnets=tuple(create),
        keypair=key is None,
        groups=tuple(name for name, found in named.items() if not found),
        reach=not reached,
        ntp=not _admits(named[REACH_GROUP], named[MANAGEMENT_GROUP], ntp_rule),
        collector=not _admits(named[REACH_GROUP], named[SENDERS_GROUP], collector_rule),
        notice=not _admits(named[REACH_GROUP], named[SENDERS_GROUP], notice_rule),
        confine=tuple(name for name in CONFINED_GROUPS if len(named[name]) == 1 and len(named[REACH_GROUP]) == 1
                      and (stray_egress(named[name][0], named[REACH_GROUP][0]["id"])
                           or missing_egress(named[name][0], named[REACH_GROUP][0]["id"]))),
        present=tuple(present),
        drifted=tuple(dict.fromkeys(drifted)),
        leftovers=tuple(leftovers),
    )


def teardown(declaration: Declaration, networks: list, subnets: list,
             keypairs: list, groups: list = ()) -> list[tuple[str, str]]:
    owned = [network["id"] for network in networks if segment_of(network) is not None]
    return (
        [("subnet", s["id"]) for s in subnets if s["network_id"] in set(owned)]
        + [("network", network_id) for network_id in owned]
        + [("keypair", k["name"]) for k in keypairs if k["name"] == KEYPAIR]
        + [("group", g["id"]) for g in groups if g["name"].startswith(LAN_GROUP_PREFIX)]
        + [("group", g["id"]) for name in (*reversed(GROUPS), *RETIRED_GROUPS)
           for g in groups if g["name"] == name]
    )


def ntp_rule(reach: str, management: str) -> dict:
    return {"security_group_id": reach, "direction": "ingress", "ethertype": "IPv4",
            "protocol": "udp", "port_range_min": NTP_PORT, "port_range_max": NTP_PORT,
            "remote_group_id": management}


def collector_rule(reach: str, senders: str) -> dict:
    return {"security_group_id": reach, "direction": "ingress", "ethertype": "IPv4",
            "protocol": "tcp", "port_range_min": COLLECTOR_PORT, "port_range_max": COLLECTOR_PORT,
            "remote_group_id": senders}


def notice_rule(reach: str, senders: str) -> dict:
    return {"security_group_id": reach, "direction": "ingress", "ethertype": "IPv4",
            "protocol": "tcp", "port_range_min": NOTICE_PORT, "port_range_max": NOTICE_PORT,
            "remote_group_id": senders}


def _admits(reach: list[dict], remote: list[dict], rule) -> bool:
    if len(reach) != 1 or len(remote) != 1:
        return False
    wanted_rule = rule(reach[0]["id"], remote[0]["id"])
    return any(all(found.get(key) == value for key, value in wanted_rule.items())
               for found in reach[0].get("security_group_rules") or [])


def egress_rules(group: str, reach: str) -> list[dict]:
    return [{"security_group_id": group, "direction": "egress", "ethertype": "IPv4", "remote_group_id": reach},
            {"security_group_id": group, "direction": "egress", "ethertype": "IPv4", "protocol": "udp",
             "port_range_min": DHCP_SERVER_PORT, "port_range_max": DHCP_SERVER_PORT}]


def _egress_shape(rule: dict) -> tuple:
    return tuple(None if key == "remote_ip_prefix" and rule.get(key) in ANYWHERE else rule.get(key)
                 for key in EGRESS_KEYS)


def _egress_of(group: dict) -> list[dict]:
    return [rule for rule in group.get("security_group_rules") or [] if rule.get("direction") == "egress"]


def stray_egress(group: dict, reach: str) -> list[str]:
    wanted = {_egress_shape(rule) for rule in egress_rules(group["id"], reach)}
    return [rule["id"] for rule in _egress_of(group) if _egress_shape(rule) not in wanted]


def missing_egress(group: dict, reach: str) -> list[dict]:
    found = {_egress_shape(rule) for rule in _egress_of(group)}
    return [rule for rule in egress_rules(group["id"], reach) if _egress_shape(rule) not in found]
