from __future__ import annotations

import json
import os
import secrets
import shlex
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator

import requests
import yaml

from bots import rest, signin
from bots import shell as bot_shell

REPO_ROOT = Path(__file__).resolve().parent.parent
PLATFORM_URL = os.environ.get("CR_PLATFORM_URL", "http://localhost:8000").rstrip("/")
SITE_DOMAIN = os.environ.get("CR_SITE_DOMAIN") or "range.fsl.aps.or.kr"
TITLE = "Acceptance {wargame}"
BOT = "acceptance"
CRS_SETUP = "/etc/nginx/modsecurity/crs/crs-setup.conf"
CRS_EXCLUSIONS = "/etc/nginx/modsecurity/crs/rules/REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf"
HTTP_CONF = "/etc/nginx/defence/http.conf"
SITE_CONF = "/etc/nginx/defence/server.conf"
RULE_ENGINE_ON = "SecRuleEngine On\n"
DETECT_WITHOUT_BLOCKING_SEARCH = {
    CRS_EXCLUSIONS: 'SecRule REQUEST_FILENAME "@beginsWith /search/" "id:10001,phase:1,pass,nolog,ctl:ruleRemoveById=949110"\n'}
SQLI_IN_SEARCH_REFUSED = ('SecRule ARGS:q "@contains or 1=1" "id:10099,phase:2,t:none,t:lowercase,deny,status:403,log,'
                          'msg:\'SQL injection in search refused\'"\n')
SEARCH_PAGE_REFUSED = ('SecRule REQUEST_FILENAME "@beginsWith /search/" "id:10510,phase:1,t:none,deny,status:403,log,'
                       'msg:\'search page refused\'"\n')

ROOM_REFUSALS = {"range_unavailable", "range_quota_full"}
ROOM_WAIT = 3600.0
BUILD_WAIT = 1800.0
POLL = 2
ALERT_WAIT = 150.0
JUDGE_WAIT = 300.0
TOOL_WAIT = 900.0
RELOAD_SECONDS = 300
HEARTBEAT_EVERY = 60.0
PROBLEM_UPDATE_ATTEMPTS = 5


def site_name(wargame: str) -> str:
    return f"{wargame}.{SITE_DOMAIN}"


@dataclass(frozen=True)
class Answer:
    status: int
    body: Any
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def codes(self) -> list[str]:
        if isinstance(self.body, dict):
            return [item.get("code", "") for item in self.body.get("errors") or []]
        return []

    @property
    def text(self) -> str:
        return json.dumps(self.body)[:2000]


def ask(operation: str, client, body: dict | None = None, **named) -> Answer:
    answered = rest.request(client, operation, body=body, **named)
    parsed = json.loads(answered.content) if answered.content else None
    return Answer(int(answered.status_code), parsed, dict(answered.headers))


def done(operation: str, client, body: dict | None = None, **named) -> Any:
    answer = ask(operation, client, body, **named)
    assert answer.ok, f"{operation} answered {answer.status}: {answer.text}"
    return answer.body


def eventually(read: Callable[[], Any], enough: Callable[[Any], bool], timeout: float) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        seen = read()
        if enough(seen) or time.monotonic() >= deadline:
            return seen
        time.sleep(POLL)


def at(stamp: str) -> float:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


KNOWN: dict[str, Any] = {}


def operator():
    if "operator" not in KNOWN:
        KNOWN["operator"] = signin.signed_in(PLATFORM_URL)
    return KNOWN["operator"]


def example(wargame: str) -> dict:
    return json.loads((REPO_ROOT / "wargames" / wargame / "wargame.json").read_text(encoding="utf-8"))["document"]


def declared_rules(wargame: str) -> str:
    return example(wargame).get("ids_rules") or ""


@dataclass(frozen=True)
class Setup:
    wargame: str
    title: str
    side: str = "defence"
    suricata_rules: str = ""
    time_limit_s: int | None = None


def round_document(setup: Setup) -> dict:
    return {
        "problem": {"wargame": setup.wargame, "side": setup.side, "title": setup.title,
                    "summary": "Live acceptance round", "body": "Driven by test/ through the schema",
                    "published": False},
        "round": {"time_limit_s": setup.time_limit_s},
        "start_posture": {"suricata_rules": setup.suricata_rules or declared_rules(setup.wargame),
                          "waf_files": DETECT_WITHOUT_BLOCKING_SEARCH},
    }


def acceptance_setup(wargame: str) -> Setup:
    return Setup(wargame=wargame, title=TITLE.format(wargame=wargame))


def problem_of(setup: Setup) -> int:
    key = f"problem:{setup.wargame}:{setup.title}"
    if key not in KNOWN:
        KNOWN[key] = problem_written(setup)
        listed_for_tidying("CR_ACCEPTANCE_PROBLEMS", KNOWN[key])
    return KNOWN[key]


def listed_for_tidying(variable: str, number: int) -> None:
    listed = os.environ.get(variable)
    if listed:
        with open(listed, "a", encoding="utf-8") as ids:
            ids.write(f"{number}\n")


def problem_written(setup: Setup) -> int:
    document = round_document(setup)
    standing = next((row for row in done("staff_problems", operator())
                     if row["title"] == setup.title and row["wargame"] == setup.wargame), None)
    if standing is None:
        return done("staff_problem_create", operator(), document)["problem"]["id"]
    for _ in range(PROBLEM_UPDATE_ATTEMPTS):
        revision = done("staff_problem", operator(), problem_id=standing["id"])["problem"]["revision"]
        updated = ask("staff_problem_update", operator(), {**document, "base_revision": revision},
                      problem_id=standing["id"])
        if "stale_revision" not in updated.codes:
            break
    assert updated.ok, f"staff_problem_update answered {updated.status}: {updated.text}"
    return standing["id"]


def waited_for_room(answer: Answer, deadline: float) -> None:
    assert answer.status == 503 and ROOM_REFUSALS & set(answer.codes) and time.monotonic() < deadline, (
        f"no range could be opened: {answer.status} {answer.text}")
    waits = [(error.get("params") or {}).get("retry_after") for error in answer.body["errors"]]
    time.sleep(min(next((float(wait) for wait in waits if isinstance(wait, (int, float))), POLL), 30.0))


@dataclass
class Played:
    allocation: int
    round: int
    wargame: str
    attack: Any
    slot: int | None = None
    defence: Any = None
    setup: Setup | None = None
    matchup: str = "def_vs_bot"
    humans: dict = field(default_factory=dict)
    closed: bool = False
    stopped: threading.Event = field(default_factory=threading.Event)


OPENED: list[Played] = []
LISTENERS: list[Callable[[Played], None]] = []


def opened_allocation(wargame: str) -> dict:
    deadline = time.monotonic() + ROOM_WAIT
    while (answer := ask("allocation_open", operator(), {"wargame": wargame})).status != 201:
        waited_for_room(answer, deadline)
    shown, deadline = answer.body, time.monotonic() + BUILD_WAIT
    while not shown["ready"]:
        assert shown["closed"] is None, (
            f"allocation {shown['allocation']} closed before its range was ready: {shown.get('closed_reason')}")
        assert time.monotonic() < deadline, (
            f"allocation {shown['allocation']}'s range was not ready within {BUILD_WAIT:.0f}s")
        time.sleep(POLL)
        ask("allocation_heartbeat", operator(), allocation_id=shown["allocation"])
        shown = done("allocation_read", operator(), allocation_id=shown["allocation"])
    return shown


def kept_alive(played: Played) -> None:
    def beat() -> None:
        while not played.stopped.wait(HEARTBEAT_EVERY):
            try:
                ask("allocation_heartbeat", operator(), allocation_id=played.allocation)
            except requests.RequestException:
                continue

    threading.Thread(target=beat, name=f"allocation-{played.allocation}-heartbeat", daemon=True).start()


def players_for(played: Played) -> dict:
    human, bot = {"username": signin.account()[0]}, {"bot": {"name": BOT}}
    seats = {"def_vs_bot": {"attack": bot, "defence": human},
             "atk_vs_bot": {"attack": human, "defence": bot},
             "pvp": {"attack": human, "defence": human}}[played.matchup]
    return {**seats, **{side: {"username": username} for side, (username, _) in played.humans.items()}}


@contextmanager
def human_account() -> Iterator[tuple[str, Any]]:
    username, password = f"acceptance-{secrets.token_hex(4)}", secrets.token_urlsafe(24)
    signed_up = ask("auth_signup", operator(), {"email": f"{username}@example.com", "username": username,
                                                "password": password})
    assert signed_up.status == 201, f"could not sign up {username}: {signed_up.text}"
    try:
        done("staff_user_approve", operator(), username=username)
        session = signin.anonymous(PLATFORM_URL)
        ask("auth_csrf", session)
        done("auth_login", session, {"username": username, "password": password})
        yield username, session
    finally:
        if not ask("staff_user_delete", operator(), username=username).ok:
            ask("staff_user_disable", operator(), username=username)


def next_round(played: Played) -> None:
    problem = ({} if played.matchup == "pvp"
               else {"problem": problem_of(played.setup or acceptance_setup(played.wargame))})
    made = done("round_create", operator(), {**problem, "matchup": played.matchup, "players": players_for(played)},
                allocation_id=played.allocation)
    done("round_start", operator(), round_id=made["round"])
    clients = {side: client for side, (_, client) in played.humans.items()}
    clients |= {side: signin.playing(PLATFORM_URL, token) for side, token in (made.get("bot_tokens") or {}).items()}
    played.round = made["round"]
    played.attack, played.defence = clients.get("attack", operator()), clients.get("defence", operator())


def play(wargame: str, setup: Setup | None = None, matchup: str = "def_vs_bot", humans: dict | None = None) -> Played:
    allocation = opened_allocation(wargame)
    played = Played(allocation=allocation["allocation"], round=0, wargame=wargame, attack=None, slot=allocation["slot"],
                    setup=setup, matchup=matchup, humans=dict(humans or {}))
    OPENED.append(played)
    kept_alive(played)
    for listener in LISTENERS:
        listener(played)
    next_round(played)
    return played


def end(played: Played) -> Answer:
    return ask("round_end", operator(), round_id=played.round)


def shut(answer: Answer) -> bool:
    return answer.ok or "allocation_closed" in answer.codes


def close(played: Played) -> Answer:
    if played.closed:
        return Answer(200, {"closed": None})
    played.stopped.set()
    end(played)
    closed = ask("allocation_close", operator(), allocation_id=played.allocation)
    played.closed = shut(closed)
    return closed


class Round:
    def __init__(self, wargame: str, setup: Setup | None = None, matchup: str = "def_vs_bot",
                 humans: dict | None = None):
        self.asked = (wargame, setup, matchup, humans)
        self.played: Played | None = None

    def __enter__(self) -> Played:
        self.played = play(*self.asked)
        return self.played

    def __exit__(self, kind, value, trace) -> None:
        closed = close(self.played)
        if kind is None:
            assert shut(closed), f"allocation {self.played.allocation} would not close: {closed.status} {closed.text}"


def fired(played: Played, case: str) -> dict:
    answer = ask("attack_fire_case", played.attack, {"case": case}, round_id=played.round)
    assert answer.status == 202, f"firing {case} answered {answer.status}: {answer.text}"
    return answer.body


def finished_run(played: Played, run: int) -> dict:
    deadline, after, output = time.monotonic() + TOOL_WAIT, 0, ""
    while True:
        page = done("attack_tool_output", played.attack, round_id=played.round, run_id=run, after=after)
        output, after = output + page["output"], page["offset"]
        if page["done"] or time.monotonic() >= deadline:
            return {**page, "output": output}
        time.sleep(POLL)


def sent(played: Played, path: str) -> dict:
    return done("attack_send", played.attack, {"method": "GET", "path": path}, round_id=played.round)


def attack_seen(played: Played) -> dict:
    return done("attack_state", played.attack, round_id=played.round)


def defence_seen(played: Played) -> dict:
    return done("defence_state", played.defence, round_id=played.round)


def objectives(shown: dict) -> dict[str, str]:
    return {line["key"]: line["state"] for line in shown["objectives"]}


def alerts(played: Played) -> list[dict]:
    found, after = [], 0
    while True:
        page = done("defence_alerts", played.defence, round_id=played.round, after=after)
        found += page["alerts"]
        if not page["alerts"] or page["next"] == after:
            return found
        after = page["next"]


def alerts_until(played: Played, enough: Callable[[list[dict]], bool], timeout: float = ALERT_WAIT) -> list[dict]:
    return eventually(lambda: alerts(played), enough, timeout)


def drawn_by(listed: list[dict], sent: str) -> list[dict]:
    return [alert for alert in listed if alert["request_id"] == sent or sent in (alert["uri"] or "")]


def signatures(listed: list[dict], sent: str) -> set[str]:
    return {alert["signature"] for alert in drawn_by(listed, sent)}


def events(played: Played, *kinds: str) -> list[dict]:
    found, after = [], 0
    while True:
        page = done("round_events", operator(), round_id=played.round, after=after)
        found += [event for event in page["events"] if event["kind"] in kinds]
        if not page["events"] or page["next"] == after:
            return found
        after = page["next"]


def round_shown(played: Played) -> dict:
    return done("round_read", operator(), round_id=played.round)


def score(played: Played, client=None) -> dict:
    shown = eventually(lambda: done("round_score", client or operator(), round_id=played.round),
                       lambda body: not body["pending"], JUDGE_WAIT)
    assert not shown["pending"], f"round {played.round} was not judged within {JUDGE_WAIT:.0f}s of its end"
    return shown


def lost_in(scored: dict) -> dict[str, tuple[str | None, bool]]:
    return {line["key"]: (line["attributed_marker"], line["detected"]) for line in scored["objectives"]["lost"]}


TERMINALS = {"attack": "attack_terminal", "defence": "defence_waf_terminal", "ids": "defence_ids_terminal"}


def in_shell(played: Played, terminal: str, command: str, seconds: int | None = None) -> dict:
    client = played.attack if terminal == "attack" else played.defence

    def grant() -> dict:
        answer = ask(TERMINALS[terminal], client, round_id=played.round)
        return {"ok": answer.ok, "status": answer.status, "body": answer.body}

    return bot_shell.run((played.round, terminal), {"command": command, **({"timeout": seconds} if seconds else {})},
                         grant)


@dataclass(frozen=True)
class Reloaded:
    shell: dict
    version: dict | None

    @property
    def ok(self) -> bool:
        return bool(self.shell.get("ok")) and self.version is not None

    @property
    def said(self) -> str:
        return f"{self.shell.get('stdout') or ''}{self.shell.get('stderr') or ''}"

    @property
    def text(self) -> str:
        return json.dumps({"shell": self.shell, "version": self.version}, ensure_ascii=False)[:2000]


def versions(played: Played, engine: str) -> list[dict]:
    return sorted(done(f"defence_{engine}_versions", played.defence, round_id=played.round),
                  key=lambda one: one["version"])


def reloaded_in(played: Played, terminal: str, engine: str, command: str) -> Reloaded:
    before = versions(played, engine)[-1]["version"]
    ran = in_shell(played, terminal, command, RELOAD_SECONDS)
    if not ran.get("ok"):
        return Reloaded(ran, None)
    head = eventually(lambda: versions(played, engine)[-1], lambda one: one["version"] > before, ALERT_WAIT)
    return Reloaded(ran, head if head["version"] > before else None)


def sensor() -> dict:
    devices = yaml.safe_load((REPO_ROOT / "deploy/range/topology.yaml").read_text())["devices"]
    return next(device for device in devices.values() if "sensor" in (device.get("roles") or []))


def ids_rules(played: Played) -> str:
    ran = in_shell(played, "ids", f"cat {sensor()['rules']}")
    assert ran.get("ok"), json.dumps(ran)[:2000]
    return ran["stdout"]


def apply_ids(played: Played, text: str) -> Reloaded:
    rules, reload = sensor()["rules"], sensor()["reload"]
    return reloaded_in(played, "ids", "ids",
                       f"cp {rules} ~/previous.rules && printf %s {shlex.quote(text)} > {rules} && sudo suricata -T "
                       f"&& sudo {reload} || {{ cat ~/previous.rules > {rules}; exit 1; }}")


def sensor_runs_the_declared_rules(played: Played) -> str:
    live = ids_rules(played)
    if live != declared_rules(played.wargame):
        return f"the sensor's live rules are not {played.wargame}'s ids_rules: {live[:300]!r}"
    checked = in_shell(played, "ids", "sudo suricata -T")
    return "ok" if checked.get("ok") else json.dumps(checked)[:2000]


def waf_files(played: Played) -> dict[str, str]:
    shown = done("defence_waf_version", played.defence, round_id=played.round,
                 version=versions(played, "waf")[-1]["version"])
    return {one["path"]: one["text"] for one in shown["files"]}


def tune_waf(played: Played, base: dict[str, str], added: dict[str, str]) -> Reloaded:
    changed = {path: base[path].rstrip("\n") + "\n" + text for path, text in added.items()}
    saved = " && ".join(f"cat {path} > ~/previous.{n}" for n, path in enumerate(changed))
    written = " && ".join(f"printf %s {shlex.quote(text)} > {path}" for path, text in changed.items())
    restored = "; ".join(f"cat ~/previous.{n} > {path}" for n, path in enumerate(changed))
    return reloaded_in(played, "defence", "waf",
                       f"{saved} && {{ {written} && sudo nginx -t && sudo nginx -s reload || {{ {restored}; exit 1; }}; }}")
