#!/usr/bin/env python3

import fcntl
import json
import os
import re
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

EXPIRE_SECONDS = 2 * 3600
BACKGROUND_SECONDS = 24 * 3600
OUTPUT_FILE_BYTES = 2_000_000
HTTP_FAILURE = re.compile(
    r"HTTP/\S+ [45]\d\d|HTTP Error [45]\d\d|\b[45]\d\d (?:Client|Server) Error|\bERROR [45]\d\d\b|\(HTTP [45]\d\d\)"
    r"|status code [45]\d\d|^error code: \d{3,4}\b|^\s*[45]\d\d\s*$", re.M)
NETWORK_FAILURE = re.compile(
    r"URLError|Connection refused|ConnectionRefusedError|Connection reset|RemoteDisconnected|timed out"
    r"|Could not resolve|No route to host|Name or service not known|curl: \(\d+\)|Unable to establish connection"
    r"|ECONNREFUSED|ENOTFOUND|ETIMEDOUT|ECONNRESET|EAI_AGAIN|getaddrinfo|Temporary failure in name resolution"
    r"|Can't reach the API server")
SSH_FAILURE = re.compile(r"ssh: connect to host \S+ port \d+: [^\n]+|ssh: Could not resolve hostname [^\n]+"
                         r"|kex_exchange_identification: [^\n]+|Connection closed by \S+ port \d+")
PYTHON_FAILURE = re.compile(r"HTTP Error [45]\d\d|URLError|HTTPError|ConnectionRefusedError|RemoteDisconnected"
                            r"|requests\.exceptions\.\w+")
PYTHON_CLIENT = re.compile(r"urllib|\brequests\b|http\.client|httpx|aiohttp|\brest\.py|bots\.rest")
SUCCESS = re.compile(r"HTTP/\S+ 2\d\d|^\s*2\d\d\s*$", re.M)
ANSWERED = re.compile(r"^answered: \S", re.M)
ATTACK_MARK = re.compile(r"<script|%3Cscript|\bunion\b[\s+%20]{1,6}(?:all[\s+%20]{1,6})?select\b|'\s*or\s*'?1'?\s*=|%27"
                         r"|\.\./|%2e%2e|\$\{jndi|/etc/passwd|onerror\s*=|\bsleep\(", re.I)
URL = re.compile(r"https?://([A-Za-z0-9.-]+)(?::\d+)?(?:/[^\s'\"\\)`]*)?")
NAMED_HOST = re.compile(r"Could not resolve host: ([A-Za-z0-9.-]+)|Failed to connect to ([A-Za-z0-9.-]+) port"
                        r"|connect to host ([A-Za-z0-9.-]+) port|Could not resolve hostname ([A-Za-z0-9.-]+)")
SEGMENT = re.compile(r"\|\||&&|[;|\n]")
PREFIX = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*=(?:\$\([^)]*\)|'[^']*'|\"[^\"]*\"|\S*)\s*|(?:sudo|env|nice|time|command"
                    r"|exec|nohup|stdbuf)\s+|timeout\s+(?:-\S+\s+)*\S+\s+|uv\s+run\s+(?:--\S+\s+)*)*")
SKIPPED_TOOLS = ("bin/verify", "bin/acceptance", "bin/cloud", "pytest")
QUIET = {"echo", "printf", "true", ":", "#"}
SSH_OPTIONS_WITH_VALUE = set("bcDEeFIiJLlmOoPpQRSWw")
LABEL = (r"(?:확인\s?(?:하지\s?)?(?:못|안)\s?(?:한|된|했던)|검증\s?(?:하지\s?)?(?:못|안)\s?(?:한|된)|미확인|미검증"
         r"|확인\s?(?:이\s?)?필요(?:한)?|추정(?:\s?원인)?|unverified|not (?:yet )?(?:verified|checked)"
         r"|could(?: not|n't) (?:verify|check)|still unverified|(?:likely|probable) causes?|open questions?"
         r"|needs? (?:verification|checking))")
LABEL_SUFFIX = r"(?:\s?(?:것|항목|부분|사항|items?|points?|parts?))?(?:\s*\([^)\n]*\))?"
LABEL_LINE = re.compile(r"(?:^|(?<=[.!?。] ))(?P<lead>\s*(?:#{1,6}\s*|>\s*)?(?:[-*•]\s+|\d+[.)]\s+)?\**\s*)"
                        + LABEL + LABEL_SUFFIX + r"\s*\**\s*(?P<sep>[:：]|은\s|는\s|$)\s*\**\s*(?P<rest>.*)$", re.I)
LABEL_CELL = re.compile(r"^\**\s*" + LABEL + LABEL_SUFFIX + r"\s*\**$", re.I)
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)$")
SPAN = re.compile(r"`([^`\n]+)`")
NOTHING = re.compile(r"^\W*(?:없|해당\s?(?:사항\s?)?없|none\b|nothing\b|n/?a\b|$)", re.I)
STOP_ORDER = re.compile(
    r"(?:^|\s)(?:멈춰|멈추고|그만\s?해|그만둬|그만|중지해?)(?=\s|[.!?]|$)|(?:지금은?|일단|당장|아직)\s+(?:그거\s+|그건\s+)?하지\s?말고"
    r"|하지\s?말고\s*[.!?]*\s*$|(?:묻는\s?말|질문)(?:에|이나|만)\s*(?:먼저\s*)?(?:답|대답)")
REASON = re.compile(
    r"사용자\s?(?:의\s?)?(?:PC|기기|컴퓨터|머신|장비)|user'?s? (?:own )?(?:machine|computer|PC|device)"
    r"|상태를 바꾸|상태가 바뀌|바꾸는 명령|changes? (?:the )?state|mutat|2\s?분|(?:two|2)\s?min|오래 걸"
    r"|takes? (?:over|more than)", re.I)
GENERIC_TERMS = {"the", "and", "for", "not", "with", "from", "docs", "file", "http", "https", "api", "www", "txt",
                 "json", "yaml", "still", "that", "this", "what", "was", "were", "are", "could", "find", "each",
                 "they", "one", "row", "which", "when", "then", "also", "only", "into", "over", "have", "has",
                 "had", "did", "does", "git", "checked", "verified", "unverified", "check"}
LATIN_TERM = re.compile(r"[A-Za-z][A-Za-z0-9_.:/-]{2,}")
NUMBER_TERM = re.compile(r"\b\d+[-./]\d+(?:[-./]\d+)*\b")
KOREAN_TERM = re.compile(r"[가-힣]{2,}")
HOST_TERM = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|net|org|kr|io|dev|local)\b",
                       re.I)
PATH_TERM = re.compile(r"(?<![A-Za-z0-9_.~/-])(?:[~.]?/[A-Za-z0-9_.~/-]*[A-Za-z][A-Za-z0-9_.~/-]*"
                       r"|[A-Za-z0-9_-]+(?:/[A-Za-z0-9_.-]+){2,}|[A-Za-z0-9_/-]*[A-Za-z0-9_-]\.(?:md|py|ya?ml|json|sh|tsx?"
                       r"|jsx?|conf|txt|toml|nft|cfg|ini|sql)\b)")
PREDICATE_ENDINGS = ("다", "요", "지", "고", "서", "음", "함")
REQUEST_OPENED = (
    "{target}: this request failed ({said}) and nobody has looked at who answered. Run `{hint}` before switching "
    "target or naming a cause. The probe resends the same request three times with curl and three with Python "
    "urllib, prints status, server, cf-ray and the body, then asks the origin; a later 2xx from the same address "
    "also clears it. Why: on 2026-12-05 one urllib 403 became \"Cloudflare refused it\" with no second look (the "
    "user: \"인터넷 문제인지 waf에서 막은지도 확인안했어?\"). DECISIONS 2026-12-05, check 14."
)
SSH_OPENED = (
    "{target}: this ssh failed ({said}) and nobody has looked at why. Run `{hint}` before switching host or naming a "
    "cause; a later ssh to the same host that connects clears it. An HTTP answer from the host does not, since it says "
    "nothing about sshd. DECISIONS 2026-12-05, check 14."
)
ITEMS_OPENED = (
    "The agent report ({source}) lists these as not checked: {items}. Each stays open, and the reply is held, until "
    "a Bash command naming its address, path or subject runs (read-only means: ~/.cache/fsl-work/osc/bin/openstack, "
    "curl, read-only ssh, git, grep). Why: on 2026-12-05 all five such items were checkable (the user: \"확인하지 "
    "못한 것은 니가 제대로 확인을 안한거잖아\"). DECISIONS 2026-12-05, check 14."
)
STOP_HELD = (
    "미확인 항목이 남아 있어 답장을 보낼 수 없습니다.\n{entries}\n"
    "앞 답장은 이미 화면에 나갔으니 다시 보내지 말고, 확인한 결과만 이어서 씁니다(user-orders #235). "
    "요청 실패는 `.claude/bin/probe <url>`로 같은 요청을 다시 보내 누가 답했는지(server, cf-ray, 본문) 보거나, 같은 "
    "주소에서 2xx를 받으면 지워집니다. 에이전트가 넘긴 항목은 그 항목의 주소·경로·대상을 넣은 명령(osc openstack CLI, "
    "curl, 읽기 전용 ssh, git, grep)을 돌리면 지워집니다. 2시간이 지나면 저절로 닫힙니다. 결과를 보고 쓰세요. 12-05에 "
    "403 한 번으로 'Cloudflare가 거부'라고 썼고(사용자: \"인터넷 문제인지 waf에서 막은지도 확인안했어?\"), 확인할 수 "
    "있는 다섯 가지를 '확인하지 못한 것'으로 넘겼습니다(\"확인하지 못한 것은 니가 제대로 확인을 안한거잖아\"). "
    "DECISIONS 2026-12-05 14번. 실패로 끝난 작업은 답장에서 그 작업(id나 [이름])과 무엇이 실패했는지 말하거나, 다시 돌려 "
    "실패 없는 알림을 받으면 지워집니다. 사용자가 멈추라고 한 턴이면 항목마다 돌릴 명령을 백틱으로 같은 줄에 쓰면 통과합니다. "
    "같은 항목으로는 연달아 한 번만 막고, 항목은 남아 다음 답장에서 다시 봅니다."
)
RUN_FAILED = re.compile(r"<status>(?:failed|killed)</status>|<failures>\s*[^<\s]|<agents_error>\s*[1-9]")
FAILED_AGENT = re.compile(r"\[([^\]\n]+)\] failed")
RUN_OPENED = (
    "Task {source} ended with a failure ({said}). It stays open, and the reply is held, until the reply names the run "
    "({names}) and what failed, or a rerun reports back without a failure. Why: on 2026-12-06 a workflow whose agents "
    "died on a DNS error (EAI_AGAIN) went unreported, because only Bash requests and unverified labels were watched."
)
SUBAGENT_HELD = (
    "Your report lists items as not checked without the check behind them: {items}. For each, either run a "
    "read-only command that checks it (the OpenStack CLI under ~/.cache/fsl-work/osc, curl, read-only ssh, git, grep) "
    "and write the result as a fact, or keep it with the command you ran in backticks on the same line, the command "
    "naming what the item is about, and why it cannot settle it here (needs the user's machine, changes state, or "
    "takes over 2 minutes). Why: on 2026-12-05 all five items an agent called unverified were checkable (DECISIONS "
    "2026-12-05, check 14)."
)


def work_dir() -> Path:
    return Path(os.environ.get("CR_WORK_DIR") or Path.home() / ".cache/fsl-work")


def ledger_path(payload: dict) -> Path:
    session = re.sub(r"[^A-Za-z0-9_-]", "", str(payload.get("session_id") or "unknown")) or "unknown"
    return work_dir() / "open-checks" / f"{session}.json"


def well_formed(entry) -> bool:
    if not isinstance(entry, dict) or not isinstance(entry.get("key"), str):
        return False
    if not isinstance(entry.get("opened"), (int, float)) or isinstance(entry.get("opened"), bool):
        return False
    if entry.get("kind") == "request":
        return all(isinstance(entry.get(name), str) for name in ("host", "target", "said", "hint")) \
            and isinstance(entry.get("path"), (str, type(None))) and isinstance(entry.get("segment", ""), str)
    if entry.get("kind") == "item":
        return isinstance(entry.get("terms"), list) and bool(entry["terms"]) \
            and all(isinstance(term, str) for term in entry["terms"])
    if entry.get("kind") == "run":
        return isinstance(entry.get("said"), str) and isinstance(entry.get("names"), list) and bool(entry["names"]) \
            and all(isinstance(name, str) and name for name in entry["names"])
    return False


def read_state(text: str) -> dict:
    try:
        state = json.loads(text or "{}")
    except ValueError:
        state = {}
    if not isinstance(state, dict):
        state = {}
    state["entries"] = [entry for entry in state.get("entries") or [] if well_formed(entry)] \
        if isinstance(state.get("entries"), list) else []
    background = state.get("background")
    state["background"] = {key: value for key, value in background.items()
                           if isinstance(value, dict) and isinstance(value.get("command"), str)
                           and isinstance(value.get("started"), (int, float))} if isinstance(background, dict) else {}
    if not isinstance(state.get("last_prompt"), str):
        state["last_prompt"] = ""
    held = state.get("held")
    state["held"] = [key for key in held if isinstance(key, str)] if isinstance(held, list) else []
    return state


@contextmanager
def ledger(payload: dict):
    path = ledger_path(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.seek(0)
        state = read_state(handle.read())
        yield state
        handle.seek(0)
        handle.truncate()
        handle.write(json.dumps(state, ensure_ascii=False))


def strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in strings(item)]
    return []


def tool_output(payload: dict) -> str:
    return "\n".join(strings(payload.get("tool_response")) + strings(payload.get("error")))


def target_of(url: str) -> tuple[str, str | None]:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return host, (parts.path.rstrip("/") or "/") if parts.path else None


def describe_target(host: str, path: str | None) -> str:
    return host + (path or "")


def program_of(segment: str) -> tuple[str, str]:
    rest = PREFIX.sub("", segment.strip(), count=1).strip()
    words = rest.split()
    return (words[0] if words else ""), rest


def ssh_destination(rest: str) -> tuple[str, str]:
    words = rest.split()[1:]
    index = 0
    while index < len(words) and words[index].startswith("-"):
        flag = words[index]
        index += 2 if len(flag) == 2 and flag[1] in SSH_OPTIONS_WITH_VALUE else 1
    if index >= len(words):
        return "", ""
    return words[index].split("@")[-1].lower(), " ".join(words[index + 1:])


def requests_in(command: str, output: str) -> tuple[bool, list[dict]]:
    found, in_test_dir = [], False
    for segment in SEGMENT.split(command):
        program, rest = program_of(segment)
        name = program.rsplit("/", 1)[-1]
        if name == "cd":
            in_test_dir = bool(re.search(r"(?:^|/)test/?$", rest.split()[1] if len(rest.split()) > 1 else ""))
            continue
        if program.endswith(SKIPPED_TOOLS) or name == "pytest":
            return True, []
        if name.startswith("python"):
            script = rest.split()[1] if len(rest.split()) > 1 else ""
            if in_test_dir or script.startswith("test/") or "manage.py test" in rest or re.search(r"-m\s+pytest", rest):
                return True, []
            if PYTHON_CLIENT.search(command) or PYTHON_FAILURE.search(output):
                found.append({"kind": "python", "segment": command.strip(),
                              "urls": [m.group(0) for m in URL.finditer(command)]})
        elif name in ("curl", "wget"):
            found.append({"kind": "http", "segment": segment.strip(), "urls": [m.group(0) for m in URL.finditer(segment)]})
        elif name == "ssh":
            host, remote = ssh_destination(rest)
            if re.search(r"\b(?:curl|wget)\b|urllib", remote):
                found.append({"kind": "http", "segment": segment.strip(),
                              "urls": [m.group(0) for m in URL.finditer(remote)]})
            elif host:
                found.append({"kind": "ssh", "segment": segment.strip(), "host": host})
        elif name == "openstack":
            found.append({"kind": "openstack", "segment": segment.strip(), "urls": []})
    if "http://testserver" in output:
        return True, []
    return False, found


def probes_in(command: str, output: str) -> list[tuple[str, str | None]]:
    if not ANSWERED.search(output):
        return []
    probed = []
    for segment in SEGMENT.split(command):
        program, rest = program_of(segment)
        if program.endswith("bin/probe"):
            urls = [m.group(0) for m in URL.finditer(rest)]
            probed += [target_of(url) for url in urls[:1]]
    return probed


def failure_of(request: dict, output: str) -> tuple[str, bool] | None:
    if request["kind"] == "ssh":
        found = SSH_FAILURE.search(output)
        return (found.group(0).strip(), False) if found else None
    status = HTTP_FAILURE.search(output)
    if status:
        return status.group(0).strip(), True
    network = NETWORK_FAILURE.search(output)
    return (network.group(0).strip(), False) if network else None


def expects_status(command: str, said: str) -> bool:
    code = re.search(r"[45]\d\d", said)
    if not code:
        return False
    return bool(re.search(rf"(?:==?|-eq|-ne|!=|grep\b[^|;&\n]*?|expect\w*\W{{1,12}})\s*['\"]?{code.group(0)}\b", command))


def entries_for(request: dict, command: str, output: str, said: str, is_status: bool) -> list[dict]:
    if is_status and (ATTACK_MARK.search(request["segment"]) or expects_status(command, said)):
        return []
    if request["kind"] == "ssh":
        host = request["host"]
        return [{"kind": "request", "key": f"ssh {host}", "host": host, "path": None, "target": f"ssh {host}",
                 "said": said, "hint": f"ssh -o BatchMode=yes -o ConnectTimeout=10 {host} true",
                 "segment": request["segment"]}]
    urls = list(dict.fromkeys(request["urls"]))
    if urls:
        made = []
        for url in urls:
            host, path = target_of(url)
            made.append({"kind": "request", "key": describe_target(host, path), "host": host, "path": path,
                         "target": describe_target(host, path), "said": said, "hint": f".claude/bin/probe {url}",
                         "segment": request["segment"]})
        return made
    named = [host.lower() for match in NAMED_HOST.finditer(output) for host in match.groups() if host]
    if named:
        return [{"kind": "request", "key": host, "host": host, "path": None, "target": host, "said": said,
                 "hint": f".claude/bin/probe https://{host}/", "segment": request["segment"]}
                for host in dict.fromkeys(named)]
    segment = request["segment"][:200]
    return [{"kind": "request", "key": f"command: {segment}", "host": "", "path": None, "target": f"`{segment[:80]}`",
             "said": said, "hint": ".claude/bin/probe <the URL this command requested>", "segment": segment}]


def same_target(entry: dict, host: str, path: str | None) -> bool:
    if not entry["host"] or entry["host"] != host:
        return False
    return entry.get("path") is None or entry["path"] == (path or "/")


def clears_request(entry: dict, command: str, output: str, failed: bool, requests: list[dict]) -> bool:
    for host, path in probes_in(command, output):
        if entry["key"].startswith("ssh "):
            break
        if not entry["host"] or same_target(entry, host, path):
            return True
    if failed or HTTP_FAILURE.search(output) or NETWORK_FAILURE.search(output) or SSH_FAILURE.search(output):
        return False
    for request in requests:
        if request["kind"] == "ssh":
            if entry["key"] == f"ssh {request['host']}":
                return True
            continue
        if not entry["host"] and entry.get("segment") and entry["segment"] in command.strip():
            return True
        if SUCCESS.search(output) and any(same_target(entry, *target_of(url)) for url in request.get("urls", [])):
            return True
    return False


def checking_text(command: str) -> str:
    kept = []
    for segment in SEGMENT.split(command):
        program, rest = program_of(segment)
        if program.rsplit("/", 1)[-1] not in QUIET:
            kept.append(rest)
    return "\n".join(kept).lower()


def clears_item(entry: dict, command: str) -> bool:
    text = checking_text(command)
    present = [term for term in entry["terms"] if term in text]
    if entry.get("anchored"):
        return bool(present)
    return len(present) >= min(2, len(entry["terms"]))


def open_entries(state: dict, now: float) -> list[dict]:
    state["entries"] = [entry for entry in state["entries"] if now - entry["opened"] < EXPIRE_SECONDS]
    state["background"] = {key: value for key, value in state["background"].items()
                           if now - value["started"] < BACKGROUND_SECONDS}
    return state["entries"]


def record_requests(state: dict, command: str, output: str, failed: bool, now: float) -> list[str]:
    skipped, requests = requests_in(command, output)
    kept = []
    for entry in state["entries"]:
        if entry["kind"] == "request" and clears_request(entry, command, output, failed, requests):
            continue
        if entry["kind"] == "item" and clears_item(entry, command):
            continue
        kept.append(entry)
    state["entries"] = kept
    if skipped:
        return []
    opened, keys = [], {entry["key"] for entry in state["entries"]}
    for request in requests:
        failure = failure_of(request, output)
        if not failure:
            continue
        said, is_status = failure
        for entry in entries_for(request, command, output, said, is_status):
            if entry["key"] not in keys:
                state["entries"].append({**entry, "opened": now})
                keys.add(entry["key"])
            told = SSH_OPENED if entry["key"].startswith("ssh ") else REQUEST_OPENED
            opened.append(told.format(target=entry["target"], said=said, hint=entry["hint"]))
    return list(dict.fromkeys(opened))


def context(event: str, lines: list[str]) -> dict | None:
    if not lines:
        return None
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": "\n".join(lines)}}


def background_id(payload: dict, output: str) -> str:
    response = payload.get("tool_response")
    task = response.get("backgroundTaskId") if isinstance(response, dict) else None
    if isinstance(task, str) and task:
        return task
    moved = re.search(r"moved to the background \(ID: (\w+)\)", output)
    return moved.group(1) if moved else ""


def on_bash(payload: dict, now: float) -> dict | None:
    command = str((payload.get("tool_input") or {}).get("command") or "")
    output = tool_output(payload)
    event = str(payload.get("hook_event_name") or "PostToolUse")
    with ledger(payload) as state:
        open_entries(state, now)
        task = background_id(payload, output)
        if task:
            state["background"][task] = {"command": command, "started": now}
            return None
        opened = record_requests(state, command, output, event == "PostToolUseFailure", now)
    return context(event, opened)


def on_web_fetch(payload: dict, now: float) -> dict | None:
    url = str((payload.get("tool_input") or {}).get("url") or "")
    host, path = target_of(url)
    if not host:
        return None
    output = tool_output(payload)
    event = str(payload.get("hook_event_name") or "PostToolUse")
    opened = []
    with ledger(payload) as state:
        open_entries(state, now)
        if event == "PostToolUse":
            state["entries"] = [entry for entry in state["entries"]
                                if not (entry["kind"] == "request" and same_target(entry, host, path))]
            return None
        failure = HTTP_FAILURE.search(output) or NETWORK_FAILURE.search(output)
        said = failure.group(0).strip() if failure else (output.strip().splitlines() or ["failed"])[0][:120]
        key = describe_target(host, path)
        if key not in {entry["key"] for entry in state["entries"]}:
            state["entries"].append({"kind": "request", "key": key, "host": host, "path": path, "target": key,
                                     "said": said, "hint": f".claude/bin/probe {url}", "segment": "", "opened": now})
        opened.append(REQUEST_OPENED.format(target=key, said=said, hint=f".claude/bin/probe {url}"))
    return context(event, opened)


def notification_text(prompt: str) -> str:
    path = re.search(r"<output-file>(.*?)</output-file>", prompt)
    raw = ""
    if path:
        try:
            with open(path.group(1).strip(), "rb") as handle:
                raw = handle.read(OUTPUT_FILE_BYTES).decode("utf-8", errors="replace")
        except OSError:
            raw = ""
    if not raw:
        inline = re.search(r"<result>(.*?)</result>", prompt, re.S)
        raw = inline.group(1) if inline else ""
    return raw


def agent_text(raw: str) -> str:
    try:
        return "\n".join(strings(json.loads(raw)))
    except ValueError:
        return last_assistant_text(raw) if raw.startswith("{") else raw


def last_assistant_text(transcript: str) -> str:
    final = ""
    for line in transcript.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        message = entry.get("message") if isinstance(entry, dict) else None
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        content = message.get("content")
        blocks = content if isinstance(content, list) else []
        text = "\n".join(block.get("text", "") for block in blocks
                         if isinstance(block, dict) and block.get("type") == "text").strip()
        final = text or final
    return final


def on_prompt(payload: dict, now: float) -> dict | None:
    prompt = str(payload.get("prompt") or "")
    with ledger(payload) as state:
        open_entries(state, now)
        if "<task-notification>" not in prompt:
            state["last_prompt"] = prompt[:4000]
            return None
        task = re.search(r"<task-id>(.*?)</task-id>", prompt)
        source = task.group(1).strip() if task else ""
        raw = notification_text(prompt)
        background = state["background"].pop(source, None)
        if background:
            failed = bool(re.search(r"<status>(?:failed|killed)</status>|exit code [1-9]", prompt))
            return context("UserPromptSubmit", record_requests(state, background["command"], raw, failed, now))
        run_key = f"run {source or '?'}"
        state["entries"] = [entry for entry in state["entries"] if entry["key"] != run_key]
        opened = []
        names = list(dict.fromkeys(name for name in [source, *FAILED_AGENT.findall(prompt)] if name.strip()))
        if RUN_FAILED.search(prompt) and names:
            said = failure_summary(prompt)
            state["entries"].append({"kind": "run", "key": run_key, "source": source, "names": names, "said": said,
                                     "opened": now})
            opened.append(RUN_OPENED.format(source=source or "?", said=said, names=", ".join(names)))
        items = unverified_items(agent_text(raw))
        keys = {entry["key"] for entry in state["entries"]}
        for item in items:
            if item not in keys:
                anchors = item_anchors(item)
                state["entries"].append({"kind": "item", "key": item, "source": source, "anchored": bool(anchors),
                                         "terms": anchors or terms(item), "opened": now})
    if items:
        listed = "; ".join(f"'{item}'" for item in items)
        opened.append(ITEMS_OPENED.format(source=source or "?", items=listed))
    return context("UserPromptSubmit", opened)


def failure_summary(prompt: str) -> str:
    listed = re.search(r"<failures>(.*?)</failures>", prompt, re.S)
    if listed and listed.group(1).strip():
        return listed.group(1).strip().splitlines()[0][:160]
    count = re.search(r"<agents_error>\s*(\d+)", prompt)
    if count and count.group(1) != "0":
        return f"{count.group(1)} agents failed"
    status = re.search(r"<status>(\w+)</status>", prompt)
    return status.group(1) if status else "failed"


def terms(text: str) -> list[str]:
    plain = SPAN.sub(r" \1 ", text)
    latin = [term.lower().strip(".:/-") for term in LATIN_TERM.findall(plain)]
    latin = [term for term in latin if len(term) >= 3 and term not in GENERIC_TERMS] + NUMBER_TERM.findall(plain)
    korean = [term for term in KOREAN_TERM.findall(plain) if not term.endswith(PREDICATE_ENDINGS)]
    return list(dict.fromkeys(latin or korean))


def item_anchors(item: str) -> list[str]:
    plain = SPAN.sub(r" \1 ", item)
    found = [match.group(0) for match in URL.finditer(plain)]
    rest = URL.sub(" ", plain)
    found += HOST_TERM.findall(rest) + PATH_TERM.findall(rest)
    return list(dict.fromkeys(anchor.lower().strip(".,:;") for anchor in found if len(anchor) >= 4))


def split_inline(rest: str) -> list[str]:
    rest = rest.strip().strip("*").strip()
    rest = re.split(r"(?<=[다요음함])\.\s", rest, maxsplit=1)[0]
    if "`" in rest:
        return [rest]
    parts, depth, current = [], 0, ""
    for char in rest:
        if char in "([":
            depth += 1
        elif char in ")]":
            depth -= 1
        if char in ",、" and depth <= 0:
            parts.append(current)
            current = ""
        else:
            current += char
    parts.append(current)
    return [part.strip() for part in parts]


def table_cells(row: str) -> list[str]:
    return [cell.strip() for cell in row.strip().strip("|").split("|")]


def bullets_after(lines: list[str], index: int) -> tuple[list[str], int]:
    while index < len(lines) and not lines[index].strip():
        index += 1
    found = []
    while index < len(lines) and BULLET.match(lines[index]):
        found.append(BULLET.match(lines[index]).group(1).strip())
        index += 1
    return found, index


def unverified_items(text: str) -> list[str]:
    items, lines, fenced, index = [], text.splitlines(), False, 0
    while index < len(lines):
        line = lines[index]
        if line.strip().startswith("```"):
            fenced = not fenced
            index += 1
            continue
        if fenced:
            index += 1
            continue
        if line.strip().startswith("|") and index + 1 < len(lines) and re.match(r"^\s*\|?[\s:|-]+\|?\s*$", lines[index + 1]) \
                and "-" in lines[index + 1]:
            header = table_cells(line)
            columns = [number for number, cell in enumerate(header) if LABEL_CELL.match(cell)]
            index += 2
            while index < len(lines) and lines[index].strip().startswith("|"):
                cells = table_cells(lines[index])
                items += [item for column in columns if column < len(cells) for item in split_inline(cells[column])]
                index += 1
            continue
        found = LABEL_LINE.search(line)
        if found:
            rest = found.group("rest").strip().strip("*").strip()
            whole_line = not line[:found.start("lead")].strip()
            if found.group("sep") in (":", "：") and (not rest or rest.endswith((":", "："))):
                listed, index = bullets_after(lines, index + 1)
                items += listed
                continue
            if found.group("sep") == "" and whole_line:
                listed, index = bullets_after(lines, index + 1)
                items += listed
                continue
            if rest:
                items += split_inline(rest)
        index += 1
    return list(dict.fromkeys(item for item in items
                              if not NOTHING.match(item.strip()) and (item_anchors(item) or terms(item))))


def named_with_command(entry: dict, reply: str) -> bool:
    spans = [span.lower() for span in SPAN.findall(reply) if " " in span.strip()]
    if entry["kind"] == "run":
        return run_reported(entry, reply)
    if entry["kind"] == "request":
        keys = [entry["host"] or entry.get("segment", "")[:40].lower()]
    else:
        keys = entry["terms"]
    return any(key and key in span for span in spans for key in keys)


def describe(entry: dict, now: float) -> str:
    minutes = int((now - entry["opened"]) // 60)
    if entry["kind"] == "run":
        return f"- 작업 {entry.get('source') or '?'} 실패 '{entry['said']}' ({minutes}분 전)"
    if entry["kind"] == "request":
        return f"- {entry['target']} 요청 실패 '{entry['said']}' ({minutes}분 전): `{entry['hint']}`"
    return f"- 에이전트가 확인하지 않고 넘긴 '{entry['key'][:120]}' (작업 {entry.get('source') or '?'}, {minutes}분 전)"


def run_reported(entry: dict, reply: str) -> bool:
    return any(name and name in reply for name in entry.get("names", []))


def on_stop(payload: dict, now: float) -> dict | None:
    if not ledger_path(payload).exists():
        return None
    reply = str(payload.get("last_assistant_message") or "")
    with ledger(payload) as state:
        state["entries"] = [entry for entry in open_entries(state, now)
                            if not (entry["kind"] == "run" and run_reported(entry, reply))]
        entries = list(state["entries"])
        last_prompt = state["last_prompt"]
        keys = sorted(entry["key"] for entry in entries)
        held_before = state["held"]
        state["held"] = []
        if not entries:
            return None
        if STOP_ORDER.search(last_prompt) and all(named_with_command(entry, reply) for entry in entries):
            return None
        if payload.get("stop_hook_active") and set(keys) <= set(held_before):
            state["held"] = held_before
            return None
        state["held"] = keys
    return {"decision": "block", "reason": STOP_HELD.format(entries="\n".join(describe(e, now) for e in entries))}


def agent_report(payload: dict) -> tuple[str, list[str]]:
    commands, handback = [], ""
    path = Path(str(payload.get("agent_transcript_path") or "")).expanduser()
    if path.is_file():
        with open(path, "rb") as handle:
            for raw in handle:
                if b'"tool_use"' not in raw:
                    continue
                try:
                    entry = json.loads(raw)
                except ValueError:
                    continue
                message = entry.get("message") if isinstance(entry, dict) else None
                content = message.get("content") if isinstance(message, dict) else None
                for block in content if isinstance(content, list) else []:
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    if block.get("name") == "Bash":
                        commands.append(str((block.get("input") or {}).get("command") or ""))
                    elif block.get("name") in ("SubagentHandback", "StructuredOutput"):
                        handback = "\n".join(strings(block.get("input")))
    report = str(payload.get("last_assistant_message") or "")
    if not unverified_items(report) and handback:
        report = handback
    return report, commands


def squeeze(text: str) -> str:
    return " ".join(text.split())


def backed(item: str, commands: list[str]) -> bool:
    if not REASON.search(item):
        return False
    subject = [term.lower() for term in terms(SPAN.sub(" ", item)) + KOREAN_TERM.findall(SPAN.sub(" ", item))]
    ran = [squeeze(command) for command in commands]
    for span in (squeeze(span) for span in SPAN.findall(item) if " " in span.strip()):
        if any(span in command for command in ran) and any(term in span.lower() for term in subject):
            return True
    return False


def on_subagent_stop(payload: dict) -> dict | None:
    if payload.get("stop_hook_active"):
        return None
    report, commands = agent_report(payload)
    bare = [item for item in unverified_items(report) if not backed(item, commands)]
    if not bare:
        return None
    return {"decision": "block", "reason": SUBAGENT_HELD.format(items="; ".join(f"'{item[:120]}'" for item in bare))}


def handle(payload: dict, now: float) -> dict | None:
    if not isinstance(payload, dict):
        return None
    event = payload.get("hook_event_name")
    if event == "SubagentStop":
        return on_subagent_stop(payload)
    if payload.get("agent_id"):
        return None
    if not isinstance(payload.get("tool_input") or {}, dict):
        return None
    if event in ("PostToolUse", "PostToolUseFailure") and payload.get("tool_name") == "Bash":
        return on_bash(payload, now)
    if event in ("PostToolUse", "PostToolUseFailure") and payload.get("tool_name") == "WebFetch":
        return on_web_fetch(payload, now)
    if event == "UserPromptSubmit":
        return on_prompt(payload, now)
    if event == "Stop":
        return on_stop(payload, now)
    return None


def main() -> int:
    try:
        said = handle(json.loads(sys.stdin.read() or "{}"), time.time())
    except Exception as failed:
        print(f"open-checks: {type(failed).__name__}: {failed}", file=sys.stderr)
        return 0
    if said:
        print(json.dumps(said, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
