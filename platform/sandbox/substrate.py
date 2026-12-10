from __future__ import annotations

import threading
import time
from importlib import import_module
from pathlib import Path

from cr.config import Config, RangeConfig, configured
from sandbox import declaration

KEPT_FOR = 300.0
KEPT_MAX = 64
clock = time.monotonic
kept: dict[tuple, tuple[float, object]] = {}
keeping = threading.Lock()


def factory(dotted: str):
    module, _, name = dotted.rpartition(".")
    return getattr(import_module(module), name)


def substrate(config: RangeConfig, declared: declaration.Declaration | None = None):
    declared = declared or declaration.read(Path(config.declaration), Path(config.source))
    return factory(config.substrate)(config.openstack, declared)


def whole_range(cfg: Config | None = None):
    return substrate((cfg or configured()).range)


def slot_range(number: int | None, cfg: Config | None = None, wargame: str = ""):
    whole = whole_range(cfg)
    if not hasattr(whole, "in_slot") or not number:
        return whole
    return whole.in_slot(number, wargame) if wargame else whole.in_slot(number)


def allocation_range(allocation, cfg: Config | None = None):
    config = cfg or configured()
    wargame = getattr(allocation, "range_wargame", "") or getattr(allocation, "wargame_id", "") or ""
    if not allocation.slot or allocation.pk is None:
        return slot_range(allocation.slot, config, wargame)
    key = (config.range, allocation.pk, allocation.slot)
    now = clock()
    with keeping:
        held = kept.get(key)
    if held is not None and now - held[0] < KEPT_FOR:
        return held[1]
    reached = slot_range(allocation.slot, config, wargame)
    with keeping:
        for stale in [old for old, (since, _) in kept.items() if now - since >= KEPT_FOR]:
            del kept[stale]
        while len(kept) >= KEPT_MAX:
            del kept[next(iter(kept))]
        kept[key] = (now, reached)
    return reached


def forget() -> None:
    with keeping:
        kept.clear()


def range_of(found, cfg: Config | None = None):
    return allocation_range(found.allocation, cfg)
