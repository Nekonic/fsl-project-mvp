#!/usr/bin/env python3

import json
import os
import re
import sys
import time
from pathlib import Path

WORK = Path(os.environ.get("CR_WORK_DIR") or Path.home() / ".cache/fsl-work")
RECORD = "questions.md"
OLDEST_SECONDS = 30 * 60
TAIL_BYTES = 4_000_000
LONGEST_QUESTION = 220
NEAR_LINES = 3
LABELS = {"동작": "동작:", "길": "일어나는 길:", "규칙": "규칙:"}
CITED_QUOTE = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w-]+\.[A-Za-z]{1,5}):(\d+)\s*`([^`\n]+)`")
RULE_SOURCE = re.compile(r"CLAUDE\.md|DECISIONS")
CODE_LIKE = re.compile(
    r"`|\b[a-z][a-z0-9]*_[a-z0-9_]+\b|\b[a-z]+[A-Z][A-Za-z]+\b|(?:[\w-]+/)+[\w-]+\.[A-Za-z]{1,5}|\b[\w-]+\.(?:py|ts|tsx|sh|yaml|json|md)\b")
WHY = (
    "2026-12-12에 점검 에이전트가 적은 질문을 직접 확인하지 않고 옮겼다가 사용자가 세 번 되물었습니다: "
    "\"이게 가능한지부터 근거를 가져와\", \"일목요연하게 다시\", \"너 메커니즘 다시보고와\". 실수를 버전 단위가 아니라 "
    "요청 단위로 잘못 적었고, 기록된 규칙으로 정할 수 있는 것을 물었습니다. 사용자: \"하네스좀 업그레이드 … 앞으로 이런일 안나오게\" "
    "(DECISIONS 2026-12-12)."
)
NO_RECORD = (
    "질문 기록 {record}이(가) 없거나 30분보다 오래됐습니다. 묻기 전에 질문마다 이 파일에 '## <header>' 절을 쓰세요. "
    "절에는 세 줄이 있어야 합니다: '동작:' 그 동작을 정하는 코드나 문서를 직접 열어 본 파일:줄 `그 줄의 글` 인용, "
    "'일어나는 길:' 누가 무엇을 해서 그 상황이 생기는지와 그것이 가능하다는 파일:줄 `인용`, "
    "'규칙:' CLAUDE.md의 'Do not ask' 목록과 DECISIONS 맨 위 규칙 가운데 이것을 정하는 규칙이 없는 이유. "
    "규칙으로 정해지면 묻지 말고 정해서 보고합니다. " + WHY
)


def record_sections(text: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    title = None
    for line in text.splitlines():
        if line.startswith("## "):
            title = line[3:].strip()
            sections[title] = ""
        elif title is not None:
            sections[title] += line + "\n"
    return sections


def labelled(section: str) -> dict[str, str]:
    found: dict[str, str] = {}
    current = None
    for line in section.splitlines():
        stripped = line.strip().lstrip("-* ").strip()
        started = next((key for key, label in LABELS.items() if stripped.startswith(label)), None)
        if started:
            current = started
            found[current] = stripped[len(LABELS[started]):].strip() + "\n"
        elif current:
            found[current] += stripped + "\n"
    return found


def quote_holds(root: Path, name: str, line: int, quote: str) -> bool:
    path = root / name
    if not path.is_file():
        return False
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    if line < 1 or line > len(lines):
        return False
    near = "\n".join(lines[max(0, line - 1 - NEAR_LINES):line + NEAR_LINES])
    return " ".join(quote.split()) in " ".join(near.split())


def session_tool_inputs(transcript: str) -> str | None:
    path = Path(transcript or "")
    if not path.is_file():
        return None
    with path.open("rb") as handle:
        handle.seek(max(0, path.stat().st_size - TAIL_BYTES))
        lines = handle.read().decode("utf-8", errors="replace").splitlines()
    inputs = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("type") != "assistant":
            continue
        content = (entry.get("message") or {}).get("content")
        inputs += [json.dumps(block.get("input", {}), ensure_ascii=False)
                   for block in content or [] if isinstance(block, dict) and block.get("type") == "tool_use"]
    return "\n".join(inputs)


def citation_problems(text: str, root: Path, opened: str | None) -> list[str]:
    problems = []
    cited = list(CITED_QUOTE.finditer(text))
    if not cited:
        return ["파일:줄 `인용`이 없음"]
    for match in cited:
        name, line, quote = match.group(1), int(match.group(2)), match.group(3)
        if not quote_holds(root, name, line, quote):
            problems.append(f"{name}:{line}의 앞뒤 {NEAR_LINES}줄에 `{quote[:40]}`이(가) 없음")
        elif opened is not None and Path(name).name not in opened:
            problems.append(f"{name}을(를) 이 세션에서 직접 열어 보지 않음(에이전트가 적어 온 인용은 안 됨)")
    return problems


def shown_text(question: dict) -> list[str]:
    texts = [str(question.get("question") or "")]
    for option in question.get("options") or []:
        if isinstance(option, dict):
            texts += [str(option.get("label") or ""), str(option.get("description") or "")]
    return texts


def asked_words() -> list[str]:
    try:
        return [line.strip() for line in (WORK / "asked-words.txt").read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return []


def question_problems(question: dict, sections: dict[str, str], root: Path, opened: str | None,
                      words: list[str]) -> list[str]:
    header = str(question.get("header") or "").strip()
    problems = []
    asked = str(question.get("question") or "")
    if len(asked) > LONGEST_QUESTION:
        problems.append(f"질문이 {len(asked)}자: {LONGEST_QUESTION}자 안에서 무엇을 정하는지와 그 결과만 쓰고 동작 설명은 답장 본문에")
    for text in shown_text(question):
        code = CODE_LIKE.search(text)
        if code:
            problems.append(f"사용자가 보는 글에 코드 이름 '{code.group(0)}': 뜻으로 풀어 씀")
        used = [word for word in words if word in text]
        if used:
            problems.append(f"사용자가 뜻을 물었던 말 {', '.join(used)}: 뜻으로 바꿔 씀")
    section = sections.get(header)
    if section is None:
        return problems + [f"질문 기록에 '## {header}' 절이 없음"]
    parts = labelled(section)
    for key in ("동작", "길"):
        if not parts.get(key, "").strip():
            problems.append(f"'{LABELS[key]}' 줄이 없음")
        else:
            problems += [f"{LABELS[key]} {problem}" for problem in citation_problems(parts[key], root, opened)]
    rules = parts.get("규칙", "")
    if not RULE_SOURCE.search(rules):
        problems.append("'규칙:' 줄이 CLAUDE.md나 DECISIONS의 어느 규칙을 봤는지 적지 않음")
    return problems


def verdict(payload: dict, now: float | None = None) -> str:
    questions = (payload.get("tool_input") or {}).get("questions") or []
    if not questions:
        return ""
    record = WORK / RECORD
    now = time.time() if now is None else now
    if not record.is_file() or now - record.stat().st_mtime > OLDEST_SECONDS:
        return NO_RECORD.format(record=record)
    sections = record_sections(record.read_text(encoding="utf-8", errors="replace"))
    root = Path(payload.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR") or ".")
    opened = session_tool_inputs(payload.get("transcript_path") or "")
    words = asked_words()
    found = []
    for question in questions:
        if not isinstance(question, dict):
            continue
        problems = question_problems(question, sections, root, opened, words)
        if problems:
            found.append(f"[{question.get('header')}] " + "; ".join(problems))
    if not found:
        return ""
    return ("질문을 보내기 전에 고칠 것: " + " / ".join(found) + f". 질문 기록은 {record}. " + WHY)


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        reason = verdict(payload)
    except Exception:
        return 0
    if reason:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": reason}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
