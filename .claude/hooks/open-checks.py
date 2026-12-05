#!/usr/bin/env python3

import fcntl
import json
import os
import re
import sys
import time
from contextlib import contextmanager
from pathlib import Path

EXPIRE_SECONDS = 2 * 3600
OUTPUT_FILE_BYTES = 2_000_000
FAILURE = re.compile(
    r"HTTP/\S+ [45]\d\d|HTTP Error [45]\d\d|\b[45]\d\d (?:Client|Server) Error|URLError|Connection refused"
    r"|timed out|Could not resolve|No route to host|curl: \(\d+\)|^\s*[45]\d\d\s*$", re.M)
SUCCESS = re.compile(r"HTTP/\S+ 2\d\d|(?:^|\s)2\d\d\s*$", re.M)
SKIP = re.compile(r"bin/verify|pytest|bin/acceptance|bin/cloud")
URL = re.compile(r"https?://([A-Za-z0-9.-]+)(?::\d+)?[^\s'\"\\)<>`]*")
NAMED_HOST = re.compile(r"Could not resolve host: ([A-Za-z0-9.-]+)|Failed to connect to ([A-Za-z0-9.-]+) port")
LABEL = (r"(?:확인\s?(?:하지\s?)?(?:못|안)\s?(?:한|된)\s?(?:것|항목|부분)|미확인|미검증|unverified|not verified"
         r"|could(?: not|n't) (?:verify|check)|still unverified)")
LABEL_LINE = re.compile(LABEL + r"(?:\s*\([^)\n]*\))?\s*\**\s*(?:[:：]|은|는|$)\s*\**\s*(.*)$", re.I)
LABEL_CELL = re.compile(LABEL, re.I)
INTRODUCES_LIST = re.compile(r"^(?:.*[:：]|(?:[0-9]+|한|두|세|네|다섯|여섯)\s?가지(?:입니다|예요|임)?[.:]?|(?:the )?following.*)$", re.I)
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)$")
SPAN = re.compile(r"`([^`\n]+)`")
NOTHING = re.compile(r"^(?:없음|없습니다|none|nothing|n/?a|—|-|–)?[.。]?$", re.I)
STOP_ORDER = re.compile(r"하지 말고|멈춰|그만")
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
PREDICATE_ENDINGS = ("다", "요", "지", "고", "서", "음", "함")
PROBE_HINT = "run `.claude/bin/probe {url}` before switching target or naming a cause"
REQUEST_OPENED = (
    "{host}: this request failed ({said}) and nobody has looked at who answered. " + PROBE_HINT +
    ". It resends the same request three times with curl and three with Python urllib, prints status, server, "
    "cf-ray and the body, then asks the origin; a later 2xx from {host} also clears it. Why: on 2026-12-05 one "
    "urllib 403 became \"Cloudflare refused it\" with no second look (the user: \"인터넷 문제인지 waf에서 막은지도 "
    "확인안했어?\"). DECISIONS 2026-12-05, check 14."
)
ITEMS_OPENED = (
    "The agent report ({source}) lists these as not checked: {items}. Each stays open, and the reply is held, until "
    "a Bash command that touches it runs (read-only means: ~/.cache/fsl-work/osc/bin/openstack, curl, read-only "
    "ssh, git, grep). Why: on 2026-12-05 all five such items were checkable (the user: \"확인하지 못한 것은 니가 "
    "제대로 확인을 안한거잖아\"). DECISIONS 2026-12-05, check 14."
)
STOP_HELD = (
    "확인하지 않은 것이 남아 있어 답장을 보낼 수 없습니다.\n{entries}\n"
    "요청 실패는 `.claude/bin/probe <url>`로 같은 요청을 다시 보내 누가 답했는지(server, cf-ray, 본문) 보거나, 같은 "
    "주소에서 2xx를 받으면 지워집니다. 에이전트가 넘긴 항목은 그 항목을 확인하는 명령(osc openstack CLI, curl, 읽기 "
    "전용 ssh, git, grep)을 돌리면 지워집니다. 2시간이 지나면 저절로 닫힙니다. 결과를 보고 쓰세요. 12-05에 403 한 번으로 "
    "'Cloudflare가 거부'라고 썼고(사용자: \"인터넷 문제인지 waf에서 막은지도 확인안했어?\"), 확인할 수 있는 다섯 가지를 "
    "'확인하지 못한 것'으로 넘겼습니다(\"확인하지 못한 것은 니가 제대로 확인을 안한거잖아\"). DECISIONS 2026-12-05 14번. "
    "사용자가 멈추라고 한 턴이면 항목마다 돌릴 명령을 백틱으로 같은 줄에 쓰면 통과합니다."
)
SUBAGENT_HELD = (
    "Your report lists items as not checked without the check behind them: {items}. For each, either run a "
    "read-only command that checks it (the OpenStack CLI under ~/.cache/fsl-work/osc, curl, read-only ssh, git, grep) "
    "and write the result as a fact, or keep it with the command you ran in backticks on the same line and why it "
    "cannot settle it here (needs the user's machine, changes state, or takes over 2 minutes). Why: on 2026-12-05 all "
    "five items an agent called unverified were checkable (DECISIONS 2026-12-05, check 14)."
)


def work_dir() -> Path:
    return Path(os.environ.get("CR_WORK_DIR") or Path.home() / ".cache/fsl-work")


def ledger_path(payload: dict) -> Path:
    session = re.sub(r"[^A-Za-z0-9_-]", "", str(payload.get("session_id") or "unknown")) or "unknown"
    return work_dir() / "open-checks" / f"{session}.json"


@contextmanager
def ledger(payload: dict):
    path = ledger_path(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.seek(0)
        try:
            state = json.loads(handle.read() or "{}")
        except ValueError:
            state = {}
        state.setdefault("entries", [])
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


def hosts_in(text: str) -> list[str]:
    return list(dict.fromkeys(match.group(1).lower() for match in URL.finditer(text)))


def first_url(text: str, host: str) -> str:
    for match in URL.finditer(text):
        if match.group(1).lower() == host:
            return match.group(0)
    return f"https://{host}/"


def failed_hosts(command: str, output: str) -> list[str]:
    named = [host.lower() for match in NAMED_HOST.finditer(output) for host in match.groups() if host]
    return list(dict.fromkeys(named)) or hosts_in(command) or hosts_in(output)


def terms(text: str) -> list[str]:
    plain = SPAN.sub(r" \1 ", text)
    latin = [term.lower().strip(".:/-") for term in LATIN_TERM.findall(plain)]
    latin = [term for term in latin if len(term) >= 3 and term not in GENERIC_TERMS] + NUMBER_TERM.findall(plain)
    korean = [term for term in KOREAN_TERM.findall(plain) if not term.endswith(PREDICATE_ENDINGS)]
    return list(dict.fromkeys(latin or korean))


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
            columns = [number for number, cell in enumerate(header) if LABEL_CELL.search(cell)]
            index += 2
            while index < len(lines) and lines[index].strip().startswith("|"):
                cells = table_cells(lines[index])
                items += [item for column in columns if column < len(cells) for item in split_inline(cells[column])]
                index += 1
            continue
        found = LABEL_LINE.search(line)
        if found:
            rest = found.group(1).strip().strip("*").strip()
            if rest and not INTRODUCES_LIST.match(rest):
                items += split_inline(rest)
            else:
                index += 1
                while index < len(lines) and not lines[index].strip():
                    index += 1
                while index < len(lines) and BULLET.match(lines[index]):
                    items.append(BULLET.match(lines[index]).group(1).strip())
                    index += 1
                continue
        index += 1
    return list(dict.fromkeys(item for item in items if not NOTHING.match(item.strip())))


def open_entries(state: dict, now: float) -> list[dict]:
    state["entries"] = [entry for entry in state["entries"] if now - entry["opened"] < EXPIRE_SECONDS]
    return state["entries"]


def clears(entry: dict, command: str, output: str) -> bool:
    lowered = command.lower()
    if entry["kind"] == "request":
        host = entry["key"]
        if host not in hosts_in(command) and host not in lowered:
            return False
        if "probe" in lowered:
            return True
        return host in hosts_in(command) and bool(SUCCESS.search(output)) and not FAILURE.search(output)
    return any(term in lowered for term in entry["terms"])


def on_bash(payload: dict, now: float) -> dict | None:
    command = str((payload.get("tool_input") or {}).get("command") or "")
    output = tool_output(payload)
    opened = []
    with ledger(payload) as state:
        entries = open_entries(state, now)
        state["entries"] = [entry for entry in entries if not clears(entry, command, output)]
        is_probe = "probe" in command.lower()
        if not is_probe and not SKIP.search(command) and FAILURE.search(output):
            said = FAILURE.search(output).group(0).strip()
            keys = {entry["key"] for entry in state["entries"]}
            for host in failed_hosts(command, output):
                url = first_url(command, host) if host in hosts_in(command) else first_url(output, host)
                if host not in keys:
                    state["entries"].append({"kind": "request", "key": host, "url": url, "said": said,
                                             "opened": now})
                opened.append(REQUEST_OPENED.format(host=host, said=said, url=url))
    if not opened:
        return None
    return {"hookSpecificOutput": {"hookEventName": payload.get("hook_event_name", "PostToolUse"),
                                   "additionalContext": "\n".join(opened)}}


def notification_text(prompt: str) -> tuple[str, str]:
    task = re.search(r"<task-id>(.*?)</task-id>", prompt)
    source = task.group(1) if task else ""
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
    try:
        return source, "\n".join(strings(json.loads(raw)))
    except ValueError:
        return source, last_assistant_text(raw) if raw.startswith("{") else raw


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
        source, text = notification_text(prompt)
        items = unverified_items(text)
        keys = {entry["key"] for entry in state["entries"]}
        for item in items:
            if item not in keys:
                state["entries"].append({"kind": "item", "key": item, "source": source, "terms": terms(item),
                                         "opened": now})
    if not items:
        return None
    listed = "; ".join(f"'{item}'" for item in items)
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                   "additionalContext": ITEMS_OPENED.format(source=source or "?", items=listed)}}


def named_with_command(entry: dict, reply: str) -> bool:
    spans = [span.lower() for span in SPAN.findall(reply) if " " in span.strip()]
    keys = [entry["key"]] if entry["kind"] == "request" else entry["terms"]
    return any(key in span for span in spans for key in keys)


def describe(entry: dict, now: float) -> str:
    minutes = int((now - entry["opened"]) // 60)
    if entry["kind"] == "request":
        return f"- {entry['key']} 요청 실패 '{entry['said']}' ({minutes}분 전): `.claude/bin/probe {entry['url']}`"
    return f"- 에이전트가 확인하지 않고 넘긴 '{entry['key'][:120]}' (작업 {entry.get('source') or '?'}, {minutes}분 전)"


def on_stop(payload: dict, now: float) -> dict | None:
    if not ledger_path(payload).exists():
        return None
    reply = str(payload.get("last_assistant_message") or "")
    with ledger(payload) as state:
        entries = list(open_entries(state, now))
        last_prompt = state.get("last_prompt", "")
    if not entries:
        return None
    if STOP_ORDER.search(last_prompt) and all(named_with_command(entry, reply) for entry in entries):
        return None
    return {"decision": "block", "reason": STOP_HELD.format(entries="\n".join(describe(e, now) for e in entries))}


def agent_report(payload: dict) -> tuple[str, list[str]]:
    commands, handback = [], ""
    path = Path(str(payload.get("agent_transcript_path") or "")).expanduser()
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            content = (entry.get("message") or {}).get("content")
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


def backed(item: str, commands: list[str]) -> bool:
    spans = [span.strip() for span in SPAN.findall(item) if " " in span.strip()]
    ran = any(span[:20] in command for span in spans for command in commands)
    return ran and bool(REASON.search(item))


def on_subagent_stop(payload: dict) -> dict | None:
    report, commands = agent_report(payload)
    bare = [item for item in unverified_items(report) if not backed(item, commands)]
    if not bare:
        return None
    return {"decision": "block", "reason": SUBAGENT_HELD.format(items="; ".join(f"'{item[:120]}'" for item in bare))}


def handle(payload: dict, now: float) -> dict | None:
    event = payload.get("hook_event_name")
    if event == "SubagentStop":
        return on_subagent_stop(payload)
    if payload.get("agent_id"):
        return None
    if event in ("PostToolUse", "PostToolUseFailure") and payload.get("tool_name") == "Bash":
        return on_bash(payload, now)
    if event == "UserPromptSubmit":
        return on_prompt(payload, now)
    if event == "Stop":
        return on_stop(payload, now)
    return None


def main() -> int:
    try:
        said = handle(json.loads(sys.stdin.read() or "{}"), time.time())
    except Exception:
        return 0
    if said:
        print(json.dumps(said, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
