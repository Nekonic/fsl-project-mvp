import json
import math
import re
from collections import Counter
from pathlib import Path

from wording_rules import WORK, masked, masked_names

LEDGERS = ("user-orders.md", "user-orders-archive.md")
ANSWERED = ("The user answered:", "Your questions have been answered:", "User has answered your questions:")
ANSWER = re.compile(r'"((?:[^"\\]|\\.|"(?!=))*)"="(.*?)"(?=, "|\. (?:Read|You can)|$)', re.S)
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
LATIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.*/-]*[A-Za-z0-9]|[A-Za-z0-9]")
HANGUL = re.compile(r"[가-힣]+")
ROW = re.compile(r"^\| (\d+) \|")
READ = 1500
SHOWN = 170
SATURATION, LENGTH = 1.2, 0.6


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(block.get("text") or "" for block in content or [] if isinstance(block, dict))


def said_in(entry: dict) -> list[tuple[str, str, str]]:
    at, queued = (entry.get("timestamp") or "")[:16], entry.get("attachment") or {}
    if queued.get("type") == "queued_command" and (queued.get("origin") or {}).get("kind") == "human":
        return [(at, "", text_of(queued.get("prompt")))]
    if entry.get("type") != "user":
        return []
    content = (entry.get("message") or {}).get("content")
    if (entry.get("origin") or {}).get("kind") == "human":
        return [(at, "", text_of(content))]
    results = [text_of(block.get("content")) for block in content if isinstance(block, dict)
               and block.get("type") == "tool_result"] if isinstance(content, list) else []
    return [(at, asked, said) for text in results if text.startswith(ANSWERED) for asked, said in ANSWER.findall(text)]


def typed(folder: Path) -> list[tuple[str, str, str]]:
    first = {}
    for path in folder.glob("*.jsonl"):
        with path.open("rb") as transcript:
            for raw in transcript:
                if b'"human"' not in raw and b"nswered" not in raw:
                    continue
                try:
                    found = said_in(json.loads(raw))
                except ValueError:
                    continue
                for at, asked, said in found:
                    said = REMINDER.sub("", said).strip()
                    if said and at < first.get((asked, said), "9"):
                        first[(asked, said)] = at
    return sorted((at, asked, said) for (asked, said), at in first.items())


def orders() -> list[tuple[str, str, str]]:
    rows = [line for name in LEDGERS if (WORK / name).is_file()
            for line in (WORK / name).read_text(encoding="utf-8").splitlines() if ROW.match(line)]
    return [("#" + ROW.match(line).group(1), "", line.split("|", 2)[2]) for line in rows]


def terms(text: str) -> list[str]:
    found = []
    for word in LATIN.findall(text.lower()):
        parts = [part for part in re.split(r"[._*/-]+", word) if len(part) > 1]
        found += [word, *(parts if len(parts) > 1 else [])]
    return found + [word[at:at + 2] for word in HANGUL.findall(text) for at in range(len(word) - 1)]


def nearest(question: str, rows: list[tuple[str, str, str]], most: int) -> list[tuple[str, str, str]]:
    held = [Counter(terms(said[:READ])) for _, _, said in rows]
    usual = sum(sum(one.values()) for one in held) / max(len(held), 1)
    spread, asked = Counter(term for one in held for term in one), set(terms(question))

    def weight(one: Counter) -> float:
        size = 1 - LENGTH + LENGTH * sum(one.values()) / usual
        return sum(math.log(1 + (len(held) - spread[term] + 0.5) / (spread[term] + 0.5))
                   * one[term] * (SATURATION + 1) / (one[term] + SATURATION * size) for term in asked & one.keys())

    ranked = sorted(((weight(one), row) for one, row in zip(held, rows)), key=lambda pair: -pair[0])
    return [row for score, row in ranked[:most] if score > 0]


def line_of(row: tuple[str, str, str]) -> str:
    at, asked, said = (masked(" ".join(part.split()), masked_names()) for part in row)
    return f"- {at} " + (f"[{asked[:60]}] " if asked else "") + said[:SHOWN]


def shown_for(questions: list[tuple[str, str]], words: list[tuple[str, str, str]], near: int = 5, last: int = 5,
              rows: int = 3) -> str:
    kept, given, parts = orders(), [], []
    for header, question in questions:
        close = nearest(question, words, near)
        given += close
        parts += [f"[{header}] 가까운 사용자 말(UTC)과 장부 행:", *map(line_of, close),
                  *map(line_of, nearest(question, kept, rows))]
    return "\n".join([*parts, "가장 최근 사용자 말:", *(line_of(row) for row in words[-last:] if row not in given)])
