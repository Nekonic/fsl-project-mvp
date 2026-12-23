from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from urllib.parse import unquote_to_bytes

DEFAULT_RATE = 1.0
FLOOR_FACTOR = 2
CUSTOMER_WORKERS_MOST = 64
NEEDED = ("users", "origins", "agents")
BOT_NEEDED = ("id", "kind", "origin", "agent", "actions")
BOT_ACTIONS = ("crawl", "monitor", "banner")
PERSON = "person"


class TrafficRefused(ValueError):
    pass


def checked(declared: object) -> dict:
    if not isinstance(declared, dict):
        raise TrafficRefused("the customers' traffic is a mapping")
    missing = [key for key in NEEDED if key not in declared]
    if missing:
        raise TrafficRefused(f"missing {', '.join(missing)}")
    if not declared["agents"]:
        raise TrafficRefused("customers need at least one browser")
    for bot in declared.get("bots") or ():
        checked_bot(bot)
    return declared


def checked_bot(bot: Mapping) -> None:
    missing = [key for key in BOT_NEEDED if key not in bot]
    if missing:
        raise TrafficRefused(f"bot {bot.get('id')!r} is missing {', '.join(missing)}")
    unknown = sorted(set(bot["actions"]) - set(BOT_ACTIONS))
    if unknown or not bot["actions"]:
        raise TrafficRefused(f"bot {bot['id']!r} names no bot action {unknown}")
    if bot["kind"] == PERSON:
        raise TrafficRefused(f"bot {bot['id']!r} needs a bot kind")
    if sum(key in bot for key in ("share", "per_round", "every_s")) != 1:
        raise TrafficRefused(f"bot {bot['id']!r} comes by a share of the flows, a number per round or a fixed "
                             f"interval, one of them")
    if "share" in bot and not 0 < float(bot["share"]) < 100:
        raise TrafficRefused(f"bot {bot['id']!r} needs a share between 0 and 100")
    for counted in ("per_round", "every_s"):
        if counted in bot and not (isinstance(bot[counted], int) and bot[counted] > 0):
            raise TrafficRefused(f"bot {bot['id']!r} needs a positive whole {counted}")


def browser_of(agents: Sequence[str], position: int) -> str:
    return agents[position % len(agents)]


def sent_from_a_browser(headers: Mapping[str, str], agent: str) -> dict[str, str]:
    if any(name.lower() == "user-agent" for name in headers):
        return dict(headers)
    return {**headers, "User-Agent": agent}


def allocated(weights: Mapping[str, float], total: int) -> list[str]:
    whole = sum(weights.values())
    shares = {origin: total * weight / whole for origin, weight in weights.items()}
    counts = {origin: int(share) for origin, share in shares.items()}
    for origin in sorted(shares, key=lambda one: (counts[one] - shares[one], one))[:total - sum(counts.values())]:
        counts[origin] += 1
    return [origin for origin in sorted(weights, key=lambda one: (-weights[one], one)) for _ in range(counts[origin])]


def rate_of(declared: Mapping) -> float:
    return float(declared.get("rate") or DEFAULT_RATE)


def busiest_per_minute(declared: Mapping) -> float:
    weights = {origin: weight for origin, weight in (declared.get("origins") or {}).items() if weight > 0}
    users = int(declared.get("users") or 0)
    if not weights or users <= 0:
        return 0.0
    homes = allocated(weights, users)
    most = max(homes.count(origin) for origin in set(homes))
    return rate_of(declared) * 60 * most / users


def limit_floor(declared: Mapping) -> int:
    return math.ceil(FLOOR_FACTOR * busiest_per_minute(declared))


def customer_workers(declared: Mapping) -> int:
    return min(CUSTOMER_WORKERS_MOST, 2 + int(rate_of(declared) * 2))


def limit_burst_floor(declared: Mapping) -> int:
    return customer_workers(declared) if limit_floor(declared) else 0


ENCODED_RUN = re.compile(r"(?:%[0-9A-Fa-f]{2})+")


def readable_path(path: str) -> str:
    where, mark, query = path.partition("?")
    return _decoded(where) + mark + _decoded(query.replace("+", " "))


def _decoded(part: str) -> str:
    return ENCODED_RUN.sub(_decoded_run, part)


def _decoded_run(found: re.Match) -> str:
    try:
        text = unquote_to_bytes(found[0]).decode("utf-8")
    except UnicodeDecodeError:
        return found[0]
    return "".join(f"%{ord(char):02X}" if ord(char) < 0x20 or ord(char) == 0x7F else char for char in text)
