from __future__ import annotations

import itertools
import re
import threading
import time
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from http.cookies import CookieError, SimpleCookie

from django.utils import timezone

from cr import errors
from domain.scoring.metrics import page_load_parts
from domain.traffic import readable_path
from training.attack import actions as attack
from training.attack import origins
from training.models import Round, Player
from training.round import auth

KEPT_PER_ROUND = 200
PASSED_WHOLE_UP_TO = 4194304
PASSED_ON = ("Accept", "Accept-Language", "Content-Type", "User-Agent")
NOT_RETURNED = frozenset({"connection", "content-length", "keep-alive", "set-cookie", "transfer-encoding",
                          "content-encoding"})
ATTACK_PANE, BROWSE_PANE = "attack", "browse"
SCRIPT_ELEMENT = re.compile(rb"<script\b[^>]*>.*?</script\s*>", re.IGNORECASE | re.DOTALL)
PAGE_LOADS = frozenset({"document", "iframe", "frame"})

kept: dict[tuple[int, str], deque] = {}
jars: dict[tuple[int, str, str], dict[str, str]] = {}
numbers = itertools.count(time.time_ns() // 1000)
guard = threading.Lock()


@dataclass(frozen=True)
class Fetched:
    status: int
    headers: tuple[tuple[str, str], ...]
    body: bytes
    origins_left: int | None


def attack_player(found: Round, playing: Sequence[Player]) -> Player | None:
    return next((player for player in playing if player.side == "attack"), None)


def pane_of(found: Round, playing: Sequence[Player]) -> str:
    return ATTACK_PANE if attack_player(found, playing) is not None else BROWSE_PANE


def checked_host(found: Round, host: str) -> str:
    if host not in list(found.snapshot.get("wargame", {}).get("hosts") or ()):
        raise errors.NotFound()
    return host


def cookie_header(round_id: int, pane: str, host: str) -> str:
    with guard:
        jar = dict(jars.get((round_id, pane, host), {}))
    return "; ".join(f"{name}={value}" for name, value in jar.items())


def keep_cookies(round_id: int, pane: str, host: str, headers: Sequence[tuple[str, str]]) -> None:
    for name, value in headers:
        if name.lower() != "set-cookie":
            continue
        try:
            parsed = SimpleCookie(value)
        except CookieError:
            continue
        with guard:
            jar = jars.setdefault((round_id, pane, host), {})
            for morsel in parsed.values():
                if morsel["max-age"] == "0":
                    jar.pop(morsel.key, None)
                else:
                    jar[morsel.key] = morsel.value


def browse_source(found: Round) -> str:
    sources = origins.customer_addresses(found)
    if not sources:
        raise errors.Unavailable(code="range_unavailable")
    return sources[0]


def remember(found: Round, pane: str, method: str, host: str, path: str, status: int, size: int,
             source: str, sent_at: datetime) -> None:
    with guard:
        kept.setdefault((found.pk, pane), deque(maxlen=KEPT_PER_ROUND)).append({
            "id": next(numbers), "at": timezone.now(), "method": method, "url": f"https://{host}{readable_path(path)}",
            "status": status, "size": size, "path": path, "source": source, "sent_at": sent_at})


def without_scripts(headers: Sequence[tuple[str, str]], body: bytes) -> bytes:
    kind = next((value for name, value in headers if name.lower() == "content-type"), "")
    return SCRIPT_ELEMENT.sub(b"", body) if kind.split(";")[0].strip().lower() == "text/html" else body


def page_load(method: str, headers: Mapping[str, str]) -> bool:
    return method != "GET" or headers.get("Sec-Fetch-Dest", "document") in PAGE_LOADS


def browse(found: Round, playing: Sequence[Player], method: str, host: str, path: str,
           headers: Mapping[str, str], body: bytes | None) -> Fetched:
    auth.refuse_write(found)
    host = checked_host(found, host)
    passed = {name: headers[name] for name in PASSED_ON if headers.get(name)}
    player = attack_player(found, playing)
    pane = pane_of(found, playing)
    cookie = cookie_header(found.pk, pane, host)
    if cookie:
        passed["Cookie"] = cookie
    if player is not None:
        sent = attack.send(found, player, method, path, host=host, headers=passed, body=body, kind="site",
                           body_limit=PASSED_WHOLE_UP_TO)
        left = origins.remaining(found).left
    else:
        sent = attack.send_as_customer(found, browse_source(found), method, path, host=host, headers=passed,
                                       body=body, marker=found.allocation.browse_marker,
                                       body_limit=PASSED_WHOLE_UP_TO)
        left = None
    keep_cookies(found.pk, pane, host, sent.headers)
    remember(found, pane, method, host, path, sent.status, len(sent.body), sent.source_ip, sent.started)
    returned = tuple((name, value) for name, value in sent.headers if name.lower() not in NOT_RETURNED)
    return Fetched(status=sent.status, headers=returned, body=without_scripts(returned, sent.body), origins_left=left)


def requests_of(found: Round, playing: Sequence[Player], after: int = 0) -> list[dict]:
    let_go_of_gone_rounds()
    with guard:
        held = list(kept.get((found.pk, pane_of(found, playing)), ()))
    folded = page_load_parts([(str(one["id"]), one["source"], one["sent_at"], one["path"]) for one in held])
    return [record for record in held if record["id"] > after and str(record["id"]) not in folded]


def let_go_of_gone_rounds() -> None:
    with guard:
        held = {key[0] for key in kept} | {key[0] for key in jars}
    standing = set(Round.objects.filter(pk__in=held).values_list("pk", flat=True))
    for round_id in held - standing:
        forget(round_id)


def forget(round_id: int) -> None:
    with guard:
        for store in (kept, jars):
            for key in [key for key in store if key[0] == round_id]:
                del store[key]
