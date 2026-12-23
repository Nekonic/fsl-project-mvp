import os
import re
from pathlib import Path

WORK = Path(os.environ.get("CR_WORK_DIR") or Path.home() / ".cache/fsl-work")
ASKED_WORDS = WORK / "asked-words.txt"
MASKED_NAMES = Path(os.environ.get("CR_MASKED_NAMES") or WORK / "masked-names.txt")
CONTROLLER = "컨트롤러"
MASKED_WHY = ("컨트롤러 노드의 실제 호스트 이름과 계정 이름은 개인정보라 '컨트롤러'로 씁니다(사용자 12-21 \"개인정보니까 학습에도 쳐 "
              "쓰지 말고\", \"앞으로 그거 본명 말고 컨트롤러라 하고 마스킹 해라\"). 가릴 이름은 ~/.cache/fsl-work/"
              "masked-names.txt에 있고, 그 파일은 읽거나 옮겨 적지 않습니다.")
QUOTED = re.compile(r"\"[^\"\n]*\"|“[^”\n]*”|「[^」\n]*」")
THING_LABEL = re.compile(r"(?:^|\|)\s*(?:(?:[-*]|\d+\.)\s+)?\**((?:[가-힣]+ ){0,4}[가-힣]+) (것|곳)\**\s*(?:\||:|$)", re.M)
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
SHOWN_ALREADY = (
    " 이 답장은 이미 사용자 화면에 나갔습니다. 답장 전체를 다시 보내지 말고 고친 문장만 보내세요(사용자 12-19 \"야 이거 "
    "2번 말하는거 처리 안하냐\"). 파일:줄을 인용하거나 묻는 답장은 보내기 전에 초안을 파일에 쓰고 "
    "`.claude/bin/draft-check <파일>`로 검사하면 이 일이 생기지 않습니다."
)
PROBLEM_ID = re.compile(r"(?<![\d#~.-])\d+(?:\s*,\s*\d+)*\s*번\s*문제(?!점)|문제\s*#\d+")


def thing_label(prose: str) -> str:
    for found in THING_LABEL.finditer(prose):
        last = ord(found.group(1)[-1]) - 0xAC00
        if 0 <= last < 11172 and last % 28 in ADNOMINAL_FINALS:
            return f"{found.group(1)} {found.group(2)}"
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


def masked_names(path: Path = MASKED_NAMES) -> list[str]:
    try:
        return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return []


def holds_masked(text: str, names: list[str]) -> bool:
    lowered = text.lower()
    return any(name.strip() and name.strip().lower() in lowered for name in names)


def masked(text: str, names: list[str]) -> str:
    for name in filter(None, (name.strip() for name in names)):
        text = re.sub(re.escape(name), CONTROLLER, text, flags=re.I)
    return text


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


def english_sentence(sentence: str) -> bool:
    if HANGUL.search(sentence):
        return False
    words = [word for word in sentence.split() if ENGLISH_WORD.match(word)]
    return len(words) > MOST_ENGLISH_WORDS and any(word.lower().strip(",.;:!?") in FUNCTION_WORDS for word in words)


def english_sentences(prose: str) -> list[str]:
    return [sentence.strip() for sentence in SENTENCE.split(prose) if english_sentence(sentence)]
