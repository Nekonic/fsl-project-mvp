from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import logging
import re
import shlex
import subprocess
import tempfile
import threading
import time
from collections.abc import Container, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import quote

import requests

from cr.config import SITE_DOMAIN, OpenStackConfig, SensorConfig, site_name
from sandbox import fabric
from sandbox import edge, pool, stack_plan, suricata, wiring
from sandbox.declaration import Declaration, Host
from sandbox.runner import Drifted, Node, NotBaked, Ran, RangeUnavailable, Segment, Sensor, Shape, execute, reported, reporting

NETWORKS = "GET {neutron}/v2.0/networks?project_id={project}&tags-any={tags}"
SLOT_NETWORKS = "GET {neutron}/v2.0/networks?project_id={project}&tags={tags}"
SLOT_PORTS = "GET {neutron}/v2.0/ports?project_id={project}&tags={tags}"
SUBNETS = "GET {neutron}/v2.0/subnets?network_id={network}"
SERVERS = "GET {nova}/servers/detail?project_id={project}"
PROJECT_NETWORKS = "GET {neutron}/v2.0/networks?project_id={project}"
PROJECT_SUBNETS = "GET {neutron}/v2.0/subnets?project_id={project}"
PORTS = "GET {neutron}/v2.0/ports?network_id={network}"
PROJECT_PORTS = "GET {neutron}/v2.0/ports?project_id={project}"
CREATE_NETWORK = "POST {neutron}/v2.0/networks"
TAG_NETWORK = "PUT {neutron}/v2.0/networks/{network}/tags"
CREATE_SUBNETS = "POST {neutron}/v2.0/subnets"
DELETE_SUBNET = "DELETE {neutron}/v2.0/subnets/{subnet}"
NO_RESOLVER = "0.0.0.0"
DELETE_NETWORK = "DELETE {neutron}/v2.0/networks/{network}"
KEYPAIRS = "GET {nova}/os-keypairs"
IMPORT_KEYPAIR = "POST {nova}/os-keypairs"
DELETE_KEYPAIR = "DELETE {nova}/os-keypairs/{keypair}"
OWN_IMAGES = "GET {glance}/v2/images?owner={project}&visibility=private&limit=100"
IMAGES = "GET {glance}/v2/images?limit=100"
ACTIVE_IMAGES = "GET {glance}/v2/images?status=active&limit=100"
IMAGE_OF = "GET {glance}/v2/images/{image}"
FLAVORS = "GET {nova}/flavors/detail"
LIMITS = "GET {nova}/limits"
DELETE_IMAGE = "DELETE {glance}/v2/images/{image}"
DELETE_SERVER = "DELETE {nova}/servers/{server}"
CREATE_SERVER = "POST {nova}/servers"
SERVER_ACTION = "POST {nova}/servers/{server}/action"
SECURITY_GROUPS = "GET {neutron}/v2.0/security-groups?project_id={project}"
CREATE_GROUP = "POST {neutron}/v2.0/security-groups"
CREATE_RULE = "POST {neutron}/v2.0/security-group-rules"
DELETE_RULE = "DELETE {neutron}/v2.0/security-group-rules/{rule}"
DELETE_GROUP = "DELETE {neutron}/v2.0/security-groups/{group}"
CREATE_PORT = "POST {neutron}/v2.0/ports"
DELETE_PORT = "DELETE {neutron}/v2.0/ports/{port}"
ATTACH = "POST {nova}/servers/{server}/os-interface"
STACKS = "GET {heat}/stacks?tags=" + "cr-range"
CREATE_STACK = "POST {heat}/stacks"
DELETE_STACK = "DELETE {heat}/stacks/{name}/{stack}"

DELETES = {
    "subnet": DELETE_SUBNET, "network": DELETE_NETWORK, "keypair": DELETE_KEYPAIR,
    "group": DELETE_GROUP, "port": DELETE_PORT, "server": DELETE_SERVER, "image": DELETE_IMAGE,
}

FIXED = "OS-EXT-IPS:type"
TARGET_ROLE = "target"
LAUNCHED = "OS-SRV-USG:launched_at"
PAGE_LIMIT = 50
BUILDS = "cr_image"
OLD_HOST = "cr_host"
OLD_BUNDLE = "cr_bundle"
SLOT_KEY = "cr_slot"
NODE_KEY = "cr_node"
IMAGE = "cr-{role}-bake1"
STACK_TIMEOUT_MINUTES = 30
QUOTA_READ_FOR = 300.0
UNLIMITED_RANGES = 10

CONNECT_TIMEOUT = 10
SERVER_ALIVE_INTERVAL = 15
SERVER_ALIVE_COUNT_MAX = 3
SHARED_CONNECTIONS = "/tmp/cr-ssh-%C"
SHARED_FOR = 900
NOVA_MICROVERSION = "2.1"
SUBJECT_TOKEN = "X-Subject-Token"
SEGMENT_TAG = fabric.TAG
ATTACKER_ROLE = "attacker"
CUSTOMERS_ROLE = "customers"
SCORER_ROLE = "scorer"
SENSOR_ROLES = ("sensor",)
EDGE_ROLE = "edge"
GONE_WAIT = 300
GONE_POLL = 3
BUILDER = "cr-build-"
BUILDER_ROLE = "infra"
BAKE_TRIES = 3
BAKE_AGAIN = 30.0
BAKE_WAIT = 1800.0
BAKE_POLL = 5.0
CONSOLE_LINES, TOLD_LINES, TOLD_CHARACTERS = 60, 6, 400
BAKE_FAILED, BAKE_DONE = re.compile(r"cr-bake-failed (\w+)"), "cr-bake-done"
BAKE_ROOM, BAKE_STOPPED, BAKE_TIME, BAKE_IMAGE = "room", "stopped", "time", "image"
UNREAD = "UNREAD"
LOST_IMAGE = ("killed", "deleted", "pending_delete")
ELEVATED = ("sudo",)
TELL_FAILED = f"echo failed; head -c 20000 {stack_plan.FAILED}"
SET_UP = ["sh", "-c", f"if [ -f {stack_plan.READY} ]; then echo ready; elif [ -f {stack_plan.FAILED} ]; then {TELL_FAILED}; "
                      f"else echo setting-up; fi"]
SET_UP_EVERY = 0.2
SET_UP_ANSWERS = 30
MANAGER = "ubuntu"

SETTINGS = {
    "keystone": "CR_OPENSTACK_KEYSTONE",
    "user": "CR_OPENSTACK_USER",
    "domain": "CR_OPENSTACK_DOMAIN",
    "password": "CR_OPENSTACK_PASSWORD_FILE",
    "project": "CR_OPENSTACK_PROJECT",
    "ssh_user": "CR_OPENSTACK_SSH_USER",
    "ssh_key": "CR_OPENSTACK_SSH_KEY",
    "region": "CR_OPENSTACK_REGION",
    "interface": "CR_OPENSTACK_INTERFACE",
    "source": "CR_SOURCE",
    "availability_zone": "CR_OPENSTACK_AVAILABILITY_ZONE",
    "subnets": "CR_OPENSTACK_SUBNETS",
    "platform": "CR_OPENSTACK_PLATFORM",
    "max_ranges": "CR_OPENSTACK_MAX_RANGES",
    "images": "CR_OPENSTACK_IMAGES",
    "flavors": "CR_OPENSTACK_FLAVORS",
}

_connected: dict[tuple, tuple["Cloud", object]] = {}
KNOWN_HOSTS = "known_hosts"
_set_up: set[str] = set()
_lan_groups_made = threading.Lock()
_held: dict[tuple[str, int], "Held"] = {}
_booting = threading.Lock()
_ranges_read: dict[str, tuple[float, int]] = {}
SLOW_CALL_SECONDS = 5.0
logger = logging.getLogger(__name__)


class EndpointGone(RangeUnavailable):
    pass


HOT_VERSION = "2021-04-16"
STACK = "cr-slot-{slot}"
STACK_TAG = "cr-range"
SLOT_TAG = "cr.slot={slot}"
WARGAME_TAG = "cr.wargame="
DIGEST_TAG = "cr.digest="
CONTROL = "control"
BUILT_FIRST = "target"
STACK_PARAMETERS = ("key_name", "control_network", "control_group", "senders_group")


def stack_name(slot: int) -> str:
    return STACK.format(slot=slot)


def _tags(plan: stack_plan.Plan, **marks: str) -> list[str]:
    return [SLOT_TAG.format(slot=plan.slot), *(f"cr.{key}={value}" for key, value in marks.items())]


def _lan_rules(plan: stack_plan.Plan, lan: stack_plan.Lan) -> list[dict]:
    if lan.name == plan.logged:
        return [{"direction": "ingress", "protocol": "tcp", "port_range_min": stack_plan.SHIPPED_PORT,
                 "port_range_max": stack_plan.SHIPPED_PORT, "remote_ip_prefix": cidr} for cidr in lan.cidrs]
    foreign = any(port.pairs for port in plan.ports if port.lan == lan.name)
    return [{"direction": "ingress", "remote_ip_prefix": cidr}
            for cidr in ((stack_plan.EVERYWHERE,) if foreign else lan.cidrs)]


def lan_groups(plan: stack_plan.Plan) -> dict[str, tuple[str, list[dict]]]:
    grouped = {}
    for lan in plan.lans:
        rules = _lan_rules(plan, lan)
        digest = hashlib.sha256(json.dumps(rules, sort_keys=True).encode()).hexdigest()[:12]
        grouped[lan.name] = (f"{fabric.LAN_GROUP_PREFIX}{digest}", rules)
    return grouped


def _port_name(port: stack_plan.Port) -> str:
    return f"port_{port.node}_{port.lan}"


def _subnet_of(plan: stack_plan.Plan, port: stack_plan.Port) -> str:
    lan = next(lan for lan in plan.lans if lan.name == port.lan)
    at = next(at for at, cidr in enumerate(lan.cidrs)
              if ipaddress.ip_address(port.address) in ipaddress.ip_network(cidr))
    return f"subnet_{lan.name}_{at}"


def template(plan: stack_plan.Plan, availability_zone: str = "") -> dict:
    prefix = stack_name(plan.slot)
    roles = sorted({node.role for node in plan.nodes})
    parameters = {name: {"type": "string"} for name in STACK_PARAMETERS}
    parameters.update({f"{kind}_{role}": {"type": "string"} for kind in ("image", "flavor") for role in roles})
    parameters.update({f"group_{lan.name}": {"type": "string"} for lan in plan.lans})
    resources: dict[str, dict] = {}
    leading = [node for node in plan.nodes if node.role == BUILT_FIRST]
    leading_lans = {port.lan for node in leading for port in node.ports}
    leading_ports = [_port_name(port) for node in leading for port in node.ports]
    leading_subnets = [f"subnet_{lan.name}_{at}" for lan in plan.lans if lan.name in leading_lans
                       for at in range(len(lan.cidrs))]
    after_leading_ports = {"depends_on": leading_ports} if leading_ports else {}
    after_leading_subnets = {"depends_on": leading_subnets} if leading_subnets else {}
    for lan in plan.lans:
        resources[f"net_{lan.name}"] = {"type": "OS::Neutron::Net", "properties": {
            "name": f"{prefix}-{lan.name}", "tags": _tags(plan, lan=lan.name)},
            **({} if lan.name in leading_lans else after_leading_subnets)}
        for at, cidr in enumerate(lan.cidrs):
            resources[f"subnet_{lan.name}_{at}"] = {"type": "OS::Neutron::Subnet", "properties": {
                "name": f"{prefix}-{lan.name}-{at}", "network": {"get_resource": f"net_{lan.name}"},
                "cidr": cidr, "enable_dhcp": False, "gateway_ip": None}}
    for node in plan.nodes:
        control_groups = [{"get_param": "control_group"}]
        if node.role == "infra":
            control_groups.append({"get_param": "senders_group"})
        resources[f"port_{node.name}_{CONTROL}"] = {"type": "OS::Neutron::Port", "properties": {
            "name": f"{prefix}-{node.name}-{CONTROL}", "network": {"get_param": "control_network"},
            "security_groups": control_groups, "tags": _tags(plan, node=node.name, lan=CONTROL)},
            **({} if node in leading else after_leading_ports)}
        for port in node.ports:
            properties = {
                "name": f"{prefix}-{node.name}-{port.lan}", "network": {"get_resource": f"net_{port.lan}"},
                "fixed_ips": [{"subnet": {"get_resource": _subnet_of(plan, port)}, "ip_address": port.address}],
                "tags": _tags(plan, node=node.name, device=port.device, lan=port.lan,
                              **({"sensor": port.sensor} if port.sensor else {})),
                "security_groups": [{"get_param": f"group_{port.lan}"}],
            }
            if port.pairs:
                properties["allowed_address_pairs"] = [{"ip_address": pair} for pair in port.pairs]
            resources[_port_name(port)] = {"type": "OS::Neutron::Port", "properties": properties}
        server = {
            "name": f"{prefix}-{node.name.removeprefix('cr-')}",
            "image": {"get_param": f"image_{node.role}"}, "flavor": {"get_param": f"flavor_{node.role}"},
            "key_name": {"get_param": "key_name"}, "config_drive": True,
            "networks": [{"network": {"get_param": "control_network"},
                          "port": {"get_resource": f"port_{node.name}_{CONTROL}"}}]
            + [{"network": {"get_resource": f"net_{port.lan}"}, "port": {"get_resource": _port_name(port)}}
               for port in node.ports],
            "user_data_format": "RAW", "user_data": node.user_data,
            "metadata": {"cr_slot": str(plan.slot), "cr_node": node.name, "cr_wargame": plan.wargame},
        }
        if availability_zone:
            server["availability_zone"] = availability_zone
        resources[f"server_{node.name}"] = {"type": "OS::Nova::Server", "properties": server}
    return {"heat_template_version": HOT_VERSION, "description": f"{prefix}: {plan.wargame}",
            "parameters": parameters, "resources": resources}


def stack_digest(rendered: dict, parameters: dict) -> str:
    hashed = hashlib.sha256(json.dumps([rendered, parameters], sort_keys=True).encode())
    return hashed.hexdigest()[:16]


def stack_body(plan: stack_plan.Plan, rendered: dict, parameters: dict, digest: str, timeout_minutes: int) -> dict:
    return {"stack_name": stack_name(plan.slot), "template": rendered, "parameters": parameters,
            "tags": ",".join([STACK_TAG, SLOT_TAG.format(slot=plan.slot), WARGAME_TAG + plan.wargame,
                              DIGEST_TAG + digest]),
            "timeout_mins": timeout_minutes, "disable_rollback": True}


def pairs(text: str) -> dict[str, str]:
    found = {}
    for word in (text or "").split():
        key, equals, value = word.partition("=")
        if not equals or not key or not value:
            raise ValueError(f"{word!r} is not key=value")
        found[key] = value
    return found


def connect(config: OpenStackConfig, declared: Declaration) -> "OpenStack":
    ssh_user = config.ssh_user or MANAGER
    given = {
        "keystone": config.keystone, "user": config.user, "password": config.password,
        "project": config.project, "ssh_user": ssh_user, "ssh_key": config.ssh_key,
        "region": config.region, "interface": config.interface, "domain": config.domain,
    }
    missing = [SETTINGS[name] for name, value in given.items() if not value]
    if missing:
        raise RangeUnavailable(
            f"the OpenStack substrate reaches no cloud without "
            f"{', '.join(missing)}"
        )
    known = tuple(given.values())

    def rediscover() -> tuple[Cloud, object]:
        cloud = discover(
            config.keystone, config.user, config.password, config.project, ssh_user, config.ssh_key,
            region=config.region, interface=config.interface, domain=config.domain,
        )
        _connected[known] = (cloud, http_reader(cloud, config.password))
        return _connected[known]

    try:
        build = Build(
            source=config.source, flavor=config.flavor, availability_zone=config.availability_zone,
            inside=pairs(config.subnets), platform=config.platform, slots=_max_ranges(config.max_ranges),
            images=pairs(config.images), flavors=pairs(config.flavors),
            site_domain=config.site_domain, range_tls=config.range_tls,
        )
    except ValueError as error:
        raise RangeUnavailable(
            f"the cloud settings ({', '.join(SETTINGS[n] for n in ('subnets', 'max_ranges', 'images', 'flavors'))}) "
            f"do not parse: {error}; they come from cloud.yaml through the Heat stack"
        ) from error
    cloud, reader = _connected.get(known) or (None, None)
    reach = Cloud(keystone=config.keystone, neutron="", nova="", project=config.project, user=config.user,
                  ssh_user=ssh_user, ssh_key=config.ssh_key, domain=config.domain)
    return OpenStack(declared, cloud, get=reader, rediscover=rediscover, build=build, reach=reach)


def _max_ranges(text: str) -> int:
    given = int(text or 0)
    if given < 0:
        raise ValueError(f"{SETTINGS['max_ranges']} is {text!r}; 0 reads it from the quota, more caps the ranges")
    return given


def ranges_held(limits: dict, others: int, nodes: int) -> int:
    instances = int(limits.get("maxTotalInstances", -1))
    if instances < 0:
        return UNLIMITED_RANGES
    return max(0, (instances - others) // nodes)


def _deleting(status: str) -> bool:
    return pool.stack_state(status) == pool.DELETING


def told(printed: str) -> str:
    lines = [line.strip() for line in printed.splitlines() if line.strip()]
    return "\n".join(lines[-TOLD_LINES:])[-TOLD_CHARACTERS:]


def room_for_one(limits: dict, flavors: list[dict]) -> bool:
    asked = {"Instances": len(flavors), "Cores": sum(int(flavor.get("vcpus") or 0) for flavor in flavors),
             "RAM": sum(int(flavor.get("ram") or 0) for flavor in flavors)}
    for name, need in asked.items():
        most = int(limits.get(f"maxTotal{name}", -1) if name != "RAM" else limits.get("maxTotalRAMSize", -1))
        used = int(limits.get(f"total{name}Used", 0))
        if most >= 0 and most - used < need:
            return False
    return True


def known_hosts(ssh_key: str) -> Path:
    return Path(ssh_key).expanduser().with_name(KNOWN_HOSTS)


def forget() -> None:
    _connected.clear()
    _set_up.clear()
    _held.clear()


def discover(
    keystone: str,
    user: str,
    password: str,
    project: str,
    ssh_user: str,
    ssh_key: str,
    region: str = "RegionOne",
    interface: str = "public",
    timeout: float = 30.0,
    domain: str = "Default",
) -> "Cloud":
    answered = _signed_in(keystone, user, password, project, timeout, domain)

    catalog = (answered.json().get("token") or {}).get("catalog") or []
    return Cloud(
        keystone=keystone,
        neutron=_endpoint(catalog, "network", region, interface),
        nova=_endpoint(catalog, "compute", region, interface),
        glance=_endpoint(catalog, "image", region, interface),
        heat=_endpoint(catalog, "orchestration", region, interface),
        project=project,
        user=user,
        ssh_user=ssh_user,
        ssh_key=ssh_key,
        domain=domain,
    )


def _signed_in(keystone: str, user: str, password: str, project: str, timeout: float,
               domain: str = "Default"):
    body = {
        "auth": {
            "identity": {
                "methods": ["password"],
                "password": {
                    "user": {
                        "name": user,
                        "domain": {"name": domain},
                        "password": password,
                    }
                },
            },
            "scope": {"project": {"id": project}},
        }
    }
    answered = _send("post", f"{keystone}/v3/auth/tokens", None, body, timeout)
    if not answered.ok:
        raise RangeUnavailable(
            f"{keystone} refused the credentials with "
            f"{answered.status_code}: {answered.text.strip()[:200]}"
        )
    return answered


def _endpoint(catalog, service: str, region: str, interface: str) -> str:
    for entry in catalog:
        if entry.get("type") != service:
            continue
        for endpoint in entry.get("endpoints") or []:
            if (endpoint.get("interface") == interface
                    and endpoint.get("region_id") == region):
                return endpoint.get("url") or ""
    raise RangeUnavailable(
        f"the token's catalogue has no {service!r} endpoint with interface "
        f"{interface!r} in region {region!r}; set {SETTINGS['region']} and "
        f"{SETTINGS['interface']} to a region and interface it lists"
    )


def http_reader(cloud: "Cloud", password: str, timeout: float = 30.0):
    held: dict = {"token": ""}

    def authenticate() -> str:
        answered = _signed_in(
            cloud.keystone, cloud.user, password, cloud.project, timeout, cloud.domain
        )
        held["token"] = answered.headers.get(SUBJECT_TOKEN, "")
        if not held["token"]:
            raise RangeUnavailable(
                f"{cloud.keystone} issued no {SUBJECT_TOKEN}, so nothing can "
                f"be asked of this cloud"
            )
        return held["token"]

    def send(call: str, body=None) -> dict:
        verb, _, url = call.partition(" ") if " " in call else ("GET", "", call)
        token = held["token"]
        if not token:
            token = authenticate()
        answered = _send(verb.lower(), url, token, body, timeout)
        if answered.status_code == 401:
            answered = _send(verb.lower(), url, authenticate(), body, timeout)
        if not answered.ok:
            refused = EndpointGone if answered.status_code == 404 else RangeUnavailable
            raise refused(
                f"{verb} {url} answered {answered.status_code}: {_refusal(answered)}"
            )
        return answered.json() if answered.content else {}

    return send


def _refusal(answered) -> str:
    try:
        body = answered.json()
    except ValueError:
        body = None
    said = [value["message"] for value in body.values()
            if isinstance(value, dict) and value.get("message")] if isinstance(body, dict) else []
    return said[0] if said else answered.text.strip()[:200]


def _send(verb: str, url: str, token: str | None, body, timeout: float):
    headers = {"X-OpenStack-Nova-API-Version": NOVA_MICROVERSION}
    if token:
        headers["X-Auth-Token"] = token
    began = time.monotonic()
    try:
        return getattr(requests, verb)(
            url, headers=headers, json=body, timeout=timeout
        )
    except requests.RequestException as exc:
        raise EndpointGone(f"could not reach {url}: {exc}") from exc
    finally:
        took = time.monotonic() - began
        if took >= SLOW_CALL_SECONDS:
            logger.info("%s %s took %.1f s", verb.upper(), url.split("?", 1)[0], took)


def _subnet_body(subnet: "fabric.Subnet", network_id: str) -> dict:
    body = {
        "network_id": network_id, "name": subnet.name, "cidr": subnet.cidr,
        "ip_version": 4, "enable_dhcp": subnet.dhcp, "dns_nameservers": [NO_RESOLVER],
    }
    if not subnet.gateway:
        body["gateway_ip"] = None
    return body


def _detached(port: dict) -> bool:
    return not port.get("device_id") and not port.get("device_owner")


def _on_management(shape: Shape, host: str) -> str:
    for segment in shape.segments:
        if segment.id != fabric.MANAGEMENT:
            continue
        for node in segment.nodes:
            if node.name == host:
                return node.address
    return ""


def _generations(servers: list[dict]) -> dict[str, str]:
    found = {}
    for server in servers:
        if not server.get("id"):
            continue
        booted = "".join(c for c in str(server.get(LAUNCHED) or "") if c.isdigit())
        generation = "-".join(filter(None, ("cr", server["id"], booted)))
        for entries in (server.get("addresses") or {}).values():
            for entry in entries:
                if entry.get(FIXED) == "fixed":
                    found[entry["addr"]] = generation
    return found


def _metadata(server: dict, key: str) -> str:
    return str((server.get("metadata") or {}).get(key) or "")


def set_up_within(seconds: float) -> list[str]:
    looks = max(1, int(seconds / SET_UP_EVERY))
    return ["sh", "-c", f"for _ in $(seq {looks}); do if [ -f {stack_plan.READY} ]; then echo ready; exit; "
                        f"elif [ -f {stack_plan.FAILED} ]; then {TELL_FAILED}; exit; fi; sleep {SET_UP_EVERY}; done; "
                        f"echo setting-up"]


def known_as(server: dict) -> str:
    return _metadata(server, NODE_KEY) or server["name"]


def _tag(stack: dict, prefix: str) -> str:
    tags = stack.get("tags") or []
    tags = tags.split(",") if isinstance(tags, str) else tags
    return next((tag[len(prefix):] for tag in tags if tag.startswith(prefix)), "")


def _slot_of(stack: dict) -> int:
    value = _tag(stack, "cr.slot=")
    return int(value) if value.isdigit() else 0


@dataclass(frozen=True)
class Cloud:
    keystone: str
    neutron: str
    nova: str
    project: str
    user: str
    ssh_user: str
    ssh_key: str
    ssh_config: str = ""
    glance: str = ""
    domain: str = "Default"
    heat: str = ""


@dataclass(frozen=True)
class Image:
    id: str
    name: str
    min_disk: int
    size: int


@dataclass(frozen=True)
class Held:
    stack: str
    addresses: dict[str, str]
    generations: dict[str, str]


@dataclass(frozen=True)
class Build:
    source: str = ""
    flavor: str = ""
    availability_zone: str = ""
    inside: dict = field(default_factory=dict)
    platform: str = ""
    slots: int = 0
    images: dict = field(default_factory=dict)
    flavors: dict = field(default_factory=dict)
    site_domain: str = SITE_DOMAIN
    range_tls: str = ""

    def image(self, role: str) -> str:
        return self.images.get(role) or IMAGE.format(role=role)

    def flavor_of(self, role: str) -> str:
        return self.flavors.get(role) or self.flavor


class OpenStack:
    def __init__(
        self, declared: Declaration, cloud: Cloud | None, get, rediscover=None,
        build: Build = Build(), slot: int = 1, reach: Cloud | None = None, wargame: str = "",
    ):
        self.declared = declared
        self.chosen = wargame
        self._running: str | None = None
        self._cloud = cloud
        self.build = build
        self._get = get
        self.rediscover = rediscover
        self.slot = slot
        self.reach = reach or cloud
        self._shape: Shape | None = None
        self._generations: dict[str, str] = {}
        self._held_stack_checked = False
        self._read_servers: list[dict] = []

    @property
    def cloud(self) -> Cloud:
        if self._cloud is None:
            self._cloud, self._get = self.rediscover()
        return self._cloud

    @cloud.setter
    def cloud(self, value: Cloud) -> None:
        self._cloud = value

    @property
    def get(self):
        if self._get is None:
            self._cloud, self._get = self.rediscover()
        return self._get

    @get.setter
    def get(self, value) -> None:
        self._get = value

    def _reaching(self) -> Cloud:
        return self._cloud or self.reach or self.cloud

    @property
    def slots(self) -> int:
        return max(1, self.build.slots or self._quota_ranges())

    def _quota_ranges(self) -> int:
        key = self._reaching().project
        held = _ranges_read.get(key)
        if held is not None and time.monotonic() - held[0] < QUOTA_READ_FOR:
            return held[1]
        limits = (self.get(self._call(LIMITS)).get("limits") or {}).get("absolute") or {}
        others = sum(1 for server in self._all(SERVERS, "servers") if not _metadata(server, SLOT_KEY))
        found = ranges_held(limits, others, len(stack_plan.ROLES))
        _ranges_read[key] = (time.monotonic(), found)
        return found

    def has_room(self) -> bool:
        limits = (self.get(self._call(LIMITS)).get("limits") or {}).get("absolute") or {}
        named = {flavor.get("name"): flavor for flavor in self._all(FLAVORS, "flavors")}
        return room_for_one(limits, [named.get(self.build.flavor_of(role)) or {} for role in stack_plan.ROLES])

    def range_size(self) -> tuple[int, int]:
        named = {flavor.get("name"): flavor for flavor in self._all(FLAVORS, "flavors")}
        chosen = [named.get(self.build.flavor_of(role)) or {} for role in stack_plan.ROLES]
        return sum(int(one.get("vcpus") or 0) for one in chosen), sum(int(one.get("ram") or 0) for one in chosen)

    def standing_stacks(self) -> dict[int, tuple[str, str]]:
        return {number: (_tag(stack, WARGAME_TAG), pool.stack_state(str(stack.get("stack_status") or "")))
                for number, stack in self._stacks().items() if number}

    def has_stack(self) -> bool:
        return self.slot in self._stacks()

    def in_slot(self, number: int, wargame: str = "") -> "OpenStack":
        if number < 1:
            raise RangeUnavailable(f"slot {number} is not a slot number; slots are numbered from 1")
        return OpenStack(self.declared, self._cloud, self._get, self.rediscover, self.build,
                         slot=number, reach=self.reach, wargame=wargame)

    @property
    def wargame(self) -> str:
        if self.chosen:
            return self.chosen
        if self._running is None:
            stack = self._stacks().get(self.slot)
            self._running = _tag(stack, WARGAME_TAG) if stack else ""
        return self._running

    @property
    def _key(self) -> tuple[str, int]:
        return self._reaching().project, self.slot

    def _definition(self, wargame: str) -> stack_plan.Definition:
        definition = self.declared.definitions.get(wargame)
        if definition is None:
            raise RangeUnavailable(f"slot {self.slot} is asked to run {wargame!r}, which names no target image")
        return definition

    def describe(self) -> Shape:
        shape = self._shape
        if shape is None:
            try:
                shape = self._read()
            except EndpointGone:
                if self.rediscover is None:
                    raise
                self.cloud, self.get = self.rediscover()
                shape = self._read()
            self._shape = shape
        return shape

    def segments(self) -> tuple[Segment, ...]:
        return self.describe().segments

    def host_key_alias(self, address: str) -> str:
        held = self._current_held()
        if held is not None and held.generations.get(address):
            return held.generations[address]
        self.describe()
        return self._generations.get(address, "")

    def _mine(self, server: dict) -> bool:
        return _metadata(server, SLOT_KEY) in ("", str(self.slot))

    def _read(self) -> Shape:
        carriers = fabric.carried(self.declared)
        wanted = ",".join(f"{SEGMENT_TAG}={carrier}" for carrier in carriers)
        bound = fabric.bound(self.declared, self._all(NETWORKS, "networks", tags=wanted))
        servers = [server for server in self._all(SERVERS, "servers") if self._mine(server)]
        self._generations = _generations(servers)
        definition = self._definition(self.wargame)
        way_in = definition.filling(EDGE_ROLE).name
        kali = stack_plan.addressed(definition.ports, self.declared.origins, self.declared.default_origin)
        internet = next(port.lan for port in kali if port.origins)
        router = next(port.address for port in kali if port.device == way_in and port.lan == internet)
        attacker = self.declared.roles.get(ATTACKER_ROLE, "")
        customers = self.declared.roles.get(CUSTOMERS_ROLE, "")
        customer_addresses = stack_plan.customer_addresses(self.declared.origins, self.declared.default_origin)
        standing = any(_metadata(server, SLOT_KEY) == str(self.slot) for server in servers)
        segments = []
        for declared in self.declared.segments:
            origin = next((one for one in self.declared.origins if one.id == declared.id), None)
            if origin is not None:
                held = (Node(name=attacker, address=stack_plan.attacker_address(origin)),) if origin.attacker else ()
                nodes = held + tuple(
                    Node(name=customers, address=address)
                    for address in (customer_addresses.get(origin.id, ()) if customers else ()))
                segments.append(Segment(id=declared.id, name=declared.name, origin=declared.origin,
                                        subnet=origin.subnet, network=f"{stack_name(self.slot)}-{internet}",
                                        gateway=router, nodes=nodes, operator=origin.operator))
            elif declared.id in carriers:
                network = bound.get(declared.id)
                if network is None:
                    raise RangeUnavailable(
                        f"the declaration names the segment {declared.id!r} and no network of "
                        f"project {self.cloud.project!r} is tagged {SEGMENT_TAG}={declared.id}")
                held = next((subnet for subnet in self._all(SUBNETS, "subnets", network=network["id"])
                             if subnet.get("ip_version", 4) == 4), {})
                cidr = held.get("cidr", "")
                segments.append(Segment(id=declared.id, name=declared.name, origin=declared.origin, subnet=cidr,
                                        network=network["id"], gateway=held.get("gateway_ip") or "",
                                        nodes=self._nodes(network["name"], servers, cidr)))
            else:
                raise RangeUnavailable(f"the declaration names the segment {declared.id!r}, which "
                                       f"neither a slot nor the fabric carries")
        sensors = tuple(Sensor(name=name, watches=host) for name, host in self.declared.watching() if standing)
        return Shape(segments=tuple(segments), sensors=sensors)

    def _nodes(self, network_name: str, servers: list[dict], cidr: str = "") -> tuple[Node, ...]:
        inside = ipaddress.ip_network(cidr) if cidr else None
        found = [
            Node(name=known_as(server), address=entry["addr"])
            for server in servers
            for entry in (server.get("addresses") or {}).get(network_name, [])
            if entry.get(FIXED) == "fixed" and entry.get("version", 4) == 4
            and (inside is None or ipaddress.ip_address(entry["addr"]) in inside)
        ]
        return tuple(sorted(found, key=lambda node: node.name))

    def _current_held(self) -> Held | None:
        held = _held.get(self._key)
        if held is None or self._held_stack_checked:
            return held
        stack = self._stacks().get(self.slot)
        self._held_stack_checked = True
        if stack is not None and str(stack["id"]) == held.stack:
            return held
        if _held.get(self._key) is held:
            _held.pop(self._key, None)
        self._shape = None
        return None

    def _address(self, host: str) -> str:
        held = self._current_held()
        if held is not None and held.addresses.get(host):
            self._generations.update(held.generations)
            return held.addresses[host]
        address = _on_management(self.describe(), host)
        if not address:
            self._shape = None
            address = _on_management(self.describe(), host)
        if not address:
            raise RangeUnavailable(f"{host} stands on no {fabric.MANAGEMENT} address this platform can reach")
        return address

    def _placed(self, role: str) -> tuple[str, str]:
        device = self.declared.host(role)
        entry = self.declared.hosts.get(device) or Host()
        return entry.node or device, entry.container

    def address(self, role: str) -> str:
        return self._address(self._placed(role)[0])

    def runner(self, role: str, segment_id: str = ""):
        node, container = self._placed(role)
        return self._shell(node, container)

    def connect_ahead(self) -> list[str]:
        nodes = sorted({entry.node or name for name, entry in self.declared.hosts.items()})
        reached = []
        for node in nodes:
            try:
                reached.append((node, self._address(node)))
            except RangeUnavailable:
                continue

        def opened(pair: tuple[str, str]) -> str:
            node, address = pair
            try:
                return node if self._shell(node, address=address)(["true"], timeout=CONNECT_TIMEOUT + 5).ok else ""
            except (RangeUnavailable, OSError):
                return ""

        with ThreadPoolExecutor(max_workers=max(len(reached), 1)) as opening:
            return [node for node in opening.map(opened, reached) if node]

    def node_runner(self, role: str):
        return self._shell(self._placed(role)[0])

    def _sent(self, argv: list[str], container: str, reads_input: bool, tty: bool = False) -> list[str]:
        if not container:
            return [*ELEVATED, *argv]
        flags = ["-i"] if reads_input else []
        flags += ["-t"] if tty else []
        return [*ELEVATED, "docker", "exec", *flags, container, *argv]

    def _shell(self, node: str, container: str = "", address: str = ""):
        def run(argv: list[str], stdin: str | bytes | None = None, timeout: float = 60.0) -> Ran:
            reached = address or self._address(node)
            with tempfile.TemporaryDirectory() as scratch:
                said = Path(scratch) / "ssh.log"
                config = self._config(Path(scratch) / "ssh_config", reached)
                command = self._ssh(reached, stdin is not None, said, config)
                command.append(shlex.join(self._sent(reporting(argv), container, stdin is not None)))
                done = execute(node, command, stdin, timeout)
                logged = said.read_text() if said.exists() else ""
                complaint = " ".join(filter(None, (
                    line.strip("@ ") for line in
                    f"{logged}\n{done.stderr or ''}".splitlines()
                )))
            ran = reported(done)
            if ran is None:
                raise RangeUnavailable(
                    f"{container or node} at {reached} never reported the command finishing: "
                    + (complaint[:1000] or "the connection ended before it did")
                )
            return ran

        return run

    def terminal(self, host: str) -> tuple[str, str, str]:
        node = (self.declared.hosts.get(host) or Host()).node
        if not node:
            raise RangeUnavailable(f"{host} is no device of a slot to open a terminal on")
        address = self._address(node)
        return address, self._generations.get(address, "") or address, node

    def wiring(self) -> wiring.Wiring:
        tags = quote(SLOT_TAG.format(slot=self.slot))
        definition = self._definition(self.wargame)
        kali = stack_plan.addressed(definition.ports, self.declared.origins, self.declared.default_origin)
        extra = {port.device: port.extra for port in kali if port.extra}
        return wiring.from_neutron(self._all(SLOT_NETWORKS, "networks", tags=tags),
                                   self._all(PROJECT_SUBNETS, "subnets"),
                                   self._all(SLOT_PORTS, "ports", tags=tags), extra)

    def _ssh(self, address: str, reads_input: bool, log: Path, config: Path) -> list[str]:
        command = ["ssh", "-F", str(config)]
        if not reads_input:
            command.append("-n")
        return command + [
            "-i", self._reaching().ssh_key,
            "-E", str(log),
            "-o", "BatchMode=yes",
            "-o", "IdentitiesOnly=yes",
            "-o", "LogLevel=ERROR",
            f"{self._reaching().ssh_user}@{address}",
        ]

    def _config(self, written: Path, address: str) -> Path:
        included = []
        reaching = self._reaching()
        if reaching.ssh_config:
            linked = written.with_name("deployment_ssh_config")
            linked.symlink_to(Path(reaching.ssh_config).expanduser().resolve())
            included.append(f'Include "{linked}"')
        defaults = [
            "Host *",
            "  BatchMode yes",
            "  LogLevel ERROR",
            "  StrictHostKeyChecking accept-new",
            f"  ConnectTimeout {CONNECT_TIMEOUT}",
            f"  ServerAliveInterval {SERVER_ALIVE_INTERVAL}",
            f"  ServerAliveCountMax {SERVER_ALIVE_COUNT_MAX}",
            "  ControlMaster auto",
            f"  ControlPath {SHARED_CONNECTIONS}",
            f"  ControlPersist {SHARED_FOR}",
        ]
        if reaching.ssh_key:
            defaults.append(f'  UserKnownHostsFile "{known_hosts(reaching.ssh_key)}"')
        generation = self._generations.get(address)
        aliased = [f"Host {address}", f"  HostKeyAlias {generation}"] if generation else []
        written.write_text("\n".join(included + aliased + defaults) + "\n")
        return written

    def launcher(self, segment_id: str):
        attacker = self.declared.roles.get(ATTACKER_ROLE, "")

        def launch(image: str, argv: list[str], timeout: float = 600.0) -> Ran:
            if image != attacker:
                raise RangeUnavailable(
                    f"asked to start {image!r} on {segment_id!r}; a tool runs on the slot's "
                    f"attacker {attacker!r} and no other box"
                )
            return self.runner(ATTACKER_ROLE)(argv, timeout=timeout)

        return launch

    def plan_fabric(self) -> fabric.Plan:
        standing_networks, subnets, keypairs, groups = self._fabric_standing()
        return fabric.plan(self.declared, standing_networks, subnets, keypairs, self._public_key(),
                           groups, self._reached(standing_networks), self.build.inside)

    def ensure_fabric(self) -> fabric.Plan:
        public_key = self._public_key(make=True)
        standing_networks, subnets, keypairs, groups = self._fabric_standing()
        plan = fabric.plan(self.declared, standing_networks, subnets, keypairs, public_key,
                           groups, self._reached(standing_networks), self.build.inside)
        if plan.drifted:
            raise Drifted("; ".join(plan.drifted))
        carriers = {segment: network["id"] for segment, network in fabric.bound(self.declared, standing_networks).items()}
        carriers.update({segment: self._make_network(segment) for segment in plan.networks})
        if plan.subnets:
            self.get(self._call(CREATE_SUBNETS), {"subnets": [
                _subnet_body(subnet, carriers[subnet.segment]) for subnet in plan.subnets
            ]})
        if plan.keypair:
            self.get(self._call(IMPORT_KEYPAIR), {
                "keypair": {"name": fabric.KEYPAIR, "public_key": public_key}
            })
        held = {group["name"]: group for group in groups}
        named = {group["name"]: group["id"] for group in groups}
        for name in plan.groups:
            held[name] = self.get(self._call(CREATE_GROUP), {"security_group": {"name": name}})["security_group"]
            named[name] = held[name]["id"]
            if name == fabric.MANAGEMENT_GROUP:
                self.get(self._call(CREATE_RULE), {"security_group_rule": {
                    "security_group_id": named[name], "direction": "ingress",
                    "ethertype": "IPv4", "remote_group_id": named[fabric.REACH_GROUP],
                }})
        if plan.ntp:
            self.get(self._call(CREATE_RULE), {"security_group_rule": fabric.ntp_rule(
                named[fabric.REACH_GROUP], named[fabric.MANAGEMENT_GROUP])})
        if plan.collector:
            self.get(self._call(CREATE_RULE), {"security_group_rule": fabric.collector_rule(
                named[fabric.REACH_GROUP], named[fabric.SENDERS_GROUP])})
        if plan.notice:
            self.get(self._call(CREATE_RULE), {"security_group_rule": fabric.notice_rule(
                named[fabric.REACH_GROUP], named[fabric.SENDERS_GROUP])})
        for name in fabric.CONFINED_GROUPS:
            if name in plan.confine or name in plan.groups:
                self._confine(held[name], named[fabric.REACH_GROUP])
        if plan.reach:
            self._attach(carriers[fabric.MANAGEMENT], named[fabric.REACH_GROUP])
        self._shape = None
        return plan

    def _confine(self, group: dict, reach: str) -> None:
        for rule in fabric.stray_egress(group, reach):
            self.get(self._call(DELETE_RULE, rule=rule))
        for rule in fabric.missing_egress(group, reach):
            self.get(self._call(CREATE_RULE), {"security_group_rule": rule})

    def _reached(self, standing_networks: list) -> bool:
        if not self.build.platform:
            return True
        management = fabric.bound(self.declared, standing_networks).get(fabric.MANAGEMENT)
        return management is not None and any(
            port.get("device_id") == self.build.platform
            for port in self._all(PORTS, "ports", network=management["id"])
        )

    def _attach(self, network: str, group: str) -> None:
        name = f"{fabric.KEYPAIR}.{fabric.MANAGEMENT}"
        left = [port["id"] for port in self._all(PORTS, "ports", network=network)
                if port.get("name") == name and _detached(port)]
        for extra in left[1:]:
            self.get(self._call(DELETE_PORT, port=extra))
        port = left[0] if left else self.get(self._call(CREATE_PORT), {"port": {
            "network_id": network, "name": name, "security_groups": [group],
        }})["port"]["id"]
        try:
            self.get(self._call(ATTACH, server=self.build.platform), {
                "interfaceAttachment": {"port_id": port}
            })
        except RangeUnavailable:
            if not left:
                self.get(self._call(DELETE_PORT, port=port))
            raise

    def teardown_fabric(self) -> list[tuple[str, str]]:
        standing_networks, subnets, keypairs, groups = self._fabric_standing()
        own = []
        for network in standing_networks:
            if fabric.segment_of(network) is None:
                continue
            ports = self._all(PORTS, "ports", network=network["id"])
            servers = [port for port in ports if str(port.get("device_owner") or "").startswith("compute:")]
            own += [("port", p["id"]) for p in ports if _detached(p)]
            own += [("port", p["id"]) for p in servers if p.get("device_id") == self.build.platform]
            standing = [p for p in servers if p.get("device_id") != self.build.platform]
            if standing:
                raise RangeUnavailable(
                    f"{len(standing)} server port(s) still stand on "
                    f"{network['name']}; delete those servers first"
                )
        steps = own + fabric.teardown(self.declared, standing_networks, subnets, keypairs, groups)
        for kind, ident in steps:
            self.get(self._call(DELETES[kind], **{kind: ident}))
        self._shape = None
        return steps

    def _make_network(self, segment: str) -> str:
        created = self.get(self._call(CREATE_NETWORK), {
            "network": {"name": fabric.network_name(segment)}
        })["network"]
        try:
            self.get(self._call(TAG_NETWORK, network=created["id"]), {
                "tags": fabric.network_tags(segment)
            })
        except RangeUnavailable:
            self.get(self._call(DELETE_NETWORK, network=created["id"]))
            raise
        return created["id"]

    def _fabric_standing(self) -> tuple[list, list, list, list]:
        return (
            self._all(PROJECT_NETWORKS, "networks"),
            self._all(PROJECT_SUBNETS, "subnets"),
            [
                entry["keypair"]
                for entry in self.get(self._call(KEYPAIRS)).get("keypairs") or []
            ],
            self._all(SECURITY_GROUPS, "security_groups"),
        )

    def _public_key(self, make: bool = False) -> str:
        private = Path(self._reaching().ssh_key).expanduser()
        public = private.with_name(private.name + ".pub")
        if make and not private.exists():
            private.parent.mkdir(parents=True, exist_ok=True)
            made = subprocess.run(
                ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C",
                 fabric.KEYPAIR, "-f", str(private)],
                capture_output=True, text=True,
            )
            if made.returncode != 0:
                raise RangeUnavailable(
                    f"ssh-keygen could not make {private}: {made.stderr.strip()[:200]}"
                )
        return public.read_text().strip() if public.exists() else ""

    def _stacks(self) -> dict[int, dict]:
        return {_slot_of(stack): stack for stack in self._all(STACKS, "stacks")
                if stack.get("stack_status") != "DELETE_COMPLETE"}

    def _collector(self, servers: list[dict]) -> str:
        scorer = self.declared.roles.get(SCORER_ROLE, "")
        network = fabric.network_name(fabric.MANAGEMENT)
        for server in servers:
            if server.get("id") == self.build.platform or known_as(server) == scorer:
                for entry in (server.get("addresses") or {}).get(network, []):
                    if entry.get(FIXED) == "fixed" and entry.get("version", 4) == 4:
                        return entry["addr"]
        return ""

    def _sandbox(self, wargame: str, collector: str) -> stack_plan.Plan:
        return stack_plan.plan(self._definition(wargame), self.slot, self.declared.origins,
                            self.declared.default_origin, collector, (self._reaching().ssh_user, self._public_key()),
                            site_name(wargame, self.build.site_domain))

    def _chosen(self, plan: stack_plan.Plan) -> dict[str, str]:
        roles = sorted({node.role for node in plan.nodes})
        target = self._target_of(plan.wargame)
        return {**{f"image_{role}": self.build.image(role) for role in roles if role != TARGET_ROLE},
                **({"image_target": target.image_id} if target is not None else {}),
                **{f"flavor_{role}": self.build.flavor_of(role) for role in roles}}

    def _target_of(self, wargame: str) -> stack_plan.Target | None:
        definition = self.declared.definitions.get(wargame)
        return definition.target if definition is not None else None

    def _rendered(self, wargame: str, collector: str) -> tuple[stack_plan.Plan, dict, str]:
        plan = self._sandbox(wargame, collector)
        rendered = template(plan, self.build.availability_zone)
        return plan, rendered, stack_digest(rendered, self._chosen(plan))

    def _provisioned_all(self, servers: list[dict], status: str) -> list[tuple[str, str]]:
        if status != pool.COMPLETE or not servers:
            return [("", "") for _ in servers]
        with ThreadPoolExecutor(max_workers=len(servers)) as checking:
            return list(checking.map(self._provisioned, servers))

    def _provisioned(self, server: dict, within: float = 0.0) -> tuple[str, str]:
        if server["id"] in _set_up:
            return pool.ACTIVE, ""
        address = next((entry["addr"] for entry in
                        (server.get("addresses") or {}).get(fabric.network_name(fabric.MANAGEMENT), [])
                        if entry.get(FIXED) == "fixed"), "")
        if not address:
            return pool.SETTING_UP, ""
        self._generations.update(_generations([server]))
        asked = set_up_within(within) if within else SET_UP
        try:
            said = self._shell(known_as(server), address=address)(asked, timeout=within + SET_UP_ANSWERS).output
        except RangeUnavailable:
            return pool.SETTING_UP, ""
        if said.startswith("ready"):
            _set_up.add(server["id"])
            logger.info("%s is set up", known_as(server))
            return pool.ACTIVE, ""
        if said.startswith("failed"):
            return pool.SETUP_FAILED, stack_plan.told(said.partition("\n")[2])
        return pool.SETTING_UP, ""

    def _unbootable(self, collector: str, wargame: str) -> list[str]:
        reasons = []
        if not collector:
            reasons.append(f"the platform stands on no {fabric.network_name(fabric.MANAGEMENT)} address, so a "
                           f"slot's logs and clock would reach nothing; build the fabric first")
        if not self.declared.wargames:
            reasons.append("no wargame names a target image, so a slot has nothing to run")
        target = self._target_of(wargame)
        held = {image.get("name") for image in self._all(IMAGES, "images") if image.get("status") == "active"}
        reasons += [f"no active image {self.build.image(role)} in Glance for the slot's {role}; bake it from "
                    f"deploy/roles/{role}/ or name another in compute.images.{role}"
                    for role in stack_plan.ROLES if role != TARGET_ROLE and self.build.image(role) not in held]
        if target is not None:
            reasons += self._target_unbootable(wargame, target)
        return reasons

    def _target_unbootable(self, wargame: str, target: stack_plan.Target) -> list[str]:
        try:
            image = self.get(self._call(IMAGE_OF, image=quote(target.image_id, safe="")))
        except RangeUnavailable as exc:
            return [f"{wargame}'s target image {target.image_id} cannot be read from Glance: {exc}"]
        named = image.get("name") or target.image_id
        if image.get("status") != "active":
            return [f"{wargame}'s target image {named} is {image.get('status') or 'of no status'} in Glance, "
                    f"not active"]
        wanted, flavor = self.build.flavor_of(TARGET_ROLE), self._target_flavor()
        if flavor is None:
            return [f"no flavor {wanted} in Nova for the slot's target; name one in compute.flavors.target"]
        needs, has = int(image.get("min_disk") or 0), int(flavor.get("disk") or 0)
        if has and needs > has:
            return [f"{wargame}'s target image {named} needs a {needs} GB disk (its min_disk) and the target "
                    f"flavor {wanted} has {has} GB; build the image on a VM of that flavor or pick a larger one"]
        return []

    def images(self) -> list[Image]:
        return sorted((Image(id=str(image["id"]), name=str(image.get("name") or ""),
                             min_disk=int(image.get("min_disk") or 0), size=int(image.get("size") or 0))
                       for image in self._glance(ACTIVE_IMAGES) if image.get("status") == "active"),
                      key=lambda image: (image.name, image.id))

    def _plan(self, stack: dict | None, servers: list[dict], collector: str) -> pool.Plan:
        name = stack_name(self.slot)
        if stack is None:
            self._running = ""
            return pool.Plan(boot=(name,), blocked=tuple(self._unbootable(collector, self.chosen)), slot=self.slot,
                             wargame=self.chosen)
        wargame = _tag(stack, WARGAME_TAG) or self.chosen
        self._running = wargame
        status = str(stack.get("stack_status") or "")
        mine = sorted((server for server in servers if _metadata(server, SLOT_KEY) == str(self.slot)),
                      key=known_as)
        self._read_servers = mine if status == pool.COMPLETE else []
        provisioned = self._provisioned_all(mine, status)
        standing = tuple((known_as(server), server["id"],
                          pool.server_status(status, str(server.get("status") or ""), found))
                         for server, (found, _) in zip(mine, provisioned)
                         ) or ((name, stack["id"], pool.stack_state(status)),)
        failures = ((f"{name} is {status}: {stack.get('stack_status_reason') or 'Heat gave no reason'}",)
                    if pool.stack_state(status) == pool.FAILED else ())
        self._hold(str(stack["id"]), mine if status == pool.COMPLETE and standing and all(
            state == pool.ACTIVE for _, _, state in standing) else [])
        stale = ()
        if collector and not status.startswith("DELETE"):
            stale = (name,) if wargame not in self.declared.definitions or (
                _tag(stack, DIGEST_TAG) != self._rendered(wargame, collector)[2]) else ()
        return pool.Plan(standing=standing, slot=self.slot, stale=stale, wargame=wargame, stack=status,
                         stack_id=str(stack["id"]), failures=failures, created=str(stack.get("creation_time") or ""),
                         told=tuple((known_as(server), told) for server, (_, told) in zip(mine, provisioned) if told))

    def settled(self, plan: pool.Plan, seconds: float) -> pool.Plan:
        servers = {server["id"]: server for server in self._read_servers}
        unset = [ident for _, ident, status in plan.standing if status == pool.SETTING_UP and ident in servers]
        if not plan.setting_up or not unset:
            return plan
        with ThreadPoolExecutor(max_workers=len(unset)) as waiting:
            found = dict(zip(unset, waiting.map(lambda ident: self._provisioned(servers[ident], seconds), unset)))
        settled = replace(plan, standing=tuple((name, ident, found.get(ident, (status, ""))[0])
                                               for name, ident, status in plan.standing),
                          told=tuple((known_as(servers[ident]), told) for ident, (_, told) in found.items() if told))
        if settled.active:
            self._hold(plan.stack_id, list(servers.values()))
        return settled

    def _hold(self, stack: str, servers: list[dict]) -> None:
        held = _held.get(self._key)
        if not servers:
            _held.pop(self._key, None)
            return
        self._held_stack_checked = True
        if held is not None and held.stack == stack:
            return
        network = fabric.network_name(fabric.MANAGEMENT)
        addresses = {known_as(server): entry["addr"] for server in servers
                     for entry in (server.get("addresses") or {}).get(network, [])
                     if entry.get(FIXED) == "fixed" and entry.get("version", 4) == 4}
        _held[self._key] = Held(stack, addresses, _generations(servers))

    def plan_slot(self) -> pool.Plan:
        servers = self._all(SERVERS, "servers")
        return self._plan(self._stacks().get(self.slot), servers, self._collector(servers))

    def plan_slots(self, numbers: Sequence[int] | None = None) -> list[pool.Plan]:
        wanted = list(range(1, self.slots + 1)) if numbers is None else list(numbers)
        if not wanted:
            return []
        with ThreadPoolExecutor(max_workers=2) as listing:
            stacks_read, servers_read = listing.submit(self._stacks), listing.submit(self._all, SERVERS, "servers")
            stacks, servers = stacks_read.result(), servers_read.result()
        collector = self._collector(servers)
        with ThreadPoolExecutor(max_workers=len(wanted)) as planning:
            return list(planning.map(lambda number: self.in_slot(number)._plan(stacks.get(number), servers, collector),
                                     wanted))

    def bake(self, name: str, user_data: str) -> str:
        self._builders_gone({server["id"] for server in self._all(SERVERS, "servers")
                             if str(server.get("name") or "").startswith(f"{BUILDER}{name.split('-', 1)[0]}-")})
        asked = self._builder(name, user_data)
        for left in reversed(range(BAKE_TRIES)):
            try:
                return self._baked(asked, name)
            except NotBaked as failed:
                if failed.step != BAKE_ROOM or not left:
                    raise
            time.sleep(BAKE_AGAIN)
        raise NotBaked(BAKE_ROOM)

    def _builder(self, name: str, user_data: str) -> dict:
        held = {port["network_id"] for port in self._all(PROJECT_PORTS, "ports")
                if self.build.platform and port.get("device_id") == self.build.platform}
        network = next((one["id"] for one in self._all(PROJECT_NETWORKS, "networks")
                        if one["id"] in held and fabric.segment_of(one) is None), None)
        image = next((one["id"] for one in self._own_images() if one.get("name") == self.build.image(BUILDER_ROLE)), None)
        flavor = self._target_flavor()
        missing = [what for what, found in (
            (f"network of the platform VM {self.build.platform or 'with no id'} outside the range", network),
            (f"image {self.build.image(BUILDER_ROLE)}", image),
            (f"flavor {self.build.flavor_of(TARGET_ROLE)}", flavor)) if not found]
        if missing:
            raise RangeUnavailable(f"a site image cannot be built: no {', no '.join(missing)}")
        return {"name": f"{BUILDER}{name}", "metadata": {BUILDS: name}, "config_drive": True, "imageRef": image,
                "flavorRef": flavor["id"], "networks": [{"uuid": network}],
                "security_groups": [{"name": fabric.EGRESS_GROUP}],
                "user_data": base64.b64encode(user_data.encode()).decode()}

    def _target_flavor(self) -> dict | None:
        wanted = self.build.flavor_of(TARGET_ROLE)
        return next((one for one in self._all(FLAVORS, "flavors") if wanted in (one.get("name"), one.get("id"))), None)

    def _baked(self, asked: dict, name: str) -> str:
        limits = (self.get(self._call(LIMITS)).get("limits") or {}).get("absolute") or {}
        if not room_for_one(limits, [self._target_flavor() or {}]):
            raise NotBaked(BAKE_ROOM)
        server = self.get(self._call(CREATE_SERVER), {"server": asked})["server"]["id"]
        try:
            until = time.monotonic() + BAKE_WAIT
            self._built(server, until)
            self.get(self._call(SERVER_ACTION, server=server), {"createImage": {"name": name}})
            return self._saved(name, until)
        finally:
            self._builders_gone({server})

    def _built(self, server: str, until: float) -> None:
        printed, done = "", False
        while (standing := self._standing(server)).get("status") != "SHUTOFF":
            status = standing.get("status") or ""
            if status == "ERROR":
                raise NotBaked(BAKE_ROOM, str((standing.get("fault") or {}).get("message") or ""))
            if not status:
                break
            printed = (self._console(server) if status == "ACTIVE" else "") or printed
            done = done or BAKE_DONE in printed
            failed = BAKE_FAILED.search(printed)
            if failed:
                raise NotBaked(failed[1], told(printed[:failed.start()]))
            if time.monotonic() > until:
                raise NotBaked(BAKE_TIME, told(printed))
            time.sleep(BAKE_POLL)
        if not done:
            raise NotBaked(BAKE_STOPPED, told(printed))

    def _saved(self, name: str, until: float) -> str:
        listed = False
        while time.monotonic() < until:
            time.sleep(BAKE_POLL)
            try:
                image = next((one for one in self._own_images() if one.get("name") == name), None)
            except RangeUnavailable as unread:
                logger.info("Glance was not read while %s is saved: %s", name, unread)
                continue
            if image is not None and image.get("status") == "active":
                return str(image["id"])
            if (image is None and listed) or (image is not None and image.get("status") in LOST_IMAGE):
                raise NotBaked(BAKE_IMAGE)
            listed = listed or image is not None
        raise NotBaked(BAKE_TIME)

    def _standing(self, server: str) -> dict:
        try:
            return next((one for one in self._all(SERVERS, "servers") if one["id"] == server), {})
        except RangeUnavailable as unread:
            logger.info("Nova was not read while the builder %s runs: %s", server, unread)
            return {"status": UNREAD}

    def _console(self, server: str) -> str:
        try:
            return str(self.get(self._call(SERVER_ACTION, server=server),
                                {"os-getConsoleOutput": {"length": CONSOLE_LINES}}).get("output") or "")
        except RangeUnavailable:
            return ""

    def _builders_gone(self, servers: set[str]) -> None:
        try:
            for server in sorted(servers):
                self.get(self._call(DELETE_SERVER, server=server))
            self._until_gone(servers)
        except (RangeUnavailable, Drifted) as failed:
            logger.warning("the builders %s were not deleted: %s", ", ".join(sorted(servers)), failed)

    def drop_images(self, named: re.Pattern, kept: Container[str]) -> list[str]:
        dropped = []
        for image in self._own_images():
            if not named.fullmatch(str(image.get("name") or "")) or image["id"] in kept:
                continue
            try:
                self.get(self._call(DELETE_IMAGE, image=image["id"]))
                dropped.append(str(image["id"]))
            except RangeUnavailable as failed:
                logger.warning("the site image %s was not deleted: %s", image.get("name"), failed)
        return dropped

    def ensure_slot(self, renew: bool = True, wargame: str = "") -> pool.Plan:
        self.chosen = wargame or self.chosen
        with _booting:
            plan = self.plan_slot()
            if plan.blocked:
                raise Drifted("; ".join(plan.blocked))
            wanted = wargame or self.chosen or plan.wargame
            if plan.boot and not wanted:
                raise Drifted(f"slot {self.slot} has no stack and no wargame was asked for it")
            if plan.boot:
                self._create(wanted)
            elif renew and not _deleting(plan.stack) and (
                    plan.failures or plan.stale or not plan.serves(wanted)):
                self._delete(plan.stack_id)
                if plan.stack == pool.CREATE_FAILED:
                    return plan
        self._shape = None
        return self.plan_slot()

    def _create(self, wargame: str) -> None:
        _held.pop(self._key, None)
        servers = self._all(SERVERS, "servers")
        plan, rendered, digest = self._rendered(wargame, self._collector(servers))
        parameters = {**self._chosen(plan), **self._fabric_ids(), **self._lan_group_ids(plan)}
        self.get(self._call(CREATE_STACK), stack_body(plan, rendered, parameters, digest, STACK_TIMEOUT_MINUTES))

    def _lan_group_ids(self, plan: stack_plan.Plan) -> dict[str, str]:
        with _lan_groups_made:
            named = {group["name"]: group["id"] for group in self._all(SECURITY_GROUPS, "security_groups")}
            for name, rules in lan_groups(plan).values():
                if name in named:
                    continue
                named[name] = self.get(self._call(CREATE_GROUP), {"security_group": {"name": name}})[
                    "security_group"]["id"]
                for rule in rules:
                    self.get(self._call(CREATE_RULE), {"security_group_rule": {
                        "security_group_id": named[name], "ethertype": "IPv4", **rule}})
            return {f"group_{lan}": named[name] for lan, (name, _) in lan_groups(plan).items()}

    def _fabric_ids(self) -> dict[str, str]:
        standing_networks, _, _, groups = self._fabric_standing()
        management = fabric.bound(self.declared, standing_networks).get(fabric.MANAGEMENT)
        named = {group["name"]: group["id"] for group in groups}
        missing = [name for name in (fabric.MANAGEMENT_GROUP, fabric.SENDERS_GROUP) if name not in named]
        if management is None or missing:
            raise Drifted(f"the fabric has no {fabric.MANAGEMENT} network or no security group "
                          f"{', '.join(missing) or '-'}; build the fabric first")
        return {"key_name": fabric.KEYPAIR, "control_network": management["id"],
                "control_group": named[fabric.MANAGEMENT_GROUP], "senders_group": named[fabric.SENDERS_GROUP]}

    def _delete(self, stack: str) -> None:
        _held.pop(self._key, None)
        self.get(self._call(DELETE_STACK, name=stack_name(self.slot), stack=stack))
        self._shape = None

    def teardown_slot(self) -> list[tuple[str, str]]:
        stack = self._stacks().get(self.slot)
        if stack is None or _deleting(str(stack.get("stack_status") or "")):
            return []
        self._delete(stack["id"])
        return [("stack", str(stack["id"]))]

    def reset_slot(self) -> list[tuple[str, str]]:
        return [(stack_name(self.slot), ident) for _, ident in self.teardown_slot()]

    def play(self, wargame: str) -> None:
        stack = self._stacks().get(self.slot)
        running = _tag(stack, WARGAME_TAG) if stack else ""
        if running and running != wargame:
            raise RangeUnavailable(f"slot {self.slot} runs {running}, not {wargame}; a session opens on a slot "
                                   f"built for its wargame")

    def configure_slot(self) -> list[tuple[str, tuple[str, ...]]]:
        self._shape = None
        done = []
        for role in SENSOR_ROLES:
            if role not in self.declared.roles:
                continue
            entry = self.declared.hosts[self.declared.host(role)]
            sensor = SensorConfig(name=self.declared.host(role), role=role, rules=entry.rules,
                                  reload=tuple(entry.reload.split()))
            try:
                suricata.seed(self.baseline_rules(role), self.runner(role), sensor)
            except suricata.RuleApplyError as exc:
                raise Drifted(f"slot {self.slot}'s {role} did not load the baseline rules: {exc}")
            done.append((self.declared.host(role), (f"loaded {entry.rules}",)))
        if EDGE_ROLE not in self.declared.roles:
            return done
        held = edge.held_certificate(self.build.range_tls) if self.build.range_tls else None
        if held is None:
            done.append((self.declared.host(EDGE_ROLE), (f"serves its boot placeholder: the platform holds no site "
                                                         f"certificate in {self.build.range_tls or 'no folder'}",)))
            return done
        try:
            handed = edge.certified(self.runner(EDGE_ROLE), held)
        except RangeUnavailable as exc:
            raise Drifted(f"slot {self.slot}'s edge did not take the site certificate: {exc}")
        done.append((self.declared.host(EDGE_ROLE), (f"serves the site certificate {held.fingerprint}"
                                                     + ("" if handed else ", already held"),)))
        return done

    def baseline_rules(self, role: str) -> str:
        return self._definition(self.wargame).target.ids_rules

    def plan_leftovers(self) -> list[tuple[str, str, str]]:
        found = [("stack", str(stack["id"]), f"{stack.get('stack_name')}: a slot beyond the {self.build.slots} the "
                                              f"cloud settings ask for")
                 for number, stack in sorted(self._stacks().items())
                 if self.build.slots and not 1 <= number <= self.build.slots]
        servers = self._all(SERVERS, "servers")
        found += [("server", server["id"], f"{server['name']}: the range host or a VM of the range before it")
                  for server in servers if _metadata(server, OLD_HOST)]
        found += [("server", server["id"], f"{server['name']}: an image builder")
                  for server in servers if BUILDS in (server.get("metadata") or {})]
        standing_networks, subnets, _, groups = self._fabric_standing()
        retired = {network["id"] for network in standing_networks if fabric.retired(network)}
        carried = {network["id"] for network in standing_networks if fabric.segment_of(network) and not fabric.retired(network)}
        platform_port = f"{fabric.KEYPAIR}.{fabric.MANAGEMENT}"
        found += [("port", port["id"], f"{port.get('name') or port['id']}: a port the range host left")
                  for port in self._all(PROJECT_PORTS, "ports")
                  if port.get("network_id") in retired
                  or (port.get("network_id") in carried and _detached(port) and port.get("name") != platform_port)]
        found += [("subnet", subnet["id"], f"{subnet.get('name') or subnet['id']}: on a retired network")
                  for subnet in subnets if subnet["network_id"] in retired]
        found += [("network", network["id"], f"{network['name']}: carried a segment no slot carries")
                  for network in standing_networks if network["id"] in retired]
        found += [("group", group["id"], f"{group['name']}: a security group of an earlier range")
                  for group in groups if group["name"] in fabric.RETIRED_GROUPS]
        found += [("image", image["id"], f"{image.get('name')}: a role image of the VM range")
                  for image in self._own_images() if OLD_BUNDLE in image]
        return found

    def clean_leftovers(self) -> list[tuple[str, str]]:
        found = self.plan_leftovers()
        stacks = [(ident, why.split(":", 1)[0]) for kind, ident, why in found if kind == "stack"]
        for ident, name in stacks:
            self.get(self._call(DELETE_STACK, name=name, stack=ident))
        servers = {ident for kind, ident, _ in found if kind == "server"}
        for ident in sorted(servers):
            self.get(self._call(DELETE_SERVER, server=ident))
        if servers:
            self._until_gone(servers)
        found = self.plan_leftovers()
        order = ("port", "subnet", "network", "group", "image")
        removed = [(kind, ident) for kind in order for each, ident, _ in found if each == kind]
        for kind, ident in removed:
            try:
                self.get(self._call(DELETES[kind], **{kind: ident}))
            except EndpointGone:
                continue
        self._shape = None
        return ([("stack", ident) for ident, _ in stacks] + [("server", ident) for ident in sorted(servers)]
                + removed)

    def _until_gone(self, servers: set[str]) -> None:
        deadline = time.monotonic() + GONE_WAIT
        while servers & {server["id"] for server in self._all(SERVERS, "servers")}:
            if time.monotonic() > deadline:
                raise Drifted(f"Nova did not delete {', '.join(sorted(servers))} within {GONE_WAIT}s")
            time.sleep(GONE_POLL)

    def _own_images(self) -> list[dict]:
        return self._glance(OWN_IMAGES)

    def _glance(self, call: str) -> list[dict]:
        found, marker = [], ""
        for _ in range(PAGE_LIMIT):
            page = self.get(self._call(call) + (f"&marker={quote(marker)}" if marker else ""))
            found += page.get("images") or []
            if not page.get("next") or not page.get("images"):
                return found
            marker = page["images"][-1]["id"]
        raise RangeUnavailable(f"Glance listed more than {PAGE_LIMIT} pages of images")

    def _call(self, call: str, **binding) -> str:
        return call.format(**vars(self.cloud), **binding)

    def _all(self, call: str, key: str, **binding) -> list:
        page = self.get(call.format(**vars(self.cloud), **binding))
        found = list(page.get(key) or [])

        for _ in range(PAGE_LIMIT):
            href = next((
                link["href"] for link in page.get(f"{key}_links") or []
                if link.get("rel") == "next" and link.get("href")
            ), "")
            if not href:
                return found
            page = self.get(f"GET {href}")
            found += list(page.get(key) or [])

        raise RangeUnavailable(
            f"{key} came back in more than {PAGE_LIMIT} pages, each one "
            f"pointing at the next; the cloud is looping or the range is not "
            f"what this platform is for"
        )
