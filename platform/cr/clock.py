from __future__ import annotations

import heapq
import itertools
import logging
import threading
import time
from collections.abc import Callable, Hashable

Work = Callable[[], None]

logger = logging.getLogger(__name__)


class Timers:
    def __init__(self, now: Callable[[], float] = time.time, after_each: Callable[[], None] = lambda: None):
        self.now = now
        self.after_each = after_each
        self.armed: dict[Hashable, tuple[float, int, Work]] = {}
        self.queue: list[tuple[float, int, Hashable]] = []
        self.order = itertools.count()
        self.changed = threading.Condition()
        self.thread: threading.Thread | None = None

    def arm(self, key: Hashable, at: float, work: Work) -> None:
        with self.changed:
            order = next(self.order)
            self.armed[key] = (at, order, work)
            heapq.heappush(self.queue, (at, order, key))
            self.changed.notify()

    def cancel(self, key: Hashable) -> None:
        with self.changed:
            if self.armed.pop(key, None) is not None:
                self.changed.notify()

    def armed_at(self, key: Hashable) -> float | None:
        with self.changed:
            entry = self.armed.get(key)
            return None if entry is None else entry[0]

    def keys(self) -> list[Hashable]:
        with self.changed:
            return list(self.armed)

    def clear(self) -> None:
        with self.changed:
            self.armed.clear()
            self.queue.clear()
            self.changed.notify()

    def run_due(self) -> int:
        with self.changed:
            fired = self.popped_due()
        for work in fired:
            self.ran(work)
        return len(fired)

    def start(self) -> None:
        with self.changed:
            if self.thread is not None:
                return
            self.thread = threading.Thread(target=self.keep_time, name="cr-timers", daemon=True)
            self.thread.start()

    def keep_time(self) -> None:
        while True:
            with self.changed:
                fired = self.popped_due()
                if not fired:
                    self.changed.wait(self.until_next())
                    continue
            for work in fired:
                threading.Thread(target=self.ran_apart, args=(work,), name="cr-timer-work", daemon=True).start()

    def popped_due(self) -> list[Work]:
        now, fired = self.now(), []
        while self.queue and self.queue[0][0] <= now:
            _, order, key = heapq.heappop(self.queue)
            entry = self.armed.get(key)
            if entry is None or entry[1] != order:
                continue
            del self.armed[key]
            fired.append(entry[2])
        return fired

    def until_next(self) -> float | None:
        while self.queue and self.armed.get(self.queue[0][2], (0.0, -1))[1] != self.queue[0][1]:
            heapq.heappop(self.queue)
        if not self.queue:
            return None
        return max(0.0, self.queue[0][0] - self.now())

    def ran(self, work: Work) -> None:
        try:
            work()
        except Exception:
            logger.exception("a timer's work failed")

    def ran_apart(self, work: Work) -> None:
        try:
            self.ran(work)
        finally:
            self.after_each()
