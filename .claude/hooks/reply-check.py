#!/usr/bin/env python3

import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from wording_rules import MOST_ENGLISH_WORDS, QUOTED, SHOWN_ALREADY, asked_words, unexplained_words, word_counts

TAIL_BYTES = 400_000
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)
QUESTION_ENDINGS = re.compile(r"(까요|습니까|인가요|은가요|는가요)(?![가-힣])")
ASKING_FOR = re.compile(r"주세요[^\n]*[?？]|[?？][^\n]*주세요")
MOST_QUESTIONS = 3
SENTENCE_END = re.compile(r"(?<=[.?？!。])\s+|\n+")
CITED = re.compile(r"(?<![\w/.-])((?:[\w-]+/)*[\w-]+\.[A-Za-z]{1,5}):\d+")
NOT_THE_USER = ("<task-notification>", "<system-reminder>")
NOT_A_READ = {"Write", "Agent", "Workflow", "SendMessage", "AskUserQuestion", "TaskCreate"}
ENGLISH_REPLY = (
    "답장이 영어로 쓰였습니다(코드, 경로, 주소, 따옴표 밖의 영어 낱말 {english}개, 한국어 낱말 {korean}개). 사용자에게 하는 "
    "답장은 한국어 합니다체 문장으로 씁니다. 영어는 파일 이름, 명령, 현업 용어(WAF, IDS, nginx, Kibana)에만 씁니다. "
    "에이전트 보고가 영어로 와도 한국어로 다시 씁니다. 사용자 12-19: \"에이젼트는 영어로 해도되는데 왜 나한테 영어로 해\"."
)
UNOPENED = (
    "답장이 이번 턴에 열어 보지 않은 파일을 근거로 듭니다: {files}. 남이 적어 온 파일:줄을 옮기지 말고, 그 파일을 Read나 "
    "grep으로 직접 확인한 뒤에 쓰거나, 확인하지 않았다고 쓰세요. 11-30에 에이전트가 적어 온 내용을 열어 보지 않고 사실처럼 "
    "전했다가 틀렸습니다."
)
TOO_MANY = (
    "답장이 한 번에 {count}가지를 묻습니다. 한 답장에서 묻는 결정은 {most}개까지입니다. 직접 정할 수 있는 것은 정해서 "
    "진행하고, 지금 막히는 {most}개만 물으세요."
)
UNEXPLAINED = (
    "답장이 사용자가 뜻을 물었던 말 {words}을(를) 풀이 없이 씁니다(~/.cache/fsl-work/asked-words.txt). 그 말 대신 뜻을 "
    "쓰거나, 같은 답장 안에서 무엇을 가리키는지 풀어 쓰세요."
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


def user_text(content) -> str | None:
    if isinstance(content, str):
        return content
    texts = [block.get("text", "") for block in content or [] if isinstance(block, dict) and block.get("type") == "text"]
    return "\n".join(texts) if texts else None


def turn_tool_input_list(payload: dict) -> list[str] | None:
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
        kind = entry.get("type")
        typed = user_text(content) if kind == "user" or (kind == "api-request-blob" and message.get("role") == "user") else None
        if typed is not None and not typed.lstrip().startswith(NOT_THE_USER):
            break
        if kind == "assistant" or (kind == "api-request-blob" and message.get("role") == "assistant"):
            inputs += [json.dumps(block.get("input", {}), ensure_ascii=False)
                       for block in content or [] if isinstance(block, dict) and block.get("type") == "tool_use"
                       and block.get("name") not in NOT_A_READ]
    return inputs


def turn_tool_inputs(payload: dict) -> str | None:
    inputs = turn_tool_input_list(payload)
    return None if inputs is None else "\n".join(inputs)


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


def verdict(reply: str, words: list[str], opened: str | None = None) -> str:
    prose = CODE.sub("", reply)
    english, korean = word_counts(QUOTED.sub(" ", prose))
    if english > MOST_ENGLISH_WORDS and english > korean:
        return ENGLISH_REPLY.format(english=english, korean=korean)
    unopened = unopened_citations(reply, opened)
    if unopened:
        return UNOPENED.format(files=", ".join(unopened))
    count = questions(prose)
    if count > MOST_QUESTIONS:
        return TOO_MANY.format(count=count, most=MOST_QUESTIONS)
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
        print(json.dumps({"decision": "block", "reason": reason + SHOWN_ALREADY}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
