from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

DEFAULT_WATCH_S = 30.0
ENDED = "ended"
RUNNING = "running"
INTENT_TEXT_MAX = 80
INTENT_LINES = ("Your intent note is one line per timeline row below and nothing else: the row's id, a "
                "colon, and one short Korean item of at most " + str(INTENT_TEXT_MAX) + " characters on one aim: "
                "what you went after with that action, and why when it fits, for example "
                "3f9a2c1e: 관리자 계정 해시를 노리고 SQL 인젝션 요청을 보냄, "
                "7b2e4d10: 데이터베이스 버전을 알아내려고 오류를 일으킴 or "
                "9c1d2e3f: 공격 요청을 보낸 출발지 IP 5.188.10.10을 deny하려고 WAF 버전 2를 적용함. Write exactly one "
                "line for every row below and use no other id. Each line names the "
                "thing it is about itself, by the address its row denies or its version, names a "
                "version by the row's name as the screen shows it (WAF 버전 2, IDS 버전 1), and never "
                "points back with 그 or 이 to something another row names. A line never repeats the origin or the "
                "ip its row already shows beside it: the learner reads the line right under that row. Say the aim "
                "with a verb, ~하려고 ~함 or ~을 노림, never as a long noun phrase stacked before 요청을 보냄 (not "
                "데이터베이스 버전을 드러내는 오류 유발 요청을 보냄). One item holds one fact: never pack the "
                "technique, the tool, the address, the parameter and the purpose into one item, and never use one "
                "word twice in it (not 기법을 써서 … 스크립트를 쓴 sqlmap). End each item the way "
                "a debrief row ends, on ~함, ~음 or ~됨 (보냄, 노림, 시도함), never on -다 or -습니다. 보냄 takes what "
                "you sent, requests or a payload, never a technique: a scan is 스캔함 or 스캐너를 돌림, never "
                "스캐닝을 보냄. Leave the subject "
                "out, since it is you, and never make a thing the subject (not 요청이 막힘을 확인했다). An item says "
                "only what you meant that action to do, never what came of it: no 확보, 탈취, 달성, 덤프함, 잡음 or "
                "막힘, since the rows and the objectives show the outcome. An item names no time, no count, no "
                "number other than an address its row denies or its version, and no counted word (세 번째, "
                "세 계정, 전체), since its row shows them, and never quotes the "
                "row's title. Any English word in an item is one the rows below show (sqlmap, tamper), never a "
                "parameter, path, header, table or column name; say what the requests did, never 케이스 or a case "
                "id. A line containing any of these is dropped. Write no heading, "
                "lead-in or closing line around the lines.")
OWN_DOINGS = ("Read round_events from the start before you write: say you applied or fired only what its "
              "events show, and call an address the attacker's only when an alert you read names it.")
ATTACK_ENDED = ("The round has ended (end_reason {reason}). Read round_score until pending is false, then write your "
                "intent note as your last message and stop; no further messages will come. " + INTENT_LINES + " "
                + OWN_DOINGS)
TIMELINE_HEAD = ("These are the debrief timeline's rows of your player, as the learner reads them, one row per line. "
                 "id names the row, screen_time is the time the timeline shows for the row, until the time it shows "
                 "for the row's end, and title the name it shows for a run. Your intent lines go beside these rows:")
TIMELINE_ROWS_MAX = 60
SENT_HEAD = ("These are the requests the attacker's origins sent, as the debrief shows them: each line is one "
             "timeline row of the attacker with its screen_time, its origin and the method and path (with the "
             "query) of its first requests. When a line of yours names what an origin sent, name the part of the "
             "site and the parameter these paths show for that origin, never one you remember or guess:")
SENT_KINDS = frozenset({"case", "free_actions", "command.run"})
SENT_REQUESTS_MAX = 3
SENT_PATH_MAX = 160
TIMELINE_TRIES = 4
SCREEN_ZONE = timezone(timedelta(hours=9))
SCREEN_CLOCK = "%H:%M:%S"
TIMELINE_DROPPED = frozenset({"id", "lane", "at", "until", "case", "alerts", "alerted_requests", "run", "spent_at",
                              "intents"})
BY_THE_PLAYER = "player"
BY_THE_SETUP = "setup"
SCREEN_ENGINES = {"waf": "WAF", "ids": "IDS"}
OFF_SCREEN_VERSION = re.compile(r"(?:탐지 ?룰|룰셋|설정|정책|규칙)\s?버전")
OWN_ACTION_KINDS = {"attack": frozenset({"case", "free_actions", "tool.started", "tool.ended", "command.run",
                                         "origin.switched", "loot.refused", "loot.submitted"}),
                    "defence": frozenset({"rule.applied", "rule.refused"})}
INTENT_LINE = re.compile(r"^\s*(?:[-*\u2022]\s*)?`?\[?([0-9a-f]{8})\]?`?\s*[:\uff1a]\s*(\S.*?)\s*$")
LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
NOT_PROSE = re.compile(r"`[^`\n]*`|https?://\S+")
DIGIT = re.compile(r"\d")
SCREEN_TERMS = frozenset({"waf", "ids", "ip", "deny", "limit_req", "rate", "limit", "kibana", "crs", "debrief",
                          "forfeit", "signature", "range", "http", "https", "url"})
REWRITE_HEAD = ("These lines of your intent note would not be shown, because each holds a digit or an English word that "
                "none of the rows shows, or is longer than " + str(INTENT_TEXT_MAX) + " characters (the reason is "
                "after the line):")
REWRITE_TAIL = ("Write only these lines again, each starting with its row's id and a colon, one short item of one aim, "
                "with no digit other than an address the row denies or its version, never the origin or ip the "
                "row already shows, naming the thing in Korean "
                "words rather than by a table, column, parameter or path name. Then stop.")
MISSING_HEAD = "These rows of yours have no intent line yet:"
MISSING_TAIL = "Write one line for each of them, starting with its row's id and a colon. Then stop."
VERSIONED_KINDS = frozenset({"rule.applied", "rule.refused"})
KEEP_PLAYING = ("The round is still running, so your run is not over. Read round_events after your last next cursor "
                "and carry on with your next action; the launcher tells you when the round has ended.")
TRAFFIC_HEAD = ("Requests and refusals per source address since the last feed. These count every client alike, the "
                "normal customers, crawlers and the attacker; nothing here says whose an address is, and an address "
                "is the attacker's only once an attack alert names it as src_ip:")
LINES_MAX = 20
ALERT_PAGES_MAX = 5
ALERT_FIELDS = ("id", "time", "engine", "rule", "signature", "src_ip", "uri", "blocked")

Read = Callable[[str, dict], Mapping]


class Unread(Exception):
    pass


class SeatGone(Unread):
    pass


@dataclass
class Seen:
    phase: str | None
    alerts_after: int = 0
    traffic_after: str = ""
    addresses: set[str] = field(default_factory=set)
    origins: dict[str, dict] = field(default_factory=dict)


@dataclass(frozen=True)
class Feed:
    phase: str | None
    phase_changed: bool
    end_reason: str
    alerts: tuple[dict, ...]
    origins: tuple[dict, ...]
    new_addresses: frozenset[str]

    @property
    def ended(self) -> bool:
        return self.phase == ENDED

    @property
    def news(self) -> bool:
        return (self.ended or self.phase_changed or bool(self.alerts) or bool(self.new_addresses)
                or any(origin["refused"] for origin in self.origins))


def interval_of(claimed: Mapping) -> float:
    given = claimed.get("watch_s")
    return float(given) if given else DEFAULT_WATCH_S


def next_start(previous: float, interval: float, now: float) -> float:
    missed = max(0, int((now - previous) // interval))
    return previous + interval * (missed + 1)


def new_alerts(read: Read, after: int) -> tuple[list[dict], int]:
    found: list[dict] = []
    for _ in range(ALERT_PAGES_MAX):
        page = read("defence_alerts", {"after": after})
        rows = [row for row in page.get("alerts") or [] if int(row.get("id") or 0) > after]
        moved = int(page.get("next") or after)
        found.extend(rows)
        if not rows or moved <= after:
            break
        after = moved
    return found, after


def merged(origins: dict[str, dict], lines) -> None:
    for line in lines:
        if not isinstance(line, Mapping) or not line.get("ip"):
            continue
        held = origins.setdefault(line["ip"], {"ip": line["ip"], "requests": 0, "refused": 0, "last_at": None})
        held["requests"] += int(line.get("requests") or 0)
        held["refused"] += int(line.get("refused") or 0)
        if line.get("last_at") and (held["last_at"] is None or line["last_at"] > held["last_at"]):
            held["last_at"] = line["last_at"]


def busiest_first(origins) -> list[dict]:
    return sorted(origins, key=lambda origin: (-origin["refused"], -origin["requests"], origin["ip"]))


def listed(kind: str, rows: list[dict], more_hint: str) -> list[str]:
    lines = [json.dumps(row, ensure_ascii=False) for row in rows[:LINES_MAX]]
    if len(rows) > LINES_MAX:
        lines.append(f"... and {len(rows) - LINES_MAX} more {kind} not listed here ({more_hint}).")
    return lines


def screen_clock(text) -> str | None:
    try:
        found = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return found.astimezone(SCREEN_ZONE).strftime(SCREEN_CLOCK) if found.tzinfo else None


def timeline_row(row: Mapping) -> dict:
    shown = {"id": row.get("id"), "screen_time": screen_clock(row.get("at"))}
    if row.get("until") and (until := screen_clock(row["until"])) and until != shown["screen_time"]:
        shown["until"] = until
    shown.update({key: value for key, value in row.items() if key not in TIMELINE_DROPPED})
    if row.get("kind") in VERSIONED_KINDS and isinstance(row.get("version"), int) and row.get("engine") in SCREEN_ENGINES:
        shown["name"] = f"{SCREEN_ENGINES[row['engine']]} 버전 {row['version']}"
    return shown


def started_by_the_player(row: Mapping) -> bool:
    if row.get("kind") == "rule.applied" and row.get("source") == BY_THE_SETUP:
        return False
    if row.get("kind") == "tool.ended":
        return row.get("stopped_by") == BY_THE_PLAYER
    if row.get("kind") == "origin.switched":
        return row.get("by") in (None, BY_THE_PLAYER)
    return True


def own_rows(rows, side: str) -> list[Mapping]:
    kinds = OWN_ACTION_KINDS.get(side, frozenset())
    own = [row for row in rows if isinstance(row, Mapping) and row.get("lane") == side and row.get("id")
           and row.get("kind") in kinds and started_by_the_player(row) and screen_clock(row.get("at"))]
    own.sort(key=lambda row: datetime.fromisoformat(str(row["at"]).replace("Z", "+00:00")))
    return own


def strings_in(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [text for one in value.values() for text in strings_in(one)]
    if isinstance(value, (list, tuple)):
        return [text for one in value for text in strings_in(one)]
    return []


def shown_words(rows) -> frozenset[str]:
    texts = [text for row in rows if isinstance(row, Mapping)
             for text in strings_in({key: value for key, value in row.items() if key not in ("id", "intents")})]
    return frozenset(word.lower() for text in texts for word in LATIN_WORD.findall(text)) | SCREEN_TERMS


def shown_addresses(row: Mapping) -> list[str]:
    return [str(one) for one in (row.get("origin"), row.get("ip")) if one]


def without_row_facts(text: str, row: Mapping) -> str:
    for address in sorted({str(one) for one in row.get("denies") or () if one}, key=len, reverse=True):
        text = text.replace(address, "")
    version = row.get("version")
    if isinstance(version, int) and row.get("kind") in VERSIONED_KINDS:
        text = re.sub(rf"(?:버전|WAF|IDS)\s?{version}(?![\d.])", "", text, flags=re.IGNORECASE)
    return text


def lines_to_rewrite(note: str, rows, side: str) -> str | None:
    own = {str(row["id"]): row for row in own_rows(rows, side)[:TIMELINE_ROWS_MAX]}
    words = shown_words(rows)
    unshown = []
    written = set()
    for line in note.splitlines():
        found = INTENT_LINE.match(line)
        if not found or found[1] not in own:
            continue
        written.add(found[1])
        missing = [word for word in LATIN_WORD.findall(NOT_PROSE.sub("", found[2])) if word.lower() not in words]
        too_long = len(found[2]) > INTENT_TEXT_MAX
        off_name = OFF_SCREEN_VERSION.search(found[2]) is not None
        repeated = [address for address in shown_addresses(own[found[1]]) if address in found[2]]
        if missing or too_long or off_name or repeated or DIGIT.search(without_row_facts(found[2], own[found[1]])):
            why = ", ".join([*dict.fromkeys(missing), *(["too long"] if too_long else []),
                             *(["a version not named as the screen names it"] if off_name else []),
                             *(f"{address}, which the row already shows" for address in repeated)]) or "digit"
            unshown.append(f"{found[1]}: {found[2]} ({why})")
    unwritten = [json.dumps(timeline_row(row), ensure_ascii=False) for key, row in own.items() if key not in written]
    asked = ([REWRITE_HEAD, *unshown, REWRITE_TAIL] if unshown else []) + ([MISSING_HEAD, *unwritten, MISSING_TAIL] if unwritten else [])
    return "\n".join(asked) if asked else None


def timeline_text(read: Read, side: str) -> str | None:
    try:
        rows = read("round_debrief", {}).get("timeline") or []
    except SeatGone:
        return ""
    except Unread:
        return None
    own = own_rows(rows, side)
    if not own:
        return ""
    lines = [json.dumps(timeline_row(row), ensure_ascii=False) for row in own[:TIMELINE_ROWS_MAX]]
    if len(own) > TIMELINE_ROWS_MAX:
        lines.append(f"... and {len(own) - TIMELINE_ROWS_MAX} later rows not listed here.")
    sent = sent_text(rows) if side == "defence" else ""
    return "\n".join([TIMELINE_HEAD, *lines, *([sent] if sent else [])])


def sent_row(row: Mapping) -> dict:
    requests = [{"method": one.get("method"), "path": str(one.get("path") or "")[:SENT_PATH_MAX]}
                for one in row.get("actions") or [] if isinstance(one, Mapping) and one.get("path")]
    return {"screen_time": screen_clock(row.get("at")), "origin": row.get("origin"),
            "requests": requests[:SENT_REQUESTS_MAX]}


def sent_text(rows) -> str:
    sent = [row for row in rows if isinstance(row, Mapping) and row.get("lane") == "attack"
            and row.get("kind") in SENT_KINDS and row.get("origin") and row.get("actions")
            and screen_clock(row.get("at"))]
    sent.sort(key=lambda row: datetime.fromisoformat(str(row["at"]).replace("Z", "+00:00")))
    if not sent:
        return ""
    lines = [json.dumps(sent_row(row), ensure_ascii=False) for row in sent[:TIMELINE_ROWS_MAX]]
    if len(sent) > TIMELINE_ROWS_MAX:
        lines.append(f"... and {len(sent) - TIMELINE_ROWS_MAX} later rows not listed here.")
    return "\n".join([SENT_HEAD, *lines])


def with_rows(text: str, rows: str | None) -> str:
    return f"{text}\n{rows}" if rows else text


class TimelineWait:
    def __init__(self):
        self.tries = 0

    def rows(self, read: Read, side: str) -> tuple[bool, str | None]:
        rows = timeline_text(read, side)
        if rows is None and self.tries < TIMELINE_TRIES:
            self.tries += 1
            return False, None
        return True, rows


def feed_text(feed: Feed, seen: Seen) -> str:
    parts = []
    if feed.ended:
        parts.append(f"The round has ended (end_reason {feed.end_reason or 'none'}). Read round_score until "
                     f"pending is false, then write your intent note as your last message and stop; no further "
                     f"feeds will come. {INTENT_LINES} {OWN_DOINGS}")
    elif feed.phase_changed:
        parts.append(f"The phase is now {feed.phase}.")
    if feed.alerts:
        parts.append(f"{len(feed.alerts)} new alerts since the last feed:")
        parts.extend(listed("alerts", [{key: alert.get(key) for key in ALERT_FIELDS} for alert in feed.alerts],
                            f"read defence_alerts; the next cursor is now {seen.alerts_after}"))
    else:
        parts.append("No new alerts since the last feed.")
    if feed.origins:
        if feed.new_addresses:
            parts.append(f"Source addresses not seen before: {', '.join(sorted(feed.new_addresses))}.")
        parts.append(TRAFFIC_HEAD)
        parts.extend(listed("addresses", busiest_first(feed.origins), "read defence_traffic"))
    return "\n".join(parts)


class Watch:
    def __init__(self, read: Read, say: Callable[[str], None], close: Callable[[], None], phase: str | None,
                 end: Callable[[str], None] | None = None, gone: Callable[[], None] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.read = read
        self.say = say
        self.end = end or say
        self.close = close
        self.gone = gone or close
        self.clock = clock
        self.ended_at: float | None = None
        self.seen = Seen(phase=phase)
        self.idle = False
        self.closed = False
        self.announced = False
        self.timeline = TimelineWait()
        self.lock = threading.Lock()

    def turn_ended(self) -> None:
        with self.lock:
            self.idle = True

    def stop(self, seat_gone: bool = False) -> None:
        with self.lock:
            if self.closed:
                return
            self.closed = True
        (self.gone if seat_gone else self.close)()

    def gathered(self, state: Mapping) -> Feed:
        seen = self.seen
        phase = state.get("phase")
        alerts, alerts_after = new_alerts(self.read, seen.alerts_after)
        traffic = self.read("defence_traffic", {"after": seen.traffic_after})
        seen.alerts_after = alerts_after
        seen.traffic_after = str(traffic.get("next") or seen.traffic_after)
        merged(seen.origins, traffic.get("by_origin") or [])
        changed = phase != seen.phase
        seen.phase = phase
        return Feed(phase=phase, phase_changed=changed, end_reason=str(state.get("end_reason") or ""),
                    alerts=tuple(alerts), origins=tuple(seen.origins.values()),
                    new_addresses=frozenset(seen.origins) - seen.addresses)

    def sent(self, feed: Feed, rows: str | None = None, ending: bool = False) -> None:
        with self.lock:
            self.idle = False
        (self.end if ending else self.say)(with_rows(feed_text(feed, self.seen), rows))
        self.seen.addresses |= set(self.seen.origins)
        self.seen.origins = {}

    def tick(self) -> None:
        try:
            self.checked()
        except Unread:
            return

    def ending(self, state: Mapping) -> Feed:
        try:
            return self.gathered(state)
        except Unread:
            return Feed(phase=ENDED, phase_changed=self.seen.phase != ENDED,
                        end_reason=str(state.get("end_reason") or ""), alerts=(), origins=(),
                        new_addresses=frozenset())

    def checked(self) -> None:
        if self.closed:
            return
        try:
            state = self.read("defence_state", {})
        except SeatGone:
            self.stop(seat_gone=True)
            return
        if "phase" not in state:
            return
        if state.get("phase") == ENDED:
            if self.ended_at is None:
                self.ended_at = self.clock()
            ready, rows = self.timeline.rows(self.read, "defence")
            if not ready:
                return
            self.sent(self.ending(state), rows=rows, ending=True)
            self.announced = True
            self.stop()
            return
        if not self.idle:
            return
        feed = self.gathered(state)
        if feed.news:
            self.sent(feed)


class EndWatch:
    def __init__(self, read: Read, say: Callable[[str], None], close: Callable[[], None], phase: str | None,
                 operation: str = "attack_state", end: Callable[[str], None] | None = None,
                 gone: Callable[[], None] | None = None, clock: Callable[[], float] = time.monotonic):
        self.read = read
        self.say = say
        self.end = end or say
        self.close = close
        self.gone = gone or close
        self.clock = clock
        self.ended_at: float | None = None
        self.operation = operation
        self.side = operation.removesuffix("_state")
        self.phase = phase
        self.idle = False
        self.closed = False
        self.announced = False
        self.timeline = TimelineWait()
        self.lock = threading.Lock()

    def turn_ended(self) -> None:
        with self.lock:
            self.idle = True

    def stop(self, seat_gone: bool = False) -> None:
        with self.lock:
            if self.closed:
                return
            self.closed = True
        (self.gone if seat_gone else self.close)()

    def tick(self) -> None:
        if self.closed:
            return
        try:
            state = self.read(self.operation, {})
        except SeatGone:
            self.stop(seat_gone=True)
            return
        except Unread:
            return
        self.phase = state.get("phase", self.phase)
        if self.phase == ENDED:
            if self.ended_at is None:
                self.ended_at = self.clock()
            ready, rows = self.timeline.rows(self.read, self.side)
            if not ready:
                return
            self.end(with_rows(ATTACK_ENDED.format(reason=state.get("end_reason") or "none"), rows))
            self.announced = True
            self.stop()
            return
        with self.lock:
            nudged = self.idle and self.phase == RUNNING
            self.idle = self.idle and not nudged
        if nudged:
            self.say(KEEP_PLAYING)
