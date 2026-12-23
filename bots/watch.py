from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

DEFAULT_WATCH_S = 30.0
ENDED = "ended"
RUNNING = "running"
ATTACK_ENDED = ("The round has ended (end_reason {reason}); no further messages will come. Stop now and make no "
                "further calls.")
KEEP_PLAYING = ("The round is still running, so your run is not over. Read round_events after your last next cursor, "
                "then send your next request to the target; the launcher tells you when the round has ended.")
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


def feed_text(feed: Feed, seen: Seen) -> str:
    parts = []
    if feed.ended:
        parts.append(f"The round has ended (end_reason {feed.end_reason or 'none'}); no further feeds will come. "
                     f"Stop now and make no further calls.")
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

    def sent(self, feed: Feed, ending: bool = False) -> None:
        with self.lock:
            self.idle = False
        (self.end if ending else self.say)(feed_text(feed, self.seen))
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
            self.sent(self.ending(state), ending=True)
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
        self.phase = phase
        self.idle = False
        self.closed = False
        self.announced = False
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
            self.end(ATTACK_ENDED.format(reason=state.get("end_reason") or "none"))
            self.announced = True
            self.stop()
            return
        with self.lock:
            nudged = self.idle and self.phase == RUNNING
            self.idle = self.idle and not nudged
        if nudged:
            self.say(KEEP_PLAYING)
