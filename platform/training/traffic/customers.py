from __future__ import annotations

import json
import logging
import random
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from cr import errors
from domain.traffic import DEFAULT_RATE, PERSON, allocated, browser_of, rate_of
from domain.types import ACTION_CASE, CORRELATION_MARKER, ActionRecord
from training.attack import actions as attack
from training.attack import origins as attack_origins
from training.content import problems as content
from training.models import CustomerRequest, Round

BENIGN_EVERY_S = 60
BENIGN_ACTION = "benign"
PLATFORM_USER = "platform"
RATE = DEFAULT_RATE
FLOWS = 2000
PULL_LIMIT = 1 << 20
KOREAN = "kr"
LANGUAGES = {KOREAN: "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7", "": "en-US,en;q=0.9"}
ROBOTS = "robots"
PREFETCH = "prefetch"
REQUEST = "request"
READ = "read"
HOME = {"step": "crawl", "method": "GET", "path": "/"}

logger = logging.getLogger(__name__)


def setup(found: Round) -> Mapping[str, Any]:
    return found.snapshot.get("round") or {}


def benign_cases(found: Round) -> list[str]:
    declared = setup(found).get("benign_cases")
    if declared is not None:
        return list(declared)
    return [case["name"] for case in content.snapshot_cases(found.snapshot)
            if case.get("malicious") is False and "tool" not in case]


def benign_sent(found: Round):
    return CustomerRequest.objects.filter(round=found).exclude(benign_case=None)


def passes(found: Round) -> int:
    names = benign_cases(found)
    if not names:
        return 0
    counted = dict(benign_sent(found).values_list("benign_case").annotate(sent=Count("id")))
    return min(counted.get(name, 0) for name in names)


def last_pass_at(found: Round) -> datetime | None:
    return benign_sent(found).order_by("-sent_at").values_list("sent_at", flat=True).first()


def pass_interval() -> timedelta:
    return timedelta(seconds=BENIGN_EVERY_S)


def due(found: Round, now: datetime) -> bool:
    last = last_pass_at(found)
    return last is None or now - last >= pass_interval()


def next_pass_at(found: Round) -> datetime:
    last = last_pass_at(found)
    return timezone.now() if last is None else last + pass_interval()


def origin_of(origins: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    return {address: origin["id"] for origin in origins for address in origin["addresses"]}


def fire_pass(found: Round) -> int:
    origins = attack_origins.customer_origins(found)
    bots = set(found.traffic.get("crawler_addresses") or ())
    sources = [address for origin in origins if not origin.get("operator")
               for address in origin["addresses"] if address not in bots]
    if not sources:
        raise errors.Unavailable(code="range_unavailable")
    home, agents = origin_of(origins), content.customer_traffic()["agents"]
    fired = 0
    for at, name in enumerate(benign_cases(found)):
        source = sources[at % len(sources)]
        try:
            sent = attack.fire_benign(found, name, source, browser_of(agents, at))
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
                       "target": target, "agent": bot["agent"], "language": "",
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
        })
    return found


def visit(case: Mapping[str, Any], host: str) -> dict:
    request = attack.on_site(dict(case), host)["request"]
    ordered = []
    prefetch = request.get("prefetch")
    if prefetch:
        ordered.append({"step": PREFETCH, "method": "GET", "path": prefetch["from"], "pattern": prefetch["pattern"]})
    sent = {"step": REQUEST, "method": request.get("method", "GET"), "path": request["path"],
            "headers": {name: value for name, value in (request.get("headers") or {}).items()
                        if name.lower() != "host"}}
    for key in ("params", "json"):
        if request.get(key) is not None:
            sent[key] = request[key]
    data = request.get("data")
    if isinstance(data, Mapping):
        sent["form"] = dict(data)
    elif data is not None:
        sent["body"] = str(data)
    if case.get("timeout"):
        sent["timeout"] = case["timeout"]
    ordered.append(sent)
    return {"case": case["name"], "steps": ordered}


def visits_of(found: Round) -> list[dict]:
    named = benign_cases(found)
    declared = {case["name"]: case for case in content.snapshot_cases(found.snapshot) if case["name"] in named}
    host = list(found.snapshot["wargame"]["hosts"])[0]
    return [visit(declared[name], host) for name in named if name in declared]


def reads(visit: Mapping[str, Any]) -> bool:
    return len(visit["steps"]) == 1 and visit["steps"][0]["method"] == "GET"


def page_of(step: Mapping[str, Any], name: str) -> dict:
    return {"step": name, "method": "GET", "path": step["path"],
            **({"params": step["params"]} if step.get("params") else {})}


def read_visits(visits: Sequence[Mapping[str, Any]]) -> list[dict]:
    found = [dict(one) for one in visits if reads(one)]
    known = [page_of(one["steps"][0], REQUEST) for one in found]
    for one in visits:
        for step in one["steps"]:
            page = page_of(step, REQUEST)
            if step["step"] == PREFETCH and page not in known:
                known.append(page)
                found.append({"case": READ, "steps": [page]})
    return found


def crawled_pages(visits: Sequence[Mapping[str, Any]]) -> list[dict]:
    pages = [dict(HOME)]
    for one in read_visits(visits):
        page = page_of(one["steps"][0], "crawl")
        if page not in pages:
            pages.append(page)
    return pages


def steps(action: str, pages: Sequence[Mapping[str, Any]], rng: random.Random) -> list[dict]:
    if action == ROBOTS:
        return [{"step": "robots", "method": "GET", "path": "/robots.txt"}]
    if action == "monitor":
        return [{"step": action, "method": "HEAD", "path": "/"}]
    if action == "banner":
        return [{"step": action, "method": "GET", "path": "/"}]
    return [dict(rng.choice(pages))]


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


def written_at(writes: Sequence[Mapping[str, Any]], placed: Mapping[int, int], rng: random.Random, count: int,
               window: int | None) -> dict[int, Mapping[str, Any]]:
    span = max(1, min(count, window or count))
    free = [position for position in range(span) if position not in placed]
    return dict(zip(rng.sample(free, min(len(free), len(writes))), writes))


def flows(declared: Mapping[str, Any], visits: Sequence[Mapping[str, Any]], users: Sequence[Mapping[str, Any]],
          rng: random.Random, count: int = FLOWS, window: int | None = None, rate: float = RATE) -> list[dict]:
    people = [index for index, user in enumerate(users) if user.get("kind", PERSON) == PERSON]
    bots = [(index, user) for index, user in enumerate(users) if user.get("kind", PERSON) != PERSON]
    placed = scheduled(bots, rng, count, window, rate)
    pages = crawled_pages(visits)
    readable = read_visits(visits)
    written = written_at([one for one in visits if not reads(one)], placed, rng, count, window)
    rendered = []
    fetched_robots: set[int] = set()
    for position in range(count):
        drawn, index = rng.random() * 100, placed.get(position)
        for at, bot in bots if index is None and position not in written else ():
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
            rendered.append({"user": index, "action": action, "steps": steps(action, pages, rng)})
        elif position in written or readable:
            chosen = written.get(position) or rng.choice(readable)
            rendered.append({"user": people[rng.randrange(len(people))], "action": chosen["case"],
                             "steps": [dict(step) for step in chosen["steps"]]})
    return rendered


def plan(declared: Mapping[str, Any], visits: Sequence[Mapping[str, Any]], users: Sequence[Mapping[str, Any]],
         host: str, seed: str, rate: float = RATE, count: int = FLOWS, seconds: int | None = None) -> dict:
    window = int(seconds * rate) if seconds else None
    return {"host": host, "rate": rate, "users": list(users),
            "flows": flows(declared, visits, users, random.Random(seed), count, window, rate)}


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
        round=found, marker=str(record["marker"])[:64], action=str(record.get("action", ""))[:100],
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


def start(found: Round) -> bool:
    visits = visits_of(found)
    if not visits:
        return False
    declared = content.customer_traffic()
    available = attack_origins.customer_origins(found)
    hosts = list(found.snapshot["wargame"]["hosts"])
    target = f"https://{hosts[0]}"
    bots, crawler_addresses = bots_placed(declared, available, target)
    users = personas(declared, available, target, random.Random(str(found.pk)), crawler_addresses) + bots
    attack.start_customers(found, plan(declared, visits, users, hosts[0], str(found.pk), rate=rate_of(declared),
                                       seconds=setup(found).get("time_limit_s")))
    kept(found, running=True, offset=0, error="", crawler_addresses=sorted(crawler_addresses))
    return True


def guarded(found: Round, what: str, work) -> None:
    try:
        work(found)
    except (errors.DomainError, OSError) as failed:
        logger.warning("round %s: %s failed: %s", found.pk, what, failed)
        kept(found, error=f"{what}: {failed}"[:300])


def begin(found: Round) -> None:
    guarded(found, "starting the customers", start)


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
