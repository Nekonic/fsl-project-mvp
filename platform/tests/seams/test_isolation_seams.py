import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
SCANNED_ROOTS = ("platform", "front/src", "bots", "test", "bin")
SCANNED_SUFFIXES = {".py", ".sh", ".conf", ".yaml", ".html", ".ts", ".tsx", ".js", ".md", ".json", ""}
SKIPPED_FOLDERS = ("platform/tests", "platform/testing")
NOT_SCANNED = re.compile(
    "".join(f"^{re.escape(folder)}/|" for folder in SKIPPED_FOLDERS) + r"^front/src/api/schema\.d\.ts$"
    r"|(?:^|/)(?:\.[^/]+|__pycache__|node_modules)/|\.sqlite3$")

ELASTICSEARCH = "Elasticsearch"
SURICATA = "the Suricata process"
CAPTURE = "packet capture"
CRS = "the CRS and ModSecurity configuration and the nginx reload"
KIBANA = "the Kibana API"
INDEX_PATTERNS = "the log index patterns"
BOX = "the attacker box"
CUSTOMERS = "the customers' box"
NODE_NAMES = "the range's node names"
JUMP = "the platform jump host and the box accounts' keys"
EDGE = "the infra router's nftables sets and its site certificate"
OPENSTACK = "the OpenStack API"
GROUND_TRUTH = "the target's ground truth"
VPN = "WireGuard"
NOTICES = "the boxes' notice line"

SEAMS = {
    ELASTICSEARCH: (
        {"platform/telemetry/elastic.py"},
        r"/_search\b|\"_search\?|_delete_by_query\b|/_bulk\b|/_ingest/|/_pit\b|(?<!saved_query)/_count\b|/_nodes\b"
        r"|/_ilm/|/_index_template/|/_data_stream\b|^\s*(?:import|from) elasticsearch"),
    SURICATA: (
        {"platform/sandbox/suricata.py"},
        r'"suricata", "-T"|suricata -T -[cS]\b|suricatasc|reload-rules|"return":"OK"|af-packet'),
    CAPTURE: (
        {"platform/sandbox/suricata.py"},
        r"\btcpdump\b|\bdumpcap\b|\btshark\b"),
    CRS: (
        {"platform/sandbox/crs.py"},
        r"nginx -s reload|REQUEST-9\d\d|modsecurity\.conf|SecRule(?!Engine\b)|/etc/nginx/modsecurity|audit\.log"),
    KIBANA: (
        {"platform/sandbox/kibana.py"},
        r"/api/saved_objects|kbn-xsrf|/api/spaces|/api/data_views|/api/index_patterns|/kibana/(?:api|internal)\b"
        r"|discover:docExplorer\w*Closed|data\.noDataPopover"),
    INDEX_PATTERNS: (
        {"platform/sandbox/kibana.py"},
        r"\blogs-(?:\{slot\}-)?\*|\bfilebeat-\*|\bsuricata-\*|\bindex_pattern\b|\bindex_patterns\b(?!\"\s*:)"),
    BOX: (
        {"platform/sandbox/attacker.py"},
        r"/usr/local/sbin/set-(?:origin|peer)|ORIGIN-SNAT|\bEXECVE\b|command-heartbeat"),
    CUSTOMERS: (
        {"platform/sandbox/customers.py"},
        r"cr-customers\.service|/var/lib/cr-users|--reuid=|setpriv\b"),
    NODE_NAMES: (
        set(),
        r"\bcr-(?:kali|waf|infra|target)\b"),
    JUMP: (
        {"platform/sandbox/jump.py"},
        r"\bauthorized_keys\b|cr-session-"),
    EDGE: (
        {"platform/sandbox/edge.py"},
        r'\["nft"|\bnft (?:add|delete|flush|list|-f|-j)\b|\bconntrack\b|\bedge-certificate\b|/etc/nginx/edge-tls\b'),
    OPENSTACK: (
        {"platform/sandbox/openstack.py"},
        r"/v2\.0/|/servers/detail|/v3/auth/tokens|os-keypairs|\{heat\}/stacks"),
    VPN: (
        {"platform/sandbox/vpn.py"},
        r"\bAllowedIPs\b|\bPersistentKeepalive\b|\bwg (?:genkey|pubkey|set|show)\b"
        r"|\bwireguard\b"),
    NOTICES: (
        {"platform/sandbox/notices.py"},
        r"\bcr_notice\b"),
    GROUND_TRUTH: (
        {"platform/scoring/loot.py", "platform/scoring/effect.py"},
        r"binlog|\bwp_(?:usermeta|options|posts)\b|\bMYSQL_PWD\b|/opt/range\b"),
}

EXCEPTIONS = {
    "platform/cr/config.py": {CRS, NODE_NAMES, INDEX_PATTERNS},
    "platform/nginx.conf": {KIBANA},
    "platform/entrypoint.sh": {NODE_NAMES, JUMP},
    "front/src/panes/Kibana.tsx": {KIBANA},
    "test/plays.py": {CRS},
    "test/shared_rounds.py": {GROUND_TRUTH},
    "test/test_event_time.py": {ELASTICSEARCH, INDEX_PATTERNS},
    "test/test_geoip_durable.py": {ELASTICSEARCH},
    "test/test_origin_placement.py": {ELASTICSEARCH},
    "test/test_waf_geolocation.py": {ELASTICSEARCH},
}
OUTSIDE_THE_SCAN = {"deploy/range/topology.yaml": {SURICATA, CRS}, "deploy/roles/infra/edge.nft": {EDGE}}
CRS_IN_CODE = re.compile(r"\bSecRuleEngine\b")
TABLE_ROWS = {
    ELASTICSEARCH: "Elasticsearch",
    SURICATA: "Suricata",
    CAPTURE: "패킷 캡처",
    CRS: "CRS/ModSecurity",
    KIBANA: "Kibana API",
    INDEX_PATTERNS: "로그 인덱스 패턴",
    BOX: "공격 박스",
    CUSTOMERS: "고객 박스",
    NODE_NAMES: "range 노드 이름",
    JUMP: "플랫폼 점프 호스트",
    EDGE: "infra 라우터",
    OPENSTACK: "OpenStack API",
    GROUND_TRUTH: "대상의 정답 데이터",
    VPN: "WireGuard",
    NOTICES: "박스 알림 줄",
}
SEAM_SECTION = re.compile(r"^## 격리 경계\n(.*?)(?=^## )", re.M | re.S)
NAMED_FILE = re.compile(r"`([\w<>./-]+\.(?:py|sh|conf|yaml|nft|tsx|ts|js|html))`")
TOP_LEVELS = ("platform/", "front/", "bots/", "test/", "bin/", "deploy/", "apps/", "wargames/", "docs/")


def scanned() -> dict[str, str]:
    paths = {str(path.relative_to(REPO)): path for root in SCANNED_ROOTS for path in (REPO / root).rglob("*")}
    return {name: path.read_text(errors="ignore") for name, path in sorted(paths.items())
            if path.suffix in SCANNED_SUFFIXES and not NOT_SCANNED.search(name) and path.is_file()}


def known(name: str, text: str) -> set[str]:
    found = {seam for seam, (_, pattern) in SEAMS.items() if re.search(pattern, text, re.M)}
    return found | ({CRS} if not name.endswith(".md") and CRS_IN_CODE.search(text) else set())


def allowed(seam: str) -> set[str]:
    return {name for name, seams in EXCEPTIONS.items() if seam in seams}


def files_in(cell: str) -> set[str]:
    named = {found if found.startswith(TOP_LEVELS) else f"platform/{found}" for found in NAMED_FILE.findall(cell)}
    return {name for name in named if not name.startswith("docs/")}


def test_each_outside_system_is_known_by_its_own_file_and_the_listed_exceptions_alone():
    files = scanned()
    found = {(seam, name) for name, text in files.items() for seam in known(name, text)}
    held = {(seam, name) for seam, (owned, _) in SEAMS.items() for name in owned | allowed(seam)}

    assert found - held == set(), "the 격리 경계 table of docs/ARCHITECTURE.md is a closed list"
    assert held - found == set(), "an owner or an exception the pattern no longer finds guards nothing"
    assert {"bots/prompts/attacker.md", "bin/verify"} <= set(files), "the scan reaches the clients that hold no seam"


def test_the_architecture_table_gives_each_seam_one_row_with_its_owners_and_exactly_its_exceptions():
    rows = [[cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip("| "))]
            for line in SEAM_SECTION.search((REPO / "docs/ARCHITECTURE.md").read_text())[1].splitlines()
            if line.startswith("|")]
    owners = set().union(*(owned for owned, _ in SEAMS.values()))
    outside = {seam: {name for name, seams in OUTSIDE_THE_SCAN.items() if seam in seams} for seam in SEAMS}
    given = {}
    for seam, head in TABLE_ROWS.items():
        [(_, owned, exceptions)] = [row for row in rows if row[0].startswith(head)]
        given[seam] = (SEAMS[seam][0] - files_in(owned), files_in(exceptions) - owners)

    assert given == {seam: (set(), allowed(seam) | outside[seam]) for seam in SEAMS}
    assert [name for name in OUTSIDE_THE_SCAN if not (REPO / name).is_file()] == []


@pytest.mark.parametrize("name, text, seams", [
    ("platform/sandbox/other.py", 'f"suricata -T -c {settings} -S {rules}"', {SURICATA}),
    ("platform/sandbox/other.py", '["suricata", "-T"]', {SURICATA}),
    ("platform/training/defence/mistakes.py", 'return "SecRuleEngine On" in files', {CRS}),
    ("bots/prompts/defender.md", "To refuse requests, set `SecRuleEngine On` and reload.", set()),
    ("bots/prompts/attacker.md", "The defender may write `SecRuleRemoveById 942100`.", {CRS}),
    ("test/other.py", '["timeout", "120", "/opt/range/check"]', {GROUND_TRUTH}),
    ("test/other.py", '"/opt/ranger/check"', set()),
])
def test_a_file_that_names_an_outside_system_is_found(name, text, seams):
    assert known(name, text) == seams
