from __future__ import annotations

import ipaddress
import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

ATTACKER = "attacker"
CUSTOMERS = "customers"
HELD = "addresses"


@dataclass(frozen=True)
class Block:
    key: str
    cidr: str
    count: int


def hosts_of(cidr: str) -> list[str]:
    return [str(address) for address in ipaddress.ip_network(cidr, strict=False).hosts()]


def drawn(blocks: Sequence[Block], reserved: Iterable[str], rng: random.Random) -> dict[str, tuple[str, ...]]:
    taken = {str(ipaddress.ip_address(address)) for address in reserved if address}
    found: dict[str, tuple[str, ...]] = {}
    for block in blocks:
        free = [address for address in hosts_of(block.cidr) if address not in taken]
        picked = free if len(free) <= block.count else rng.sample(free, block.count)
        found[block.key] = tuple(picked)
        taken.update(picked)
    return found


def split(origins: Mapping[str, int], attackers: Iterable[str], subnets: Mapping[str, str],
          reserved: Iterable[str], rng: random.Random) -> dict[str, dict]:
    attacking = set(attackers)
    blocks = [Block(key=origin, cidr=subnets[origin], count=count + (1 if origin in attacking else 0))
              for origin, count in sorted(origins.items())]
    held = drawn(blocks, reserved, rng)
    return {ATTACKER: {origin: held[origin][0] for origin in sorted(attacking) if held.get(origin)},
            CUSTOMERS: {origin: list(held[origin][1:] if origin in attacking else held[origin])
                        for origin in sorted(origins)}}


def customers_held(origins: Sequence[Mapping], held: Mapping | None) -> list[dict]:
    placed = (held or {}).get(CUSTOMERS)
    if not placed:
        return [dict(origin) for origin in origins]
    return [{**origin, "addresses": sorted(placed.get(origin["id"], ()), key=ipaddress.ip_address)}
            for origin in origins if placed.get(origin["id"])]


def people_of(origins: Sequence[Mapping], crawlers: Iterable[str]) -> list[str]:
    left_out = set(crawlers)
    return [address for origin in origins if not origin.get("operator")
            for address in origin["addresses"] if address not in left_out]


def attacker_held(origin_id: str, booted: str, held: Mapping | None) -> str:
    return ((held or {}).get(ATTACKER) or {}).get(origin_id) or booted
