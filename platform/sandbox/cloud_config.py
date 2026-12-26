from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "deploy/openstack"
EXAMPLE = FOLDER / "cloud.example.yaml"
CONFIGURED = FOLDER / "cloud.yaml"
COMPOSE = ROOT / "compose.yaml"
DECLARATION = Path(__file__).resolve().parent / "declaration.yaml"
INSIDE = ("mgmt",)
OPTIONAL_SECTIONS = ("backups",)
IMAGE_ROLES = ("kali", "waf", "infra")
TARGET_ROLE = "target"
ROLES = (*IMAGE_ROLES, TARGET_ROLE)
SLOT_FLAVOR = "dba.small"
SLOT_IMAGE = "cr-{role}-bake1"
BOT_RUNS = 2
BOT_RUNS_MAX = 8
RETIRED = {"network": ("estate", "mtu", "external", "address", "dns", "platform", "allowed"),
           "compute": ("slots", "target_tag", "pool", "base_image"), "flavors": ("range", "platform"),
           "images": ("target",), "platform": ("stack", "repository", "ref")}
RETIRED_SECTIONS = ("keys",)
DOCKER_DEFAULT_POOLS = ("172.17.0.0/16", "172.18.0.0/16", "172.19.0.0/16", "172.20.0.0/14",
                        "172.24.0.0/14", "172.28.0.0/14", "192.168.0.0/16")
DOMAIN = re.compile(r"(?=.{1,240}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*")
CLOUDS = Path("~/.config/openstack/clouds.yaml")
ENTRY = {
    "keystone": ("auth", "auth_url"), "user": ("auth", "username"), "password": ("auth", "password"),
    "user_domain": ("auth", "user_domain_name"), "region": ("region_name",),
}


class Invalid(ValueError):
    pass


@dataclass(frozen=True)
class Identity:
    cloud: str
    file: str
    keystone: str
    user: str
    password: str = field(repr=False)
    user_domain: str
    region: str
    interface: str

    def cli_environment(self) -> dict[str, str]:
        return {"OS_CLOUD": self.cloud, "OS_CLIENT_CONFIG_FILE": self.file}


def entries(path: Path = CLOUDS) -> dict:
    path = Path(path).expanduser()
    if not path.is_file():
        return {}
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as error:
        raise Invalid(f"{path} is not YAML: {error}") from error
    clouds = document.get("clouds") if isinstance(document, dict) else None
    return clouds if isinstance(clouds, dict) else {}


def _setting(entry: dict, path: tuple[str, ...]):
    for key in path:
        entry = entry.get(key) if isinstance(entry, dict) else None
    return entry


def signed_in(name: str, path: Path = CLOUDS) -> Identity:
    path = Path(path).expanduser()
    entry = entries(path).get(name)
    if not isinstance(entry, dict):
        raise Invalid(f"{path} has no entry {name}, so nothing was changed; write it there (README 설치, steps 1 and 2)")
    found = {field_name: _setting(entry, where) for field_name, where in ENTRY.items()}
    missing = [".".join(ENTRY[field_name]) for field_name, value in found.items() if not value]
    if missing:
        raise Invalid(f"{path}: the entry {name} has no {', '.join(missing)}, so nothing was changed")
    keystone = found.pop("keystone").rstrip("/").removesuffix("/v3")
    complaint = _url(keystone)
    if complaint:
        raise Invalid(f"{path}: clouds.{name}.auth.auth_url {complaint}")
    return Identity(cloud=name, file=str(path), keystone=keystone,
                    interface=_setting(entry, ("interface",)) or "public", **found)


@dataclass(frozen=True)
class Cloud:
    cloud: str
    availability_zone: str = ""
    inside: dict[str, str] = field(default_factory=dict)
    flavors: dict[str, str] = field(default_factory=dict)
    images: dict[str, str] = field(default_factory=dict)
    max_ranges: int = 0
    site_domain: str = ""
    public_url: str = ""
    trusted_proxies: tuple[str, ...] = ()
    backups_keep: int = 1
    bot_runs: int = BOT_RUNS
    retired: tuple[str, ...] = ()
    signed_in: Identity | None = None

    def compose_settings(self, publish: str, commit: str) -> dict[str, str]:
        return {
            "CR_PUBLISH": publish, "CR_SYSLOG_PUBLISH": "0.0.0.0", "CR_PUBLIC_URL": self.public_url,
            "CR_TRUSTED_PROXIES": ",".join(self.trusted_proxies), "CR_BOT_RUNS_MAX": str(self.bot_runs),
            "CR_IMAGE_TAG": commit,
        }

    def platform_settings(self, server: str, project: str, address: str) -> dict[str, str]:
        return {
            "DJANGO_ALLOWED_HOSTS": f"localhost,127.0.0.1,[::1],platform,{address}",
            "CR_OPENSTACK_KEYSTONE": self.signed_in.keystone, "CR_OPENSTACK_USER": self.signed_in.user,
            "CR_OPENSTACK_DOMAIN": self.signed_in.user_domain, "CR_OPENSTACK_PROJECT": project,
            "CR_OPENSTACK_REGION": self.signed_in.region, "CR_OPENSTACK_INTERFACE": self.signed_in.interface,
            "CR_OPENSTACK_AVAILABILITY_ZONE": self.availability_zone, "CR_OPENSTACK_SUBNETS": joined(self.inside),
            "CR_OPENSTACK_MAX_RANGES": str(self.max_ranges), "CR_OPENSTACK_SSH_USER": "ubuntu",
            "CR_OPENSTACK_SSH_KEY": "/data/ssh/id_ed25519", "CR_OPENSTACK_IMAGES": joined(self.images),
            "CR_OPENSTACK_FLAVORS": joined(self.flavors), "CR_OPENSTACK_PLATFORM": server,
            "CR_SITE_DOMAIN": self.site_domain,
        }


def joined(pairs: dict) -> str:
    return " ".join(f"{key}={value}" for key, value in pairs.items())


def _url(value) -> str | None:
    if not isinstance(value, str) or not value.startswith(("http://", "https://")):
        return "must be an http:// or https:// URL"
    return None


def _public_url(value) -> str | None:
    if value in ("", None):
        return None
    if _url(value) or "/" in value.split("://", 1)[1].rstrip("/"):
        return "must be the platform's public http:// or https:// address with no path, such as https://range.example.org"
    return None


def _site_domain(value) -> str | None:
    if not isinstance(value, str) or not DOMAIN.fullmatch(value):
        return "must be a domain name in lower case, such as range.example.org"
    return None


def _trusted_proxies(value) -> str | None:
    if value in (None, []):
        return None
    if not isinstance(value, list):
        return "must be a list of the IPv4 addresses or networks of the web servers in front, such as [192.0.2.10]"
    for entry in value:
        try:
            network = ipaddress.ip_network(str(entry), strict=True)
        except ValueError:
            return f"holds {entry!r}, which is not an IPv4 address or network such as 192.0.2.10"
        if network.version != 4:
            return f"holds {entry!r}, which is not an IPv4 address or network"
    return None


def _name(value) -> str | None:
    if not isinstance(value, str) or not NAME.fullmatch(value):
        return "must be a name of letters, digits, '.', '_', ':' or '-'"
    return None


def _optional_name(value) -> str | None:
    return None if value in ("", None) else _name(value)


def _cidr(value) -> str | None:
    try:
        network = ipaddress.ip_network(str(value), strict=True)
    except ValueError:
        return "must be an IPv4 network such as 10.30.0.0/24"
    if network.version != 4 or not network.is_private:
        return "must be a private IPv4 network"
    return None


def _named_per(value, keys: tuple[str, ...], what: str, retired: tuple[str, ...] = ()) -> str | None:
    if not isinstance(value, dict):
        return f"must map {', '.join(keys)} to {what} names"
    extra = [key for key in value if key not in keys and key not in retired]
    if extra:
        return f"names {', '.join(map(str, extra))}, which is none of {', '.join(keys)}"
    wrong = [key for key, name in value.items() if key in keys and _name(name)]
    return f"has {', '.join(map(str, wrong))} not naming a {what}" if wrong else None


def _flavors(value) -> str | None:
    return _named_per(value, ROLES, "flavor", RETIRED["flavors"])


def _images(value) -> str | None:
    return _named_per(value, IMAGE_ROLES, "image", RETIRED["images"])


def _max_ranges(value) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return "must be a whole number of ranges standing at once, or 0 to read it from the project quota"
    return None


def _bot_runs(value) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return "must be a whole number of bot runs played at once, 1 or more"
    if value > BOT_RUNS_MAX:
        return (f"must be at most {BOT_RUNS_MAX}: the bots image has eight bot users (bot0 to bot7), "
                f"and each run at once plays as one of them")
    return None


def _keep(value) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return "must be a whole number of backups, 1 or more: the one just taken is always kept"
    return None


SCHEMA = {
    "network": {"mgmt": (_cidr, True)},
    "compute": {
        "availability_zone": (_optional_name, False), "max_ranges": (_max_ranges, False),
        "flavors": (_flavors, False), "images": (_images, False),
    },
    "platform": {"site_domain": (_site_domain, False), "public_url": (_public_url, False),
                 "trusted_proxies": (_trusted_proxies, False), "bot_runs": (_bot_runs, False)},
    "backups": {"keep": (_keep, False)},
}
SETTINGS = ("cloud", *RETIRED_SECTIONS)


def _complaints(document) -> list[str]:
    if not isinstance(document, dict):
        return ["the file holds no mapping of sections"]
    said = [f"{section}: not a section this file has (expected one of {', '.join(SCHEMA)})"
            for section in document if section not in SCHEMA and section not in SETTINGS]
    if document.get("cloud") in ("", None):
        said.append("cloud: missing, the clouds.yaml entry to sign in with")
    elif _name(document["cloud"]):
        said.append(f"cloud: {_name(document['cloud'])}")
    for section, keys in SCHEMA.items():
        entries = document.get(section)
        if entries is None and section in OPTIONAL_SECTIONS:
            continue
        if not isinstance(entries, dict):
            said.append(f"{section}: missing, or not a mapping")
            continue
        said += [f"{section}.{key}: not a setting this section has (expected one of {', '.join(keys)})"
                 for key in entries if key not in keys and key not in RETIRED.get(section, ())]
        for key, (check, required) in keys.items():
            if key not in entries or entries[key] in ("", None):
                if required:
                    said.append(f"{section}.{key}: missing")
                continue
            complaint = check(entries[key])
            if complaint:
                said.append(f"{section}.{key}: {complaint}")
    return said + _overlaps(document.get("network"))


def _compose_networks(path: Path = COMPOSE) -> dict[str, ipaddress.IPv4Network]:
    if not path.is_file():
        return {}
    networks = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("networks") or {}
    return {
        f"the compose network {name}": ipaddress.ip_network(pool["subnet"])
        for name, entry in networks.items()
        for pool in ((entry or {}).get("ipam") or {}).get("config") or []
        if pool.get("subnet")
    }


def _origins(path: Path = DECLARATION) -> dict[str, ipaddress.IPv4Network]:
    if not path.is_file():
        return {}
    declared = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {
        f"origin {origin['id']}": ipaddress.ip_network(origin["subnet"])
        for segment in declared.get("segments") or []
        for origin in segment.get("origins") or []
    }


def taken() -> dict[str, ipaddress.IPv4Network]:
    return {
        **{f"docker's default address pool {pool}": ipaddress.ip_network(pool)
           for pool in DOCKER_DEFAULT_POOLS},
        **_compose_networks(),
        **_origins(),
    }


def _overlaps(network) -> list[str]:
    if not isinstance(network, dict):
        return []
    named = {key: network.get(key) for key in INSIDE}
    if any(_cidr(value) for value in named.values()):
        return []
    held = {key: ipaddress.ip_network(value) for key, value in named.items()}
    return [
        f"network: {key} {net} overlaps {name} {used}"
        for key, net in held.items() for name, used in taken().items()
        if net.overlaps(used)
    ]


def _retired(document: dict) -> tuple[str, ...]:
    compute = document["compute"]
    held = {**document, "compute.flavors": compute.get("flavors") or {}, "compute.images": compute.get("images") or {}}
    return (*(f"{section}.{key}" for section in held for key in RETIRED.get(section.removeprefix("compute."), ())
              if key in held[section]), *(section for section in RETIRED_SECTIONS if section in document))


def parse(document, source: str = "cloud.yaml") -> Cloud:
    said = _complaints(document)
    if said:
        raise Invalid(f"{source} is not usable:\n  " + "\n  ".join(said))
    network, compute, platform = document["network"], document["compute"], document["platform"]

    def named(section: str) -> dict:
        return {str(role): name for role, name in (compute.get(section) or {}).items() if role not in RETIRED[section]}

    return Cloud(
        cloud=document["cloud"],
        inside={segment: network[segment] for segment in INSIDE},
        availability_zone=compute.get("availability_zone") or "",
        flavors={**{role: SLOT_FLAVOR for role in ROLES}, **named("flavors")},
        images={**{role: SLOT_IMAGE.format(role=role) for role in IMAGE_ROLES}, **named("images")},
        max_ranges=compute.get("max_ranges") or 0,
        site_domain=platform.get("site_domain") or "",
        public_url=str(platform.get("public_url") or "").rstrip("/"),
        trusted_proxies=tuple(str(ipaddress.ip_network(str(entry))) for entry in platform.get("trusted_proxies") or ()),
        backups_keep=(document.get("backups") or {}).get("keep") or 1,
        bot_runs=platform.get("bot_runs") or BOT_RUNS,
        retired=_retired(document),
    )


def read(path: Path = CONFIGURED) -> Cloud:
    path = Path(path)
    if not path.is_file():
        raise Invalid(f"{path} does not exist; cp {EXAMPLE} {path} makes it")
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise Invalid(f"{path} is not YAML: {error}") from error
    return parse(document, str(path))
