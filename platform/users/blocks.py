from __future__ import annotations

import hashlib
import ipaddress
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from users.models import SignInBlock, SignInCount

COUNTED_FOR = 60 * 60
TIERS = {
    "staff": {"failures": 3, "blocked_for": 60 * 60, "challenged_after": 5},
    "learner": {"failures": 10, "blocked_for": 15 * 60, "challenged_after": 10},
}
IPV6_COUNTED_PREFIX = 64
PLATFORM_HOST = ("127.0.0.0/8", "172.31.0.1/32")


def address(request) -> str:
    return request.META.get("REMOTE_ADDR", "")


def counted_network(given: str) -> str:
    if not is_address(given):
        return given
    caller = ipaddress.ip_address(given)
    if caller.version == 4:
        return str(caller)
    if caller.ipv4_mapped is not None:
        return str(caller.ipv4_mapped)
    return str(ipaddress.ip_network((caller.exploded.split("%")[0], IPV6_COUNTED_PREFIX), strict=False))


def network(request) -> str:
    return counted_network(address(request))


def is_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def from_the_platform_host(given: str) -> bool:
    if not is_address(given):
        return False
    caller = ipaddress.ip_address(given)
    own = [*PLATFORM_HOST, *(host for host in settings.ALLOWED_HOSTS if is_address(host))]
    return any(caller in ipaddress.ip_network(network, strict=False) for network in own)


def within(request, networks) -> bool:
    given = address(request)
    if not is_address(given):
        return False
    caller = ipaddress.ip_address(given)
    return any(caller in ipaddress.ip_network(network, strict=False) for network in networks)


def standing(request) -> SignInBlock | None:
    if from_the_platform_host(address(request)):
        return None
    return standing_blocks().filter(value=network(request)).first()


def tier(username: str) -> str:
    return "staff" if get_user_model().objects.filter(username=username, is_staff=True).exists() else "learner"


def count_of(key: str) -> int:
    return SignInCount.objects.filter(key=key, until__gt=timezone.now()).values_list("count", flat=True).first() or 0


def counted(key: str, seconds: int = COUNTED_FOR) -> int:
    now = timezone.now()
    SignInCount.objects.filter(until__lte=now).delete()
    if not SignInCount.objects.filter(key=key).update(count=F("count") + 1):
        try:
            with transaction.atomic():
                SignInCount.objects.create(key=key, count=1, until=now + timedelta(seconds=seconds))
        except IntegrityError:
            SignInCount.objects.filter(key=key).update(count=F("count") + 1)
    return count_of(key)


def uncounted(key: str, by: int) -> None:
    if by <= 0:
        return
    SignInCount.objects.filter(key=key, count__lte=by).delete()
    SignInCount.objects.filter(key=key, count__gt=by).update(count=F("count") - by)


def forgotten(keys: list[str]) -> None:
    SignInCount.objects.filter(key__in=keys).delete()


def address_failures(named_tier: str, caller_network: str) -> str:
    return f"sign-in-failures:{named_tier}:address:{caller_network}"


def hashed(username: str) -> str:
    return hashlib.sha256(username.encode()).hexdigest()[:32]


def account_failures(named_tier: str, caller_network: str, username: str) -> str:
    return f"{address_failures(named_tier, caller_network)}:account:{hashed(username)}"


def username_failures(username: str) -> str:
    return f"sign-in-failures:username:{hashed(username)}"


def challenged(username: str) -> bool:
    return count_of(username_failures(username)) >= TIERS[tier(username)]["challenged_after"]


def block(value: str, username: str, named_tier: str, failures: int) -> None:
    SignInBlock.objects.update_or_create(kind="address", value=value, defaults={
        "username": username, "reason": f"{named_tier}-failures", "failures": failures,
        "until": timezone.now() + timedelta(seconds=TIERS[named_tier]["blocked_for"]),
    })


def failed(request, username: str) -> None:
    if from_the_platform_host(address(request)):
        return
    caller, named_tier = network(request), tier(username)
    by_address = counted(address_failures(named_tier, caller))
    counted(account_failures(named_tier, caller, username))
    counted(username_failures(username))
    if by_address >= TIERS[named_tier]["failures"]:
        block(caller, username, named_tier, by_address)


def succeeded(request, username: str) -> None:
    caller = network(request)
    for named_tier in TIERS:
        own = account_failures(named_tier, caller, username)
        uncounted(address_failures(named_tier, caller), count_of(own))
        forgotten([own])
    forgotten([username_failures(username)])


def lift(block_id: int) -> bool:
    lifted = SignInBlock.objects.filter(pk=block_id).first()
    if lifted is None:
        return False
    forgotten([address_failures(named_tier, lifted.value) for named_tier in TIERS])
    lifted.delete()
    return True


def standing_blocks():
    return SignInBlock.objects.filter(kind="address", until__gt=timezone.now())


def sign_ups_from(request) -> int:
    return count_of(f"sign-ups:{network(request)}")


def count_sign_up(request) -> None:
    counted(f"sign-ups:{network(request)}")
