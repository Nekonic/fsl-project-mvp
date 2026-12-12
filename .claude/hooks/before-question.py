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
LONGEST_QUESTION = 450
FEWEST_STEPS = 2
FEWEST_RECORD_STEPS = 3
NEAR_LINES = 3
LABELS = {"동작": "동작:", "길": "일어나는 길:", "시나리오": "시나리오:", "동기": "동기:", "규칙": "규칙:"}
BY_ACCIDENT = re.compile(r"실수로")
ON_PURPOSE = re.compile(r"일부러")
BREAKING = re.compile(r"망가뜨|파괴")
STEP = re.compile(r"(?:^|\s)\d{1,2}[.)]\s")
FEWEST_STEP_CITATIONS = 2
CITED_QUOTE = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w-]+\.[A-Za-z]{1,5}):(\d+)\s*`([^`\n]+)`")
RULE_SOURCE = re.compile(r"CLAUDE\.md|DECISIONS")
CODE_LIKE = re.compile(
    r"`|\b[a-z][a-z0-9]*_[a-z0-9_]+\b|\b[a-z]+[A-Z][A-Za-z]+\b|(?:[\w-]+/)+[\w-]+\.[A-Za-z]{1,5}|\b[\w-]+\.(?:py|ts|tsx|sh|yaml|json|md)\b")
WHY = (
    "2026-12-12에 점검 에이전트가 적은 질문을 직접 확인하지 않고 옮겼다가 사용자가 세 번 되물었습니다: "
    "\"이게 가능한지부터 근거를 가져와\", \"일목요연하게 다시\", \"너 메커니즘 다시보고와\", \"차라리 시나리오를 정확하게 해놔\", \"재현하지 말고 말로 하라고\", \"코드를 보지말고 … 시나리오로 풀어서 설명해보라고\", \"그건 이 시스템 파괘하려는 사람만 하는 거잖아 구분하라고\". 실수를 버전 단위가 아니라 "
    "요청 단위로 잘못 적었고, 기록된 규칙으로 정할 수 있는 것을 물었습니다. 사용자: \"하네스좀 업그레이드 … 앞으로 이런일 안나오게\" "
    "(DECISIONS 2026-12-12)."
)
NO_RECORD = (
    "질문 기록 {record}이(가) 없거나 30분보다 오래됐습니다. 묻기 전에 질문마다 이 파일에 '## <header>' 절을 쓰세요. "
    "절에는 세 줄이 있어야 합니다: '동작:' 그 동작을 정하는 코드나 문서를 직접 열어 본 파일:줄 `그 줄의 글` 인용, "
    "'일어나는 길:' 누가 무엇을 해서 그 상황이 생기는지와 그것이 가능하다는 파일:줄 `인용`, "
    "'시나리오:' 누가 어느 화면이나 명령에서 무엇을 하고 플랫폼이 무엇을 기록해 결과에 무엇이 나오는지 번호 단계 셋 이상, "
    "단계마다 그 단계를 정하는 코드의 파일:줄 `인용`(둘 이상; 라운드를 돌려 재현하지 않고 코드를 읽어 말로 씀), "
    "'동기:' 실제 라운드에서 누가(학습자, AI 공격 봇, 방어자, 고객) 왜 그렇게 하는지, 셋 중 하나로: 플레이 중 실수로, "
    "플레이하며 일부러(얻는 것과 함께), 시스템을 망가뜨리려는 사람만; 셋째는 학습자 문제가 아니므로 묻지 않고 기록만 함, "
    "'규칙:' CLAUDE.md의 'Do not ask' 목록과 DECISIONS 맨 위 규칙 가운데 이것을 정하는 규칙이 없는 이유. "
    "질문 글에도 그 시나리오를 번호 단계로 씁니다(사용자는 질문 창만 볼 수 있음). "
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
        problems.append(f"질문이 {len(asked)}자: {LONGEST_QUESTION}자 안에서 시나리오 단계와 정할 것만 씀")
    if len(STEP.findall(asked)) < FEWEST_STEPS:
        problems.append(f"질문 글에 시나리오 번호 단계가 {FEWEST_STEPS}개보다 적음: 누가 무엇을 하면 결과에 무엇이 나오는지 1. 2. 로 씀")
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
    if len(STEP.findall("\n" + parts.get("시나리오", ""))) < FEWEST_RECORD_STEPS:
        problems.append(f"'시나리오:'에 번호 단계가 {FEWEST_RECORD_STEPS}개보다 적음")
    steps_cited = CITED_QUOTE.findall(parts.get("시나리오", ""))
    if len(steps_cited) < FEWEST_STEP_CITATIONS:
        problems.append(f"'시나리오:'에 코드 인용이 {FEWEST_STEP_CITATIONS}개보다 적음: 단계마다 파일:줄 `인용`")
    elif "시나리오" in parts:
        problems += [f"시나리오: {problem}" for problem in citation_problems(parts["시나리오"], root, opened)]
    motive = parts.get("동기", "")
    if BREAKING.search(motive) and not (BY_ACCIDENT.search(motive) or ON_PURPOSE.search(motive)):
        problems.append("시스템을 망가뜨리려는 사람만 하는 일은 학습자 문제가 아님: 묻지 말고 DECISIONS 2026-12-12의 구분대로 기록만 함")
    elif not (BY_ACCIDENT.search(motive) or ON_PURPOSE.search(motive)):
        problems.append("'동기:' 줄이 실제 라운드에서 누가 왜 하는지(플레이 중 실수로, 플레이하며 일부러, 시스템을 망가뜨리려는 사람만)를 적지 않음")
    elif ON_PURPOSE.search(motive) and not BY_ACCIDENT.search(motive) and not re.search(r"얻|이득", motive):
        problems.append("플레이하며 일부러 하는 일인데 '동기:'에 학습자가 그걸로 얻는 것이 없음: 얻는 게 없으면 시스템을 망가뜨리려는 사람의 일임")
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
