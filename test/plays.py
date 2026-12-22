from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

import requests
import yaml

from bots import rest, signin
from bots import shell as bot_shell
from opening import refused_for_room

REPO_ROOT = Path(__file__).resolve().parent.parent
PLATFORM_URL = os.environ.get("CR_PLATFORM_URL", "http://localhost:8000").rstrip("/")
WARGAMES = REPO_ROOT / "wargames"
TITLE = "Acceptance {wargame}"
BOT = "acceptance"
CRS_SETUP = "/etc/nginx/modsecurity/crs/crs-setup.conf"
CRS_EXCLUSIONS = "/etc/nginx/modsecurity/crs/rules/REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf"
SITE_CONF = "/etc/nginx/defence/server.conf"
SITE_DOMAIN = os.environ.get("CR_SITE_DOMAIN") or "range.fsl.aps.or.kr"
HTTP_CONF = "/etc/nginx/defence/http.conf"
RULE_ENGINE_OFF = "SecRuleEngine Off\n"
RULE_ENGINE_ON = "SecRuleEngine On\n"
DETECT_WITHOUT_BLOCKING_SEARCH = {
    CRS_EXCLUSIONS: 'SecRule REQUEST_FILENAME "@beginsWith /search/" "id:10001,phase:1,pass,nolog,ctl:ruleRemoveById=949110"\n'}


def site_name(wargame: str) -> str:
    return f"{wargame}.{SITE_DOMAIN}"


BOT_SEARCH_RULE = ('SecRule ARGS:q "@contains or 1=1" "id:10099,phase:2,t:none,t:lowercase,deny,status:403,log,'
                   'msg:\'bot rule for SQL injection in search\'"\n')
STATIC_EXCLUDED = 'SecRule REQUEST_FILENAME "@beginsWith /static/" "id:10002,phase:1,pass,nolog,ctl:ruleRemoveById=930130"\n'


def appended_and_reloaded(path: str, text: str) -> str:
    return f"printf %s {shlex.quote(text)} >> {path} && sudo nginx -t && sudo nginx -s reload"


def refusing_path(path: str, rule_id: int) -> str:
    return (f'SecRule REQUEST_FILENAME "@beginsWith {path}" '
            f'"id:{rule_id},phase:1,t:none,deny,status:403,log,msg:\'refused {path}\'"\n')


def paranoia(level: int, inbound: int | None = None) -> str:
    lines = (f'SecAction "id:900000,phase:1,pass,t:none,nolog,setvar:tx.blocking_paranoia_level={level}"\n'
             f'SecAction "id:900001,phase:1,pass,t:none,nolog,setvar:tx.detection_paranoia_level={level}"\n')
    if inbound:
        lines += f'SecAction "id:900110,phase:1,pass,t:none,nolog,setvar:tx.inbound_anomaly_score_threshold={inbound}"\n'
    return lines


BENIGN_EVERY_S = 60
ROOM_WAIT = 3600
BUILD_WAIT = 1800
POLL = 2
SCORE_WAIT = 150.0
JUDGE_WAIT = 300.0
TOOL_WAIT = 900.0
ALERT_PAGES = 200
HEARTBEAT_EVERY = 60.0
PROBLEM_UPDATE_ATTEMPTS = 5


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


def done(operation, client, body: dict | None = None, **named) -> Any:
    answer = ask(operation, client, body, **named)
    assert answer.ok, f"{operation} answered {answer.status}: {answer.text}"
    return answer.body


KNOWN: dict[str, Any] = {}


def operator():
    if "operator" not in KNOWN:
        KNOWN["operator"] = signin.signed_in(PLATFORM_URL)
    return KNOWN["operator"]


def operator_username() -> str:
    user, _ = signin.account()
    return user


def example(wargame: str) -> dict:
    return json.loads((WARGAMES / wargame / "wargame.json").read_text(encoding="utf-8"))["document"]


def objective_keys(wargame: str) -> list[str]:
    return [objective["key"] for objective in example(wargame)["objectives"]]


def declared_cases(wargame: str) -> list[dict]:
    document = example(wargame)
    attacks = [{**{name: value for name, value in entry.items() if name != "objectives"}, "malicious": True}
               for entry in document["attack_requests"]]
    return attacks + [{**entry, "malicious": False} for entry in document["benign_requests"]]


def declared_rules(wargame: str) -> str:
    return example(wargame).get("ids_rules") or ""


@dataclass(frozen=True)
class Setup:
    wargame: str
    title: str
    side: str = "defence"
    suricata_rules: str = ""
    waf_files: dict = field(default_factory=lambda: dict(DETECT_WITHOUT_BLOCKING_SEARCH))
    time_limit_s: int | None = None


def round_document(setup: Setup) -> dict:
    return {
        "problem": {"wargame": setup.wargame, "side": setup.side, "title": setup.title,
                    "summary": "Live acceptance round", "body": "Driven by test/ through the schema",
                    "published": False},
        "round": {"time_limit_s": setup.time_limit_s},
        "start_posture": {"suricata_rules": setup.suricata_rules or declared_rules(setup.wargame),
                          "waf_files": setup.waf_files},
    }


def acceptance_setup(wargame: str) -> Setup:
    return Setup(wargame=wargame, title=TITLE.format(wargame=wargame))


def problem_of(setup: Setup) -> int:
    key = f"problem:{setup.wargame}:{setup.title}"
    if key not in KNOWN:
        KNOWN[key] = problem_written(setup)
        listed_for_deletion(KNOWN[key])
    return KNOWN[key]


def listed_for_deletion(problem: int) -> None:
    listed = os.environ.get("CR_ACCEPTANCE_PROBLEMS")
    if listed:
        with open(listed, "a", encoding="utf-8") as ids:
            ids.write(f"{problem}\n")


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


def slots() -> list[dict]:
    try:
        answer = ask("staff_range", operator())
    except (requests.RequestException, signin.Refused):
        return []
    return answer.body["slots"] if answer.ok else []


def open_rounds() -> list[dict]:
    answer = ask("round_list", operator(), state="open")
    return answer.body if answer.ok else []


def retry_after(answer: Answer) -> float:
    for item in (answer.body or {}).get("errors") or []:
        waited = (item.get("params") or {}).get("retry_after")
        if isinstance(waited, (int, float)):
            return float(waited)
    return float(POLL)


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


def built(opened: dict, wait: float = BUILD_WAIT) -> dict:
    deadline = time.monotonic() + wait
    shown = opened
    while not shown["ready"]:
        assert shown["closed"] is None, (
            f"allocation {shown['allocation']} closed before its range was ready: {shown.get('closed_reason')}")
        assert time.monotonic() < deadline, f"allocation {shown['allocation']}'s range was not ready within {wait:.0f}s"
        time.sleep(POLL)
        ask("allocation_heartbeat", operator(), allocation_id=shown["allocation"])
        shown = ask("allocation_read", operator(), allocation_id=shown["allocation"]).body
    return shown


def opened_allocation(wargame: str, wait: float = ROOM_WAIT) -> dict:
    deadline = time.monotonic() + wait
    while True:
        answer = ask("allocation_open", operator(), {"wargame": wargame})
        if answer.status == 201:
            return built(answer.body)
        assert refused_for_room(answer.status, answer.codes) and time.monotonic() < deadline, (
            f"could not open an allocation on {wargame}: {answer.status} {answer.text}")
        time.sleep(min(retry_after(answer), 30.0))


def kept_alive(played: Played) -> None:
    def beat() -> None:
        while not played.stopped.wait(HEARTBEAT_EVERY):
            try:
                ask("allocation_heartbeat", operator(), allocation_id=played.allocation)
            except requests.RequestException:
                continue

    threading.Thread(target=beat, name=f"allocation-{played.allocation}-heartbeat", daemon=True).start()


def players_for(matchup: str, humans: dict | None = None) -> dict:
    human = {"username": operator_username()}
    bot = {"bot": {"name": BOT}}
    named = {side: {"username": username} for side, (username, _) in (humans or {}).items()}
    return {**{"def_vs_bot": {"attack": bot, "defence": human},
               "atk_vs_bot": {"attack": human, "defence": bot},
               "pvp": {"attack": human, "defence": human}}[matchup], **named}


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
        account_removed(username)


def account_removed(username: str) -> Answer:
    deleted = ask("staff_user_delete", operator(), username=username)
    if deleted.ok:
        return deleted
    return ask("staff_user_disable", operator(), username=username)


def round_asked(played: Played) -> dict:
    asked = {"matchup": played.matchup, "players": players_for(played.matchup, played.humans)}
    if played.matchup == "pvp":
        return asked
    return {"problem": problem_of(played.setup or acceptance_setup(played.wargame)), **asked}


def next_round(played: Played) -> None:
    made = done("round_create", operator(), round_asked(played), allocation_id=played.allocation)
    done("round_start", operator(), round_id=made["round"])
    tokens = made.get("bot_tokens") or {}
    played.round = made["round"]
    humans = {side: client for side, (_, client) in played.humans.items()}
    played.attack = signin.playing(PLATFORM_URL, tokens["attack"]) if "attack" in tokens else humans.get("attack", operator())
    played.defence = (signin.playing(PLATFORM_URL, tokens["defence"]) if "defence" in tokens
                      else humans.get("defence", operator()))


def play(wargame: str = "w1", setup: Setup | None = None, matchup: str = "def_vs_bot",
         humans: dict | None = None) -> Played:
    allocation = opened_allocation(wargame)
    played = Played(allocation=allocation["allocation"], round=0, wargame=wargame, attack=None, slot=allocation.get("slot"),
                    setup=setup, matchup=matchup, humans=dict(humans or {}))
    OPENED.append(played)
    kept_alive(played)
    for listener in LISTENERS:
        listener(played)
    next_round(played)
    return played


def replay(played: Played) -> Played:
    end(played)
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


def unclosed(opened: list[Played]) -> dict[int, str]:
    left = {}
    for played in opened:
        try:
            closed = close(played)
        except requests.RequestException as failed:
            left[played.allocation] = str(failed)
            continue
        if not shut(closed):
            left[played.allocation] = f"{closed.status} {closed.text}"
    return left


class Round:
    def __init__(self, wargame: str = "w1", setup: Setup | None = None, matchup: str = "def_vs_bot",
                 humans: dict | None = None):
        self.wargame = wargame
        self.setup = setup
        self.matchup = matchup
        self.humans = humans
        self.played: Played | None = None

    def __enter__(self) -> Played:
        self.played = play(self.wargame, self.setup, self.matchup, self.humans)
        return self.played

    def __exit__(self, kind, value, trace) -> None:
        closed = close(self.played)
        if kind is None:
            assert shut(closed), f"allocation {self.played.allocation} would not close: {closed.status} {closed.text}"


def fire(played: Played, case: str) -> Answer:
    return ask("attack_fire_case", played.attack, {"case": case}, round_id=played.round)


def fired(played: Played, case: str, wait: float = TOOL_WAIT) -> dict:
    answer = fire(played, case)
    assert answer.status == 202, f"firing {case} answered {answer.status}: {answer.text}"
    if answer.body.get("run") is not None:
        finished_run(played, answer.body["run"], wait)
    return answer.body


def finished_run(played: Played, run: int, wait: float = TOOL_WAIT) -> dict:
    deadline, after, output = time.monotonic() + wait, 0, ""
    while True:
        page = done("attack_tool_output", played.attack, round_id=played.round, run_id=run, after=after)
        output, after = output + page["output"], page["offset"]
        if page["done"] or time.monotonic() >= deadline:
            return {**page, "output": output}
        time.sleep(POLL)


def start_tool(played: Played, tool: str, args: list[str]) -> Answer:
    return ask("attack_start_tool", played.attack, {"tool": tool, "args": args}, round_id=played.round)


def tools_listed(played: Played) -> dict:
    return done("attack_tools", played.attack, round_id=played.round)


def send(played: Played, method: str, path: str, **given) -> Answer:
    return ask("attack_send", played.attack, {"method": method, "path": path, **given}, round_id=played.round)


def attack_seen(played: Played) -> dict:
    return done("attack_state", played.attack, round_id=played.round)


def cases_listed(played: Played) -> list[dict]:
    return done("attack_cases", played.attack, round_id=played.round)


def loot(played: Played, value: Any) -> Answer:
    return ask("attack_loot", played.attack, {"value": value}, round_id=played.round)


def next_origin(played: Played) -> dict:
    return done("attack_next_origin", played.attack, round_id=played.round)


def choose_origin(played: Played, ip: str) -> dict:
    return done("attack_choose_origin", played.attack, {"ip": ip}, round_id=played.round)


def defence_seen(played: Played) -> dict:
    return done("defence_state", played.defence, round_id=played.round)


def alerts(played: Played) -> list[dict]:
    found, after = [], 0
    for _ in range(ALERT_PAGES):
        page = done("defence_alerts", played.defence, round_id=played.round, after=after)
        found += page["alerts"]
        if not page["alerts"] or page["next"] == after:
            return found
        after = page["next"]
    return found


def marked(listed: list[dict], marker: str) -> list[dict]:
    return [alert for alert in listed if alert["request_id"] == marker]


def engines(listed: list[dict], marker: str) -> set[str]:
    return {alert["engine"] for alert in marked(listed, marker)}


def alerts_until(played: Played, until: Callable[[list[dict]], bool], timeout: float = SCORE_WAIT) -> list[dict]:
    deadline = time.monotonic() + timeout
    while True:
        listed = alerts(played)
        if until(listed) or time.monotonic() >= deadline:
            return listed
        time.sleep(POLL)


RELOAD_SECONDS = 300


def versions(played: Played, engine: str) -> list[dict]:
    return done(f"defence_{engine}_versions", played.defence, round_id=played.round)


def head_version(played: Played, engine: str) -> dict | None:
    return max(versions(played, engine), key=lambda one: one["version"], default=None)


def version_number(played: Played, engine: str) -> int:
    head = head_version(played, engine)
    return head["version"] if head else 0


def sensor_device(wargame: str) -> dict:
    devices = yaml.safe_load((REPO_ROOT / "deploy/range/topology.yaml").read_text())["devices"]
    return next(device for device in devices.values() if "sensor" in (device.get("roles") or []))


def ids_rules(played: Played) -> str:
    ran = in_shell(played, "ids", f"cat {sensor_device(played.wargame)['rules']}")
    assert ran.get("ok"), json.dumps(ran)[:2000]
    return ran["stdout"]


def ids_written_and_reloaded(wargame: str, text: str) -> str:
    sensor = sensor_device(wargame)
    rules = sensor["rules"]
    return (f"cp {rules} ~/previous.rules && printf %s {shlex.quote(text)} > {rules} && sudo suricata -T "
            f"&& sudo {sensor['reload']} || {{ cat ~/previous.rules > {rules}; exit 1; }}")


def waf_written_and_reloaded(files: dict[str, str]) -> str:
    paths = list(files)
    saved = [f"cat {path} > ~/previous.{at}" for at, path in enumerate(paths)]
    written = [f"printf %s {shlex.quote(files[path])} > {path}" for path in paths]
    restored = [f"cat ~/previous.{at} > {path}" for at, path in enumerate(paths)]
    reloaded = " && ".join([*written, "sudo nginx -t", "sudo nginx -s reload"])
    if not restored:
        return reloaded
    return " && ".join(saved) + f" && {{ {reloaded} || {{ {'; '.join(restored)}; exit 1; }}; }}"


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


def recorded_after(played: Played, engine: str, before: int, ran: dict, timeout: float) -> Reloaded:
    deadline = time.monotonic() + timeout
    while ran.get("ok"):
        head = head_version(played, engine)
        if head is not None and head["version"] > before:
            return Reloaded(ran, head)
        if time.monotonic() >= deadline:
            break
        time.sleep(POLL)
    return Reloaded(ran, None)


def ids_reloaded(played: Played, text: str) -> dict:
    return in_shell(played, "ids", ids_written_and_reloaded(played.wargame, text), RELOAD_SECONDS)


def apply_ids(played: Played, text: str, timeout: float = SCORE_WAIT) -> Reloaded:
    before = version_number(played, "ids")
    return recorded_after(played, "ids", before, ids_reloaded(played, text), timeout)


def said_nothing_more(shell: dict) -> bool:
    return bool(shell.get("ok")) and not (shell.get("stderr") or "").strip()


NGINX_LINE = re.compile(r"nginx: |\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2} \[\w+\] \d+#\d+: ")


def nginx_said_only(shell: dict) -> bool:
    return bool(shell.get("ok")) and all(NGINX_LINE.match(line)
                                         for line in (shell.get("stderr") or "").splitlines() if line.strip())


def benign_alerts(listed: list[dict], attack_markers: set[str]) -> set[str]:
    return {alert["signature"] for alert in listed if alert["request_id"] and alert["request_id"] not in attack_markers}


def sensor_runs_the_declared_rules(played: Played) -> str:
    live = ids_rules(played)
    if live != declared_rules(played.wargame):
        return f"the sensor's live rules are not {played.wargame}'s ids_rules: {live[:300]!r}"
    checked = in_shell(played, "ids", "sudo suricata -T")
    return "ok" if checked.get("ok") else json.dumps(checked)[:2000]


def waf_files(played: Played) -> dict[str, str]:
    head = head_version(played, "waf")
    shown = done("defence_waf_version", played.defence, round_id=played.round, version=head["version"])
    return {one["path"]: one["text"] for one in shown["files"]}


def appended(played: Played, path: str, *lines: str) -> dict[str, str]:
    return {path: waf_files(played)[path].rstrip("\n") + "\n" + "".join(lines)}


def tune_waf(played: Played, files: dict[str, str], timeout: float = SCORE_WAIT) -> Reloaded:
    before = version_number(played, "waf")
    current = waf_files(played)
    changed = {path: text for path, text in files.items() if current.get(path) != text}
    ran = in_shell(played, "defence", waf_written_and_reloaded(changed), RELOAD_SECONDS)
    return recorded_after(played, "waf", before, ran, timeout)


RECORDED_LINES = ("benign_answered", "attack_alerted")


def recorded_cases(wargame: str) -> set[str]:
    checked = done("staff_wargame_check_progress", operator(), wargame_id=wargame)
    if checked["state"] != "passed":
        return set()
    return {line["subject"] for line in checked["lines"] if line["code"] in RECORDED_LINES and line["passed"]}


def traffic(played: Played) -> dict:
    return done("defence_traffic", played.defence, round_id=played.round)


TERMINALS = {"attack": "attack_terminal", "defence": "defence_waf_terminal", "ids": "defence_ids_terminal"}


def in_shell(played: Played, terminal: str, command: str, seconds: int | None = None) -> dict:
    client = played.attack if terminal == "attack" else played.defence

    def grant() -> dict:
        answer = ask(TERMINALS[terminal], client, round_id=played.round)
        return {"ok": answer.ok, "status": answer.status, "body": answer.body}

    return bot_shell.run((played.round, terminal), {"command": command, **({"timeout": seconds} if seconds else {})},
                         grant)


def live_score(played: Played, correlation: str | None = None, client=None) -> Answer:
    named = {"correlation": correlation} if correlation else {}
    return ask("round_score", client or operator(), round_id=played.round, **named)


def score(played: Played, correlation: str | None = None, client=None) -> Answer:
    deadline = time.monotonic() + JUDGE_WAIT
    while True:
        answer = live_score(played, correlation, client)
        if not answer.ok or not (answer.body or {}).get("pending"):
            return answer
        assert time.monotonic() < deadline, (
            f"round {played.round}'s score was still pending {JUDGE_WAIT:.0f}s after it was first read once the round "
            f"ended, so the judge never ran: {answer.text}")
        time.sleep(POLL)


def score_when_ready(played: Played, until: Callable[[dict], bool], timeout: float = SCORE_WAIT,
                     correlation: str | None = None) -> dict:
    deadline, last = time.monotonic() + timeout, {}
    while time.monotonic() < deadline:
        alerts(played)
        answer = live_score(played, correlation)
        if answer.ok:
            last = answer.body
            if until(last):
                return last
        time.sleep(POLL)
    assert alerts(played), (
        f"round {played.round} took in no alert at all in {timeout:.0f}s, so nothing was scored and nothing can be "
        f"concluded about the defence. This is a pipeline failure, not a detection failure: check the platform log for failed reads, "
        f"Filebeat and Elasticsearch.")
    assert last, "never got a score back. Check the platform log for failed reads and Elasticsearch."
    return last


def naming(listed: list[dict], marker: str, expect: str) -> list[dict]:
    return [alert for alert in marked(listed, marker) if expect.lower() in alert["signature"].lower()]


def expecting(declared: list[dict], markers: dict[str, str]) -> dict[str, str]:
    return {case["name"]: case["expect"] for case in declared
            if case.get("malicious") and case.get("expect") and case["name"] in markers}


def silent_cases(listed: list[dict], markers: dict[str, str], declared: list[dict]) -> list[str]:
    return sorted(name for name, expect in expecting(declared, markers).items()
                  if not naming(listed, markers[name], expect))


def events(played: Played, kinds: set[str] | None = None) -> list[dict]:
    found, after = [], 0
    for _ in range(ALERT_PAGES):
        page = done("round_events", operator(), round_id=played.round, after=after)
        found += [event for event in page["events"] if kinds is None or event["kind"] in kinds]
        if not page["events"] or page["next"] == after:
            return found
        after = page["next"]
    return found


def topology(played: Played) -> dict:
    return done("round_topology", operator(), round_id=played.round)


def round_shown(played: Played, client=None) -> Answer:
    return ask("round_read", client or operator(), round_id=played.round)
