import os
import re
from pathlib import Path

WORK = Path(os.environ.get("CR_WORK_DIR") or Path.home() / ".cache/fsl-work")
ASKED_WORDS = WORK / "asked-words.txt"
QUOTED = re.compile(r"\"[^\"\n]*\"|“[^”\n]*”|「[^」\n]*」")

THING_LABEL = re.compile(r"(?:^|\|)\s*(?:[-*]\s+)?\**((?:[가-힣]+ )?[가-힣]+) 것\**\s*(?:\||:|$)", re.M)
ADNOMINAL_FINALS = (4, 8)

MIDDLE_DOT_JOIN = re.compile(r"(?<![\w·])\w+(?:·\w+)+")
HADOE = re.compile(r"[가-힣]*하되(?![가-힣])")

HANGUL = re.compile(r"[가-힣]")
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
ENGLISH_WORD = re.compile(r"^[A-Za-z][A-Za-z'’-]*[,.;:!?]?$")
FUNCTION_WORDS = {"the", "a", "an", "is", "are", "was", "were", "be", "of", "to", "and", "or", "in", "on", "for",
                  "with", "by", "from", "when", "that", "it", "its", "not", "every", "each", "this", "into", "as"}
MOST_ENGLISH_WORDS = 5
KOREAN_PAGE = 20
URL = re.compile(r"https?://\S+")
WORD_EDGE = "*_()[]{}<>\"'“”‘’.,;:!?|#~`"
LATIN_WORD = re.compile(r"^[A-Za-z][A-Za-z'’-]*$")
DOTTED = re.compile(r"\w\.\w")

LABEL_LINE = re.compile(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)?\**\s*([가-힣][가-힣 ]{0,8}?)\s*\**\s*[:：]\s*\**\s*(\S.*?)\s*$")
EXPLAINING_LABELS = {"내용", "지금", "현재", "바꾸면", "변경안", "제안", "위험", "추천", "근거", "대가", "비용", "문제점",
                     "이유", "원인", "영향", "효과", "장점", "단점", "대안", "배경", "목적", "상황", "결론"}
VALUE_TAIL = " .。!?()[]*\"'“”‘’`"
SENTENCE_ENDS = ("다", "요", "까")
FRAGMENT_LINES = 3

RULING_DATE = re.compile(r"(?<![\d-])(?:20\d\d-)?(\d{1,2})-(\d{1,2})(?![\d-])|(\d{1,2})월\s?(\d{1,2})일")
EARLIER_DECISION = re.compile(
    r"(?:(?<![\d-])(?:20\d\d-)?\d{1,2}-\d{1,2}(?![\d-])|\d{1,2}월\s?\d{1,2}일|#\d+)[^.\n|]{0,40}?(?:정한|정했|정하신|결정|판정|규칙|지시)"
    r"|(?:기존|옛|이전|앞선|예전|이미 정한|앞서 정한)\s?(?:결정|판정|규칙|지시)")
CLASH = re.compile(r"부딪|충돌|어긋|막히|막혀|막힘|위배|어기|어겨|맞지 않|안 맞|반하|반됩|때문에[^.\n]{0,30}?(?:안 |못 |없|않|불가)")
SHORTEST_REASON = 8

PROBLEM_ID = re.compile(r"(?<![\d#~.-])\d+(?:\s*,\s*\d+)*\s*번\s*문제(?!점)|문제\s*#\d+")
USER_APPROVED = re.compile(r"(?:승인|결정|지시|허락)하(?:신|셨)|(?:정하|고르|말씀하)(?:신|셨)")
SHORTEST_USER_WORDS = 4
MACHINE_CANNOT = re.compile(r"(?:기계로|코드로|검사로|자동으로)\s?(?:셀|잴|가릴|잡을|판별할|막을)\s?수\s?(?:가\s)?없")
SHOWN_ALREADY = (
    " 이 답장은 이미 사용자 화면에 나갔습니다. 답장 전체를 다시 보내지 말고 고친 문장만 보내세요. 첫 문장에 앞 답장의 어느 "
    "부분을 바꾸는지 쓰고, 고칠 것이 확인뿐이면(그 파일을 열어 봄) 확인한 결과 한 문장만 씁니다. 전체를 다시 보내면 사용자는 "
    "같은 글을 두 번 읽습니다(사용자 12-12 \"이거 왜 자꾸 두번 말하냐\", 12-19 \"야 이거 2번 말하는거 처리 안하냐\"). "
    "파일:줄을 인용하거나 추천하거나 묻는 답장은 보내기 전에 초안을 Write로 파일에 쓰고 `.claude/bin/draft-check <파일>`로 "
    "검사하면 이 일이 생기지 않습니다(user-orders #235)."
)


def thing_label(prose: str) -> str:
    for found in THING_LABEL.finditer(prose):
        last = ord(found.group(1)[-1]) - 0xAC00
        if 0 <= last < 11172 and last % 28 in ADNOMINAL_FINALS:
            return found.group(1)
    return ""


def explained(word: str, prose: str) -> bool:
    quoted = re.escape(word)
    return bool(re.search(
        rf"{quoted}['\"”’]?\s*(\(|:|—|=)"
        rf"|{quoted}['\"”’]?(이?란|이라는 것은|은|는|이라 함은)\s[^.\n]{{0,80}}(뜻|말합니다|말입니다|가리킵니다|의미|것입니다|것이다)",
        prose))


def unexplained_words(prose: str, words: list[str]) -> list[str]:
    return [word for word in words if word in prose and not explained(word, prose)]


def asked_words(path: Path = ASKED_WORDS) -> list[str]:
    try:
        return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return []


def joins(prose: str) -> list[str]:
    return [found for pattern in (MIDDLE_DOT_JOIN, HADOE) for found in pattern.findall(prose)]


def word_counts(prose: str) -> tuple[int, int]:
    english = korean = 0
    for token in URL.sub(" ", prose).split():
        if HANGUL.search(token):
            korean += 1
            continue
        bare = token.strip(WORD_EDGE)
        if "/" in bare or DOTTED.search(bare):
            continue
        if LATIN_WORD.match(bare):
            english += 1
    return english, korean


def label_fragments(prose: str) -> list[str]:
    run: list[str] = []
    for line in prose.splitlines() + [""]:
        found = LABEL_LINE.match(line)
        if found:
            label, value = found.group(1).strip(), found.group(2).rstrip(VALUE_TAIL)
            if label in EXPLAINING_LABELS and value and not value.endswith(SENTENCE_ENDS):
                run.append(f"{label}: {value}")
            continue
        if len(run) >= FRAGMENT_LINES:
            return run
        run = []
    return []


def english_sentence(sentence: str) -> bool:
    if HANGUL.search(sentence):
        return False
    words = [word for word in sentence.split() if ENGLISH_WORD.match(word)]
    return len(words) > MOST_ENGLISH_WORDS and any(word.lower().strip(",.;:!?") in FUNCTION_WORDS for word in words)


def english_sentences(prose: str) -> list[str]:
    return [sentence.strip() for sentence in SENTENCE.split(prose) if english_sentence(sentence)]
