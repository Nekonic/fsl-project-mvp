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
        rf"|{quoted}['\"”’]?(이?란|이라는 것은|은|는|이라 함은)\s[^.\n]{{0,80}}(뜻|말합니다|가리킵니다|의미|것입니다|것이다)",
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
