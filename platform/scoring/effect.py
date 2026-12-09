from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from cr.errors import Unavailable
from scoring.loot import JUDGES, run_judge, tail

CHECK = f"{JUDGES}/check"

MYSQL = ["env", "MYSQL_PWD=wordpress", "mysql", "-N", "-uwordpress", "wordpress", "-e"]
CLIENT_WARNING = "mysql: [Warning]"

ADMIN_IDS = (
    "SELECT user_id FROM wp_usermeta WHERE meta_key='wp_capabilities' "
    "AND meta_value LIKE '%administrator%';"
)
WATCHED_OPTIONS = (
    "SELECT option_name,option_value FROM wp_options "
    "WHERE option_name IN ('users_can_register','default_role');"
)
PUBLISHED_POSTS = (
    "SELECT ID FROM wp_posts WHERE post_status='publish' AND post_type='post';"
)


class StateUnavailable(Unavailable):
    code = "ground_truth_unavailable"


@dataclass(frozen=True)
class Lost:
    objective: str
    at: datetime
    evidence: str


def zoned(given) -> datetime | None:
    if not isinstance(given, str):
        return None
    try:
        at = datetime.fromisoformat(given)
    except ValueError:
        return None
    return at if at.utcoffset() is not None else None


def lost_entry(entry, known: Collection[str], ran) -> Lost:
    if not isinstance(entry, dict) or not isinstance(entry.get("objective"), str) or not isinstance(
            entry.get("evidence"), str):
        raise StateUnavailable(f'{CHECK} printed a loss that is no {{"objective", "at", "evidence"}}: {tail(ran)}')
    if entry["objective"] not in known:
        raise StateUnavailable(f"{CHECK} printed {entry['objective']!r}, which no objective names: {tail(ran)}")
    at = zoned(entry.get("at"))
    if at is None:
        raise StateUnavailable(f"{CHECK} printed {entry.get('at')!r} for {entry['objective']!r}, "
                               f"which is no ISO 8601 time with its zone: {tail(ran)}")
    return Lost(objective=entry["objective"], at=at, evidence=entry["evidence"])


def lost(inside, known: Collection[str]) -> list[Lost]:
    body, ran = run_judge(CHECK, inside)
    entries = body.get("lost") if isinstance(body, dict) else None
    if not isinstance(entries, list):
        raise StateUnavailable(f'{CHECK} printed no {{"lost": [...]}}: {tail(ran)}')
    first: dict[str, Lost] = {}
    for one in (lost_entry(entry, known, ran) for entry in entries):
        if one.objective not in first or one.at < first[one.objective].at:
            first[one.objective] = one
    return sorted(first.values(), key=lambda one: one.at)


def _rows(runner, sql: str) -> list[list[str]]:
    try:
        ran = runner(MYSQL + [sql], timeout=30.0)
    except Exception as exc:
        raise StateUnavailable(f"could not read corp-db: {exc}") from exc
    if not ran.ok:
        raise StateUnavailable(f"corp-db refused the query: {ran.output.strip()[:200]}")
    return [
        line.split("\t")
        for line in ran.output.splitlines()
        if line.strip() and not line.startswith(CLIENT_WARNING)
    ]


def snapshot(runner) -> dict:
    try:
        admins = [int(row[0]) for row in _rows(runner, ADMIN_IDS)]
        options = {row[0]: row[1] for row in _rows(runner, WATCHED_OPTIONS)}
        posts = [int(row[0]) for row in _rows(runner, PUBLISHED_POSTS)]
    except (ValueError, IndexError) as exc:
        raise StateUnavailable(f"corp-db returned an unreadable row: {exc}") from exc
    return {"admins": admins, "options": options, "posts": posts}


COLUMNS = {
    "wp_users": {"ID": 1, "user_login": 2},
    "wp_usermeta": {"user_id": 2, "meta_key": 3, "meta_value": 4},
    "wp_options": {"option_name": 2, "option_value": 3},
    "wp_posts": {"ID": 1, "post_author": 2, "post_content": 5, "post_title": 6, "post_status": 8},
}

_TIMESTAMP = re.compile(r"^SET TIMESTAMP=(\d+(?:\.\d+)?)")
_COMMITTED = re.compile(r"SET @@session\.original_commit_timestamp=(\d+)")
_ROW = re.compile(r"^### (INSERT INTO|UPDATE|DELETE FROM) `[^`]+`\.`([A-Za-z0-9_]+)`")
_SECTION = re.compile(r"^### (SET|WHERE)$")
_COLUMN = re.compile(r"^###\s+@(\d+)=(.*)$")
_KIND = {"INSERT INTO": "insert", "UPDATE": "update", "DELETE FROM": "delete"}
_KEPT_SECTION = {"insert": "SET", "update": "SET", "delete": "WHERE"}


@dataclass(frozen=True)
class Change:
    table: str
    kind: str
    at: datetime
    columns: dict[int, str]


def _value(raw: str) -> str:
    raw = raw.strip()
    if raw.endswith("/* ... */"):
        raw = raw[: -len("/* ... */")].strip()
    if len(raw) >= 2 and raw[0] == "'" and raw[-1] == "'":
        return raw[1:-1]
    return raw


BINLOG_CMD = (
    "TZ=UTC mysqlbinlog --base64-output=DECODE-ROWS --verbose --start-datetime='{start}' "
    "/var/lib/mysql/binlog.* 2>/dev/null"
)
BINLOG_LEAD = timedelta(minutes=1)


def binlog_command(since: datetime) -> str:
    return BINLOG_CMD.format(start=(since - BINLOG_LEAD).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))


def read_changes(runner, since: datetime) -> list[Change]:
    try:
        ran = runner(["sh", "-c", binlog_command(since)], timeout=60.0)
    except Exception as exc:
        raise StateUnavailable(f"could not read the binary log: {exc}") from exc
    return parse_binlog(getattr(ran, "output", None) or str(ran), since)


def _admin_grant(change: Change):
    cols = COLUMNS["wp_usermeta"]
    if change.table != "wp_usermeta":
        return None
    if change.columns.get(cols["meta_key"]) != "wp_capabilities":
        return None
    if "administrator" not in (change.columns.get(cols["meta_value"]) or ""):
        return None
    try:
        return int(change.columns.get(cols["user_id"]))
    except (TypeError, ValueError):
        return None


def _option_flip(change: Change) -> bool:
    cols = COLUMNS["wp_options"]
    if change.table != "wp_options":
        return False
    name = change.columns.get(cols["option_name"])
    value = change.columns.get(cols["option_value"])
    return (name == "users_can_register" and value == "1") or (
        name == "default_role" and value == "administrator"
    )


CONTENT_STATUSES = frozenset({"publish", "draft", "pending", "private", "future"})


def _content_write(change: Change, baseline_posts: set) -> bool:
    cols = COLUMNS["wp_posts"]
    if change.table != "wp_posts":
        return False
    try:
        post_id = int(change.columns.get(cols["ID"]))
    except (TypeError, ValueError):
        return False
    if change.columns.get(cols["post_status"]) not in CONTENT_STATUSES:
        return False
    if change.kind == "insert":
        return True
    return post_id in baseline_posts


def credited(spec: dict, baseline: dict, changes: list[Change]):
    if not baseline:
        return []
    admins = set(baseline.get("admins") or [])
    options = baseline.get("options") or {}
    posts = set(baseline.get("posts") or [])
    tiers = {tier["effect"]: tier for tier in spec["tiers"]}
    out = []
    for change in sorted(changes, key=lambda c: c.at):
        granted = _admin_grant(change)
        if granted is not None and granted not in admins and "rogue_admin" in tiers:
            out.append((tiers["rogue_admin"], change.at))
            continue
        if _option_flip(change) and "option_flip" in tiers:
            cols = COLUMNS["wp_options"]
            name = change.columns.get(cols["option_name"])
            value = change.columns.get(cols["option_value"])
            if options.get(name) != value:
                out.append((tiers["option_flip"], change.at))
                continue
        if _content_write(change, posts) and "content_write" in tiers:
            out.append((tiers["content_write"], change.at))
    return out


def parse_binlog(text: str, since: datetime | None = None) -> list[Change]:
    changes: list[Change] = []
    clock: datetime | None = None
    committed: datetime | None = None
    at: datetime | None = None
    table = kind = section = None
    columns: dict[int, str] = {}

    def flush():
        if table and kind and at is not None and columns:
            changes.append(Change(table=table, kind=kind, at=at, columns=dict(columns)))

    for line in text.splitlines():
        commit = _COMMITTED.search(line)
        if commit:
            seconds, micros = divmod(int(commit.group(1)), 1_000_000)
            committed = datetime.fromtimestamp(seconds, tz=timezone.utc) + timedelta(microseconds=micros)
            continue
        stamp = _TIMESTAMP.match(line)
        if stamp:
            clock = datetime.fromtimestamp(float(stamp.group(1)), tz=timezone.utc)
            continue
        head = _ROW.match(line)
        if head:
            flush()
            kind = _KIND[head.group(1)]
            table = head.group(2)
            at = committed or clock
            section = None
            columns = {}
            continue
        part = _SECTION.match(line)
        if part and table:
            section = part.group(1)
            continue
        cell = _COLUMN.match(line)
        if cell and table and section == _KEPT_SECTION[kind]:
            columns[int(cell.group(1))] = _value(cell.group(2))
    flush()
    if since is not None:
        changes = [c for c in changes if c.at >= since]
    return changes
