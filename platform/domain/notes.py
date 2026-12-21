from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from datetime import timezone as fixed_offset
from typing import Any

SHOWN_NOTES = frozenset({"text"})
KOREAN = re.compile("[\uac00-\ud7a3]")
LATIN = re.compile("[A-Za-z]")
NOT_PROSE = re.compile(r"`[^`\n]*`|https?://\S+")
LATIN_PER_SYLLABLE = 3
CODE_SPAN = re.compile(r"`([^`\n]+)`")
EMPHASIS = re.compile(r"(?<![A-Za-z0-9/*])(\*\*|__)(?=\S)(.+?)(?<=\S)\1(?![A-Za-z0-9/*])")
HEADING = re.compile(r"(?m)^\s{0,3}#{1,6}\s+")
LEAD_IN_END = (":", "：")
PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")
WORKING_TALK = re.compile(r"예산|비용|budget|pending|round_score|(?<![가-힣])턴(?![가-힣])|권한 ?(설정|모드)|"
                          r"don't ask|dontask|permission", re.IGNORECASE)
ENGLISH_GLOSS = re.compile(r"(?<=[가-힣])\s?\([a-z][a-z \-]*\)")
SCREEN_ZONE = fixed_offset(timedelta(hours=9))
CLOCK = re.compile(r"(?<![\d:])([01]\d|2[0-3]):([0-5]\d):([0-5]\d)(?![\d:])")
CLOCK_NEAR = timedelta(hours=3)
DAY = timedelta(days=1)
ZONE_GLOSS = re.compile(r"\s?\((?:Korean time|KST|UTC\+?9?|UTC\+09:00)\s*[\d:]*\)|(?<=\d)\s?UTC\b", re.IGNORECASE)
WENT_LIVE = re.compile(r"라이브(?:가|로)?\s?(?=되|된|됨)")
LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
CLOCK_MINUTE = re.compile(r"(?<![\d:])([01]\d|2[0-3]):([0-5]\d)(?![\d:])")
OFF_THE_SCREEN = re.compile(r"케이스|브리프|브리핑|(?:탐지 ?룰|룰셋|설정|정책|규칙)\s?버전")
SCREEN_TERMS = frozenset({"waf", "ids", "ip", "deny", "limit_req", "rate", "limit", "kibana", "crs", "debrief",
                          "forfeit", "signature", "range", "http", "https", "url"})
SHOWN_KEYS = ("title", "tool", "args", "origin", "ip", "signature", "rule", "engine", "name", "command", "matched",
              "actions")
TIMED_KEYS = ("at", "until", "spent_at")
INTENT_LINE = re.compile(r"(?m)^\s*(?:[-*\u2022]\s*)?`?\[?[0-9a-f]{8}\]?`?\s*[:\uff1a]")
HANGUL_SPELLINGS = {"디브리핑": "debrief", "디버리핑": "debrief", "워드프레스": "WordPress", "페이로드": "payload",
                    "브루트포스": "brute force", "레이트 리밋": "rate limit", "레이트리밋": "rate limit",
                    "로봇 배제 파일": "robots.txt"}


def plain(text: str) -> str:
    spans = CODE_SPAN.split(text)
    kept = [span if odd else HEADING.sub("", EMPHASIS.sub(r"\2", span)) for odd, span in
            ((index % 2 == 1, span) for index, span in enumerate(spans))]
    return "".join(kept).strip()


def written_in_korean(text: str) -> bool:
    prose = NOT_PROSE.sub("", text)
    syllables = len(KOREAN.findall(prose))
    return syllables > 0 and syllables * LATIN_PER_SYLLABLE >= len(LATIN.findall(prose))


def in_practitioners_words(text: str) -> str:
    for spelled, term in HANGUL_SPELLINGS.items():
        text = text.replace(spelled, term)
    return ENGLISH_GLOSS.sub("", WENT_LIVE.sub("적용", text))


def apart(clock: timedelta, other: timedelta) -> timedelta:
    gap = (clock - other) % DAY
    return min(gap, DAY - gap)


def on_screen_clock(text: str, at: datetime | None) -> str:
    if at is None:
        return text
    written_at = at.astimezone(UTC)
    utc = timedelta(hours=written_at.hour, minutes=written_at.minute, seconds=written_at.second)
    shown = (utc + timedelta(hours=9)) % DAY

    def moved(found: re.Match) -> str:
        clock = timedelta(hours=int(found[1]), minutes=int(found[2]), seconds=int(found[3]))
        if apart(clock, shown) <= CLOCK_NEAR or apart(clock, utc) > CLOCK_NEAR:
            return found[0]
        seconds = int(((clock + timedelta(hours=9)) % DAY).total_seconds())
        return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"

    return CLOCK.sub(moved, ZONE_GLOSS.sub("", text))


def written_at(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def without_working_talk(paragraph: str) -> str:
    sentences = SENTENCE_BREAK.split(paragraph.strip())
    return " ".join(sentence for sentence in sentences if not WORKING_TALK.search(sentence))


def korean_paragraphs(text: str) -> str:
    kept = (without_working_talk(paragraph) for paragraph in PARAGRAPH_BREAK.split(text)
            if written_in_korean(paragraph) and not paragraph.strip().endswith(LEAD_IN_END))
    return "\n\n".join(paragraph for paragraph in kept if paragraph)


def shown_closing(text: str, at: datetime | None = None) -> str:
    return on_screen_clock(in_practitioners_words(korean_paragraphs(plain(text))), at)


def shown_note(kind: str, text: str, at: datetime | None = None) -> str | None:
    if kind not in SHOWN_NOTES:
        return None
    return shown_closing(text, at) or None


def intent_note(text: str) -> bool:
    return bool(INTENT_LINE.search(text))


def strings_in(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [text for one in value.values() for text in strings_in(one)]
    if isinstance(value, (list, tuple)):
        return [text for one in value for text in strings_in(one)]
    return []


def row_words(rows: Sequence[Mapping[str, Any]]) -> frozenset[str]:
    shown = [text for row in rows for key in SHOWN_KEYS for text in strings_in(row.get(key))]
    return frozenset(word.lower() for text in shown for word in LATIN_WORD.findall(text)) | SCREEN_TERMS


def row_clocks(rows: Sequence[Mapping[str, Any]]) -> frozenset[str]:
    times = (written_at(row.get(key)) for row in rows for key in TIMED_KEYS)
    return frozenset(at.astimezone(SCREEN_ZONE).strftime("%H:%M:%S") for at in times if at is not None)


def on_the_rows(sentence: str, words: frozenset[str], clocks: frozenset[str]) -> bool:
    minutes = {clock[:5] for clock in clocks}
    return (not OFF_THE_SCREEN.search(sentence)
            and all(word.lower() in words for word in LATIN_WORD.findall(NOT_PROSE.sub("", sentence)))
            and all(found[0] in clocks for found in CLOCK.finditer(sentence))
            and all(found[0] in minutes for found in CLOCK_MINUTE.finditer(sentence)))


def kept_to_the_rows(text: str, words: frozenset[str], clocks: frozenset[str]) -> str:
    paragraphs = (" ".join(sentence for sentence in SENTENCE_BREAK.split(paragraph.strip())
                           if on_the_rows(sentence, words, clocks))
                  for paragraph in PARAGRAPH_BREAK.split(text))
    return "\n\n".join(paragraph for paragraph in paragraphs if paragraph)
