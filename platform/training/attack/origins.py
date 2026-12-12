from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from django.db import transaction
from django.utils import timezone

from cr import errors
from cr.config import configured
from domain import addresses as drawing
from domain.types import ENGINE_WAF, RESPONSE_ORIGIN, ResponseRecord
from sandbox import attacker as box
from sandbox import crs, customers, edge
from sandbox.substrate import range_of
from telemetry import waf_log
from telemetry import events as log
from telemetry.models import AccessCursor
from training.models import Origin, Round, RuleSet

PROXY = "proxy"
ERROR_PAGES = 10
GIVEN_UP = "player"
ORIGIN_SWITCHED = "origin.switched"


@dataclass(frozen=True)
class Current:
    id: str
    label: str
    ip: str


@dataclass(frozen=True)
class Remaining:
    origin: Current | None
    left: int
    total: int
    spent: tuple[str, ...]
    origin_spent: bool = False


@dataclass(frozen=True)
class OriginLine:
    id: str
    label: str
    ip: str
    spent_at: datetime | None
    spent_by: str


def rows(found: Round) -> list[Origin]:
    return list(Origin.objects.filter(round=found))


def current_of(held: Sequence[Origin]) -> Origin | None:
    return next((row for row in held if row.spent_at is None), None)


def worn_of(held: Sequence[Origin]) -> Origin | None:
    worn = [row for row in held if row.worn_at is not None]
    return max(worn, key=lambda row: (row.worn_at, row.pk)) if worn else None


def following_of(held: Sequence[Origin]) -> Origin | None:
    worn = worn_of(held)
    start = held.index(worn) + 1 if worn is not None else 0
    return next((row for row in [*held[start:], *held[:start]] if row.spent_at is None and row is not worn), None)


def choosable(found: Round, ip: str) -> Origin:
    chosen = next((row for row in rows(found) if row.ip == ip), None)
    if chosen is None:
        raise errors.NotFound(code="unknown_origin")
    if chosen.spent_at is not None and chosen.pk != getattr(worn_of(rows(found)), "pk", None):
        raise errors.Conflict(code="origin_blocked")
    return chosen


def remaining_of(held: Sequence[Origin]) -> Remaining:
    worn = worn_of(held)
    return Remaining(origin=Current(id=worn.origin_id, label=worn.label, ip=worn.ip) if worn else None,
                     left=sum(1 for row in held if row.spent_at is None), total=len(held),
                     spent=tuple(row.ip for row in held if row.spent_at is not None),
                     origin_spent=worn is not None and worn.spent_at is not None)


def remaining(found: Round) -> Remaining:
    return remaining_of(rows(found))


def all_spent_at(found: Round) -> datetime | None:
    held = rows(found)
    if not held or current_of(held) is not None:
        return None
    return max(row.spent_at for row in held)


def lines(held: Sequence[Origin]) -> tuple[OriginLine, ...]:
    return tuple(OriginLine(id=row.origin_id, label=row.label, ip=row.ip, spent_at=row.spent_at,
                            spent_by=row.spent_by) for row in held)


def spends(found: Round) -> list[ResponseRecord]:
    return [ResponseRecord(at=row.spent_at, kind=RESPONSE_ORIGIN, source_ip=row.ip, by=row.spent_by or None)
            for row in rows(found)
            if row.spent_at is not None and row.spent_by != GIVEN_UP]


def attack_ips(found: Round) -> set[str]:
    return {row.ip for row in rows(found)}


def allow_writes(found: Round) -> None:
    held = rows(found)
    if held and current_of(held) is None:
        raise errors.Conflict(code="origins_spent")


def wearing(found: Round) -> Origin:
    held = rows(found)
    if not held:
        fill_pool(found)
        held = rows(found)
    if current_of(held) is None:
        raise errors.Conflict(code="origins_spent")
    return worn_of(held) or current_of(held)


def fill_pool(found: Round) -> Remaining:
    settings, reached = configured(), range_of(found)
    described = reached.describe()
    offered = sorted(box.origins(described, settings.box), key=lambda origin: (not origin["default"], origin["id"]))
    if not offered:
        raise box.AttackerUnavailable("the attacker box stands on no origin")
    with transaction.atomic():
        for origin in offered:
            Origin.objects.get_or_create(round=found, ip=drawing.attacker_held(origin["id"], origin["source_ip"],
                                                                               held_addresses(found)),
                                         defaults={"origin_id": origin["id"], "label": origin["label"]})
        AccessCursor.objects.get_or_create(allocation=found.allocation)
        held = rows(found)
        if held and worn_of(held) is None:
            Origin.objects.filter(pk=held[0].pk).update(worn_at=timezone.now())
    load_edge(found, reached)
    worn = worn_of(rows(found))
    if worn is not None:
        box.wear_origin({"source_ip": worn.ip}, reached.runner(PROXY))
    return remaining(found)


def held_addresses(found: Round) -> dict | None:
    return (found.traffic or {}).get(drawing.HELD)


def customer_origins(found: Round) -> list[dict]:
    return drawing.customers_held(customers.customer_origins(range_of(found).describe(), configured().box),
                                  held_addresses(found))


def draw_addresses(found: Round, rng: random.Random | None = None) -> dict:
    settings, reached = configured(), range_of(found)
    described = reached.describe()
    attacking = box.origins(described, settings.box)
    serving = customers.customer_origins(described, settings.box)
    counts = {origin["id"]: 0 for origin in attacking}
    counts.update({origin["id"]: len(origin["addresses"]) for origin in serving})
    subnets = {origin["id"]: origin["subnet"] for origin in [*serving, *attacking]}
    fixed = [origin["source_ip"] for origin in attacking if origin["default"]]
    gateways = [segment.gateway for segment in described.segments if segment.origin]
    held = held_addresses(found) or drawing.split(counts, [origin["id"] for origin in attacking], subnets,
                                                  [*fixed, *gateways], rng or random.SystemRandom())
    box.hold_origins(reached.runner(PROXY), sorted(held[drawing.ATTACKER].values()))
    customers.hold(reached.runner(customers.CUSTOMERS_ROLE),
                   sorted(address for placed in held[drawing.CUSTOMERS].values() for address in placed))
    with transaction.atomic():
        stored = Round.objects.select_for_update().filter(pk=found.pk).values_list("traffic", flat=True).first()
        found.traffic = {**(stored or {}), drawing.HELD: held}
        Round.objects.filter(pk=found.pk).update(traffic=found.traffic)
    return held


def customer_addresses(found: Round) -> list[str]:
    return [address for origin in customer_origins(found) for address in origin["addresses"]]


def load_edge(found: Round, reached) -> None:
    held = rows(found)
    pool = [row.ip for row in held]
    spent = [row.ip for row in held if row.left_at is not None]
    settings = configured()
    edge.restart(reached.runner(settings.edge.role), pool, spent, settings.edge)


def keep_edge(found: Round) -> None:
    held = rows(found)
    if not held:
        return
    settings, reached = configured(), range_of(found)
    if edge.listed(reached.runner(settings.edge.role), settings.edge.pool, settings.edge) != {row.ip for row in held}:
        load_edge(found, reached)


def close_edge(found: Round) -> None:
    if not rows(found):
        return
    settings = configured()
    edge.restart(range_of(found).runner(settings.edge.role), (), (), settings.edge)


def marked_spent(found: Round, ip: str, at: datetime, by: str) -> Origin | None:
    with transaction.atomic():
        if not Origin.objects.select_for_update().filter(round=found, ip=ip, spent_at=None).update(
                spent_at=at, spent_by=by):
            return None
    return Origin.objects.get(round=found, ip=ip)


def announce(found: Round, fallen: Sequence[Origin]) -> None:
    for row in fallen:
        log.append(found.pk, "origin.spent", {"ip": row.ip, "by": row.spent_by,
                                              "spent_at": row.spent_at.isoformat() if row.spent_at else None},
                   player_side="attack")
        if row.spent_by in (waf_log.DENY, waf_log.LIMIT_REQ):
            log.append(found.pk, "origin.refused", {"ip": row.ip, "by": row.spent_by}, player_side="defence")
    if fallen and current_of(rows(found)) is None:
        log.append(found.pk, "origins.spent", {}, player_side="attack")


def worn_instead(found: Round, leaving: Origin, ip: str) -> tuple[list[Origin], Origin | None]:
    with transaction.atomic():
        held = list(Origin.objects.select_for_update().filter(round=found))
        worn = worn_of(held)
        chosen = next((row for row in held if row.ip == ip), None)
        if chosen is not None and chosen.spent_at is not None and chosen.pk != getattr(worn, "pk", None):
            raise errors.Conflict(code="origin_blocked")
        if worn is None or worn.pk != leaving.pk or chosen is None or chosen.pk == worn.pk:
            return [], None
        now = timezone.now()
        cut = [row for row in held if row.spent_at is not None and row.left_at is None]
        Origin.objects.filter(pk__in=[row.pk for row in cut]).update(left_at=now)
        Origin.objects.filter(pk=chosen.pk).update(worn_at=now)
    return cut, chosen


def switch(found: Round, reached, leaving: Origin, ip: str) -> tuple[bool, list[errors.Unavailable]]:
    settings = configured()
    cut, chosen = worn_instead(found, leaving, ip)
    if chosen is None:
        return False, []
    try:
        box.wear_origin({"source_ip": chosen.ip}, reached.runner(PROXY))
    finally:
        refused = closed_at_the_edge(cut, reached.runner(settings.edge.role), settings.edge)
    log.append(found.pk, ORIGIN_SWITCHED, {"ip": chosen.ip, "by": GIVEN_UP}, player_side="attack")
    return True, refused


def closed_at_the_edge(fallen: Sequence[Origin], router, settings) -> list[errors.Unavailable]:
    refused: list[errors.Unavailable] = []
    for row in fallen:
        try:
            edge.spend(router, row.ip, settings)
        except errors.Unavailable as failed:
            refused.append(failed)
    return refused


def floor_of(found: Round) -> int | None:
    return (found.snapshot.get("round") or {}).get("limit_floor_rpm")


def waf_versions(found: Round) -> list[tuple[datetime, crs.LimitZones]]:
    waf = configured().waf
    return [(held.took_effect, crs.limit_zones_in("\n".join(crs.nginx_texts(held.files, waf))))
            for held in RuleSet.objects.filter(round=found, engine=ENGINE_WAF).order_by("version")]


def zones_at(versions: Sequence[tuple[datetime, crs.LimitZones]], at: datetime) -> crs.LimitZones:
    in_force = [zones for since, zones in versions if since <= at]
    if in_force:
        return in_force[-1]
    return versions[0][1] if versions else crs.LimitZones(rates={}, shared=frozenset())


def keep_cursor(held: AccessCursor, key: str, merged) -> None:
    with transaction.atomic():
        fresh = AccessCursor.objects.select_for_update().get(pk=held.pk)
        fresh.cursor = {**fresh.cursor, key: merged(fresh.cursor.get(key))}
        fresh.save(update_fields=["cursor"])
    held.cursor = fresh.cursor


def warned_once(found: Round, held: AccessCursor, key: str, kind: str, body: dict) -> None:
    warned = held.cursor.get("limit_warned", {})
    told = set(warned.get(str(found.pk), []))
    if key in told:
        return
    log.append(found.pk, kind, body, player_side="defence")
    keep_cursor(held, "limit_warned", lambda kept: {**(kept or {}), str(found.pk): sorted(
        set((kept or {}).get(str(found.pk), [])) | told | {key})})


def counted(found: Round, refusal: waf_log.Refusal, held: AccessCursor,
            versions: Sequence[tuple[datetime, crs.LimitZones]]) -> bool:
    if refusal.by == waf_log.DENY:
        return True
    zones = zones_at(versions, refusal.at)
    if refusal.zone in zones.shared:
        warned_once(found, held, f"shared:{refusal.zone}", "limit.shared_key", {"zone": refusal.zone})
        return False
    floor = floor_of(found)
    if not floor:
        return True
    rate = zones.rates.get(refusal.zone)
    if rate is None:
        return False
    if rate < floor:
        warned_once(found, held, f"{refusal.zone}:{rate}", "limit.below_floor",
                    {"zone": refusal.zone, "rate_rpm": rate, "floor_rpm": floor})
        return False
    return True


def within(found: Round, at: datetime) -> bool:
    return (found.started is not None and at >= found.started
            and (found.ends_at is None or at <= found.ends_at))


def spent_by_log(found: Round) -> list[Origin]:
    open_ips = {row.ip for row in rows(found) if row.spent_at is None}
    if not open_ips or not found.counts_play:
        return []
    held, _ = AccessCursor.objects.get_or_create(allocation=found.allocation)
    cursor = held.cursor.get("errors")
    versions: list[tuple[datetime, crs.LimitZones]] | None = None
    fallen: list[Origin] = []
    for _ in range(ERROR_PAGES):
        found_refusals, moved = waf_log.refusals(found, cursor)
        for refusal in found_refusals:
            if refusal.ip not in open_ips or not within(found, refusal.at):
                continue
            if refusal.by == waf_log.LIMIT_REQ and versions is None:
                versions = waf_versions(found)
            if not counted(found, refusal, held, versions or []):
                continue
            row = marked_spent(found, refusal.ip, refusal.at, refusal.by)
            if row is not None:
                open_ips.discard(row.ip)
                fallen.append(row)
        keep_cursor(held, "errors", lambda _kept, moved=moved: moved)
        if moved == cursor or not open_ips:
            break
        cursor = moved
    return fallen
