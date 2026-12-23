from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from cr.config import WAF_FILES
from sandbox import crs, edge, suricata
from sandbox.slot_builds import SlotBuild
from sandbox.crs import READ_FILES, WRITE_FILE
from sandbox.runner import Ran, RangeUnavailable, decoded

SID = re.compile(r"sid\s*:\s*(\d+)")
OK = Ran(exit_code=0, output="")


@dataclass
class Sent:
    argv: list[str]
    stdin: str | None
    timeout: float

    @property
    def text(self) -> str:
        return " ".join(self.argv)


@dataclass
class FakeRunner:
    answers: list[tuple[str, str | bytes, int]] = field(default_factory=list)
    sent: list[Sent] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    faults: list[tuple[str, Exception]] = field(default_factory=list)

    def answer(self, matching: str, output: str | bytes = "", exit_code: int = 0) -> "FakeRunner":
        self.answers.insert(0, (matching, output, exit_code))
        return self

    def fail(self, matching: str, raised: Exception) -> "FakeRunner":
        self.faults.insert(0, (matching, raised))
        return self

    def __call__(self, argv: list[str], stdin: str | None = None, timeout: float = 60.0) -> Ran:
        one = Sent(list(argv), stdin, timeout)
        with self.lock:
            self.sent.append(one)
            raised = next((fault for matching, fault in self.faults if matching in one.text), None)
            if raised is not None:
                raise raised
            output, code = next(((said, code) for matching, said, code in self.answers if matching in one.text),
                                ("", 0))
        raw = output if isinstance(output, bytes) else output.encode()
        return Ran(exit_code=code, output=decoded(raw), stdout=raw)

    def texts(self) -> list[str]:
        return [one.text for one in self.sent]

    def matching(self, part: str) -> list[Sent]:
        return [one for one in self.sent if part in one.text]


EDGE_FLUSH = re.compile(r"^flush set \S+ \S+ (\S+)$")
EDGE_ADD = re.compile(r"^add element \S+ \S+ (\S+) \{ (.*) \}$")


@dataclass
class FakeEdge(FakeRunner):
    sets: dict[str, set[str]] = field(default_factory=dict)
    served: str = "placeholder"

    def __call__(self, argv: list[str], stdin: str | None = None, timeout: float = 60.0) -> Ran:
        said = super().__call__(argv, stdin, timeout)
        if argv == [edge.CERTIFICATE_TOOL, "--fingerprint"] and not said.output:
            return Ran(exit_code=0, output=f"{self.served}\n")
        if argv == [edge.CERTIFICATE_TOOL] and not said.output:
            self.served = edge.fingerprint(stdin or "")
            return Ran(exit_code=0, output=f"{self.served}\n")
        if argv[:2] == ["nft", "-f"]:
            for line in (stdin or "").splitlines():
                self.applied(line)
        elif argv[:1] == ["nft"] and len(argv) == 2:
            self.applied(argv[1])
        elif argv[:4] == ["nft", "-j", "list", "set"] and not said.output:
            listed = sorted(self.sets.get(argv[-1], set()))
            return Ran(exit_code=0, output=json.dumps({"nftables": [{"set": {"name": argv[-1], "elem": listed}}]}))
        return said

    def applied(self, line: str) -> None:
        if flushed := EDGE_FLUSH.match(line):
            self.sets[flushed.group(1)] = set()
        elif added := EDGE_ADD.match(line):
            self.sets.setdefault(added.group(1), set()).update(one.strip() for one in added.group(2).split(","))

    def rebooted(self) -> None:
        self.sets.clear()


INGESTED = "event.ingested"


@dataclass
class FakeResponse:
    status_code: int = 200
    body: dict = field(default_factory=dict)
    text: str = ""

    @property
    def ok(self) -> bool:
        return self.status_code < 400

    def json(self) -> dict:
        return self.body


@dataclass
class FakeElastic:
    documents: list[dict] = field(default_factory=list)
    posted: list[tuple[str, dict]] = field(default_factory=list)
    put: list[tuple[str, bytes]] = field(default_factory=list)
    put_status: int = 200
    streams: list[str] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)

    def add(self, doc_id: str, source: dict, ingested: str | None = None) -> "FakeElastic":
        self.documents.append({"_id": doc_id, "_source": source, INGESTED: ingested or source.get("@timestamp")})
        return self

    def post(self, url: str, json=None, timeout: float = 0.0) -> FakeResponse:
        self.posted.append((url, json))
        query = (json or {}).get("query") or {}
        hidden = {doc_id for clause in (query.get("bool") or {}).get("must_not") or ()
                  for doc_id in (clause.get("ids") or {}).get("values") or ()}
        by = _sorted_by(json or {})
        hits = [{"_id": hit["_id"], "_source": hit["_source"], "sort": [_value(hit, by)]}
                for hit in sorted(self.documents, key=lambda hit: _value(hit, by) or "")
                if hit["_id"] not in hidden and _matches(hit, query)]
        return FakeResponse(body={"hits": {"hits": hits[:int((json or {}).get("size") or 10)]}})

    def put_pipeline(self, url: str, data: bytes = b"", timeout: float = 0.0, headers=None) -> FakeResponse:
        self.put.append((url, data))
        return FakeResponse(status_code=self.put_status)

    def get_streams(self, url: str, timeout: float = 0.0) -> FakeResponse:
        self.asked.append(url)
        if not self.streams:
            return FakeResponse(status_code=404)
        return FakeResponse(body={"data_streams": [{"name": name} for name in self.streams]})


def _sorted_by(body: dict) -> str:
    [(name, _)] = ((body.get("sort") or [{"@timestamp": {}}])[0]).items()
    return name


def _value(hit: dict, name: str):
    return hit[INGESTED] if name == INGESTED else _field(hit["_source"], name)


def _matches(hit: dict, query: dict) -> bool:
    clauses = (query.get("bool") or {})
    for clause in clauses.get("filter") or ():
        if "exists" in clause and _value(hit, clause["exists"]["field"]) is None:
            return False
        if "term" in clause:
            [(name, wanted)] = clause["term"].items()
            if _field(hit["_source"], name) != wanted:
                return False
        if "terms" in clause:
            [(name, wanted)] = clause["terms"].items()
            if _field(hit["_source"], name) not in wanted:
                return False
        if "range" in clause:
            [(name, bounds)] = clause["range"].items()
            value = _value(hit, name)
            if "gte" in bounds and _compared(value, bounds["gte"]) < 0:
                return False
            if "lte" in bounds and _compared(value, bounds["lte"]) > 0:
                return False
            if "lt" in bounds and _compared(value, bounds["lt"]) >= 0:
                return False
    return True


def _millisecond(value) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return moment.replace(microsecond=moment.microsecond // 1000 * 1000)


def _compared(value, bound) -> int:
    moment, limit = _millisecond(value), _millisecond(bound)
    if moment is None or limit is None:
        moment, limit = str(value or ""), str(bound)
    return (moment > limit) - (moment < limit)


def _field(source: dict, dotted: str):
    held = source
    for part in dotted.split("."):
        if not isinstance(held, dict):
            return None
        held = held.get(part)
    return held


def eve(*alerts: dict) -> str:
    return "\n".join(json.dumps({"event_type": "alert", **alert}) for alert in alerts) + "\n"


@dataclass
class FakeTarget:
    runners: dict[str, FakeRunner] = field(default_factory=dict)
    reached: list[str] = field(default_factory=list)

    def __call__(self, role: str) -> FakeRunner:
        self.reached.append(role)
        if role not in self.runners:
            raise RangeUnavailable(f"no role {role!r} on the fake target")
        return self.runners[role]


@dataclass
class Recorded:
    sent: list[Sent] = field(default_factory=list)

    def texts(self) -> list[str]:
        return [one.text for one in self.sent]

    def note(self, argv, stdin, timeout) -> Sent:
        one = Sent(list(argv), stdin, timeout)
        self.sent.append(one)
        return one


@dataclass
class Sensor(Recorded):
    rules: str = ""
    path: str = "/var/lib/suricata/rules/local.rules"
    syntax: dict[int, str] = field(default_factory=dict)
    reload_fails: bool = False
    loaded: str = ""
    snapshot: str | None = None
    snapshot_at: float = 1_800_000_000.0

    def edited(self, text: str, reloaded: bool) -> None:
        self.rules = text
        if reloaded:
            self.loaded = self.snapshot = text
            self.snapshot_at += 1

    def __call__(self, argv, stdin=None, timeout=60.0) -> Ran:
        one = self.note(argv, stdin, timeout)
        if argv[:2] == ["cat", self.path]:
            return Ran(0, self.rules)
        if "suricata -T" in one.text:
            wrong = [f"E: detect: error parsing signature at line {line}: {message}"
                     for line, message in self.syntax.items() if line <= len((stdin or "").splitlines())]
            return Ran(1, "\n".join(wrong)) if wrong else OK
        if f"cat > {self.path}" in one.text:
            self.rules = stdin or ""
            return OK
        if "reload-rules" in one.text:
            if self.reload_fails:
                return Ran(1, "refused")
            self.loaded = self.rules
            return Ran(0, '{"return":"OK"}')
        return OK


@dataclass
class SensorNode(Recorded):
    fires: dict[str, dict[str, str]] = field(default_factory=dict)
    candidate: str = ""
    during: Callable[[], None] | None = None
    sensor: Sensor | None = None
    staged: set[str] = field(default_factory=set)

    def __call__(self, argv, stdin=None, timeout=60.0) -> Ran:
        one = self.note(argv, stdin, timeout)
        if argv[:3] == ["sh", "-c", suricata.READ_AT]:
            if self.sensor is None or self.sensor.snapshot is None:
                return Ran(1, "cat: /var/lib/cr-reloaded/ids/at: No such file or directory")
            return Ran(0, f"{self.sensor.snapshot_at:.9f}\n")
        if argv[:3] == ["sh", "-c", suricata.READ_SNAPSHOT]:
            if self.sensor is None or self.sensor.snapshot is None:
                return Ran(1, "cat: /var/lib/cr-reloaded/ids/at: No such file or directory")
            size = len(self.sensor.snapshot.encode())
            shown = self.sensor.snapshot if size <= int(argv[6]) else ""
            return Ran(0, f"{self.sensor.snapshot_at:.9f}\n{size}\n{shown}")
        if "candidate.rules" in one.text and stdin is not None:
            self.candidate = stdin
            return OK
        if argv[:2] == ["test", "-f"]:
            return OK if argv[2] in self.staged else Ran(1, "")
        unpacked = re.search(r"tar -x -C (\S+) && touch (\S+)", one.text)
        if unpacked:
            self.staged.add(unpacked[2])
            return OK
        replayed = re.search(r"for name in ((?:[A-Za-z0-9_-]+\.pcap ?)+); do", one.text)
        if replayed and "sh /scratch/replay.sh" in one.text:
            if self.during is not None:
                self.during()
            sids = set(SID.findall(self.candidate))
            lines = []
            for name in replayed[1].split():
                case = name.removesuffix(".pcap")
                lines += [json.dumps({"event_type": "alert", "pcap_filename": f"/scratch/pcaps/{name}",
                                      "alert": {"signature_id": int(sid), "signature": signature}})
                          for sid, signature in self.fires.get(case, {}).items() if sid in sids]
            return Ran(0, "\n".join(lines))
        return OK


LAID_CONFIG = re.compile(r"^printf %s (\S*) \| base64 -d > \S+/probes\.curl$", re.M)
CURL_AGENT = "curl/8.5.0"
CONFIG_LINE = re.compile(r'^(header|url) = "(.*)"$', re.M)


def replayed_requests(script: str) -> list[tuple[str, str, dict[str, str]]]:
    found = LAID_CONFIG.search(script)
    config = base64.b64decode(found[1]).decode() if found else ""
    made = []
    for segment in filter(None, config.split("\nnext\n")):
        lines = [(name, value.replace('\\"', '"').replace("\\\\", "\\"))
                 for name, value in CONFIG_LINE.findall(segment)]
        headers = dict(value.split(": ", 1) for name, value in lines if name == "header")
        made.append((headers["X-Request-ID"], next(value for name, value in lines if name == "url"), headers))
    return made


@dataclass
class Gateway(Recorded):
    files: dict[str, str] = field(default_factory=lambda: {path: "" for path in WAF_FILES})
    blocks: dict[str, str] = field(default_factory=dict)
    blocks_with: str = ""
    tried: dict[str, str] = field(default_factory=dict)
    refused_paths: tuple[str, ...] = ()
    let_through: tuple[str, ...] = ()
    refused_agents: tuple[str, ...] = ()
    limited: tuple[str, ...] = ()
    nginx_errors: str = ""
    reload_fails: str = ""
    workers: int = 1
    probes: list[dict] = field(default_factory=list)
    answers: list[str] = field(default_factory=list)
    limits_run_dry: bool = False
    names_the_customer: bool = False
    asked_from: dict[str, str] = field(default_factory=dict)
    snapshot: dict[str, str] | None = None
    snapshot_at: float = 1_800_000_000.0
    stock_setup: str = 'SecAction "id:900990,phase:1,pass,t:none,nolog,setvar:tx.crs_setup_version=4251"\n'
    passed: list[str] = field(default_factory=list)
    asked: str | None = None
    reload_answer: str | None = None

    def edited(self, path: str, text: str, reloaded: bool) -> None:
        self.files[path] = text
        if reloaded:
            self.workers += 1
            self.snapshot = dict(self.files)
            self.snapshot_at += 1

    def answered(self, marker: str, url: str, headers: dict[str, str]) -> str:
        agent = headers.get("User-Agent", CURL_AGENT)
        client = headers.get("X-Forwarded-For", crs.LOOPBACK) if self.names_the_customer else crs.LOOPBACK
        self.asked_from[marker] = client
        blocked = marker in self.blocks and self.blocks_with in "\n".join(self.tried.values())
        kept_away = client not in self.let_through and any(path in url for path in self.refused_paths)
        if blocked or kept_away or any(name in agent for name in self.refused_agents):
            return "403|"
        if marker in self.limited and not self.limits_run_dry:
            return "429|"
        recorded = next((probe.get("response") for probe in self.probes if probe.get("marker") == marker), None)
        status = (recorded or {}).get("status") or 200
        return f"{status}|{status}"

    def __call__(self, argv, stdin=None, timeout=60.0) -> Ran:
        one = self.note(argv, stdin, timeout)
        text = one.text
        self.limits_run_dry |= "limit_req_dry_run on;" in text and "limit_conn_dry_run on;" in text
        self.names_the_customer |= (f"set_real_ip_from {crs.LOOPBACK};" in text
                                    and "real_ip_header X-Forwarded-For;" in text)
        if "replay.sh" in text:
            self.answers = [f"{port}|{self.answered(*asked)}"
                            for port, asked in enumerate(replayed_requests(stdin or ""), start=40_000)]
            return Ran(0, "".join(f"{at} {' '.join(line.split('|')[:2])} 0\n" for at, line in enumerate(self.answers)))
        if text.startswith("sh -c cat") and "answers.log" in text:
            return Ran(0, "\n".join(self.answers))
        if argv[:3] == ["sh", "-c", READ_FILES]:
            return Ran(0, "".join(base64.b64encode(self.files.get(path, "").encode()).decode() + "\n"
                                  for path in argv[4:]))
        if argv[:3] == ["sh", "-c", crs.ASKED]:
            return Ran(0, f"{self.asked}\n" if self.asked else "")
        if argv[:3] == ["sh", "-c", crs.ANSWER_FLOOR]:
            if self.asked is None:
                return Ran(1, "")
            self.reload_answer, self.asked = stdin, None
            return OK
        if argv[:3] == ["sh", "-c", crs.REMOVED]:
            self.asked = self.reload_answer = None
            return OK
        if argv[:3] == ["sh", "-c", crs.PERMIT]:
            self.passed.append(argv[5])
            return OK
        if argv[:3] == ["sh", "-c", crs.FORGET]:
            self.passed.clear()
            return OK
        if argv[:3] == ["sh", "-c", crs.LISTED]:
            return OK if argv[5] in self.passed else Ran(1, "")
        if argv[:3] == ["sh", "-c", crs.REVOKE]:
            self.passed = [one for one in self.passed if one != argv[5]]
            return OK
        if argv[:3] == ["sh", "-c", crs.READ_STOCK]:
            return Ran(0, base64.b64encode(self.stock_setup.encode()).decode())
        if argv[:3] == ["sh", "-c", crs.READ_AT]:
            if self.snapshot is None:
                return Ran(1, "cat: /var/lib/cr-reloaded/waf/at: No such file or directory")
            return Ran(0, f"{self.snapshot_at:.9f}\n")
        if argv[:3] == ["sh", "-c", crs.READ_SNAPSHOT]:
            if self.snapshot is None:
                return Ran(1, "cat: /var/lib/cr-reloaded/waf/at: No such file or directory")
            return Ran(0, f"{self.snapshot_at:.9f}\n" + "".join(
                base64.b64encode(self.snapshot.get(path, "").encode()).decode() + "\n" for path in argv[5:]))
        if argv[:3] == ["sh", "-c", WRITE_FILE]:
            if argv[4] in self.files:
                self.files[argv[4]] = stdin or ""
            else:
                self.tried[Path(argv[4]).name] = stdin or ""
            return OK
        if "probe-upstream.py" in text:
            self.probes = json.loads(stdin or "[]")
            return OK
        if "audit.log" in text and text.startswith("sh -c cat"):
            return Ran(0, "\n".join(json.dumps({"transaction": {
                "request": {"headers": {"X-Request-ID": marker}},
                "messages": [{"message": signature, "details": {"ruleId": "942100"}}]}})
                for marker, signature in self.blocks.items()))
        if "nginx -t -p" in text:
            return Ran(1, f"nginx: [emerg] {self.nginx_errors} in /x.conf:3") if self.nginx_errors else OK
        if "nginx -s reload" in text:
            if self.reload_fails:
                return Ran(1, f"nginx: [emerg] {self.reload_fails} in /etc/nginx/defence/http.conf:2")
            self.workers += 1
            return OK
        if "/proc/[0-9]*" in text:
            return Ran(0, str(self.workers))
        return OK


IP_STUB = ('#!/bin/sh\n'
           'if printf "%s\\n" "$FAILING" | grep -qxF -- "$*"; then\n'
           '  echo "RTNETLINK answers: Cannot assign requested address" >&2\n'
           '  exit 2\n'
           'fi\n'
           'case "$*" in "-o -4 addr show"|"-o -4 addr show dev "*) printf "%s\\n" "$LISTED" ;; esac\n')


def ip_stubbed(folder: Path, failing: Sequence[str] = (), listed: Sequence[str] = (),
               slot_env: Path | None = None) -> Callable[..., Ran]:
    stubs = folder / "stubs"
    stubs.mkdir()
    for name, text in (("ip", IP_STUB), ("sysctl", "#!/bin/sh\n")):
        (stubs / name).write_text(text)
        (stubs / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}", "FAILING": "\n".join(failing),
           "LISTED": "\n".join(listed)}

    def run(argv: list[str], stdin: str | None = None, timeout: float = 60.0) -> Ran:
        script = argv[-1].replace("/etc/slot.env", str(slot_env)) if slot_env else argv[-1]
        done = subprocess.run(["sh", "-c", script], input=stdin, capture_output=True, text=True, timeout=timeout,
                              env=env)
        return Ran(done.returncode, done.stdout + done.stderr)

    return run


W1_TRUTH = {"admin": "pbkdf2_sha256$placeholder-admin", "jiwoo": "pbkdf2_sha256$placeholder-jiwoo"}
W2_TRUTH = {"webadmin": "$P$Bplaceholder-webadmin", "jiwoo": "$P$Bplaceholder-jiwoo"}


JUDGE_RESET = "timeout 120 /opt/range/reset"
JUDGE_CHECK = "timeout 120 /opt/range/check"
NOTHING_LOST = json.dumps({"lost": []})


def w1_runner(truth: dict) -> FakeRunner:
    return (FakeRunner().answer(JUDGE_RESET, json.dumps({"values": truth})).answer(JUDGE_CHECK, NOTHING_LOST)
            .answer("stat -c", "root 700"))


def check_runner(*lost: dict) -> FakeRunner:
    return (FakeRunner().answer(JUDGE_CHECK, json.dumps({"lost": list(lost)}))
            .answer(JUDGE_RESET, json.dumps({"values": W2_TRUTH})).answer("stat -c", "root 700"))


class MemoryStore:
    def __init__(self):
        self._held: dict[int, SlotBuild] = {}
        self._guard = threading.Lock()

    def get(self, slot: int) -> SlotBuild | None:
        with self._guard:
            return self._held.get(slot)

    def put(self, build: SlotBuild) -> None:
        with self._guard:
            self._held[build.slot] = build

    def slots(self) -> list[int]:
        with self._guard:
            return sorted(self._held)
