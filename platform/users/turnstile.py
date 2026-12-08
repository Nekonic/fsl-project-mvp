from __future__ import annotations

import requests

from cr import errors
from cr.config import turnstile

SITEVERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
ACTION = "signup"
SIGN_IN_ACTION = "signin"
WAIT_SECONDS = 5


def siteverify(fields: dict[str, str]) -> dict:
    answer = requests.post(SITEVERIFY, data=fields, timeout=WAIT_SECONDS)
    answer.raise_for_status()
    return answer.json()


def on() -> bool:
    return turnstile().on


def site_key() -> str:
    held = turnstile()
    return held.site_key if held.on else ""


def passed(said, hostname: str, action: str = ACTION) -> bool:
    return (isinstance(said, dict) and said.get("success") is True and said.get("hostname") == hostname
            and said.get("action") in (None, "", action))


def check(token: str, address: str, hostname: str, action: str = ACTION) -> None:
    held = turnstile()
    if not held.on:
        return
    if not token:
        raise errors.Invalid(code="turnstile_failed", path="turnstile")
    try:
        said = siteverify({"secret": held.secret, "response": token, "remoteip": address})
    except (requests.RequestException, ValueError) as failed:
        raise errors.Unavailable(code="turnstile_unavailable") from failed
    if not passed(said, hostname, action):
        raise errors.Invalid(code="turnstile_failed", path="turnstile")
