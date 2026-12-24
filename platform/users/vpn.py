from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction

from cr import errors
from cr.config import configured
from sandbox import attacker
from sandbox import vpn as tunnel
from sandbox.substrate import allocation_range, slot_range
from users.models import VpnProfile

ATTACKER = attacker.ATTACKER_ROLE

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Issued:
    profile: VpnProfile
    text: str


def in_no_round(user) -> None:
    return None


attach_to_running: list[Callable[..., None]] = [in_no_round]


def attach_by(attacher: Callable[..., None]) -> Callable[..., None]:
    before = attach_to_running[0]
    attach_to_running[0] = attacher
    return before


def profile_of(user) -> VpnProfile | None:
    return VpnProfile.objects.filter(user=user).first()


def profiles() -> list[VpnProfile]:
    return list(VpnProfile.objects.select_related("user"))


def endpoint_host(request_host: str) -> str:
    return settings.JUMP_HOST if settings.JUMP_HOST and request_host == settings.PUBLIC_HOST else request_host


def free_port(config) -> int:
    taken = set(VpnProfile.objects.values_list("port", flat=True))
    port = next((port for port in tunnel.ports(config) if port not in taken), None)
    if port is None:
        raise errors.Conflict(code="vpn_ports_full")
    return port


def issue(user, request_host: str) -> Issued:
    cfg = configured()
    pc, server = tunnel.key_pair(), tunnel.key_pair()
    with transaction.atomic():
        held = VpnProfile.objects.select_for_update().filter(user=user).first()
        if held is None:
            port = free_port(cfg.vpn)
            held = VpnProfile(user=user, port=port, address=tunnel.address_for(port, cfg.vpn))
        held.public_key, held.server_public_key, held.server_private_key = pc.public, server.public, server.private
        try:
            held.save()
        except IntegrityError as taken:
            raise errors.Conflict(code="vpn_ports_full") from taken
    if held.attached_slot is not None:
        put_on_kali(held)
        write_map()
    else:
        attach_to_running[0](user)
        held.refresh_from_db()
    shown = tunnel.profile_for(pc.private, held.port, held.server_public_key, endpoint_host(request_host),
                               Path(cfg.range.source), cfg.vpn)
    return Issued(profile=held, text=tunnel.profile_text(shown))


def revoke(user) -> None:
    held = profile_of(user)
    if held is None:
        return
    take_off_kali(held)
    held.delete()
    write_map()


def revoke_for(username: str) -> None:
    account = get_user_model().objects.filter(username=username).first()
    if account is None:
        raise errors.NotFound(code="unknown_user")
    revoke(account)


def put_on_kali(held: VpnProfile, reached=None) -> None:
    config = configured().vpn
    attacker.attach_peer((reached or slot_range(held.attached_slot)).runner(ATTACKER), held.server_private_key, held.public_key,
                         held.address, tunnel.kali_interface(config))


def take_off_kali(held: VpnProfile) -> None:
    if held.attached_slot is None:
        return
    try:
        attacker.detach_peer(slot_range(held.attached_slot).runner(ATTACKER))
    except (errors.DomainError, OSError) as failed:
        logger.warning("vpn profile %s: kali kept the tunnel: %s", held.pk, failed)


def attach(user, round_id: int, allocation, not_ended) -> bool:
    held = VpnProfile.objects.filter(user=user).first()
    if held is None:
        return False
    if held.attached_round not in (None, round_id) and not_ended(held.attached_round):
        raise errors.Conflict(code="playing_elsewhere", params={"username": user.username})
    reached = allocation_range(allocation)
    address = attacker.kali_address(reached)
    put_on_kali(held, reached)
    if not VpnProfile.objects.filter(pk=held.pk).update(attached_round=round_id, attached_slot=allocation.slot,
                                                        attached_address=address):
        attacker.detach_peer(reached.runner(ATTACKER))
        return False
    write_map()
    return True


def detach(round_id: int) -> int:
    attached = list(VpnProfile.objects.filter(attached_round=round_id))
    for held in attached:
        take_off_kali(held)
    VpnProfile.objects.filter(pk__in=[held.pk for held in attached]).update(
        attached_round=None, attached_slot=None, attached_address=None)
    if attached:
        write_map()
    return len(attached)


def write_map() -> None:
    attached = VpnProfile.objects.exclude(attached_address=None).values_list("port", "attached_address")
    tunnel.write_port_map(dict(attached), configured().vpn)


def endpoint(held: VpnProfile, request_host: str) -> str:
    return f"{endpoint_host(request_host)}:{held.port}"


def targets(held: VpnProfile) -> tuple[tuple[str, str], ...]:
    if held.attached_slot is None:
        return ()
    attached = slot_range(held.attached_slot).wargame
    held_range = configured().range
    return tuple((wargame, url) for wargame, url in tunnel.target_urls(Path(held_range.source),
                                                                       held_range.openstack.site_domain)
                 if wargame == attached)
