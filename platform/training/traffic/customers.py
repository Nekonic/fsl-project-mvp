from __future__ import annotations

import json
import logging
import random
import secrets
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import yaml
from django.conf import settings
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from cr import errors
from domain.traffic import DEFAULT_RATE, allocated, rate_of
from domain.types import ACTION_CASE, CORRELATION_MARKER, ActionRecord
from training.attack import actions as attack
from training.attack import origins as attack_origins
from training.models import CustomerRequest, Round

BENIGN_EVERY_S = 60
BENIGN_ACTION = "benign"
PLATFORM_USER = "platform"
RATE = DEFAULT_RATE
FLOWS = 2000
PULL_LIMIT = 1 << 20
KOREAN = "kr"
KOREAN_WRITES_ENGLISH = 0.15
LANGUAGES = {KOREAN: "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7", "": "en-US,en;q=0.9"}
SEARCHES = ("search-korean", "search-english", "search-unusual")
COMMENTS = {"comment": None, "comment-code": "code"}
ACTIONS = ("home", "newest", "post", *SEARCHES, "login", *COMMENTS)
BOT_ACTIONS = ("crawl", "monitor", "banner")
ROBOTS = "robots"
BOT_NEEDED = ("id", "kind", "origin", "agent", "actions")
PERSON = "person"
NEEDED = ("users", "origins", "accounts", "posts", "agents", "searches", "comments", "profiles", "default_profile")

logger = logging.getLogger(__name__)


class TrafficRefused(ValueError):
    pass


def setup(found: Round) -> Mapping[str, Any]:
    return found.snapshot.get("round") or {}


def benign_cases(found: Round) -> list[str]:
    declared = setup(found).get("benign_cases")
    if declared:
        return list(declared)
    return [case["name"] for case in attack.declared_cases(found)
            if case.get("malicious") is False and "tool" not in case]


def benign_sent(found: Round):
    return CustomerRequest.objects.filter(round=found).exclude(benign_case=None)


def passes(found: Round) -> int:
    names = benign_cases(found)
    if not names:
        return 0
    counted = dict(benign_sent(found).values_list("benign_case").annotate(sent=Count("id")))
    return min(counted.get(name, 0) for name in names)


def due(found: Round, now: datetime) -> bool:
    last = benign_sent(found).order_by("-sent_at").values_list("sent_at", flat=True).first()
    return last is None or now - last >= timedelta(seconds=BENIGN_EVERY_S)


def origin_of(origins: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    return {address: origin["id"] for origin in origins for address in origin["addresses"]}


def fire_pass(found: Round) -> int:
    origins = attack_origins.customer_origins(found)
    bots = set(found.traffic.get("crawler_addresses") or ())
    sources = [address for origin in origins if not origin.get("operator")
               for address in origin["addresses"] if address not in bots]
    if not sources:
        raise errors.Unavailable(code="range_unavailable")
    home = origin_of(origins)
    fired = 0
    for at, name in enumerate(benign_cases(found)):
        source = sources[at % len(sources)]
        try:
            sent = attack.fire_benign(found, name, source)
        except errors.DomainError:
            logger.exception("round %s: the benign case %s did not reach the target", found.pk, name)
            continue
        CustomerRequest.objects.create(
            round=found, marker=sent.marker, action=BENIGN_ACTION, user=PLATFORM_USER, origin=home.get(source, ""),
            source_ip=source, method=sent.method, path=sent.path, status=sent.status, sent_at=sent.started,
            elapsed_ms=max(0, int((sent.ended - sent.started).total_seconds() * 1000)), benign_case=name)
        fired += 1
    return fired


def benign_records(found: Round) -> tuple[ActionRecord, ...]:
    return tuple(
        ActionRecord(action_id=f"benign-{row.pk}", kind=ACTION_CASE, marker=row.marker,
                     correlation=CORRELATION_MARKER, source_ip=row.source_ip, started_at=row.sent_at,
                     ended_at=row.sent_at + timedelta(milliseconds=row.elapsed_ms), case_id=row.benign_case,
                     malicious=False, method=row.method, path=row.path)
        for row in benign_sent(found).order_by("sent_at", "id"))


def declared_traffic(wargame_id: str) -> dict[str, Any] | None:
    path = Path(settings.CR_SOURCE) / "wargames" / wargame_id / "traffic.yaml"
    if not path.is_file():
        return None
    return checked(yaml.safe_load(path.read_text(encoding="utf-8")))


def checked(declared: Any) -> dict[str, Any]:
    if not isinstance(declared, dict):
        raise TrafficRefused("the customers' traffic is a mapping")
    missing = [key for key in NEEDED if key not in declared]
    if missing:
        raise TrafficRefused(f"missing {', '.join(missing)}")
    for name, weights in declared["profiles"].items():
        unknown = sorted(set(weights) - set(ACTIONS))
        if unknown:
            raise TrafficRefused(f"profile {name!r} names no action {unknown}")
        if any(action in SEARCHES and not declared["searches"].get(action.removeprefix("search-"))
               for action in weights):
            raise TrafficRefused(f"profile {name!r} searches with no term declared")
        if any(COMMENTS.get(action) and not declared["comments"].get(COMMENTS[action]) for action in weights):
            raise TrafficRefused(f"profile {name!r} posts a comment kind with no comment declared")
    if not isinstance(declared["accounts"], dict) or not all(
            isinstance(password, str) and password for password in declared["accounts"].values()):
        raise TrafficRefused("accounts maps each account to the password the site keeps for it")
    if declared["default_profile"] not in declared["profiles"]:
        raise TrafficRefused(f"default_profile {declared['default_profile']!r} is not a profile")
    if not declared["posts"] or not declared["agents"]:
        raise TrafficRefused("customers need at least one post and one browser")
    for bot in declared.get("bots") or ():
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
    return declared


def bots_placed(declared: Mapping[str, Any], available: Sequence[Mapping[str, Any]],
                target: str) -> tuple[list[dict], set[str]]:
    offered = {origin["id"]: list(origin.get("addresses") or ()) for origin in available}
    operated = {origin["id"]: bool(origin.get("operator")) for origin in available}
    taken: set[str] = set()
    placed = []
    for bot in declared.get("bots") or ():
        spare = [address for address in offered.get(bot["origin"], ()) if address not in taken]
        if len(spare) < (1 if operated.get(bot["origin"]) else 2):
            continue
        taken.add(spare[-1])
        placed.append({"id": str(bot["id"]), "kind": str(bot["kind"]), "origin": bot["origin"], "bind": spare[-1],
                       "target": target, "agent": bot["agent"], "language": "", "account": None,
                       "share": float(bot.get("share") or 0), "per_round": int(bot.get("per_round") or 0),
                       "every_s": int(bot.get("every_s") or 0),
                       "actions": dict(bot["actions"]),
                       "robots": bool(bot.get("robots")), "encoding": str(bot.get("encoding") or ""),
                       "accept": str(bot.get("accept") or ""),
                       "host": str(bot.get("host") or "")})
    return placed, taken


def personas(declared: Mapping[str, Any], available: Sequence[Mapping[str, Any]], target: str, rng: random.Random,
             kept_for_bots: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    offered = {origin["id"]: origin for origin in available}
    weights = {origin: weight for origin, weight in declared["origins"].items() if origin in offered and weight > 0}
    if not weights:
        raise errors.Unavailable(code="range_unavailable")
    accounts = list(declared["accounts"])
    turns: dict[str, int] = {}
    found = []
    for index, home in enumerate(allocated(weights, int(declared["users"]))):
        origin = offered[home]
        addresses = [address for address in origin.get("addresses") or () if address not in kept_for_bots] or [""]
        turn = turns.get(home, 0)
        turns[home] = turn + 1
        found.append({
            "id": f"u{index + 1:02d}", "kind": PERSON, "origin": home, "bind": addresses[turn % len(addresses)],
            "target": target, "agent": rng.choice(declared["agents"]),
            "language": LANGUAGES.get(home, LANGUAGES[""]),
            "account": accounts.pop(0) if accounts and (home == KOREAN or KOREAN not in weights) else None,
        })
    return found


def comment_of(declared: Mapping[str, Any], persona: Mapping[str, Any], rng: random.Random,
               kind: str | None) -> dict:
    if kind:
        chosen = rng.choice(declared["comments"][kind])
    else:
        korean = persona["origin"] == KOREAN and rng.random() >= KOREAN_WRITES_ENGLISH
        chosen = rng.choice(declared["comments"]["korean" if korean else "english"])
    return dict(chosen) if isinstance(chosen, Mapping) else {"text": chosen}


def steps(declared: Mapping[str, Any], action: str, persona: Mapping[str, Any], rng: random.Random) -> list[dict]:
    if action == ROBOTS:
        return [{"step": "robots", "method": "GET", "path": "/robots.txt"}]
    if action == "monitor":
        return [{"step": action, "method": "HEAD", "path": "/"}]
    if action == "banner":
        return [{"step": action, "method": "GET", "path": "/"}]
    if action == "crawl":
        page = rng.choice(["/", *(f"/posts/{post}/" for post in declared["posts"])])
        return [{"step": "crawl", "method": "GET", "path": page}]
    if action == "home":
        return [{"step": "home", "method": "GET", "path": "/"}]
    if action == "newest":
        return [{"step": "home", "method": "GET", "path": "/?" + urlencode({"sort": "-created_at"})}]
    if action == "post":
        return [{"step": "post", "method": "GET", "path": f"/posts/{rng.choice(declared['posts'])}/"}]
    if action in SEARCHES:
        term = rng.choice(declared["searches"][action.removeprefix("search-")])
        return [{"step": "search", "method": "GET", "path": "/search/?" + urlencode({"q": term})}]
    if action == "login":
        account = persona["account"]
        return [{"step": "login.form", "method": "GET", "path": "/accounts/login/"},
                {"step": "login", "method": "POST", "path": "/accounts/login/", "csrf": True, "follow": True,
                 "form": {"username": account["username"], "password": account["password"], "next": ""}}]
    said = comment_of(declared, persona, rng, COMMENTS[action])
    post = rng.choice(said.get("posts") or declared["posts"])
    return [{"step": "post", "method": "GET", "path": f"/posts/{post}/"},
            {"step": "comment", "method": "POST", "path": f"/posts/{post}/comments/", "csrf": True, "follow": True,
             "form": {"body": said["text"]}}]


def scheduled(bots: Sequence[tuple[int, Mapping[str, Any]]], rng: random.Random, count: int,
              window: int | None, rate: float = RATE) -> dict[int, int]:
    span = max(1, min(count, window or count))
    placed: dict[int, int] = {}
    for index, bot in bots:
        if bot.get("every_s"):
            step = max(1, round(int(bot["every_s"]) * rate))
            for position in range(rng.randrange(step), count, step):
                placed[position] = index
    for index, bot in bots:
        free = [position for position in range(span) if position not in placed]
        for position in rng.sample(free, min(len(free), int(bot.get("per_round") or 0))):
            placed[position] = index
    return placed


def flows(declared: Mapping[str, Any], profile: str, users: Sequence[Mapping[str, Any]], rng: random.Random,
          count: int = FLOWS, window: int | None = None, rate: float = RATE) -> list[dict]:
    weights = declared["profiles"][profile]
    people = [index for index, user in enumerate(users) if user.get("kind", PERSON) == PERSON]
    bots = [(index, user) for index, user in enumerate(users) if user.get("kind", PERSON) != PERSON]
    placed = scheduled(bots, rng, count, window, rate)
    rendered = []
    fetched_robots: set[int] = set()
    for position in range(count):
        drawn, index = rng.random() * 100, placed.get(position)
        for at, bot in bots if index is None else ():
            drawn -= float(bot.get("share") or 0)
            if drawn < 0:
                index = at
                break
        if index is not None:
            persona = users[index]
            allowed = [action for action, weight in persona["actions"].items() if weight > 0]
            action = rng.choices(allowed, [persona["actions"][action] for action in allowed])[0]
            if persona.get("robots") and index not in fetched_robots:
                fetched_robots.add(index)
                action = ROBOTS
        else:
            index = people[rng.randrange(len(people))]
            persona = users[index]
            allowed = [action for action in weights
                       if weights[action] > 0 and (action != "login" or persona["account"])]
            action = rng.choices(allowed, [weights[action] for action in allowed])[0]
        rendered.append({"user": index, "action": action, "steps": steps(declared, action, persona, rng)})
    return rendered


def plan(declared: Mapping[str, Any], profile: str, users: Sequence[Mapping[str, Any]], host: str, seed: str,
         rate: float = RATE, count: int = FLOWS, seconds: int | None = None) -> dict:
    window = int(seconds * rate) if seconds else None
    return {"host": host, "rate": rate, "profile": profile, "users": list(users),
            "flows": flows(declared, profile, users, random.Random(f"{seed}:{profile}"), count, window, rate)}


def records(chunk: str) -> tuple[list[dict], int]:
    complete = chunk[:chunk.rfind("\n") + 1]
    found = []
    for line in complete.splitlines():
        try:
            record = json.loads(line) if line.strip() else None
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("marker"):
            found.append(record)
    return found, len(complete.encode())


def row_of(found: Round, record: Mapping[str, Any]) -> CustomerRequest:
    return CustomerRequest(
        round=found, marker=str(record["marker"])[:64], action=str(record.get("action", ""))[:32],
        user=str(record.get("user", ""))[:32], origin=str(record.get("origin", ""))[:32],
        source_ip=record.get("source_ip") or None, method=str(record.get("method", ""))[:8],
        path=str(record.get("path", "")), status=int(record.get("status") or 0),
        sent_at=parse_datetime(str(record.get("sent_at") or "")) or timezone.now(),
        elapsed_ms=max(0, int(record.get("elapsed_ms") or 0)))


def kept(found: Round, **changed) -> dict:
    with transaction.atomic():
        stored = Round.objects.select_for_update().filter(pk=found.pk).values_list("traffic", flat=True).first()
        found.traffic = {**(stored or {}), **changed}
        Round.objects.filter(pk=found.pk).update(traffic=found.traffic)
    return found.traffic


def pull(found: Round) -> int:
    offset, taken = int(found.traffic.get("offset", 0)), 0
    while True:
        chunk = attack.customer_records(found, offset, PULL_LIMIT)
        rows, used = records(chunk)
        CustomerRequest.objects.bulk_create([row_of(found, record) for record in rows], ignore_conflicts=True)
        offset, taken = offset + used, taken + len(rows)
        kept(found, offset=offset)
        if used == 0 or len(chunk.encode()) < PULL_LIMIT:
            return taken


def fresh_passwords(found: Round) -> dict[str, str]:
    try:
        declared = declared_traffic(found.snapshot["wargame"]["id"])
    except TrafficRefused:
        return {}
    accounts = (declared or {}).get("accounts") or {}
    if found.snapshot["wargame"].get("judge_files"):
        return {str(name): str(password) for name, password in accounts.items()}
    return {str(name): secrets.token_urlsafe(18) for name in accounts}


def signing_in(declared: Mapping[str, Any], passwords: Mapping[str, str]) -> dict[str, Any]:
    return {**declared, "accounts": [{"username": str(name), "password": passwords[str(name)]}
                                     for name in declared["accounts"] if str(name) in passwords]}


def start(found: Round, passwords: Mapping[str, str]) -> bool:
    declared = declared_traffic(found.snapshot["wargame"]["id"])
    if declared is None:
        return False
    declared = signing_in(declared, passwords)
    profile = declared["default_profile"]
    available = attack_origins.customer_origins(found)
    hosts = list(found.snapshot["wargame"]["hosts"])
    target = f"http://{hosts[0]}"
    bots, crawler_addresses = bots_placed(declared, available, target)
    users = personas(declared, available, target, random.Random(str(found.pk)), crawler_addresses) + bots
    attack.start_customers(found, plan(declared, profile, users, hosts[0], str(found.pk), rate=rate_of(declared),
                                       seconds=setup(found).get("time_limit_s")))
    kept(found, running=True, profile=profile, offset=0, error="", crawler_addresses=sorted(crawler_addresses))
    return True


def guarded(found: Round, what: str, work) -> None:
    try:
        work(found)
    except (errors.DomainError, TrafficRefused, OSError) as failed:
        logger.warning("round %s: %s failed: %s", found.pk, what, failed)
        kept(found, error=f"{what}: {failed}"[:300])


def begin(found: Round, passwords: Mapping[str, str]) -> None:
    guarded(found, "starting the customers", lambda one: start(one, passwords))


def catch_up(found: Round, now: datetime | None = None) -> None:
    if found.traffic.get("running"):
        guarded(found, "reading the customers' records", pull)
    if due(found, now or timezone.now()):
        guarded(found, "the benign pass", fire_pass)


def stop(found: Round) -> None:
    if not found.traffic.get("running"):
        return
    guarded(found, "stopping the customers", lambda one: attack.stop_customers(one))
    guarded(found, "reading the customers' records", pull)
    kept(found, running=False)
