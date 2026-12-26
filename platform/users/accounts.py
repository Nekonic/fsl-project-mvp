from __future__ import annotations

import math
import secrets
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import auth
from django.contrib.auth import get_user_model, password_validation
from django.contrib.sessions.backends.db import SessionStore
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.middleware.csrf import get_token
from django.utils import timezone

from cr import errors
from cr.config import sign_up_from
from users import blocks, turnstile
from users.models import DisabledAccount, PasswordChangeRequired

SIGN_UPS_PER_ADDRESS_PER_HOUR = 40
PENDING_AT_MOST = 50
STAFF_SESSION_SECONDS = 3600


def issue_csrf(request) -> str:
    return get_token(request)


def refused_while_blocked(request) -> None:
    standing = blocks.standing(request)
    if standing is None:
        return
    left = max(1, math.ceil((standing.until - timezone.now()).total_seconds()))
    raise errors.TooMany(code="sign_in_blocked", params={
        "until": standing.until.isoformat(), "by": standing.kind, "retry_after": left,
    })


def inactive_refusal(username: str, password: str) -> str | None:
    waiting = get_user_model().objects.filter(username=username, is_active=False).first()
    if waiting is None or not waiting.check_password(password):
        return None
    return "account_disabled" if DisabledAccount.objects.filter(user=waiting).exists() else "account_pending"


def caller_hostname(request) -> str:
    return urlsplit("//" + request.get_host()).hostname or ""


def challenged_when_guessed(request, username: str, turnstile_token: str) -> None:
    if not turnstile.on() or blocks.from_the_platform_host(blocks.address(request)) or not blocks.challenged(username):
        return
    if not turnstile_token:
        raise errors.Invalid(code="turnstile_required", path="turnstile")
    turnstile.check(turnstile_token, blocks.address(request), caller_hostname(request), turnstile.SIGN_IN_ACTION)


def sign_in(request, username: str, password: str, turnstile_token: str = ""):
    refused_while_blocked(request)
    challenged_when_guessed(request, username, turnstile_token)
    user = auth.authenticate(request, username=username, password=password)
    refusal = inactive_refusal(username, password) if user is None else None
    if refusal is not None:
        raise errors.NotAPlayer(code=refusal)
    if user is None:
        blocks.failed(request, username)
        refused_while_blocked(request)
        raise errors.NotSignedIn(code="wrong_credentials")
    blocks.succeeded(request, user.get_username())
    auth.login(request, user)
    return user


def sign_out(request) -> None:
    auth.logout(request)


def staff_session() -> str:
    staff = get_user_model().objects.filter(is_staff=True, is_active=True, password_change_required=None)
    first = staff.order_by("pk").first()
    if first is None:
        raise errors.NotFound(code="unknown_user")
    session = SessionStore()
    session.update({auth.SESSION_KEY: str(first.pk), auth.BACKEND_SESSION_KEY: settings.AUTHENTICATION_BACKENDS[0],
                    auth.HASH_SESSION_KEY: first.get_session_auth_hash()})
    session.set_expiry(STAFF_SESSION_SECONDS)
    session.create()
    return session.session_key


TEMPORARY_PASSWORD_BYTES = 12


def password_errors(username: str, password: str, path: str = "password", user=None) -> list[errors.FieldError]:
    try:
        password_validation.validate_password(password, user=user or get_user_model()(username=username))
    except ValidationError as refused:
        return [errors.FieldError(path=path, code=error.code if error.code in errors.Invalid.codes else "invalid",
                                  params={key: value for key, value in (error.params or {}).items()
                                          if isinstance(value, int) and not isinstance(value, bool)})
                for error in refused.error_list]
    return []


def change_password(request, current_password: str, new_password: str) -> None:
    refused_while_blocked(request)
    user = request.user
    if not user.check_password(current_password):
        blocks.failed(request, user.username)
        refused_while_blocked(request)
        raise errors.Invalid(code="wrong_password", path="current_password")
    refusals = password_errors(user.username, new_password, path="new_password", user=user)
    if refusals:
        raise errors.Invalid(errors=tuple(refusals))
    blocks.succeeded(request, user.get_username())
    user.set_password(new_password)
    user.save(update_fields=["password"])
    PasswordChangeRequired.objects.filter(user=user).delete()
    auth.update_session_auth_hash(request, user)


def username_refusals(username: str) -> list[errors.FieldError]:
    if get_user_model().objects.filter(username__iexact=username).exists():
        return [errors.FieldError(path="username", code="username_taken")]
    return []


def create(username: str) -> tuple[object, str]:
    temporary = secrets.token_urlsafe(TEMPORARY_PASSWORD_BYTES)
    refusals = username_refusals(username)
    if refusals:
        raise errors.Invalid(errors=tuple(refusals))
    try:
        with transaction.atomic():
            made = get_user_model().objects.create_user(username=username, password=temporary)
            PasswordChangeRequired.objects.create(user=made)
    except IntegrityError as taken:
        raise errors.Invalid(code="username_taken", path="username") from taken
    return made, temporary


def reset_password(username: str) -> tuple[object, str]:
    found = user(username)
    if found.is_staff:
        raise errors.Conflict(code="staff_account")
    temporary = secrets.token_urlsafe(TEMPORARY_PASSWORD_BYTES)
    found.set_password(temporary)
    found.save(update_fields=["password"])
    PasswordChangeRequired.objects.get_or_create(user=found)
    return found, temporary


def refuse_from_outside(request) -> None:
    if not blocks.within(request, sign_up_from()):
        raise errors.NotAPlayer(code="sign_up_internal_only")


def pending() -> int:
    return get_user_model().objects.filter(is_active=False, disabled_account=None).count()


def sign_up_settings() -> dict[str, str]:
    return {"turnstile_site_key": turnstile.site_key()}


def sign_up(request, email: str, username: str, password: str, turnstile_token: str = ""):
    refuse_from_outside(request)
    users = get_user_model().objects
    if pending() >= PENDING_AT_MOST:
        raise errors.Unavailable(code="sign_ups_closed")
    if blocks.sign_ups_from(request) >= SIGN_UPS_PER_ADDRESS_PER_HOUR:
        raise errors.TooMany(code="sign_ups_throttled", params={"retry_after": blocks.COUNTED_FOR})
    if not (request.user.is_authenticated and request.user.is_staff):
        turnstile.check(turnstile_token, blocks.address(request), caller_hostname(request))
    refusals = username_refusals(username) + password_errors(username, password)
    if refusals:
        raise errors.Invalid(errors=tuple(refusals))
    blocks.count_sign_up(request)
    if users.filter(email__iexact=email).exists():
        unsaved = get_user_model()(username=username, email=email, is_active=False)
        unsaved.set_password(password)
        return unsaved
    return users.create_user(username=username, email=email, password=password, is_active=False)


def user(username: str):
    found = get_user_model().objects.filter(username=username).first()
    if found is None:
        raise errors.NotFound(code="unknown_user")
    return found


def users():
    return get_user_model().objects.select_related("disabled_account").order_by("is_active", "-date_joined")


def approved_names() -> list[str]:
    return list(get_user_model().objects.filter(is_active=True).order_by("username").values_list("username", flat=True))


def approve(username: str):
    found = user(username)
    DisabledAccount.objects.filter(user=found).delete()
    if not found.is_active:
        found.is_active = True
        found.save(update_fields=["is_active"])
    return found


def disable(username: str, by):
    found = user(username)
    if found.pk == by.pk:
        raise errors.Conflict(code="own_account")
    if found.is_active:
        found.is_active = False
        found.save(update_fields=["is_active"])
    DisabledAccount.objects.get_or_create(user=found)
    return found


def delete(username: str, by) -> None:
    found = user(username)
    if found.pk == by.pk:
        raise errors.Conflict(code="own_account")
    try:
        with transaction.atomic():
            found.delete()
    except ProtectedError as in_play:
        raise errors.Conflict(code="account_in_play") from in_play


def standing_blocks():
    return blocks.standing_blocks()


def unblock(block_id: int) -> None:
    if not blocks.lift(block_id):
        raise errors.NotFound(code="unknown_block")
