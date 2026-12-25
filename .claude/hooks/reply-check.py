#!/usr/bin/env python3

import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from wording_rules import (MASKED_WHY, MOST_ENGLISH_WORDS, QUOTED, SHOWN_ALREADY, WORK, asked_words, holds_masked, masked,
                           masked_names, thing_label, unexplained_words, word_counts)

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
MASKED_REPLY = "답장에 가릴 이름이 들어 있습니다. " + MASKED_WHY
MASKED_MEMORY = "메모리 파일 {files}에 가릴 이름이 들어 있습니다. 그 이름을 지우거나 '컨트롤러'로 바꿉니다. " + MASKED_WHY
FENCED = re.compile(r"```[^\n]*\n(.*?)```", re.S)
BEFORE_OR = re.compile(r"&&|;|\||\(|\{|\$\(")
AFTER_OR = re.compile(r"&&|;|\||\)|\}")
GUESSED = (
    "답장의 코드 블록이 같은 명령을 ||로 잇습니다(`{verb} … || {verb} …`). 경로나 계정을 모를 때 두 곳을 다 넣은 추측입니다. "
    "사용자가 돌릴 명령은 확인한 경로 하나만 쓰고, 모르면 그 경로를 찾는 명령을 먼저 드립니다. 어느 계정으로 돌릴지는 사용자가 "
    "정합니다. 사용자 12-21: \"야 개판으로 자꾸 할래?\", \"아니 그리고 root 에서 돌릴껀데 니가 뭔데\"."
)
MEMORY_FILES, MEMORY_WORDS = 17, 2_982
OVER_BUDGET = (
    "메모리가 user-orders #245의 예산을 넘었습니다: {over}. 메모리는 대화마다 읽혀 토큰을 씁니다. 상식, 이미 CLAUDE.md나 "
    "DECISIONS나 훅이 지키는 규칙은 넣지 않고, 넘친 만큼 지웁니다. 사용자 12-21: \"메모리에 넣는게 맞아? 야 너 그거 메모리에 "
    "넣어두면 그냥 공간만 차지하고 토큰만 나가는거아니야?\"."
)
NOTE = "reply-note"
LAST_REPLY = (
    "지난 답장의 표현 문제입니다. 이번 답장에서 같은 표현을 쓰지 않습니다. 지난 답장을 고쳐 보내거나 이 일을 답장에 적지 않습니다"
    "(사용자 12-25 \"출력되고 고치면 뭐하자는거야\"). {reason}"
)
MEMORY_ONLY = " 이 답장은 이미 사용자 화면에 나갔으니 다시 보내지 않습니다. 메모리만 고칩니다."
HOOK_CHECKOUT = Path(__file__).resolve().parents[2]
LABELLED = (
    "답장이 {label}을(를) 항목 이름으로 씁니다. '~것', '~곳' 대신 현업이 부르는 명사를 씁니다(지킬 곳 → 플래그 경로). "
    "사용자 12-24: \"지킬 곳 / 이런게 슬롭이라니까\"."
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


def leading_word(command: str) -> str:
    words = command.split()
    while words and (words[0] in ("sudo", "!") or re.match(r"^[A-Za-z_]\w*=", words[0])):
        words = words[1:]
    return words[0] if words else ""


def guessed_verb(reply: str) -> str:
    for block in FENCED.findall(reply):
        for line in block.splitlines():
            parts = line.split("||")
            for left, right in zip(parts, parts[1:]):
                verb = leading_word(BEFORE_OR.split(left)[-1])
                if verb and verb == leading_word(AFTER_OR.split(right)[0]):
                    return verb
    return ""


def wrong(reply: str, opened: str | None) -> str:
    unopened = unopened_citations(reply, opened)
    if unopened:
        return UNOPENED.format(files=", ".join(unopened))
    verb = guessed_verb(reply)
    return GUESSED.format(verb=verb) if verb else ""


def worded(reply: str, words: list[str], names: list[str]) -> str:
    if holds_masked(reply, names):
        return MASKED_REPLY
    prose = CODE.sub("", reply)
    english, korean = word_counts(QUOTED.sub(" ", prose))
    if english > MOST_ENGLISH_WORDS and english > korean:
        return ENGLISH_REPLY.format(english=english, korean=korean)
    count = questions(prose)
    if count > MOST_QUESTIONS:
        return TOO_MANY.format(count=count, most=MOST_QUESTIONS)
    label = thing_label(QUOTED.sub(" ", prose))
    if label:
        return LABELLED.format(label=f"'{label}'")
    unexplained = unexplained_words(prose, words)
    if unexplained:
        return UNEXPLAINED.format(words=", ".join(f"'{word}'" for word in unexplained))
    return ""


def verdict(reply: str, words: list[str], opened: str | None = None, names: list[str] | None = None) -> str:
    return worded(reply, words, masked_names() if names is None else names) or wrong(reply, opened)


def note_file(payload: dict) -> Path:
    session = re.sub(r"[^\w-]", "", str(payload.get("session_id") or ""))
    return WORK / f"{NOTE}-{session}.txt"


def told_next_turn(payload: dict) -> int:
    note = note_file(payload)
    if note.is_file():
        print(LAST_REPLY.format(reason=note.read_text(encoding="utf-8")))
        note.unlink()
    return 0


def memory_dir(payload: dict) -> Path | None:
    if os.environ.get("CR_MEMORY_DIR"):
        return Path(os.environ["CR_MEMORY_DIR"])
    transcript = payload.get("transcript_path")
    return Path(transcript).parent / "memory" if payload.get("hook_event_name") == "Stop" and transcript else None


def memory_verdict(directory: Path | None, names: list[str]) -> str:
    if directory is None or not directory.is_dir():
        return ""
    notes = {path.name: path.read_text(encoding="utf-8", errors="replace")
             for path in sorted(directory.iterdir()) if path.is_file()}
    holding = [masked(name, names) for name, text in notes.items() if holds_masked(name + "\n" + text, names)]
    if holding:
        return MASKED_MEMORY.format(files=", ".join(holding))
    words = sum(len(text.split()) for text in notes.values())
    over = [f"{what} {count:,}개, 예산 {most:,}개" for what, count, most in
            (("파일", len(notes), MEMORY_FILES), ("낱말", words, MEMORY_WORDS)) if count > most]
    return OVER_BUDGET.format(over=", ".join(over)) if over else ""


def catch_up(root: Path) -> None:
    def git(*arguments: str, timeout: float | None = 3) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "--no-optional-locks", "-C", str(root), *arguments], capture_output=True,
                              text=True, timeout=timeout)

    try:
        if git("symbolic-ref", "-q", "--short", "HEAD").stdout.strip() != "dev":
            return
        head, ahead = (git("rev-parse", "-q", "--verify", ref).stdout.strip()
                       for ref in ("HEAD^{commit}", "refs/remotes/origin/dev^{commit}"))
        if not head or not ahead or head == ahead or git("merge-base", "--is-ancestor", head, ahead).returncode:
            return
        if git("status", "--porcelain", "--untracked-files=no").stdout.strip():
            return
        git("merge", "--ff-only", "-q", ahead, timeout=None)
    except (OSError, subprocess.SubprocessError):
        return


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception:
        return 0
    if payload.get("hook_event_name") == "UserPromptSubmit":
        return told_next_turn(payload)
    if payload.get("hook_event_name") == "Stop":
        catch_up(HOOK_CHECKOUT)
    try:
        if payload.get("stop_hook_active"):
            return 0
        names = masked_names()
        reply = last_reply(payload)
        wording = worded(reply, asked_words(), names)
        if wording:
            note_file(payload).write_text(wording, encoding="utf-8")
        reason = wrong(reply, turn_tool_inputs(payload))
        reason = reason and reason + SHOWN_ALREADY
        if not reason:
            reason = memory_verdict(memory_dir(payload), names)
            reason = reason and reason + MEMORY_ONLY
    except Exception:
        return 0
    if reason:
        print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
