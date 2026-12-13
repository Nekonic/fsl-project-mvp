from __future__ import annotations

import threading
from collections.abc import Hashable, Iterable


class Changes:
    def __init__(self):
        self.told = threading.Condition()
        self.counted: dict[Hashable, int] = {}

    def seen(self, key: Hashable) -> int:
        with self.told:
            return self.counted.get(key, 0)

    def seen_all(self, keys: Iterable[Hashable]) -> tuple[int, ...]:
        with self.told:
            return tuple(self.counted.get(key, 0) for key in keys)

    def tell(self, *keys: Hashable) -> None:
        with self.told:
            for key in keys:
                self.counted[key] = self.counted.get(key, 0) + 1
            self.told.notify_all()

    def wait(self, key: Hashable, since: int, seconds: float) -> bool:
        return self.wait_any((key,), (since,), seconds)

    def wait_any(self, keys: tuple[Hashable, ...], since: tuple[int, ...], seconds: float) -> bool:
        with self.told:
            return self.told.wait_for(lambda: tuple(self.counted.get(key, 0) for key in keys) != since,
                                      max(0.0, seconds))

    def forget(self, keys: Iterable[Hashable]) -> None:
        with self.told:
            for key in keys:
                self.counted.pop(key, None)
