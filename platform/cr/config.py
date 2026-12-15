from __future__ import annotations

import os
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from django.conf import settings

SOURCE = Path(__file__).resolve().parents[2]
RANGE_TEMPLATE = "deploy/range/topology.yaml"
SITE_PORTS = (80, 443, 3000, 5000, 8000, 8080, 8443)
SITE_PORT = 80
HTTPS_SITE_PORTS = (443, 8443)
DECLARATION = "platform/sandbox/declaration.yaml"
DECLARATION_BESIDE_THE_CODE = Path(__file__).resolve().parents[1] / "sandbox" / "declaration.yaml"
SURICATA_RULES = "/var/lib/suricata/rules/local.rules"
SURICATA_IMAGE = "jasonish/suricata@sha256:7ca2546f7f2735f621b981b6a5ec84fb962984636f7629a1a2fa6a324d4b6840"
CRS_TREE = "/etc/nginx/modsecurity"
NGINX_SITES = "/etc/nginx/defence"
WAF_FILES = (
    f"{CRS_TREE}/crs/crs-setup.conf",
    f"{CRS_TREE}/crs/rules/REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf",
    f"{CRS_TREE}/crs/rules/RESPONSE-999-EXCLUSION-RULES-AFTER-CRS.conf",
    f"{NGINX_SITES}/http.conf",
    f"{NGINX_SITES}/server.conf",
)
NGINX_RELOAD = "nginx -t 2>&1 && nginx -s reload 2>&1"
NGINX_PID = "/tmp/nginx.pid"
RELOAD_SNAPSHOTS = "/var/lib/cr-reloaded"
SUBSTRATE = "sandbox.openstack.connect"
SIGN_UP_FROM = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")
SIGN_UP_FROM_ANYWHERE = ("0.0.0.0/0", "::/0")
SITE_DOMAIN = "range.fsl.aps.or.kr"
WARGAME_ID = re.compile(r"w([1-9]|[1-4][0-9]|50)")
CHECK_RANGE = re.compile(r"(?P<wargame>w[0-9]+)\.check(?P<number>[0-9]+)")
UNNUMBERED = 1 << 16
TRY_RANGE_IDLE_SECONDS = 900


def site_domain(environ: Mapping[str, str] = os.environ) -> str:
    return environ.get("CR_SITE_DOMAIN", "").strip().strip(".") or SITE_DOMAIN


def site_port(declared) -> int:
    if declared is None:
        return SITE_PORT
    if isinstance(declared, bool) or not isinstance(declared, int):
        raise ValueError(f"port {declared!r} is no port number")
    if declared not in SITE_PORTS:
        raise ValueError(f"port {declared} is none of {list(SITE_PORTS)}")
    return declared


def site_scheme(port: int) -> str:
    return "https" if port in HTTPS_SITE_PORTS else "http"


def check_range(wargame: str, number: int) -> str:
    return f"{wargame}.check{number}"


def site_wargame(range_wargame: str) -> str:
    found = CHECK_RANGE.fullmatch(range_wargame)
    return found["wargame"] if found else range_wargame


def site_name(wargame: str, domain: str = "") -> str:
    return f"{site_wargame(wargame)}.{domain or site_domain()}"


def numbered(wargame: str) -> tuple[int, str]:
    return (int(wargame[1:]) if WARGAME_ID.fullmatch(wargame) else UNNUMBERED, wargame)


def in_number_order(wargames) -> list[str]:
    return sorted(wargames, key=numbered)


@dataclass(frozen=True)
class ElasticConfig:
    url: str = "http://elasticsearch:9200"
    slot_index: str = "logs-{slot}-*"
    command_index: str = "commands-{slot}"
    edge_index: str = "logs-edge-{slot}"
    pipeline_file: str = str(SOURCE / "deploy/elastic/ingest-pipeline.json")
    pipeline: str = "geoip"
    lifecycle: str = "logs-retention"
    retention_days: int = 30
    rollover_after: str = "7d"
    command_template: str = "commands"
    retained: tuple[str, ...] = ("logs-*", "commands-*")

    def index_of(self, slot: int) -> str:
        return self.slot_index.format(slot=slot)

    def commands_of(self, slot: int) -> str:
        return self.command_index.format(slot=slot)

    def edge_of(self, slot: int) -> str:
        return self.edge_index.format(slot=slot)


@dataclass(frozen=True)
class SensorConfig:
    name: str
    role: str = "sensor"
    rules: str = SURICATA_RULES
    reload: tuple[str, ...] = ()
    image: str = SURICATA_IMAGE
    settings_file: str = "/etc/suricata/suricata.yaml"
    live_logs: str = "/var/log/suricata"
    scratch: str = "/var/lib/cr-ruletest"
    interface: str = "dmz"
    snapshot: str = f"{RELOAD_SNAPSHOTS}/ids"


@dataclass(frozen=True)
class WafConfig:
    role: str = "waf"
    files: tuple[str, ...] = WAF_FILES
    reload: str = NGINX_RELOAD
    pid: str = NGINX_PID
    tree: str = CRS_TREE
    sites: str = NGINX_SITES
    served: str = "/etc/nginx/conf.d/sites.conf"
    wrapper: str = "/usr/local/sbin/nginx"
    scratch: str = "/var/lib/cr-crstest"
    probe_template: str = "/usr/local/share/cr/probe.conf"
    probe_upstream: str = "/usr/local/share/cr/probe-upstream.py"
    first_port: int = 18000
    snapshot: str = f"{RELOAD_SNAPSHOTS}/waf"
    passed: str = f"{RELOAD_SNAPSHOTS}/waf.passed"
    asked: str = f"{RELOAD_SNAPSHOTS}/waf.request"
    answers: str = f"{RELOAD_SNAPSHOTS}/waf.answer"


RANGE_TLS = "/data/range-tls"


@dataclass(frozen=True)
class EdgeConfig:
    role: str = "edge"
    family: str = "ip"
    table: str = "edge"
    pool: str = "pool"
    spent: str = "spent"
    certificates: str = RANGE_TLS


@dataclass(frozen=True)
class BoxConfig:
    attacker: str = "cr-kali"
    proxy: str = "cr-kali"
    customers: str = "cr-customers"
    way_in: str = "cr-edge"
    default_origin: str = ""
    tool_image: str = "cr-kali"


@dataclass(frozen=True)
class JumpConfig:
    directory: str = str(SOURCE / "platform/jump")
    port: int = 2222
    host: str = ""


@dataclass(frozen=True)
class VpnConfig:
    directory: str = str(SOURCE / "platform/vpn")
    first_port: int = 51820
    last_port: int = 51919
    network: str = "10.99.0.0/16"
    host: str = ""


@dataclass(frozen=True)
class KibanaConfig:
    url: str = ""
    objects: str = str(SOURCE / "deploy/kibana/objects.ndjson")

    @property
    def base(self) -> str:
        return self.url or "http://kibana:5601/kibana"


@dataclass(frozen=True)
class OpenStackConfig:
    keystone: str = ""
    user: str = ""
    password: str = field(default="", repr=False)
    project: str = ""
    ssh_user: str = ""
    ssh_key: str = ""
    region: str = ""
    interface: str = ""
    domain: str = ""
    source: str = str(SOURCE)
    flavor: str = "dba.small"
    availability_zone: str = ""
    subnets: str = ""
    platform: str = ""
    pool: str = ""
    max_ranges: str = ""
    images: str = ""
    flavors: str = ""
    site_domain: str = SITE_DOMAIN
    range_tls: str = RANGE_TLS


@dataclass(frozen=True)
class SlotBuildConfig:
    directory: str = str(SOURCE / "platform/slot-builds")


@dataclass(frozen=True)
class RangeConfig:
    substrate: str = SUBSTRATE
    source: str = str(SOURCE)
    declaration: str = str(DECLARATION_BESIDE_THE_CODE)
    openstack: OpenStackConfig = OpenStackConfig()


@dataclass(frozen=True)
class Config:
    range: RangeConfig = RangeConfig()
    elastic: ElasticConfig = ElasticConfig()
    sensors: tuple[SensorConfig, ...] = ()
    waf: WafConfig = WafConfig()
    edge: EdgeConfig = EdgeConfig()
    box: BoxConfig = BoxConfig()
    jump: JumpConfig = JumpConfig()
    vpn: VpnConfig = VpnConfig()
    kibana: KibanaConfig = KibanaConfig()
    slot_builds: SlotBuildConfig = SlotBuildConfig()


OPENSTACK_VARIABLES = {
    "keystone": "CR_OPENSTACK_KEYSTONE",
    "user": "CR_OPENSTACK_USER",
    "domain": "CR_OPENSTACK_DOMAIN",
    "project": "CR_OPENSTACK_PROJECT",
    "ssh_user": "CR_OPENSTACK_SSH_USER",
    "ssh_key": "CR_OPENSTACK_SSH_KEY",
    "region": "CR_OPENSTACK_REGION",
    "interface": "CR_OPENSTACK_INTERFACE",
    "availability_zone": "CR_OPENSTACK_AVAILABILITY_ZONE",
    "subnets": "CR_OPENSTACK_SUBNETS",
    "platform": "CR_OPENSTACK_PLATFORM",
    "pool": "CR_OPENSTACK_POOL",
    "max_ranges": "CR_OPENSTACK_MAX_RANGES",
    "images": "CR_OPENSTACK_IMAGES",
    "flavors": "CR_OPENSTACK_FLAVORS",
}


def devices(source: Path) -> tuple[dict[str, dict], dict[str, str]]:
    found: dict[str, dict] = {}
    watches: dict[str, str] = {}
    template = Path(source) / RANGE_TEMPLATE
    if not template.is_file():
        return found, watches
    document = yaml.safe_load(template.read_text()) or {}
    for name, entry in (document.get("devices") or {}).items():
        found.setdefault(name, dict(entry or {}))
    watches.update(document.get("watches") or {})
    return found, watches


def filling(found: Mapping[str, dict], role: str) -> tuple[str, dict]:
    return next(((name, entry) for name, entry in sorted(found.items()) if role in (entry.get("roles") or ())),
                ("", {}))


def sensors(found: Mapping[str, dict], watches: Mapping[str, str]) -> tuple[SensorConfig, ...]:
    listed = []
    for role in sorted(watches):
        name, entry = filling(found, role)
        if not name:
            continue
        listed.append(SensorConfig(name=name, role=role, rules=entry.get("rules") or SURICATA_RULES,
                                   reload=tuple(str(entry.get("reload") or "").split())))
    return tuple(listed)


def waf(found: Mapping[str, dict]) -> WafConfig:
    _, entry = filling(found, "waf")
    return WafConfig(files=tuple(entry.get("files") or WAF_FILES), reload=entry.get("reload") or NGINX_RELOAD,
                     pid=entry.get("pid") or NGINX_PID)


def kept_secret(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def build(environ: Mapping[str, str] = os.environ, source: Path | str | None = None) -> Config:
    root = Path(source or environ.get("CR_SOURCE") or SOURCE)
    found, watches = devices(root)
    declaration = root / DECLARATION if (root / DECLARATION).is_file() else DECLARATION_BESIDE_THE_CODE
    declared = yaml.safe_load(declaration.read_text()) if declaration.is_file() else {}
    attacker, _ = filling(found, "attacker")
    proxy, _ = filling(found, "proxy")
    customers, _ = filling(found, "customers")
    way_in = filling(found, "edge")[0] or filling(found, "waf")[0]
    password = kept_secret(environ.get("CR_OPENSTACK_PASSWORD_FILE") or "/run/secrets/openstack_password")
    range_tls = environ.get("CR_RANGE_TLS_DIR") or RANGE_TLS
    openstack = OpenStackConfig(source=str(root), password=password, site_domain=site_domain(environ),
                                range_tls=range_tls,
                                **{name: environ.get(variable, "") for name, variable in OPENSTACK_VARIABLES.items()})
    return Config(
        range=RangeConfig(substrate=SUBSTRATE, source=str(root),
                          declaration=str(declaration), openstack=openstack),
        elastic=ElasticConfig(url=environ.get("ELASTIC_URL") or ElasticConfig.url,
                              pipeline_file=str(root / "deploy/elastic/ingest-pipeline.json")),
        sensors=sensors(found, watches),
        waf=waf(found),
        edge=EdgeConfig(certificates=range_tls),
        box=BoxConfig(attacker=attacker or BoxConfig.attacker, proxy=proxy or attacker or BoxConfig.proxy,
                      customers=customers or BoxConfig.customers, way_in=way_in or BoxConfig.way_in,
                      default_origin=str((declared or {}).get("default_origin") or ""),
                      tool_image=environ.get("CR_TOOL_IMAGE") or attacker or BoxConfig.tool_image),
        jump=JumpConfig(directory=environ.get("CR_JUMP_DIR") or JumpConfig.directory,
                        port=int(environ.get("CR_JUMP_PORT") or JumpConfig.port),
                        host=environ.get("CR_JUMP_HOST", "")),
        vpn=VpnConfig(directory=environ.get("CR_VPN_DIR") or VpnConfig.directory, host=environ.get("CR_JUMP_HOST", "")),
        kibana=KibanaConfig(url=environ.get("KIBANA_URL", ""), objects=str(root / "deploy/kibana/objects.ndjson")),
        slot_builds=SlotBuildConfig(directory=environ.get("CR_SLOT_BUILD_DIR") or environ.get("CR_REFILL_DIR")
                                    or SlotBuildConfig.directory),
    )


@dataclass(frozen=True)
class TurnstileConfig:
    site_key: str = ""
    secret: str = ""

    @property
    def on(self) -> bool:
        return bool(self.site_key and self.secret)


def turnstile(environ: Mapping[str, str] = os.environ) -> TurnstileConfig:
    return TurnstileConfig(site_key=environ.get("CR_TURNSTILE_SITE_KEY", "").strip(),
                           secret=environ.get("CR_TURNSTILE_SECRET", "").strip())


def sign_up_from(environ: Mapping[str, str] = os.environ) -> tuple[str, ...]:
    given = [network.strip() for network in environ.get("CR_SIGNUP_FROM", "").split(",") if network.strip()]
    if given:
        return tuple(given)
    return SIGN_UP_FROM_ANYWHERE if turnstile(environ).on else SIGN_UP_FROM


def stamps(paths) -> tuple:
    found = []
    for path in paths:
        try:
            held = os.stat(path)
        except OSError:
            found.append((str(path), None))
            continue
        found.append((str(path), held.st_mtime_ns, held.st_size))
    return tuple(found)


def read_from(root: Path, environ: Mapping[str, str]) -> tuple:
    return (root / RANGE_TEMPLATE, root / DECLARATION, DECLARATION_BESIDE_THE_CODE,
            Path(environ.get("CR_OPENSTACK_PASSWORD_FILE") or "/run/secrets/openstack_password"))


built: dict[tuple, Config] = {}
building = threading.Lock()


def configured() -> Config:
    root = Path(settings.CR_SOURCE)
    environ = dict(os.environ)
    key = (str(root), tuple(sorted(environ.items())), stamps(read_from(root, environ)))
    with building:
        held = built.get(key)
    if held is not None:
        return held
    made = build(environ, source=root)
    with building:
        built.clear()
        built[key] = made
    return made
