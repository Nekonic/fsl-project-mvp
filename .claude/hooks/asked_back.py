import json
import re
from datetime import datetime, timezone
from pathlib import Path

TAIL_BYTES = 16_000_000
OPEN_SECONDS = 12 * 3600
NOT_ANSWERED = "[User did not answer"
ASKED_BACK = re.compile(r"뭔\s?(?:개\s?)?소리|무슨\s?(?:소리|말)|풀어서|다시|제대로|일목요연|모르겠|[뭐뭘]\s?말하|말하라|정확히 [뭐뭘]"
                        r"|뭘 위한|목적이 뭐|몰라[?？]|근거를 가져")
PAIR = re.compile(r'"((?:[^"\\]|\\.)*)"="((?:[^"\\]|\\.)*)"')


def seconds_of(stamp: str) -> float | None:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
    except (AttributeError, TypeError, ValueError):
        return None


def chosen(answer: str, labels: list[str]) -> bool:
    if answer in labels:
        return True
    parts = [part.strip() for part in answer.split(",") if part.strip()]
    return bool(parts) and all(part in labels for part in parts)


def asked_back(answer: str, labels: list[str]) -> bool:
    return not answer.startswith(NOT_ANSWERED) and not chosen(answer, labels) and bool(ASKED_BACK.search(answer))


def result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    return ""


def answers_of(entry: dict, block: dict) -> dict[str, str]:
    given = entry.get("toolUseResult")
    if isinstance(given, dict) and isinstance(given.get("answers"), dict):
        return {str(key): ", ".join(value) if isinstance(value, list) else str(value)
                for key, value in given["answers"].items()}
    return {match.group(1): match.group(2) for match in PAIR.finditer(result_text(block.get("content")))}


def tail_lines(transcript: str, size: int = TAIL_BYTES) -> list[str]:
    path = Path(transcript or "")
    if not path.is_file():
        return []
    with path.open("rb") as handle:
        handle.seek(max(0, path.stat().st_size - size))
        return handle.read().decode("utf-8", errors="replace").splitlines()


def question_entries(lines: list[str]) -> list[dict]:
    entries = []
    for line in lines:
        if "AskUserQuestion" not in line and "tool_result" not in line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        content = (entry.get("message") or {}).get("content")
        if not entry.get("isSidechain") and isinstance(content, list):
            entries.append(entry)
    return entries


def stamps_by_call(entries: list[dict]) -> dict[tuple[str, str], str]:
    stamps: dict[tuple[str, str], str] = {}
    for entry in entries:
        if not entry.get("timestamp"):
            continue
        for block in entry["message"]["content"]:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                stamps.setdefault(("asked", str(block.get("id"))), entry["timestamp"])
            elif block.get("type") == "tool_result":
                stamps.setdefault(("answered", str(block.get("tool_use_id"))), entry["timestamp"])
    return stamps


def asked(lines: list[str]) -> list[dict]:
    pending: dict[str, dict] = {}
    settled: set[str] = set()
    shown = []
    entries = question_entries(lines)
    stamps = stamps_by_call(entries)
    for entry in entries:
        for block in entry["message"]["content"]:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("name") == "AskUserQuestion":
                call_id = str(block.get("id"))
                if call_id not in settled:
                    pending[call_id] = {"at": seconds_of(entry.get("timestamp") or stamps.get(("asked", call_id))),
                                        "questions": (block.get("input") or {}).get("questions") or []}
            elif block.get("type") == "tool_result" and str(block.get("tool_use_id")) in pending:
                call_id = str(block.get("tool_use_id"))
                call = pending.pop(call_id)
                settled.add(call_id)
                if block.get("is_error"):
                    continue
                answers = answers_of(entry, block)
                for question in call["questions"]:
                    if not isinstance(question, dict):
                        continue
                    labels = [str(option.get("label") or "") for option in question.get("options") or []
                              if isinstance(option, dict)]
                    text = str(question.get("question") or "")
                    shown.append({"at": call["at"],
                                  "answered": seconds_of(entry.get("timestamp") or stamps.get(("answered", call_id))),
                                  "header": str(question.get("header") or ""), "question": text, "labels": labels,
                                  "answer": answers.get(text, "")})
    return shown


def still_open(shown: list[dict], now: float) -> list[dict]:
    found = []
    for index, one in enumerate(shown):
        if not asked_back(one["answer"], one["labels"]):
            continue
        when = one["answered"] or one["at"]
        if when is not None and now - when > OPEN_SECONDS:
            continue
        if any(later["header"] == one["header"] for later in shown[index + 1:]):
            continue
        found.append(one)
    return found


def open_questions(transcript: str, now: float) -> list[dict]:
    return still_open(asked(tail_lines(transcript)), now)

