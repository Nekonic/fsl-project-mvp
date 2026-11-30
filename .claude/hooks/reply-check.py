#!/usr/bin/env python3

import json
import os
import re
import sys
from pathlib import Path

WORDS = Path(os.environ.get("CR_WORK_DIR") or Path.home() / ".cache/fsl-work") / "asked-words.txt"
TAIL_BYTES = 400_000
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)
QUESTION_ENDINGS = re.compile(r"(까요|습니까|인가요|은가요|는가요)(?![가-힣])")
ASKING_FOR = re.compile(r"주세요[^\n]*[?？]|[?？][^\n]*주세요")
PARTS = {
    "무엇인지": re.compile(r"무엇|질문|결정할 것|정할 것|고를 것|선택지"),
    "영향": re.compile(r"영향|효과|바뀌는 것|달라지는 것|결과"),
    "추천": re.compile(r"추천|권장|제안|권고"),
    "답이 없으면": re.compile(r"(답|응답|대답|회신)(이|을)? ?없으면|답하지 않으면|말씀이 없으면"),
}
INSTRUCTION = (
    "답장이 사용자에게 묻는데 다음이 빠졌습니다: {missing}. 물을 때는 한 번에 네 가지를 씁니다: "
    "무엇을 정하는지, 그 선택의 영향, 추천안, 답이 없으면 어떻게 진행하는지. CLAUDE.md의 'Do not ask' 목록에 "
    "드는 일이면 묻지 말고 직접 정해 진행합니다. 답장을 고쳐 다시 쓰세요."
)
MOST_QUESTIONS = 3
SENTENCE_END = re.compile(r"(?<=[.?？!。])\s+|\n+")
RECOMMENDATION = re.compile(r"추천|권장|제안|권고")
BASIS = re.compile(r"\b[\w-]+(?:[./][\w-]+)+:\d+|`[^`\n]+`|https?://\S+|\"[^\"\n]{2,}\"|“[^”\n]{2,}”|「[^」\n]{2,}」")
RUN_REQUEST = re.compile(r"(실행|돌려|입력|붙여 ?넣어|쳐)\s?(해\s?)?주세요|실행하세요|돌리세요|입력하세요|붙여 ?넣으세요")
CHECKED = re.compile(r"(?<![안못] )(확인한 것|확인했|확인됨|확인된 것|검사한 것|본 것|봤)")
UNCHECKED = re.compile(r"확인하지 않|확인 안 |확인 못 |확인하지 못|안 본 것|못 본 것|보지 않은|미확인")
TOO_MANY = (
    "답장이 한 번에 {count}가지를 묻습니다. 한 답장에서 묻는 결정은 {most}개까지입니다. 직접 정할 수 있는 것은 "
    "정해서 진행하고, 남은 것 가운데 지금 막히는 {most}개만 물으세요."
)
NO_BASIS = (
    "답장이 묻는 질문의 추천에 근거가 없습니다: {lines}. 추천마다 같은 줄에 근거를 붙입니다: 파일:줄, "
    "명령과 그 결과(`...`), 또는 출처 인용(\"...\", URL). 근거를 대지 못하면 추천하지 말고 모른다고 쓰세요."
)
RUN_WITHOUT_SCOPE = (
    "답장이 사용자에게 명령을 실행하라고 하는데 {missing}이(가) 없습니다. 실행을 부탁할 때는 그 명령에 대해 "
    "확인한 것과 확인하지 않은 것을 함께 씁니다."
)
CITED = re.compile(r"(?<![\w/.-])((?:[\w-]+/)*[\w-]+\.[A-Za-z]{1,5}):\d+")
UNOPENED = (
    "답장이 이번 턴에 열어 보지 않은 파일을 근거로 듭니다: {files}. 남이 적어 온 파일:줄을 옮기지 말고, "
    "그 파일을 Read나 grep으로 직접 확인한 뒤에 쓰거나, 확인하지 않았다고 쓰세요."
)
UNEXPLAINED = (
    "답장이 사용자가 뜻을 물었던 말 {words}을(를) 풀이 없이 씁니다(~/.cache/fsl-work/asked-words.txt). "
    "같은 답장 안에서 무엇을 가리키는지 풀어 쓰거나, 그 말 대신 뜻을 쓰세요."
)


def last_reply(payload: dict) -> str:
    if isinstance(payload.get("last_assistant_message"), str):
        return payload["last_assistant_message"]
    path = Path(payload.get("transcript_path") or "")
    with path.open("rb") as transcript:
        transcript.seek(max(0, path.stat().st_size - TAIL_BYTES))
        lines = transcript.read().decode("utf-8", errors="replace").splitlines()
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        message = entry.get("message") or {}
        if entry.get("type") != "assistant" or message.get("role") != "assistant":
            continue
        content = message.get("content")
        texts = [content] if isinstance(content, str) else [
            block.get("text", "") for block in content or [] if isinstance(block, dict) and block.get("type") == "text"]
        text = "\n".join(texts).strip()
        if text:
            return text
    return ""


def turn_tool_inputs(payload: dict) -> str | None:
    path = Path(payload.get("transcript_path") or "")
    if not path.is_file():
        return None
    with path.open("rb") as transcript:
        transcript.seek(max(0, path.stat().st_size - TAIL_BYTES))
        lines = transcript.read().decode("utf-8", errors="replace").splitlines()
    inputs = []
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        message = entry.get("message") or {}
        content = message.get("content")
        if entry.get("type") == "user" and (isinstance(content, str) or any(
                isinstance(block, dict) and block.get("type") == "text" for block in content or [])):
            break
        if entry.get("type") == "assistant":
            inputs += [json.dumps(block.get("input", {}), ensure_ascii=False)
                       for block in content or [] if isinstance(block, dict) and block.get("type") == "tool_use"]
    return "\n".join(inputs)


def unopened_citations(reply: str, opened: str | None) -> list[str]:
    if opened is None:
        return []
    cited = {match.group(1) for match in CITED.finditer(reply)}
    return sorted(name for name in cited if Path(name).name not in opened)


def asks(prose: str) -> bool:
    stripped = prose.rstrip()
    return (stripped.endswith(("?", "？")) or bool(QUESTION_ENDINGS.search(prose))
            or bool(ASKING_FOR.search(prose)))


def questions(prose: str) -> int:
    return sum(1 for sentence in SENTENCE_END.split(prose) if sentence.strip() and asks(sentence))


def unsupported_recommendations(reply: str) -> list[str]:
    return [line.strip()[:60] for line in reply.splitlines()
            if RECOMMENDATION.search(CODE.sub("", line)) and not BASIS.search(line)]


def run_scope_missing(reply: str, prose: str) -> list[str]:
    if "`" not in reply or not RUN_REQUEST.search(prose):
        return []
    return [name for name, pattern in (("확인한 것", CHECKED), ("확인하지 않은 것", UNCHECKED))
            if not pattern.search(prose)]


def missing_parts(prose: str) -> list[str]:
    return [name for name, pattern in PARTS.items() if not pattern.search(prose)]


def explained(word: str, prose: str) -> bool:
    quoted = re.escape(word)
    return bool(re.search(
        rf"{quoted}['\"”’]?\s*(\(|:|—|=)"
        rf"|{quoted}['\"”’]?(이?란|이라는 것은|은|는|이라 함은)\s[^.\n]{{0,80}}(뜻|말합니다|가리킵니다|의미|것입니다|것이다)",
        prose))


def unexplained_words(prose: str, words: list[str]) -> list[str]:
    return [word for word in words if word in prose and not explained(word, prose)]


def asked_words(path: Path = WORDS) -> list[str]:
    try:
        return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return []


def verdict(reply: str, words: list[str], opened: str | None = None) -> str:
    prose = CODE.sub("", reply)
    unopened = unopened_citations(reply, opened)
    if unopened:
        return UNOPENED.format(files=", ".join(unopened))
    if asks(prose):
        count = questions(prose)
        if count > MOST_QUESTIONS:
            return TOO_MANY.format(count=count, most=MOST_QUESTIONS)
        missing = missing_parts(prose)
        if missing:
            return INSTRUCTION.format(missing=", ".join(missing))
        unsupported = unsupported_recommendations(reply)
        if unsupported:
            return NO_BASIS.format(lines=" / ".join(f"'{line}'" for line in unsupported))
    scope = run_scope_missing(reply, prose)
    if scope:
        return RUN_WITHOUT_SCOPE.format(missing=", ".join(scope))
    unexplained = unexplained_words(prose, words)
    if unexplained:
        return UNEXPLAINED.format(words=", ".join(f"'{word}'" for word in unexplained))
    return ""


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        if payload.get("stop_hook_active"):
            return 0
        reason = verdict(last_reply(payload), asked_words(), turn_tool_inputs(payload))
    except Exception:
        return 0
    if reason:
        print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
