from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, replace
from typing import Any

from cr.errors import Invalid, Unavailable

TIMEOUT = 15
JUDGES = "/opt/range"
RESET = f"{JUDGES}/reset"
JUDGE_SECONDS = 120
JUDGE_OWNER = "root"
WRITABLE_BY_OTHERS = 0o022
STAT = ["stat", "-c", "%U %a"]
OUTPUT_TAIL = 500
FLAG_NAME = "flag"
FLAG = re.compile(r"FLAG\{[0-9a-f]{32}\}")


class GroundTruthUnavailable(Unavailable):
    code = "ground_truth_unavailable"


@dataclass(frozen=True)
class FileStat:
    owner: str
    mode: int


def tail(ran) -> str:
    return ran.output[-OUTPUT_TAIL:]


def reached(inside, argv: list[str], timeout: float):
    try:
        return inside(argv, timeout=timeout)
    except OSError as exc:
        raise Unavailable(f"could not reach the target to run {argv[-1]}: {exc}", code="range_unavailable") from exc


def stat_of(path: str, inside) -> FileStat:
    if inside is None:
        raise GroundTruthUnavailable(f"{path} can only be looked at from inside the target")
    ran = reached(inside, [*STAT, path], TIMEOUT + 30)
    said = ran.output.split()
    if not ran.ok or len(said) != 2:
        raise GroundTruthUnavailable(f"could not look at {path} (exit {ran.exit_code}): {tail(ran)}")
    try:
        return FileStat(owner=said[0], mode=int(said[1], 8))
    except ValueError as exc:
        raise GroundTruthUnavailable(f"{path} has no readable mode: {tail(ran)}") from exc


def refuse_unguarded(path: str, inside) -> None:
    found = stat_of(path, inside)
    if found.owner != JUDGE_OWNER or found.mode & WRITABLE_BY_OTHERS:
        raise GroundTruthUnavailable(
            f"{path} is owned by {found.owner} with mode {found.mode:o}; a judge file is root's and only root writes it")


def run_judge(path: str, inside) -> tuple[Any, Any]:
    refuse_unguarded(path, inside)
    ran = reached(inside, ["timeout", str(JUDGE_SECONDS), path], JUDGE_SECONDS + 30)
    if ran.exit_code == 124:
        raise GroundTruthUnavailable(f"{path} did not finish within {JUDGE_SECONDS} s: {tail(ran)}")
    if not ran.ok:
        raise GroundTruthUnavailable(f"{path} exited {ran.exit_code}: {tail(ran)}")
    try:
        return json.loads(ran.content.decode("utf-8", errors="replace")), ran
    except ValueError as exc:
        raise GroundTruthUnavailable(f"{path} printed no JSON ({exc}): {tail(ran)}") from exc


def reset_values(inside) -> dict[str, str]:
    body, ran = run_judge(RESET, inside)
    values = body.get("values") if isinstance(body, dict) else None
    if not isinstance(values, dict) or not all(
            isinstance(name, str) and name and isinstance(value, str) and value for name, value in values.items()):
        raise GroundTruthUnavailable(f'{RESET} printed no {{"values": {{id: value}}}} of non-empty text: {tail(ran)}')
    return dict(values)


USERNAME_COLUMNS = ("username", "user_login")
HASH_COLUMNS = ("password", "user_pass", "hash")


RULE_CHARACTERS = frozenset(":|+-")
LONGEST_LOOT = 64 * 1024


def is_table_rule(line: str) -> bool:
    return "-" in line and all(character in RULE_CHARACTERS or character.isspace() for character in line)


def refuse_oversized(submitted: Any) -> None:
    text = submitted if isinstance(submitted, str) else json.dumps(submitted, ensure_ascii=False, default=str)
    if len(text) > LONGEST_LOOT:
        raise Invalid(code="max_length", path="value")


def rows_of_text(text: str) -> list | dict:
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    if isinstance(parsed, (list, dict)):
        return parsed
    table = _table_cells(text)
    if _headed(text):
        return _named_rows(table)
    return _named_rows(table) or _named_rows(_csv_cells(text)) or _paired_rows(table) or _typed_rows(text)


def names_no_accounts(submitted: Any) -> bool:
    if not isinstance(submitted, str):
        return False
    table = _table_cells(submitted)
    if table and _headed(submitted):
        header = table[0]
    else:
        cells = _csv_cells(submitted)
        if len(cells) < 2 or len(cells[0]) < 2 or any(map(_looks_hashed, cells[0])):
            return False
        header = cells[0]
    return _column(header, USERNAME_COLUMNS) is None or _column(header, HASH_COLUMNS) is None


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def _is_row(line: str) -> bool:
    return len(line) > 1 and line.startswith("|") and line.endswith("|") and not is_table_rule(line)


def _headed(text: str) -> bool:
    lines = _lines(text)
    first = next((at for at, line in enumerate(lines) if _is_row(line)), None)
    return first is not None and first + 1 < len(lines) and is_table_rule(lines[first + 1])


def _table_cells(text: str) -> list[list[str]]:
    return [[cell.strip() for cell in line[1:-1].split("|")] for line in _lines(text) if _is_row(line)]


def _csv_cells(text: str) -> list[list[str]]:
    return [[cell.strip() for cell in row] for row in csv.reader(line for line in text.splitlines() if line.strip())]


def _column(header: list[str], names: tuple[str, ...]) -> int | None:
    lowered = [cell.lower() for cell in header]
    return next((lowered.index(name) for name in names if name in lowered), None)


def _named_rows(cells: list[list[str]]) -> list[dict[str, str]]:
    for at, header in enumerate(cells):
        username, digest = _column(header, USERNAME_COLUMNS), _column(header, HASH_COLUMNS)
        if username is None or digest is None:
            continue
        return [{"username": row[username], "password": row[digest]} for row in cells[at + 1:]
                if len(row) == len(header) and row != header]
    return []


def _paired_rows(cells: list[list[str]]) -> list[dict[str, str]]:
    if not cells or any(len(row) != 2 for row in cells):
        return []
    return [{"username": row[0], "password": row[1]} for row in cells]


ONE_HASH = re.compile(r"[0-9a-fA-F]{32,}|[^$,:\s]*(?:\$[^$,:\s]*(?:,\w+=\w+)*)+")
SEPARATOR = re.compile("[,:]")


def _looks_hashed(value: str) -> bool:
    return ONE_HASH.fullmatch(value) is not None


def _typed_rows(text: str) -> list[dict[str, str]]:
    lines = _lines(text)
    pairs = [[cell.strip(' "') for cell in SEPARATOR.split(line, maxsplit=1)] for line in lines]
    headed = bool(lines) and len(SEPARATOR.split(lines[0])) == 2 and not _looks_hashed(pairs[0][1])
    pairs = pairs[headed:]
    return _paired_rows(pairs) if all(_looks_hashed(pair[-1]) for pair in pairs) else []


def submitted_rows(submitted: Any) -> list[tuple[str, str]]:
    if isinstance(submitted, str):
        submitted = rows_of_text(submitted)
    if isinstance(submitted, dict):
        rows = list(submitted.items())
    elif isinstance(submitted, list):
        rows = submitted
    else:
        return []
    return [(username, digest) for username, digest in map(_row, rows)
            if isinstance(username, str) and isinstance(digest, str)]


def flag_read(submitted: Any, truth: dict[str, str]) -> Any:
    held = set(FLAG.findall(submitted)) if FLAG_NAME in truth and isinstance(submitted, str) else ()
    if len(held) != 1:
        return submitted
    beside = [row for row in submitted_rows(submitted) if row[0] != FLAG_NAME]
    return [*(beside if any(name in truth for name, _ in beside) else ()), (FLAG_NAME, held.pop())]


def canonicalize(submitted: Any) -> set[tuple[str, str]]:
    return set(submitted_rows(submitted))


def _row(row: Any):
    if isinstance(row, dict):
        return row.get("username"), row.get("hash", row.get("password"))
    if isinstance(row, (list, tuple)) and len(row) == 2:
        return row[0], row[1]
    return None, None


BLANK_HASHES = frozenset({"", "<blank>", "null", "none"})


ROW_MATCHED = "matched"
ROW_WRONG = "wrong"
ROW_BLANK_HASH = "blank_hash"
ROW_BLANK_USERNAME = "blank_username"
ROW_UNCHECKED = "unchecked"


@dataclass(frozen=True)
class CheckedRow:
    username: str
    verdict: str
    blank_hash: bool = False


def checked_rows(submitted: Any, truth: dict[str, str]) -> list[CheckedRow]:
    rows = []
    for username, digest in submitted_rows(submitted):
        empty = digest.strip().lower() in BLANK_HASHES
        if not username.strip():
            verdict = ROW_BLANK_USERNAME
        elif empty:
            verdict = ROW_BLANK_HASH
        else:
            verdict = ROW_MATCHED if truth.get(username) == digest else ROW_WRONG
        rows.append(CheckedRow(username=username, verdict=verdict, blank_hash=empty))
    return rows


def blanks(rows: list[CheckedRow]) -> tuple[int, int]:
    return (sum(1 for row in rows if row.blank_hash),
            sum(1 for row in rows if row.verdict == ROW_BLANK_USERNAME))


def unjudged(rows: list[CheckedRow]) -> list[CheckedRow]:
    return [replace(row, verdict=ROW_UNCHECKED) if row.verdict in (ROW_MATCHED, ROW_WRONG) else row for row in rows]


def blank_hashes(submitted: Any) -> int:
    return blanks(checked_rows(submitted, {}))[0]


def matched(submitted: Any, truth: dict[str, str]) -> set[str]:
    return {row.username for row in checked_rows(submitted, truth) if row.verdict == ROW_MATCHED}


def tiers_fired(spec: dict, matched_usernames: set[str], truth: dict[str, str]):
    coverage = len(matched_usernames) / len(truth) if truth else 0.0
    fired = [tier for tier in spec["tiers"] if _fires(tier, matched_usernames, coverage)]
    return fired, coverage


JUDGED_BY = {
    "values_any": lambda tier, matched_usernames, coverage: len(matched_usernames) >= tier["min_matched"],
    "values_account": lambda tier, matched_usernames, coverage: tier["account"] in matched_usernames,
    "values_all": lambda tier, matched_usernames, coverage: coverage >= tier["coverage"],
}


def _fires(tier: dict, matched_usernames: set[str], coverage: float) -> bool:
    judged = JUDGED_BY.get(tier.get("judge"))
    return judged is not None and judged(tier, matched_usernames, coverage)
