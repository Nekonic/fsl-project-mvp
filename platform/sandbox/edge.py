from __future__ import annotations

import hashlib
import ipaddress
import json
import ssl
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from cr.config import EdgeConfig
from sandbox.runner import RangeUnavailable

NO_ENTRIES = 1
CERTIFICATE_TOOL = "/usr/local/sbin/edge-certificate"
CA = "ca.pem"
CHAIN = "fullchain.pem"
KEY = "privkey.pem"
TRUST = 'cat > "/usr/local/share/ca-certificates/range-sites-$1.crt" && update-ca-certificates --fresh'
PEM_END = "-----END CERTIFICATE-----"


@dataclass(frozen=True)
class Certificate:
    ca: str
    chain: str
    key: str
    fingerprint: str


def _addresses(given: Iterable[str]) -> list[str]:
    try:
        return sorted({str(ipaddress.IPv4Address(str(one).strip())) for one in given}, key=ipaddress.IPv4Address)
    except ipaddress.AddressValueError as exc:
        raise ValueError(f"an edge set holds IPv4 addresses only: {exc}") from exc


def _element(config: EdgeConfig, set_name: str, addresses: list[str]) -> str:
    return f"add element {config.family} {config.table} {set_name} {{ {', '.join(addresses)} }}"


def _ran(router, argv: list[str], what: str, stdin: str | None = None):
    ran = router(argv, stdin=stdin)
    if not ran.ok:
        raise RangeUnavailable(f"the edge router could not {what}: {ran.output.strip()[:300]}")
    return ran


def admit(router, addresses: Iterable[str], config: EdgeConfig = EdgeConfig()) -> None:
    refill(router, addresses, (), config)


def _elements(pool: Iterable[str], spent: Iterable[str], config: EdgeConfig) -> list[str]:
    return [_element(config, name, found) for name, found in
            ((config.pool, _addresses(pool)), (config.spent, _addresses(spent))) if found]


def refill(router, pool: Iterable[str], spent: Iterable[str], config: EdgeConfig = EdgeConfig()) -> None:
    lines = _elements(pool, spent, config)
    if lines:
        _ran(router, ["nft", "-f", "-"], "add the round's addresses", stdin="\n".join(lines) + "\n")


def restart(router, pool: Iterable[str], spent: Iterable[str], config: EdgeConfig = EdgeConfig()) -> None:
    lines = [f"flush set {config.family} {config.table} {name}" for name in (config.pool, config.spent)]
    lines += _elements(pool, spent, config)
    _ran(router, ["nft", "-f", "-"], "start the round's addresses afresh", stdin="\n".join(lines) + "\n")


def spend(router, address: str, config: EdgeConfig = EdgeConfig()) -> None:
    [ip] = _addresses([address])
    _ran(router, ["nft", _element(config, config.spent, [ip])], f"mark {ip} spent")
    flushed = router(["conntrack", "-D", "-s", ip])
    if not flushed.ok and flushed.exit_code != NO_ENTRIES:
        raise RangeUnavailable(f"the edge router could not drop {ip}'s connections: {flushed.output.strip()[:300]}")


def listed(router, set_name: str, config: EdgeConfig = EdgeConfig()) -> set[str]:
    ran = _ran(router, ["nft", "-j", "list", "set", config.family, config.table, set_name], f"list {set_name}")
    try:
        document = json.loads(ran.output)
    except ValueError as exc:
        raise RangeUnavailable(f"the edge router listed {set_name} as no JSON: {exc}") from exc
    found: set[str] = set()
    for entry in document.get("nftables") or ():
        for element in (entry.get("set") or {}).get("elem") or ():
            found.add(element if isinstance(element, str) else str((element.get("elem") or {}).get("val", "")))
    return {one for one in found if one}


def fingerprint(chain: str) -> str:
    first = chain[:chain.index(PEM_END) + len(PEM_END)]
    digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(first)).hexdigest().upper()
    return ":".join(digest[at:at + 2] for at in range(0, len(digest), 2))


def held_certificate(directory: str) -> Certificate | None:
    try:
        ca, chain, key = ((Path(directory) / name).read_text() for name in (CA, CHAIN, KEY))
        return Certificate(ca=ca, chain=chain, key=key, fingerprint=fingerprint(chain))
    except (OSError, ValueError):
        return None


def _last_line(output: str) -> str:
    return next((line.strip() for line in reversed(output.splitlines()) if line.strip()), "")


def served_fingerprint(router) -> str:
    return _last_line(_ran(router, [CERTIFICATE_TOOL, "--fingerprint"], "read its certificate").output)


def hand_certificate(router, held: Certificate) -> None:
    bundle = held.chain.rstrip("\n") + "\n" + held.key.rstrip("\n") + "\n"
    took = _last_line(_ran(router, [CERTIFICATE_TOOL], "take the site certificate", stdin=bundle).output)
    if took != held.fingerprint:
        raise RangeUnavailable(f"the edge router serves {took[-120:]!r} after taking {held.fingerprint}")


def trust(box, held: Certificate) -> None:
    ran = box(["sh", "-c", TRUST, "sh", held.fingerprint.replace(":", "")], stdin=held.ca)
    if not ran.ok:
        raise RangeUnavailable(f"a box could not take the sites' CA into its trust store: {ran.output.strip()[-300:]}")


def certified(router, attacker, held: Certificate) -> bool:
    if served_fingerprint(router) == held.fingerprint:
        return False
    for box in (attacker, router):
        trust(box, held)
    hand_certificate(router, held)
    return True
