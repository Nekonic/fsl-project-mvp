import re
from pathlib import Path

import pytest

from sandbox import declaration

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
CODE_ONLY = {CRS: r"\bSecRuleEngine\b"}
PROSE = ".md"
OUTSIDE_THE_SCAN = {"deploy/range/topology.yaml", "deploy/roles/infra/edge.nft"}
TABLE_ROWS = {
    ELASTICSEARCH: r"^Elasticsearch",
    SURICATA: r"^Suricata",
    CAPTURE: r"^패킷 캡처",
    CRS: r"^CRS/ModSecurity",
    KIBANA: r"^Kibana API",
    INDEX_PATTERNS: r"^로그 인덱스 패턴",
    BOX: r"^공격 박스",
    CUSTOMERS: r"^고객 박스",
    NODE_NAMES: r"^range 노드 이름",
    JUMP: r"^플랫폼 점프 호스트",
    EDGE: r"^infra 라우터",
    OPENSTACK: r"^OpenStack API",
    GROUND_TRUTH: r"^대상의 정답 데이터",
    VPN: r"^WireGuard",
    NOTICES: r"^박스 알림 줄",
}
NOT_WRITTEN_YET: set[str] = set()

ARCHITECTURE = REPO / "docs/ARCHITECTURE.md"
SEAM_SECTION = re.compile(r"^## 격리 경계\n(.*?)(?=^## )", re.M | re.S)
TABLE_CELL = re.compile(r"(?<!\\)\|")
NAMED_FILE = re.compile(r"`([\w<>./-]+\.(?:py|sh|conf|yaml|nft|tsx|ts|js|html))`")
TOP_LEVELS = ("platform/", "front/", "bots/", "test/", "bin/", "deploy/", "apps/", "wargames/", "docs/")


def is_scanned(name: str, path: Path) -> bool:
    return path.is_file() and path.suffix in SCANNED_SUFFIXES and not NOT_SCANNED.search(name)


def scanned() -> dict[str, str]:
    files = {}
    for root in SCANNED_ROOTS:
        for path in sorted((REPO / root).rglob("*")):
            name = str(path.relative_to(REPO))
            if is_scanned(name, path):
                files[name] = path.read_text(errors="ignore")
    return files


def knowing(files: dict[str, str], seam: str) -> set[str]:
    pattern = SEAMS[seam][1]
    in_code = CODE_ONLY.get(seam)
    return {name for name, text in files.items() if re.search(pattern, text, re.M)
            or (in_code is not None and not name.endswith(PROSE) and re.search(in_code, text, re.M))}


def owners() -> set[str]:
    return {owner for owned, _ in SEAMS.values() for owner in owned}


def repo_path(named: str) -> str:
    return named if named.startswith(TOP_LEVELS) else f"platform/{named}"


def seam_table(text: str) -> list[tuple[str, str, str]]:
    section = SEAM_SECTION.search(text)
    assert section, "docs/ARCHITECTURE.md has no '## 격리 경계' section to hold the list against"
    rows = []
    for line in section.group(1).splitlines():
        if not line.startswith("|") or set(line) <= set("|-: "):
            continue
        cells = [cell.strip() for cell in TABLE_CELL.split(line.strip().strip("|"))]
        if len(cells) == 3 and cells[0] != "대상":
            rows.append((cells[0], cells[1], cells[2]))
    return rows


def files_in(cell: str) -> set[str]:
    return {repo_path(found) for found in NAMED_FILE.findall(cell)}


def seams_by_row(rows: list[tuple[str, str, str]]) -> dict[str, list[tuple[str, str, str]]]:
    return {seam: [row for row in rows if re.search(pattern, row[0])] for seam, pattern in TABLE_ROWS.items()}


def named_in_the_table(rows: list[tuple[str, str, str]]) -> set[str]:
    named = {name for _, _, exceptions in rows for name in files_in(exceptions)}
    return {name for name in named if not name.startswith("docs/")} - owners()


def exceptions_by_file(rows: list[tuple[str, str, str]]) -> dict[str, set[str]]:
    named: dict[str, set[str]] = {}
    for seam, found in seams_by_row(rows).items():
        for _, _, exceptions in found:
            for name in files_in(exceptions):
                named.setdefault(name, set()).add(seam)
    return named


@pytest.fixture(scope="module")
def table():
    return seam_table(ARCHITECTURE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def files():
    return scanned()


@pytest.fixture(scope="module")
def known(files):
    return {seam: frozenset(knowing(files, seam)) for seam in SEAMS}


@pytest.mark.parametrize("seam", sorted(SEAMS))
def test_only_the_seam_s_own_files_and_the_listed_exceptions_know_it(known, seam):
    owned, _ = SEAMS[seam]
    allowed = {name for name, seams in EXCEPTIONS.items() if seam in seams}
    found = known[seam]

    assert found <= owned | allowed, (
        f"{sorted(found - owned - allowed)} know {seam}; the 격리 경계 table of docs/ARCHITECTURE.md keeps that to "
        f"{sorted(owned)} and the exceptions it lists, {sorted(allowed)}")
    assert owned <= found, f"the pattern for {seam} no longer finds {sorted(owned - found)}, so it guards nothing"


def test_every_exception_still_knows_exactly_what_it_is_allowed_to(files, known):
    stale = {name: sorted(seams - {seam for seam in SEAMS if name in known[seam]})
             for name, seams in EXCEPTIONS.items() if name in files}

    assert {name: gone for name, gone in stale.items() if gone} == {}


def test_every_listed_exception_exists_or_is_named_as_not_written_yet():
    present = {name for name in EXCEPTIONS if (REPO / name).is_file()}

    assert set(EXCEPTIONS) - present == NOT_WRITTEN_YET
    assert all(is_scanned(name, REPO / name) for name in present)
    assert (REPO / "deploy/roles/infra/edge.nft").is_file()
    assert (REPO / "deploy/range/topology.yaml").is_file()
    assert not list(REPO.glob("wargames/*/topology.yaml"))


def test_every_folder_the_scan_skips_is_there():
    assert [folder for folder in SKIPPED_FOLDERS if not (REPO / folder).is_dir()] == []


def test_the_exception_list_is_the_one_the_architecture_table_gives(table):
    assert named_in_the_table(table) == set(EXCEPTIONS) | OUTSIDE_THE_SCAN


def test_every_seam_has_exactly_one_row_in_the_architecture_table_naming_its_owners(table):
    assert set(TABLE_ROWS) == set(SEAMS)
    found = seams_by_row(table)

    assert {seam: len(rows) for seam, rows in found.items() if len(rows) != 1} == {}
    assert {seam: sorted(SEAMS[seam][0] - files_in(rows[0][1])) for seam, rows in found.items()
            if SEAMS[seam][0] - files_in(rows[0][1])} == {}


def test_the_architecture_table_names_each_exception_on_exactly_the_seams_it_is_allowed_to_know(table):
    named = exceptions_by_file(table)

    assert {name: (sorted(named.get(name, set())), sorted(seams)) for name, seams in EXCEPTIONS.items()
            if named.get(name, set()) != seams} == {}


def test_the_table_check_fails_on_an_exception_added_or_dropped_in_the_document():
    text = ARCHITECTURE.read_text(encoding="utf-8")
    added = text.replace("`test/shared_rounds.py` |", "`test/shared_rounds.py`, `bots/ghost.py` |")
    dropped = text.replace("`test/plays.py`가", "acceptance 드라이버가")

    assert added != text and dropped != text
    assert named_in_the_table(seam_table(added)) != set(EXCEPTIONS) | OUTSIDE_THE_SCAN
    assert exceptions_by_file(seam_table(dropped)).get("test/plays.py") is None


def test_the_suricata_pattern_finds_a_config_test_in_a_shell_string_as_well_as_in_an_argv_list():
    pattern = SEAMS[SURICATA][1]

    assert re.search(pattern, 'f"suricata -T -c {settings} -S {rules}"') and re.search(pattern, '["suricata", "-T"]')


def test_code_outside_the_crs_seam_may_not_read_the_engine_mode_while_a_prompt_may_name_it():
    planted = {
        "platform/training/defence/mistakes.py":
            'def blocking(files):\n    return "SecRuleEngine On" in files.get("crs-setup.conf", "")\n',
        "bots/prompts/defender.md": "To make CRS refuse requests, set `SecRuleEngine On` and reload.\n",
        "bots/prompts/attacker.md": "The defender may write `SecRuleRemoveById 942100`.\n",
    }

    assert knowing(planted, CRS) == {"platform/training/defence/mistakes.py", "bots/prompts/attacker.md"}, (
        "review of wave 4: SecRule(?!Engine) let product code read the engine mode outside sandbox/crs.py")


def test_the_ground_truth_pattern_finds_the_judge_files_by_their_folder():
    pattern = SEAMS[GROUND_TRUTH][1]

    assert re.search(pattern, 'JUDGES = "/opt/range"') and re.search(pattern, '["timeout", "120", "/opt/range/check"]')
    assert not re.search(pattern, '"/opt/ranger/check"')


def test_the_scan_reaches_every_client_and_skips_the_generated_types(files):
    reached = {name.split("/", 1)[0] if not name.startswith("front/") else "front/src" for name in files}

    assert {"platform", "bots", "test", "bin"} <= reached
    assert {f"platform/{unit}" for unit in ("users", "sandbox", "telemetry", "training", "scoring")} <= {
        "/".join(name.split("/")[:2]) for name in files}
    assert {"bots/prompts/attacker.md", "bots/prompts/defender.md", "bots/README.md"} <= set(files)
    assert "front/src/api/schema.d.ts" not in files


def test_every_sensor_names_the_rule_file_and_the_reload_rules_suricata_py_is_handed():
    shape = declaration.read()
    sensing = [shape.roles[role] for role in ("sensor", *shape.watches) if role in shape.roles]

    assert sensing and not [host for host in sensing if not (shape.hosts[host].rules and shape.hosts[host].reload)]
