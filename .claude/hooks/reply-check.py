#!/usr/bin/env python3

import json
import os
import re
import sys
import time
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
}
INSTRUCTION = (
    "답장이 사용자에게 묻는데 다음이 빠졌습니다: {missing}. 물을 때는 무엇을 정하는지, 그 선택의 영향, 근거를 붙인 "
    "추천안을 함께 씁니다. 사용자가 정할 결정은 산문 질문 대신 AskUserQuestion 선택지로 묻고 추천안을 맨 앞에 둡니다"
    "(사용자 12-06 \"결정 필요한거 채팅으로 그냥 해라\"). CLAUDE.md의 'Do not ask' 목록에 드는 일이면 묻지 말고 직접 "
    "정해 진행합니다. 사용자가 답장만 읽고 바로 정할 수 있게 하려는 규칙입니다(DECISIONS 2026-11-28 5번). 묻는 문장이 "
    "아닌데 걸렸다면(남의 말 인용 등) 그 부분을 백틱 안에 두면 검사에서 빠집니다."
)
MOST_QUESTIONS = 3
SENTENCE_END = re.compile(r"(?<=[.?？!。])\s+|\n+")
RECOMMENDATION = re.compile(r"추천|권장|제안|권고")
BASIS = re.compile(r"\b[\w-]+(?:[./][\w-]+)+:\d+|`[^`\n]+`|https?://\S+|\"[^\"\n]{2,}\"|“[^”\n]{2,}”|「[^」\n]{2,}」")
RUN_REQUEST = re.compile(r"(실행|돌려|입력|붙여 ?넣어|쳐)\s?(해\s?)?주세요|실행하세요|돌리세요|입력하세요|붙여 ?넣으세요")
CHECKED = re.compile(r"(?<![안못] )(확인한 것|확인했|확인됨|확인된 것|검사한 것|본 것|봤)|(?<!미)확인(?: 결과)?\s*\**\s*[:|]")
UNCHECKED = re.compile(r"확인하지 않|확인 안 |확인 못 |확인하지 못|안 본 것|못 본 것|보지 않은|미확인")
TOO_MANY = (
    "답장이 한 번에 {count}가지를 묻습니다. 한 답장에서 묻는 결정은 {most}개까지입니다. 직접 정할 수 있는 것은 "
    "정해서 진행하고, 나머지 가운데 지금 막히는 {most}개만 물으세요. 한 번에 여러 개를 물어 답하기 어려웠던 "
    "일에서 나온 규칙입니다(DECISIONS 2026-11-30 12번)."
)
NO_BASIS = (
    "답장이 묻는 질문의 추천에 근거가 없습니다: {lines}. 추천마다 같은 줄에 근거를 붙입니다: 파일:줄, "
    "명령과 그 결과(`...`), 또는 출처 인용(\"...\", URL). 근거를 대지 못하면 추천하지 말고 모른다고 쓰세요. "
    "사용자가 추천을 믿고 고르기 때문입니다(DECISIONS 2026-11-30 12번)."
)
RUN_WITHOUT_SCOPE = (
    "답장이 사용자에게 명령을 실행하라고 하는데 {missing}이(가) 없습니다. 실행을 부탁할 때는 그 명령에 대해 "
    "확인한 내용과 확인하지 못한 내용을 함께 씁니다. 사용자가 그 명령을 어디까지 믿고 돌려도 되는지 알게 하려는 "
    "규칙입니다(DECISIONS 2026-11-30 12번)."
)
CITED = re.compile(r"(?<![\w/.-])((?:[\w-]+/)*[\w-]+\.[A-Za-z]{1,5}):\d+")
NOT_THE_USER = ("<task-notification>", "<system-reminder>")
UNOPENED = (
    "답장이 이번 턴에 열어 보지 않은 파일을 근거로 듭니다: {files}. 남이 적어 온 파일:줄을 옮기지 말고, "
    "그 파일을 Read나 grep으로 직접 확인한 뒤에 쓰거나, 확인하지 않았다고 쓰세요. 11-30에 에이전트가 적어 온 "
    "내용을 열어 보지 않고 사실처럼 전했다가 틀렸습니다(사용자: \"대책을 니가 세웠잖아\")."
)
SECRET_REASSURANCE = re.compile(
    r"(비밀번호|패스워드|토큰|비밀 ?키|개인 ?키|키 파일|secret|password|token)[^.\n]{0,40}?"
    r"(출력|찍|노출|보이|보여|남기|남겨|적|읽어 ?보|열어 ?보)[^.\n]{0,6}?(지 ?않|지 ?않았|지 ?않는|않았|않고|않습|않음|안 ?했|안 ?함|안 ?함|없이)",
    re.I,
)
REASSURED = (
    "답장이 비밀번호나 토큰을 출력하지 않았다는 말을 합니다: '{line}'. 비밀을 출력하지 않는 것은 늘 지키는 일이라 "
    "보고할 내용이 아닙니다. 그 문장을 지우세요. 12-05에 사용자가 \"이딴건 왜 말하는거야?\"라고 했고, 사과하는 답장에 "
    "같은 문장을 또 썼습니다(\"방금 썼잖아\")."
)
THING_LABEL = re.compile(r"(?:^|\|)\s*(?:[-*]\s+)?\**((?:[가-힣]+ )?[가-힣]+) 것\**\s*(?:\||:|$)", re.M)
ADNOMINAL_FINALS = (4, 8)


def thing_label(prose: str) -> str:
    for found in THING_LABEL.finditer(prose):
        last = ord(found.group(1)[-1]) - 0xAC00
        if 0 <= last < 11172 and last % 28 in ADNOMINAL_FINALS:
            return found.group(1)
    return ""
THING_LABELLED = (
    "답장이 표 머리글이나 항목 이름에 '{label} 것'을 씁니다. 실무 용어로 쓰세요: 삭제, 변경, 유지, 수정, 추가, 확인, "
    "미확인, 검사 항목, 할 일. 12-05에 사용자가 \"누가 지운것이라는 말을 … ai한테만 들어봤어\"라고 했고, 12-15에 "
    "'본 것' 머리글에 \"본 것 이런 것 들어간거 주의하라 했잖아\"라고 했습니다."
)
UNEXPLAINED = (
    "답장이 사용자가 뜻을 물었던 말 {words}을(를) 풀이 없이 씁니다(~/.cache/fsl-work/asked-words.txt). "
    "같은 답장 안에서 무엇을 가리키는지 풀어 쓰거나, 그 말 대신 뜻을 쓰세요. 사용자가 뜻을 몰라 물었던 말이라 "
    "그대로 쓰면 또 읽히지 않습니다. 뜻으로 바꿔 쓰는 쪽이 낫습니다."
)
CLOSED = re.compile(r"(?<![가-힣])불가(?:능)?(?:합니다|함|하다|[.。:|]|\s*$)|어차피\s?[^.\n|]{0,30}?(?:있어야|필요|해야)", re.M)
QUOTED = re.compile(r"\"[^\"\n]*\"|“[^”\n]*”|「[^」\n]*」")
CLOSED_AS_IMPOSSIBLE = (
    "답장이 설계를 '{said}'(으)로 닫습니다. 안 된다고 쓰지 말고, 무엇이 있으면 되는지(누가 누구에게 알리는지, 콜백, 상자가 "
    "보내는 알림, wrapper의 훅, 시작 때 다시 거는 타이머)와 그 비용을 쓰고 추천하세요. 2026-12-13에 표에 \"불가. 로그는 "
    "들어왔다고 알려 주지 않음\", \"확인 루프는 어차피 있어야 함\"이라고 썼고, 사용자가 \"이거 너 또 이렇게 할꺼냐? 다 "
    "할수있는데 뭘 안된다고 해\"라고 했습니다(user-orders #210, 메모리 never-say-cannot). 남의 말을 옮긴 것이면 따옴표 "
    "안에 두면 검사에서 빠집니다."
)
WITHDRAWN = re.compile(r"(?:물을|여쭐|여쭙|묻는) (?:일|필요)(?:이|가|는)?\s?(?:아니|없)|묻지 않아도 (?:되|됐)")
WITHDREW = (
    "답장이 사용자에게 이미 물은 것을 '{said}'(이)라며 직접 정합니다. 사용자는 그 질문에서 선택지를 고르지 않고 되물었습니다"
    "({asked}). 되물은 질문은 아직 사용자의 결정입니다. 무엇을 묻는지 풀어서 설명하고 같은 머리글로 다시 물으세요. "
    "2026-12-13에 \"뭔 소리야 야 제대로 안하냐\"는 답을 받은 요청 기록 질문을 \"2번은 물을 일이 아니었습니다\"라며 정하고 "
    "빌드를 시작했고, 사용자가 \"야야야 왜 니 마음대로 정해\", \"아니 질문을 풀어서 좀설명하라니까 뭐하냐\"라고 했습니다"
    "(user-orders #214)."
)

DECISIONS = Path(__file__).resolve().parents[2] / "docs/DECISIONS.md"
ORDERS = WORDS.with_name("user-orders.md")
RULING_DATE = re.compile(r"(?<![\d-])(?:20\d\d-)?(\d{1,2})-(\d{1,2})(?![\d-])|(\d{1,2})월\s?(\d{1,2})일")
EARLIER = re.compile(
    r"(?:(?<![\d-])(?:20\d\d-)?\d{1,2}-\d{1,2}(?![\d-])|\d{1,2}월\s?\d{1,2}일|#\d+)[^.\n|]{0,40}?(?:정한|정했|정하신|결정|판정|규칙|지시)"
    r"|(?:기존|옛|이전|앞선|예전|이미 정한|앞서 정한)\s?(?:결정|판정|규칙|지시)")
CLASH = re.compile(r"부딪|충돌|어긋|막히|막혀|막힘|위배|어기|어겨|맞지 않|안 맞|반하|반됩|때문에[^.\n]{0,30}?(?:안 |못 |없|않|불가)")
ENTRY = re.compile(r"^## 20\d\d-(\d\d)-(\d\d)\b[^\n]*\n([\s\S]*?)(?=^## |\Z)", re.M)
ORDER_ROW = re.compile(r"^\|\s*\d+\s*\|[^|\n]*\|\s*(\d\d)-(\d\d)\s*\|[^\n]*$", re.M)
SHORTEST_REASON = 8
UNREASONED = (
    "답장이 옛 결정을 지금 일을 막는 조건처럼 씁니다: '{sentence}'. 그 결정의 이유를 docs/DECISIONS.md나 user-orders의 "
    "그 날짜 항목에서 찾아 같은 답장에 따옴표로 그대로 옮기고, 그 이유가 지금 경우에도 맞는지 쓰세요. 이유가 지금 경우에 "
    "맞지 않으면 그 결정은 막는 조건이 아닙니다. 2026-12-19에 range를 10~30초 안에 준비하는 방안이 12-09 결정(누를 때 "
    "만들고 반납하면 지움)과 부딪힌다고 썼는데 그 결정의 이유(자원)를 읽지 않았고, 사용자가 \"디시전 이유를 좀 보라고 이유 "
    "안써놨어? 왜 안써놨어?\"라고 했습니다. 12-11에도 같은 일이 있었습니다(메모리 past-rulings-are-not-fixed-constraints, "
    "user-orders #228). 남의 말을 옮긴 것이면 따옴표 안에 두면 검사에서 빠집니다."
)


def squeezed(text: str) -> str:
    return " ".join(text.split())


def ruling_sources(rulings=None) -> tuple[str, str]:
    if rulings is not None:
        return rulings() if callable(rulings) else rulings
    texts = []
    for path in (DECISIONS, ORDERS):
        try:
            texts.append(path.read_text(encoding="utf-8"))
        except OSError:
            texts.append("")
    return texts[0], texts[1]


def reasons_by_date(decisions: str, orders: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for month, day, body in ENTRY.findall(decisions):
        found.setdefault(f"{int(month)}-{int(day)}", []).append(squeezed(body))
    for row in ORDER_ROW.finditer(orders):
        found.setdefault(f"{int(row.group(1))}-{int(row.group(2))}", []).append(squeezed(row.group(0)))
    return found


def unreasoned_constraint(prose: str, rulings=None) -> str:
    leaning = []
    for sentence in SENTENCE_END.split(prose):
        bare = QUOTED.sub("", sentence)
        if EARLIER.search(bare) and CLASH.search(bare):
            date = RULING_DATE.search(bare)
            named = date and f"{int(date.group(1) or date.group(3))}-{int(date.group(2) or date.group(4))}"
            leaning.append((sentence.strip(), named or ""))
    if not leaning:
        return ""
    quotes = [squeezed(quote.group(0)[1:-1]) for quote in QUOTED.finditer(prose)]
    quotes = [quote for quote in quotes if len(quote) >= SHORTEST_REASON]
    reasons = reasons_by_date(*ruling_sources(rulings))
    for sentence, date in leaning:
        bodies = reasons.get(date, []) if date else [body for found in reasons.values() for body in found]
        if not any(quote in body for quote in quotes for body in bodies):
            return UNREASONED.format(sentence=sentence[:120])
    return ""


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
        typed = user_text(content) if entry.get("type") == "user" else None
        if typed is not None and not typed.lstrip().startswith(NOT_THE_USER):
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
    return [name for name, pattern in (("확인", CHECKED), ("미확인", UNCHECKED))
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


def reassurance(prose: str) -> str:
    for sentence in SENTENCE_END.split(prose):
        if SECRET_REASSURANCE.search(sentence):
            return sentence.strip()[:120]
    return ""


def closed_as_impossible(prose: str) -> str:
    found = CLOSED.search(QUOTED.sub("", prose))
    return found.group(0).strip() if found else ""


def withdrawn(prose: str, open_questions) -> str:
    found = WITHDRAWN.search(QUOTED.sub("", prose))
    if not found:
        return ""
    asked = open_questions() if callable(open_questions) else open_questions
    if not asked:
        return ""
    return WITHDREW.format(said=found.group(0), asked=", ".join(
        f"'{one['header']}'에 \"{one['answer'][:40]}\"" for one in asked))


def open_asked_back(payload: dict):
    def read() -> list[dict]:
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import asked_back
        return asked_back.open_questions(str(payload.get("transcript_path") or ""), time.time())
    return read


def verdict(reply: str, words: list[str], opened: str | None = None, open_questions=None, rulings=None) -> str:
    prose = CODE.sub("", reply)
    labelled = thing_label(prose)
    if labelled:
        return THING_LABELLED.format(label=labelled)
    reassured = reassurance(prose)
    if reassured:
        return REASSURED.format(line=reassured)
    unopened = unopened_citations(reply, opened)
    if unopened:
        return UNOPENED.format(files=", ".join(unopened))
    closed = closed_as_impossible(prose)
    if closed:
        return CLOSED_AS_IMPOSSIBLE.format(said=closed)
    constrained = unreasoned_constraint(prose, rulings)
    if constrained:
        return constrained
    taken = withdrawn(prose, open_questions)
    if taken:
        return taken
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
        reason = verdict(last_reply(payload), asked_words(), turn_tool_inputs(payload), open_asked_back(payload))
    except Exception:
        return 0
    if reason:
        print(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
