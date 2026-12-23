from __future__ import annotations

import base64
import binascii
import hashlib
import ipaddress
import json
import re
import shlex
import time
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath

from cr.config import WafConfig
from cr.errors import EngineRefused, FieldError, Unavailable

PERMIT = 'umask 077; mkdir -p "$(dirname "$1")"; printf "%s\\n" "$2" >> "$1"'
FORGET = 'umask 077; mkdir -p "$(dirname "$1")"; : > "$1"'
LISTED = 'grep -qxF "$2" "$1"'
ASKED = 'cat "$1" 2>/dev/null; true'
ANSWER_FLOOR = '[ -p "$1" ] && timeout "$2" dd of="$1" conv=nocreat status=none'
FLOOR_WRITE_SECONDS = 10
ASKED_SHA = re.compile(r"[0-9a-f]{64}")
REMOVED = 'rm -f "$@"'
REVOKE = ('[ -f "$1" ] || exit 0; umask 077; { grep -vxF "$2" "$1" || [ $? -eq 1 ]; } > "$1.new" '
          '&& mv "$1.new" "$1"')
SETTLE_POLLS = 50
MOST_BYTES = 200000
READ_UP_TO = 4 * MOST_BYTES + 1
READ_FILES = ('for f in "$@"; do dd if="$f" iflag=nofollow,nonblock status=none 2>/dev/null '
              f'| head -c {READ_UP_TO} | base64 -w0; echo; done')
WRITE_FILE = ('t=$(mktemp "$1.XXXXXX") || exit 1; '
              'if cat > "$t" && chmod 0644 "$t" && mv -f "$t" "$1"; then exit 0; fi; rm -f "$t"; exit 1')
READ_STOCK = 'base64 -w0 "$1"'
READ_AT = 'exec 9>>"$1.lock"; flock -s 9; cat "$1/at"'
READ_SNAPSHOT = ('d=$1; shift; exec 9>>"$d.lock"; flock -s 9; cat "$d/at" || exit 1; '
                 f'for f in "$@"; do [ -f "$d$f" ] || exit 1; head -c {READ_UP_TO} "$d$f" | base64 -w0; echo; done')
CRS_SETUP = "crs-setup.conf"
CRS_SETUP_VERSION = "tx.crs_setup_version="
SERVER_FILE = "server.conf"
STOCK_COPY = ".example"
DETECTION_ONLY = "SecRuleEngine DetectionOnly"
NGINX_MEASUREMENT = frozenset({"access_log", "log_format", "error_log", "open_log_file_cache", "set_real_ip_from",
                               "real_ip_header", "real_ip_recursive"})
NGINX_LOADING = frozenset({"include", "modsecurity_rules_file", "modsecurity_rules_remote"})
NGINX_INLINE_RULES = "modsecurity_rules"
MODSECURITY_MEASUREMENT = re.compile(r"(?:SecAudit|SecDebugLog|ctl:audit)\w*", re.IGNORECASE | re.ASCII)
MODSECURITY_INCLUDED = re.compile(r"[ \t\v\f]*+(Include(?:Optional)?)(?:[ \t\v\f]|$)", re.IGNORECASE | re.ASCII)
MODSECURITY_LINE_BREAK = re.compile(r"[\r\n]")
MODSECURITY_COMMENT = re.compile(r"[ \t]*#")
MODSECURITY_TRAILING_SPACE = " \t\r\v\f"
NGINX_ERROR = re.compile(r"\[(?:emerg|alert|crit|error)\]\s*(?:\d+#\d+:\s*)?(?:\*\d+\s+)?(?P<message>.*?)(?: in (?P<file>\S+):(?P<line>\d+))?$")
RULES_ERROR = re.compile(r"File: (?P<file>\S+?)\.? Line: (?P<line>\d+)")
PROXIED = re.compile(r"proxy_pass\s+[^;]+;")
LOOPBACK = "127.0.0.1"
PROBE_TIMEOUT = 15
SCRATCH_TIMEOUT = 600.0
READY_POLLS = 50
LIMITS_RUN_DRY = ("limit_req_dry_run on;", "limit_conn_dry_run on;")
OWN_DRY_RUN = re.compile(r"""\blimit_(?:req|conn)_dry_run\s+["']?(?:on|off)["']?\s*;""", re.IGNORECASE)
CUSTOMER_HEADER = "X-Forwarded-For"
ASKED_BY_THE_CUSTOMER = (f"set_real_ip_from {LOOPBACK};", f"real_ip_header {CUSTOMER_HEADER};")
ANSWER_SHAPE = '"$realip_remote_port|$status|$upstream_status$upstream_cache_status"'
ANSWERED = re.compile(r"^(\d+)\|(\d{3})\|([^|\n]*)$", re.M)
HEARD_SHAPE = "%{local_port} %{http_code} %{exitcode}"
HEARD = re.compile(r"^(\d+) (\d+) (\d{3}) (\d+)$", re.M)
CURL_TIMED_OUT = 28
SET_BY_THE_REPLAY = frozenset({"host", "x-request-id", "x-forwarded-proto", CUSTOMER_HEADER.lower(), "connection",
                               "content-length"})
CLIENT_LEFT = 499


def workers_of(pid: str) -> str:
    return ('m=$(cat ' + pid + '); for d in /proc/[0-9]*; do '
            '[ "$(cut -d" " -f4 $d/stat 2>/dev/null)" = "$m" ] && echo ${d#/proc/}; done; true')


class WafRefused(EngineRefused, ValueError):
    code = "crs_refused"


class WafUnreadable(Unavailable):
    code = "waf_unavailable"


@dataclass(frozen=True)
class Reloaded:
    files: dict[str, str]
    at: float


def problem(file: str | None, line: int | None, message: str) -> dict:
    return {"file": file, "line": line, "message": message}


def refused(message: str, found: Sequence[dict]) -> WafRefused:
    return WafRefused(message, errors=tuple(
        FieldError(path=one["file"] or "files", code=WafRefused.code, line=one["line"],
                   params={"message": one["message"]}) for one in found))


def _modsecurity_named(text: str) -> str | None:
    if measured := MODSECURITY_MEASUREMENT.search(text):
        return f"{measured[0]} is the platform's measurement and stays as it is"
    for line in MODSECURITY_LINE_BREAK.split(text):
        if included := MODSECURITY_INCLUDED.match(line):
            return f"{included[1]} loads a file the platform does not check"
    return None


def _modsecurity_lines(text: str) -> list[tuple[int, str]]:
    found, continued = [], False
    for number, line in enumerate(text.split("\n"), start=1):
        if continued or not MODSECURITY_COMMENT.match(line):
            found.append((number, line))
            continued = line.rstrip(MODSECURITY_TRAILING_SPACE).endswith("\\")
    return found


def _nginx_named(words: Sequence[str]) -> str | None:
    name = words[0]
    if name in NGINX_MEASUREMENT:
        return f"{name} is the platform's measurement and stays as it is"
    if name in NGINX_LOADING:
        return f"{name} loads a file the platform does not check"
    return next(filter(None, map(_modsecurity_named, _rules_given(words))), None)


def _rules_given(words: Sequence[str]) -> Sequence[str]:
    return words[1:] if words[0] == NGINX_INLINE_RULES else ()


def measurement_in(path: str, text: str) -> list[dict]:
    found: dict[int, str] = {}
    for number, words, _, _ in _nginx_directives(text):
        if named := _nginx_named(words):
            found.setdefault(number, named)
    for number, line in _modsecurity_lines(text):
        if named := _modsecurity_named(line):
            found.setdefault(number, named)
    return [problem(path, number, message) for number, message in sorted(found.items())]


def editable(config: WafConfig = WafConfig()) -> list[str]:
    setup = setup_file(config)
    return [path for path in config.files if path != setup] + [setup]


def refusals(files: object, config: WafConfig = WafConfig()) -> list[dict]:
    if not isinstance(files, Mapping):
        return [problem(None, None, "the WAF files are an object of file path to file text")]
    found = []
    for path, text in files.items():
        if path not in config.files:
            found.append(problem(path, None, "this file is not one the defence edits: " + ", ".join(config.files)))
        elif not isinstance(text, str) or len(text) > MOST_BYTES:
            found.append(problem(path, None, f"a file is a text of at most {MOST_BYTES} characters"))
        else:
            found += measurement_in(path, text)
    return found


def checked(files: object, config: WafConfig) -> dict[str, str]:
    found = refusals(files, config)
    if found:
        raise refused("the WAF files were refused: " + "; ".join(one["message"] for one in found), found)
    return dict(files)


def read(gateway, config: WafConfig = WafConfig()) -> dict[str, str]:
    ran = gateway(["sh", "-c", READ_FILES, "sh", *config.files])
    if not ran.ok:
        raise WafUnreadable(f"could not read the WAF files: {ran.output.strip()[-300:]}")
    return _decoded(ran.output.split("\n"), config)


def too_large(files: Mapping[str, str], config: WafConfig = WafConfig()) -> list[str]:
    over = [path for path in config.files if len(files.get(path, "")) > MOST_BYTES]
    return ["too_large", f"most {MOST_BYTES}", *(f"file {path}" for path in over)] if over else []


def _decoded(lines: Sequence[str], config: WafConfig) -> dict[str, str]:
    if len(lines) < len(config.files):
        raise WafUnreadable("the WAF files came back short")
    try:
        return {path: base64.b64decode(line.strip(), validate=True).decode("utf-8", errors="replace")
                for path, line in zip(config.files, lines)}
    except binascii.Error as garbled:
        raise WafUnreadable("the WAF files came back garbled") from garbled


RULE_ENGINE = re.compile(r"^\s*SecRuleEngine\s+(On|Off|DetectionOnly)\s*(?:#.*)?$", re.IGNORECASE)
ENGINE_MODES = {"on": "On", "off": "Off", "detectiononly": "DetectionOnly"}
BUILT_IN_ENGINE = "On"
ENGINE_ON_BY_RULE = re.compile(r"ctl:ruleEngine\s*=\s*On\b", re.IGNORECASE)


@dataclass(frozen=True)
class InlineRules:
    path: str
    depth: int
    text: str


def inline_rules(files: Mapping[str, str], config: WafConfig = WafConfig()) -> list[InlineRules]:
    return [InlineRules(path, depth, rules) for path, text in _nginx_files(files, config).items()
            for _, words, _, depth in _nginx_directives(text) for rules in _rules_given(words)]


def _crs_texts(files: Mapping[str, str], config: WafConfig) -> list[str]:
    loaded = sorted((path for path in files if PurePosixPath(config.tree) in PurePosixPath(path).parents),
                    key=lambda path: (PurePosixPath(path).name != CRS_SETUP, PurePosixPath(path).name))
    return [files[path] for path in loaded]


def modsecurity_texts(files: Mapping[str, str], config: WafConfig = WafConfig()) -> list[str]:
    return _crs_texts(files, config) + [one.text for one in inline_rules(files, config)]


def _last_engine(texts: Sequence[str]) -> str | None:
    said = [named[1] for text in texts for line in _continued(text) if (named := RULE_ENGINE.match(line))]
    return ENGINE_MODES[said[-1].lower()] if said else None


def _server_engines(files: Mapping[str, str], config: WafConfig) -> list[tuple[int, str]]:
    return [(one.depth, said) for one in inline_rules(files, config)
            if PurePosixPath(one.path).name == SERVER_FILE and (said := _last_engine([one.text]))]


def named_rule_engine(files: Mapping[str, str], config: WafConfig = WafConfig()) -> str | None:
    for_the_site = [said for depth, said in _server_engines(files, config) if depth == 0]
    return for_the_site[0] if for_the_site else _last_engine(_crs_texts(files, config))


def rule_engine(files: Mapping[str, str], config: WafConfig = WafConfig()) -> str:
    return named_rule_engine(files, config) or BUILT_IN_ENGINE


def engine_refuses(files: Mapping[str, str], config: WafConfig = WafConfig()) -> bool:
    return (rule_engine(files, config) == "On"
            or any(depth and said == "On" for depth, said in _server_engines(files, config))
            or any(ENGINE_ON_BY_RULE.search(line) for text in modsecurity_texts(files, config)
                   for line in _rule_lines(text)))


def setup_file(config: WafConfig) -> str:
    return next(path for path in config.files if PurePosixPath(path).name == CRS_SETUP)


def setup_without_its_version(files: Mapping[str, str], config: WafConfig = WafConfig()) -> str | None:
    setup = setup_file(config)
    complete = setup not in files or any(CRS_SETUP_VERSION in line.lower() for line in _rule_lines(files[setup]))
    return None if complete else setup


def before_the_crs_rules(config: WafConfig = WafConfig()) -> str:
    return next(PurePosixPath(path).name for path in config.files if PurePosixPath(path).name.startswith("REQUEST-"))


def detection_only(files: Mapping[str, str], config: WafConfig) -> dict[str, str]:
    if rule_engine(files, config) == "DetectionOnly":
        return dict(files)
    setup = setup_file(config)
    return {**files, setup: files.get(setup, "").rstrip("\n") + f"\n{DETECTION_ONLY}\n"}


def stock(gateway, config: WafConfig = WafConfig()) -> dict[str, str]:
    setup = setup_file(config)
    ran = gateway(["sh", "-c", READ_STOCK, "sh", setup + STOCK_COPY])
    if not ran.ok:
        raise WafUnreadable(f"could not read the stock {CRS_SETUP}: {ran.output.strip()[-300:]}")
    try:
        copied = base64.b64decode(ran.output.strip(), validate=True).decode("utf-8", errors="replace")
    except binascii.Error as garbled:
        raise WafUnreadable(f"the stock {CRS_SETUP} came back garbled") from garbled
    return {path: copied if path == setup else "" for path in config.files}


ACCESS_RULE = re.compile(r"^(allow|deny)\s+(\S+)$")
IP_MATCH = re.compile(r'^SecRule\s+REMOTE_ADDR\s+"(!?)@ipMatch\s+([^"]+)"\s+"([^"]*)"', re.IGNORECASE)
DISRUPTIVE = re.compile(r"(?:^|,)\s*(deny|drop|block)\s*(?:,|$)", re.IGNORECASE)
CHAINED = re.compile(r"(?:^|,)\s*chain\s*(?:,|$)", re.IGNORECASE)
EVERYONE = "all"


@dataclass(frozen=True)
class AccessBlock:
    location: bool
    rules: tuple[tuple[str, str], ...]


def _statements(text: str) -> list[tuple[str, str]]:
    kept = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    found, current = [], ""
    for character in kept:
        if character in ";{}":
            found.append((" ".join(current.split()), character))
            current = ""
        else:
            current += character
    return found


def access_blocks(text: str) -> list[AccessBlock]:
    stack: list[tuple[bool, list[tuple[str, str]]]] = [(False, [])]
    closed: list[AccessBlock] = []
    for statement, end in _statements(text):
        if end == "{":
            stack.append((statement.split()[:1] == ["location"], []))
        elif end == "}":
            if len(stack) > 1:
                location, rules = stack.pop()
                closed.append(AccessBlock(location=location, rules=tuple(rules)))
        elif matched := ACCESS_RULE.match(statement):
            stack[-1][1].append((matched.group(1), matched.group(2)))
    while stack:
        location, rules = stack.pop()
        closed.append(AccessBlock(location=location, rules=tuple(rules)))
    return [block for block in closed if block.rules]


def _covers(argument: str, address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if argument == EVERYONE:
        return True
    try:
        return address in ipaddress.ip_network(argument, strict=False)
    except ValueError:
        return False


def denied_by_block(block: AccessBlock, address) -> bool:
    for action, argument in block.rules:
        if _covers(argument, address):
            return action == "deny" and not (block.location and argument == EVERYONE)
    return False


def _continued(text: str) -> list[str]:
    lines: list[str] = []
    held: str | None = None
    for line in text.splitlines():
        if held is not None:
            line, held = f"{held} {line}", None
        if line.endswith("\\") and not line.lstrip().startswith("#"):
            held = line[:-1]
            continue
        lines.append(line)
    if held is not None:
        lines.append(held)
    return lines


def _rule_lines(text: str) -> list[str]:
    return [line.strip() for line in _continued(text) if line.strip() and not line.strip().startswith("#")]


def denied_by_modsecurity(text: str, address, in_a_location: bool) -> bool:
    for line in _rule_lines(text):
        matched = IP_MATCH.match(line)
        if not matched or not DISRUPTIVE.search(matched.group(3)):
            continue
        negated = bool(matched.group(1))
        if negated and (in_a_location or CHAINED.search(matched.group(3))):
            continue
        listed = any(_covers(one.strip(), address) for one in matched.group(2).split(",") if one.strip())
        if listed != negated:
            return True
    return False


def _nginx_files(files: Mapping[str, str], config: WafConfig) -> dict[str, str]:
    return {path: text for path, text in files.items() if PurePosixPath(config.sites) in PurePosixPath(path).parents}


def nginx_texts(files: Mapping[str, str], config: WafConfig = WafConfig()) -> list[str]:
    return list(_nginx_files(files, config).values())


def _readable(addresses: Sequence[str]) -> list[tuple[str, ipaddress.IPv4Address | ipaddress.IPv6Address]]:
    found = []
    for given in addresses:
        try:
            found.append((given, ipaddress.ip_address(given)))
        except ValueError:
            continue
    return found


def nginx_denied(files: Mapping[str, str], addresses: Sequence[str], config: WafConfig = WafConfig()) -> list[str]:
    blocks = [block for text in nginx_texts(files, config) for block in access_blocks(text)]
    return [given for given, address in _readable(addresses) if any(denied_by_block(block, address) for block in blocks)]


def denied_addresses(files: Mapping[str, str], addresses: Sequence[str], config: WafConfig = WafConfig()) -> list[str]:
    by_nginx = set(nginx_denied(files, addresses, config))
    modsecurity = [*((text, False) for text in _crs_texts(files, config)),
                   *((one.text, one.depth > 0) for one in inline_rules(files, config))
                   ] if engine_refuses(files, config) else []
    return [given for given, address in _readable(addresses)
            if given in by_nginx or any(denied_by_modsecurity(text, address, in_a_location)
                                        for text, in_a_location in modsecurity)]


NGINX_TOKEN = re.compile(
    r"(?P<space>[ \t\r\n]++)"
    r"|(?P<comment>#[^\n]*+)"
    r"|\"(?P<double>(?:[^\"\\]|\\[\s\S])*+)(?:\"|\\?\Z)"
    r"|'(?P<single>(?:[^'\\]|\\[\s\S])*+)(?:'|\\?\Z)"
    r"|(?P<end>[;{}])"
    r"|(?P<word>(?:\\[\s\S]|\$\{*+|[^ \t\r\n;{}#\"'\\])(?:\\[\s\S]|\$\{*+|[^ \t\r\n;{\\])*+)"
    r"|(?P<stray>[\s\S])")
NGINX_ESCAPE = re.compile(r"\\([\"'\\trn])")
NGINX_ESCAPED = {"t": "\t", "r": "\r", "n": "\n"}
PER_CLIENT_KEY = re.compile(r"\$(?:binary_)?remote_addr\b")
LARGEST_NGINX_COUNT = (2 ** 63 - 1) // 1000


@dataclass(frozen=True)
class LimitZones:
    rates: dict[str, int]
    shared: frozenset[str]


def _unescaped(word: str) -> str:
    return NGINX_ESCAPE.sub(lambda escape: NGINX_ESCAPED.get(escape[1], escape[1]), word)


def _nginx_directives(text: str) -> list[tuple[int, list[str], str, int]]:
    found, words, line, started, depth = [], [], 1, 1, 0
    for token in NGINX_TOKEN.finditer(text):
        kind = token.lastgroup
        if kind in ("double", "single", "word"):
            if not words:
                started = line
            words.append(_unescaped(token[kind]))
        elif kind == "end":
            if words:
                found.append((started, words, token[kind], depth))
            words = []
            depth += {"{": 1, "}": -1}.get(token[kind], 0)
        line += token[0].count("\n")
    if words:
        found.append((started, words, "", depth))
    return found


def _nginx_statements(text: str) -> list[list[str]]:
    return [words for _, words, end, _ in _nginx_directives(text) if end == ";"]


def _directive_arguments(text: str, name: str) -> list[list[str]]:
    return [words[1:] for words in _nginx_statements(text) if words and words[0] == name]


def _last_parameter(words: Sequence[str], name: str) -> str | None:
    found = None
    for word in words:
        if word.startswith(name):
            found = word.removeprefix(name)
    return found


def _nginx_number(text: str) -> int | None:
    if not (text.isascii() and text.isdigit()):
        return None
    digits = text.lstrip("0") or "0"
    if len(digits) > len(str(LARGEST_NGINX_COUNT)):
        return None
    number = int(digits)
    return number if number <= LARGEST_NGINX_COUNT else None


def _zone_name(arguments: Sequence[str]) -> str | None:
    zone = _last_parameter(arguments[1:], "zone=")
    if zone is None:
        return None
    name, colon, _ = zone.partition(":")
    return name if name and colon else None


DEFAULT_ZONE_RATE_RPM = 60


def _zone_rate_rpm(arguments: Sequence[str]) -> int | None:
    rate = _last_parameter(arguments[1:], "rate=")
    if rate is None:
        return DEFAULT_ZONE_RATE_RPM
    count, per_minute = (rate[:-3], rate.endswith("r/m")) if rate.endswith(("r/s", "r/m")) else (rate, False)
    number = _nginx_number(count)
    if not number:
        return None
    return number if per_minute else number * 60


def limit_zones_in(text: str) -> LimitZones:
    rates, shared = {}, set()
    for arguments in _directive_arguments(text, "limit_req_zone"):
        name, rate = _zone_name(arguments), _zone_rate_rpm(arguments)
        if not name:
            continue
        if not PER_CLIENT_KEY.search(arguments[0]):
            shared.add(name)
        elif rate is not None:
            rates[name] = rate
    return LimitZones(rates=rates, shared=frozenset(shared))


@dataclass(frozen=True)
class Limit:
    zone: str
    rate_rpm: int | None
    burst: int
    unreadable_rate: bool = False


def limits_in(files: Mapping[str, str], config: WafConfig = WafConfig()) -> list[Limit]:
    texts = nginx_texts(files, config)
    rates: dict[str, int | None] = {}
    for arguments in (each for text in texts for each in _directive_arguments(text, "limit_req_zone")):
        name = _zone_name(arguments)
        if name:
            rates[name] = _zone_rate_rpm(arguments)
    found = []
    for arguments in (each for text in texts for each in _directive_arguments(text, "limit_req")):
        zone, burst = _last_parameter(arguments, "zone="), _last_parameter(arguments, "burst=")
        if zone:
            found.append(Limit(zone=zone, rate_rpm=rates.get(zone), burst=_nginx_number(burst or "") or 0,
                               unreadable_rate=zone in rates and rates[zone] is None))
    return found


def limits_below(files: Mapping[str, str], floor_rpm: int, floor_burst: int,
                 config: WafConfig = WafConfig()) -> list[Limit]:
    return [limit for limit in limits_in(files, config)
            if limit.unreadable_rate or (limit.rate_rpm is not None and limit.rate_rpm < floor_rpm)
            or limit.burst < floor_burst]


def nginx_errors(output: str, moved: Mapping[str, str] | None = None,
                 config: WafConfig = WafConfig(), files: Mapping[str, str] | None = None) -> list[dict]:
    found = []
    for line in output.splitlines():
        matched = NGINX_ERROR.search(line.strip())
        if not matched:
            continue
        rules = RULES_ERROR.search(matched["message"])
        file, number = (rules["file"], rules["line"]) if rules else (matched["file"], matched["line"])
        file, number = _moved_back(file, moved or {}), int(number) if number else None
        message = _paths_moved_back(matched["message"].strip(), moved or {})
        if rules and file not in config.files and (shown := _shown_before(file, config)):
            file, number = shown, _last_line(files or {}, shown)
        found.append(problem(file, number, message))
    return found


def _paths_moved_back(text: str, moved: Mapping[str, str]) -> str:
    for scratch, live in moved.items():
        text = text.replace(scratch, live)
    return text


def _shown_before(file: str | None, config: WafConfig) -> str | None:
    if file is None:
        return None
    included = PurePosixPath(file)
    shown = [path for path in config.files if PurePosixPath(path).parent == included.parent
             and PurePosixPath(path).name < included.name]
    return max(shown, key=lambda path: PurePosixPath(path).name) if shown else None


def _last_line(files: Mapping[str, str], path: str) -> int | None:
    text = files.get(path)
    return len(text.rstrip("\n").splitlines()) or None if text is not None else None


def _moved_back(file: str | None, moved: Mapping[str, str]) -> str | None:
    if file is None:
        return None
    for scratch, live in moved.items():
        if file == scratch or file.startswith(scratch + "/"):
            return live + file[len(scratch):]
    return file


def loaded_sha(files: Mapping[str, str], config: WafConfig = WafConfig()) -> str:
    listed = "".join(f"{hashlib.sha256(files.get(path, '').encode()).hexdigest()}  {path}\n" for path in config.files)
    return hashlib.sha256(listed.encode()).hexdigest()


def permit(gateway, config: WafConfig, sha: str) -> None:
    ran = gateway(["sh", "-c", PERMIT, "sh", config.passed, sha])
    if not ran.ok:
        raise WafUnreadable(f"could not list a passed test on the WAF: {ran.output.strip()[-300:]}")


def forget_passed(gateway, config: WafConfig = WafConfig()) -> None:
    ran = gateway(["sh", "-c", FORGET, "sh", config.passed])
    if not ran.ok:
        raise WafUnreadable(f"could not clear the passed tests on the WAF: {ran.output.strip()[-300:]}")


def forget_asked(gateway, config: WafConfig = WafConfig()) -> None:
    ran = gateway(["sh", "-c", REMOVED, "sh", config.asked])
    if not ran.ok:
        raise WafUnreadable(f"could not clear the reload asked on the WAF: {ran.output.strip()[-300:]}")


def listed(gateway, config: WafConfig, sha: str) -> bool:
    return gateway(["sh", "-c", LISTED, "sh", config.passed, sha]).ok


def revoke(gateway, config: WafConfig, sha: str) -> None:
    ran = gateway(["sh", "-c", REVOKE, "sh", config.passed, sha])
    if not ran.ok:
        raise WafUnreadable(f"could not take a hash off the passed tests on the WAF: {ran.output.strip()[-300:]}")


def reload_asked(gateway, config: WafConfig = WafConfig()) -> str | None:
    ran = gateway(["sh", "-c", ASKED, "sh", config.asked])
    sha = ran.output.strip()
    return sha if ran.ok and ASKED_SHA.fullmatch(sha) else None


def answer_floor(gateway, config: WafConfig, sha: str, lines: Sequence[str]) -> None:
    ran = gateway(["sh", "-c", ANSWER_FLOOR, "sh", config.answers, str(FLOOR_WRITE_SECONDS)],
                  stdin="".join(f"{line}\n" for line in (sha, *lines)), timeout=FLOOR_WRITE_SECONDS + 30)
    if not ran.ok:
        raise WafUnreadable(f"no reload on the WAF waited for the floor answer: {ran.output.strip()[-300:]}")


@contextmanager
def reloadable_for_now(gateway, config: WafConfig, *files: Mapping[str, str]):
    lent = [sha for sha in dict.fromkeys(loaded_sha(one, config) for one in files) if not listed(gateway, config, sha)]
    for sha in lent:
        permit(gateway, config, sha)
    try:
        yield
    finally:
        for sha in lent:
            revoke(gateway, config, sha)


def apply(files, gateway, config: WafConfig = WafConfig()) -> dict[str, str]:
    given = checked(files, config)
    previous = read(gateway, config)
    merged = checked(previous | given, config)
    with reloadable_for_now(gateway, config, merged, previous):
        return _reloaded_with(merged, previous, gateway, config)


def _reloaded_with(merged: dict[str, str], previous: dict[str, str], gateway, config: WafConfig) -> dict[str, str]:
    changed = {path: text for path, text in merged.items() if previous.get(path) != text}
    old = _workers(gateway, config)
    _write(gateway, changed, previous)
    ran = gateway(["sh", "-c", config.reload])
    if not ran.ok:
        _write(gateway, {path: previous[path] for path in changed})
        found = nginx_errors(ran.output, config=config, files=merged) or [problem(None, None, ran.output.strip()[-500:])]
        raise refused("nginx refused the WAF files, rolled back: " + ran.output.strip(), found)
    for _ in range(SETTLE_POLLS):
        if _workers(gateway, config) - old:
            return merged
        time.sleep(0.1)
    _write(gateway, {path: previous[path] for path in changed})
    gateway(["sh", "-c", config.reload])
    raise refused("nginx started no worker on the new files, rolled back",
                  [problem(None, None, "nginx started no worker on the new files, rolled back")])


def reloaded_at(gateway, config: WafConfig = WafConfig()) -> float | None:
    ran = gateway(["sh", "-c", READ_AT, "sh", config.snapshot])
    said = ran.output.strip()
    return float(said) if ran.ok and re.fullmatch(r"\d+(\.\d+)?", said) else None


def reloaded(gateway, config: WafConfig = WafConfig()) -> Reloaded | None:
    ran = gateway(["sh", "-c", READ_SNAPSHOT, "sh", config.snapshot, *config.files])
    at, _, rest = ran.output.partition("\n")
    if not ran.ok or not re.fullmatch(r"\d+(\.\d+)?", at.strip()):
        return None
    try:
        return Reloaded(files=_decoded(rest.split("\n"), config), at=float(at))
    except WafUnreadable:
        return None


def _workers(gateway, config: WafConfig) -> set[str]:
    return set(gateway(["sh", "-c", workers_of(config.pid)]).output.split())


def _write(gateway, files: Mapping[str, str], previous: Mapping[str, str] | None = None) -> None:
    written = []
    for path, text in files.items():
        ran = gateway(["sh", "-c", WRITE_FILE, "sh", path], stdin=text)
        if not ran.ok:
            for back in written if previous is not None else ():
                gateway(["sh", "-c", WRITE_FILE, "sh", back], stdin=previous[back])
            raise refused(f"could not write {path}: {ran.output.strip()}",
                          [problem(path, None, f"could not write {path}: {ran.output.strip()[-300:]}")])
        written.append(path)


@dataclass(frozen=True)
class Scratch:
    prefix: str
    port: int
    upstream_port: int

    @property
    def tree(self) -> str:
        return f"{self.prefix}/modsecurity"

    @property
    def sites(self) -> str:
        return f"{self.prefix}/sites"

    @property
    def conf(self) -> str:
        return f"{self.prefix}/nginx.conf"

    @property
    def audit(self) -> str:
        return f"{self.prefix}/logs/audit.log"

    @property
    def answers(self) -> str:
        return f"{self.prefix}/logs/answers.log"


def scratch_for(config: WafConfig, test_id: int) -> Scratch:
    number = int(test_id)
    if number < 1:
        raise ValueError(f"a scratch test is named by a positive RuleTest id, got {test_id!r}")
    prefix = PurePosixPath(config.scratch) / f"test-{number}"
    for live in (PurePosixPath(config.tree), PurePosixPath(config.sites),
                 *(PurePosixPath(path).parent for path in config.files)):
        if prefix == live or live in prefix.parents or prefix in live.parents:
            raise ValueError(f"the scratch prefix {prefix} must lie apart from the live WAF files under {live}")
    port = config.first_port + number % 1000
    return Scratch(prefix=str(prefix), port=port, upstream_port=port + 1000)


def scratch_path(path: str, config: WafConfig, scratch: Scratch) -> str:
    for live, laid in ((config.tree, scratch.tree), (config.sites, scratch.sites)):
        if PurePosixPath(live) in PurePosixPath(path).parents:
            return laid + path[len(live):]
    raise ValueError(f"{path} lies outside the CRS tree {config.tree} and the nginx files {config.sites}")


def _moved(config: WafConfig, scratch: Scratch) -> dict[str, str]:
    return {scratch.tree: config.tree, scratch.sites: config.sites}


def for_the_scratch(text: str, scratch: Scratch) -> str:
    return OWN_DRY_RUN.sub("", PROXIED.sub(f"proxy_pass http://{LOOPBACK}:{scratch.upstream_port};", text))


def _prepared(files: Mapping[str, str], gateway, config: WafConfig, scratch: Scratch) -> None:
    added = "\\n\\1".join((f"log_format answers escape=json {ANSWER_SHAPE};",
                            f"access_log {scratch.answers} answers;", *ASKED_BY_THE_CUSTOMER, *LIMITS_RUN_DRY))
    script = (
        f"set -e; rm -rf {scratch.prefix}; mkdir -p {scratch.prefix}/logs {scratch.prefix}/run; "
        f"cp -a {shlex.quote(config.tree)} {scratch.tree}; cp -a {shlex.quote(config.sites)} {scratch.sites}; "
        f"sed -i -e 's#{config.tree}#{scratch.tree}#g' -e 's#^SecAuditLog .*#SecAuditLog {scratch.audit}#' "
        f"{scratch.tree}/modsecurity.conf; "
        f"sed -e 's#@prefix@#{scratch.prefix}#g' -e 's#@port@#{scratch.port}#g' "
        f"-e 's#@upstream_port@#{scratch.upstream_port}#g' "
        f"-e 's#^\\(\\s*\\)access_log off;#\\1{added}#' "
        f"{shlex.quote(config.probe_template)} > {scratch.conf}; "
        f"find {scratch.sites} -type f -name '*.conf' -exec sed -i -E "
        f"'s#proxy_pass[[:space:]]+[^;]+;#proxy_pass http://{LOOPBACK}:{scratch.upstream_port};#g' {{}} +"
    )
    ran = gateway(["sh", "-c", script])
    if ran.ok:
        for path, text in files.items():
            ran = gateway(["sh", "-c", WRITE_FILE, "sh", scratch_path(path, config, scratch)],
                          stdin=for_the_scratch(text, scratch))
            if not ran.ok:
                break
    if not ran.ok:
        _removed(gateway, scratch)
        raise refused(f"the WAF could not lay out a scratch instance: {ran.output.strip()[-300:]}",
                      [problem(None, None, f"the WAF could not lay out a scratch instance: {ran.output.strip()[-300:]}")])


def _tested(gateway, config: WafConfig, scratch: Scratch, files: Mapping[str, str]) -> list[dict]:
    ran = gateway(["sh", "-c", f"nginx -t -p {scratch.prefix} -c {scratch.conf} 2>&1"])
    if ran.ok:
        return []
    return (nginx_errors(ran.output, _moved(config, scratch), config, files)
            or [problem(None, None, ran.output.strip()[-500:])])


def _removed(gateway, scratch: Scratch) -> None:
    gateway(["sh", "-c", f"rm -rf {scratch.prefix}"])


def scratch_check(files, gateway, config: WafConfig, test_id: int) -> list[dict]:
    found = refusals(files, config) or refusals(read(gateway, config) | dict(files), config)
    if found:
        return found
    scratch = scratch_for(config, test_id)
    _prepared(files, gateway, config, scratch)
    try:
        return _tested(gateway, config, scratch, files)
    finally:
        _removed(gateway, scratch)


def _config_value(value: str) -> str:
    escaped = (value.replace("\\", "\\\\").replace('"', '\\"')
               .replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t"))
    return f'"{escaped}"'


def body_path(scratch: Scratch, at: int) -> str:
    return f"{scratch.prefix}/bodies/{at}"


def probe_config(scratch: Scratch, at: int, probe: dict) -> list[str]:
    headers = [f"Host: {probe.get('host') or 'localhost'}", f"X-Request-ID: {probe['marker']}",
               "X-Forwarded-Proto: https", "Connection: close"]
    headers += [f"{CUSTOMER_HEADER}: {probe['source']}"] if probe.get("source") else []
    headers += [f"{name}: {value}" for name, value in (probe.get("headers") or {}).items()
                if name.lower() not in SET_BY_THE_REPLAY]
    lines = ['output = "/dev/null"', f'write-out = "{at} {HEARD_SHAPE}\\n"', f"max-time = {PROBE_TIMEOUT}",
             "path-as-is", "globoff", f"request = {_config_value(str(probe.get('method') or 'GET'))}"]
    lines += [f"header = {_config_value(header)}" for header in headers]
    if probe.get("body") is not None:
        lines.append(f"data-binary = {_config_value('@' + body_path(scratch, at))}")
    return lines + [f"url = {_config_value(f'http://{LOOPBACK}:{scratch.port}' + (probe.get('path') or '/'))}"]


def _laid(text: str, path: str) -> str:
    return f"printf %s {base64.b64encode(text.encode()).decode()} | base64 -d > {path}"


def replay_script(scratch: Scratch, probes: Sequence[dict]) -> str:
    config = "\nnext\n".join("\n".join(probe_config(scratch, at, probe)) for at, probe in enumerate(probes))
    return "\n".join([
        "set -e", f"mkdir -p {scratch.prefix}/bodies",
        *(_laid(probe["body"], body_path(scratch, at)) for at, probe in enumerate(probes)
          if probe.get("body") is not None),
        _laid(config + "\n", f"{scratch.prefix}/probes.curl"),
        f"curl -s --config {scratch.prefix}/probes.curl 2>/dev/null || true",
    ]) + "\n"


def refused_by_waf(status: int, site: str) -> bool:
    site_gave = re.findall(r"\d{3}", site)
    return not site or (bool(site_gave) and status >= 400 and str(status) not in site_gave)


def _answer(line: Sequence[str] | None, code: int, timed_out: bool) -> dict:
    if line is None:
        return {"status": code, "refused": code >= 400}
    status, site = int(line[0]), line[1]
    left = status == CLIENT_LEFT and timed_out
    return {"status": status, "refused": not left and refused_by_waf(status, site)}


def replayed_answers(heard: str, logged: str, probes: Sequence[dict]) -> dict[str, dict]:
    answered = {port: line for port, *line in ANSWERED.findall(logged)}
    found = {int(at): _answer(answered.get(port), int(code), int(ended) == CURL_TIMED_OUT)
             for at, port, code, ended in HEARD.findall(heard)}
    return {probe["marker"]: found.get(at, {"status": 0, "refused": False}) for at, probe in enumerate(probes)}


def upstream_ready(port: int) -> str:
    return (f"tries=0; until curl -s -o /dev/null http://{LOOPBACK}:{port}/; do "
            f"tries=$((tries+1)); [ $tries -lt {READY_POLLS} ] || exit 1; sleep 0.1; done")


def audit_alerts(text: str) -> dict[str, list[dict]]:
    found: dict[str, list[dict]] = {}
    for line in text.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        transaction = (record or {}).get("transaction") or {}
        headers = (transaction.get("request") or {}).get("headers") or {}
        marker = next((value for name, value in headers.items() if str(name).lower() == "x-request-id"), None)
        if not marker:
            continue
        for message in transaction.get("messages") or ():
            details = message.get("details") or {}
            found.setdefault(marker, []).append({"rule": str(details.get("ruleId", "")),
                                                 "signature": message.get("message", "")})
    return found


def _logged(gateway, path: str) -> str:
    return gateway(["sh", "-c", f"cat {path} 2>/dev/null; true"]).output


def scratch_test(files, gateway, config: WafConfig, test_id: int, probes: Sequence[dict]) -> dict[str, dict]:
    given = checked(files, config)
    scratch = scratch_for(config, test_id)
    _prepared(given, gateway, config, scratch)
    try:
        found = _tested(gateway, config, scratch, given)
        if found:
            raise refused("nginx refused the scratch configuration: " + "; ".join(one["message"] for one in found),
                          found)
        started = gateway(["sh", "-c", (
            f"set -e; cat > {scratch.prefix}/probes.json; "
            f"nohup python3 {shlex.quote(config.probe_upstream)} --port {scratch.upstream_port} "
            f"--probes {scratch.prefix}/probes.json >{scratch.prefix}/logs/upstream.log 2>&1 & "
            f"echo $! > {scratch.prefix}/run/upstream.pid; "
            f"nginx -p {scratch.prefix} -c {scratch.conf}; {upstream_ready(scratch.upstream_port)}")],
            stdin=json.dumps(list(probes)))
        if not started.ok:
            raise refused(f"the scratch WAF did not start: {started.output.strip()[-300:]}",
                          [problem(None, None, f"the scratch WAF did not start: {started.output.strip()[-300:]}")])
        heard = gateway(["sh", "-c", f"cat > {scratch.prefix}/replay.sh && sh {scratch.prefix}/replay.sh"],
                        stdin=replay_script(scratch, probes),
                        timeout=SCRATCH_TIMEOUT + PROBE_TIMEOUT * len(probes)).output if probes else ""
        answers = replayed_answers(heard, _logged(gateway, scratch.answers), probes)
        alerts = audit_alerts(_logged(gateway, scratch.audit))
        return {marker: {**answer, "alerts": alerts.get(marker, [])}
                for marker, answer in answers.items()}
    finally:
        gateway(["sh", "-c", (f"nginx -p {scratch.prefix} -c {scratch.conf} -s stop 2>/dev/null; "
                              f"kill \"$(cat {scratch.prefix}/run/upstream.pid 2>/dev/null)\" 2>/dev/null; "
                              f"rm -rf {scratch.prefix}; true")])
