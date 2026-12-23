import functools
import io
import json
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from bots import calls, cli, launcher, shell, tools, watch
from bots.relay import Relay
from scoring import loot
from training.content import bot_catalog
from training.round import bot_runs

BOTS = Path(__file__).resolve().parents[2] / "bots"
TOKEN = "player-token-placeholder"
RUN_KEY = "run-key-placeholder"
ROUND = 7
OTHER_ROUND = 8


class FakePlatform:
    def __init__(self):
        self.answers = {}
        self.seen = []
        platform = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self):
                split = urlsplit(self.path)
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                platform.seen.append({"method": self.command, "path": split.path, "query": parse_qs(split.query),
                                      "body": json.loads(raw) if raw else None, "headers": self.headers})
                given = platform.answers.get((self.command, split.path), (404, {}))
                status, body, *headers = given() if callable(given) else given
                content = body if isinstance(body, bytes) else b"" if body is None else json.dumps(body).encode()
                self.send_response(status)
                for key, value in {"Content-Length": str(len(content)), **(headers[0] if headers else {})}.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(content)

            do_GET = do_POST = do_DELETE = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def on(self, method, path, answer, round_id=ROUND):
        self.answers[(method, path if path.startswith("/") else f"/api/rounds/{round_id}/{path}")] = answer

    def sent(self, path):
        return [seen for seen in self.seen if seen["path"].endswith(path)]


@pytest.fixture
def platform():
    fake = FakePlatform()
    threading.Thread(target=fake.server.serve_forever, args=(0.05,), daemon=True).start()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.mark.parametrize("side,other", [("attack", "defence"), ("defence", "attack")])
def test_a_bot_is_offered_what_its_side_may_do_and_nothing_of_the_other_side_or_of_staff(side, other):
    tagged = {one: {name for name, (_, _, operation) in tools.operation_entries(tools.contract()).items()
                    if one in operation["tags"]} for one in (side, other)}
    offered = {spec["name"]: spec for spec in tools.specs(side)}

    assert set(offered) == (tagged[side] - {"defence_kibana"}) | set(tools.ROUND_OPERATIONS) | {
        "attack": {"shell"}, "defence": {"shell", "ids_shell"}}[side]
    assert not set(offered) & tagged[other]
    assert [name for name, spec in offered.items() if not spec["description"] or "$ref" in json.dumps(spec)
            or tools.ROUND_PARAMETER in spec["input_schema"]["properties"]] == []


@pytest.mark.parametrize("side", tools.SIDES)
def test_every_argument_of_every_tool_reaches_its_place_in_the_request(side):
    class Session:
        def request(self, method, url, params, json):
            self.sent = method.lower(), url, set(params), set(json or {})

    for name in tools.names_for(side, tools.contract()):
        operation, spec = tools.build(name, tools.contract())
        _, path, documented = tools.operation_entries(tools.contract())[name]
        in_query = {one["name"] for one in documented.get("parameters", []) if one["in"] == "query"}
        given, session = dict.fromkeys(spec["input_schema"]["properties"], 5), Session()

        calls.sent(operation, calls.Player("", TOKEN, ROUND, side), session, given)

        filled = path.replace("{round_id}", str(ROUND))
        in_path = set(re.findall(r"{(\w+)}", filled))
        assert session.sent == (operation.method, re.sub(r"{\w+}", "5", filled), in_query & set(given),
                                set(given) - in_query - in_path), name


def test_the_loot_tool_names_the_shapes_that_take_the_objective_and_no_other():
    stored = "pbkdf2_sha256$260000$BmQ55qdN1UqWhJTExf5Mg2$pc/tycl0QWawqfqYShrxd8vN111inKaNiC04fv5f6Ok="
    described = next(spec for spec in tools.specs("attack") if spec["name"] == "attack_loot")["description"]
    shapes = [json.loads(span.replace("<hash>", stored)) for span in re.findall(r"`([{[][^`]+)`", described)]

    assert [loot.matched(shape, {"admin": stored}) for shape in shapes] == [{"admin"}] * 3
    assert [loot.matched(guess, {"admin": stored}) for guess in (
        "admin | " + stored, {"username": "admin", "password": stored})] == [set(), set()]


@pytest.mark.parametrize("text", [*sorted((BOTS / "prompts").glob("*.md")), BOTS / "README.md"],
                         ids=lambda path: path.name)
def test_every_tool_and_error_code_a_bot_is_told_of_exists(text):
    schemas = tools.contract()["components"]["schemas"]
    codes = set(schemas["ErrorCodeEnum"]["enum"])
    offered = {name for side in tools.SIDES for name in tools.offered(side)}
    told, _, of_errors = text.read_text().partition("## Errors")
    in_quotes = r"`([a-z]+(?:_[a-z]+)*)`"

    assert {word for word in re.findall(in_quotes, told + of_errors)
            if word.startswith(("attack_", "defence_", "round_", "allocation_"))} <= offered | codes
    assert set(re.findall(in_quotes, of_errors)) - offered <= codes | {
        *schemas["FieldError"]["properties"], "local", "base_version"}


def run_cli(argv, stdin, environment):
    out = io.StringIO()
    code = cli.main(argv, stdin=io.StringIO(json.dumps(stdin)), out=out, environment=environment)
    return code, out.getvalue()


def player_environment(platform_url):
    return {cli.TOKEN_VARIABLE: TOKEN, cli.PLATFORM_VARIABLE: platform_url, cli.ROUND_VARIABLE: str(ROUND)}


SEND = {"method": "GET", "path": "/search", "query": {"q": 'x\' ORDER BY "a"-- -'}}
ORIGIN = {"X-Origin": "198.51.100.10", "X-Origins-Left": "2"}
SPENT = {"errors": [{"path": "", "code": "origins_spent"}]}


@pytest.mark.parametrize("argv,stdin,answer,sent,told", [
    (["call", "--side", "attack"], {"name": "attack_send", "arguments": SEND}, (200, {"action": 3}, ORIGIN),
     ("POST", "attack/requests/", {}, SEND), {"ok": True, "status": 200, "body": {"action": 3}, "headers": ORIGIN}),
    (["attack_send", "--json-file", "call.json"], None, (200, {}), ("POST", "attack/requests/", {}, SEND), {"ok": True}),
    (["defence_alerts", "--json", '{"engine": "ids", "after": 4}'], None, (200, {"alerts": [], "next": 4}),
     ("GET", "defence/alerts/", {"engine": ["ids"], "after": ["4"]}, None), {"body": {"alerts": [], "next": 4}}),
    (["attack_stop_tool", "--json", '{"run_id": 12}'], None, (204, None), ("DELETE", "attack/tools/12/", {}, None),
     {"ok": True, "status": 204, "body": None}),
    (["attack_fire_case", "--json", '{"case": "sqli"}'], None, (409, SPENT),
     ("POST", "attack/cases/", {}, {"case": "sqli"}), {"ok": False, "status": 409, "body": SPENT}),
    (["attack_state"], None, (502, b"<html>bad gateway</html>"), ("GET", "attack/state/", {}, None),
     {"ok": False, "status": 502, "body": "<html>bad gateway</html>"}),
])
def test_a_call_goes_out_as_the_player_and_the_answer_is_printed_whatever_it_is(
        platform, tmp_path, monkeypatch, argv, stdin, answer, sent, told):
    monkeypatch.chdir(tmp_path)
    Path("call.json").write_text(json.dumps(SEND))
    method, path, query, body = sent
    platform.on(method, path, answer)

    code, printed = run_cli(argv, stdin, player_environment(platform.url))

    assert code == 0 and told.items() <= json.loads(printed).items()
    [seen] = platform.seen
    assert (seen["method"], seen["path"], seen["query"], seen["body"]) == (
        method, f"/api/rounds/{ROUND}/{path}", query, body)
    assert seen["headers"]["Authorization"] == f"Bearer {TOKEN}"


@pytest.mark.parametrize("argv,stdin,changed,code,said", [
    (["call", "--side", "attack"], {"name": "defence_waf_versions"}, {}, cli.USAGE_ERROR, "unknown_tool"),
    (["attack_fire_case", "--json", '{"case": "x", "bogus": 1}'], None, {}, cli.USAGE_ERROR, "unknown_field"),
    (["attack_fire_case"], None, {}, cli.USAGE_ERROR, "required"),
    (["attack_send", "--json", '{"method": "BREW", "path": "/"}'], None, {}, cli.USAGE_ERROR, "invalid"),
    (["attack_send", "--json", '{"method": "GET", "path": 3}'], None, {}, cli.USAGE_ERROR, "invalid"),
    (["shell", "--side", "defence", "--json", '{"command": "id", "timeout": "soon"}'], None, {}, cli.USAGE_ERROR,
     "invalid"),
    (["shell", "--json", '{"command": "id"}'], None, {}, cli.USAGE_ERROR, "--side"),
    (["attack_everything"], None, {}, cli.USAGE_ERROR, "attack_everything"),
    (["attack_state"], None, {cli.TOKEN_VARIABLE: ""}, cli.USAGE_ERROR, cli.TOKEN_VARIABLE),
    (["attack_state"], None, {cli.PLATFORM_VARIABLE: "http://127.0.0.1:9"}, cli.UNREACHABLE, "unreachable"),
])
def test_a_call_that_cannot_be_made_says_why_and_nothing_is_sent(platform, capsys, argv, stdin, changed, code, said):
    exited, printed = run_cli(argv, stdin, {**player_environment(platform.url), **changed})

    assert exited == code and said in printed + capsys.readouterr().err
    assert platform.seen == []


@pytest.fixture
def ssh(monkeypatch):
    ran, answers = [], []

    def run(argv, **named):
        key = Path(argv[argv.index("-i") + 1])
        ran.append((argv[-2], argv[-1], next(word for word in argv if word.startswith("ProxyCommand="))))
        assert key.read_text() == "-----KEY-----\n" and key.stat().st_mode & 0o777 == 0o600
        answer = answers.pop(0) if answers else (0, "ok\n", "")
        if answer == "late":
            raise subprocess.TimeoutExpired(argv, named["timeout"], output=b"partial")
        return subprocess.CompletedProcess(argv, *answer)

    monkeypatch.setattr(shell.subprocess, "run", run)
    monkeypatch.setattr(shell, "OPEN", {})
    return ran, answers


def grant(host):
    return 200, {"ssh": {"host": "jump.example", "port": 2222, "user": "jump", "private_key": "-----KEY-----",
                         "target_host": host, "target_user": "analyst"}}


def test_a_shell_opens_the_grant_of_its_own_round_and_server_once(platform, ssh):
    for round_id in (ROUND, OTHER_ROUND):
        platform.on("GET", "defence/waf/terminal/", grant(f"10.{round_id}.0.5"), round_id)
        platform.on("GET", "defence/ids/terminal/", grant(f"10.{round_id}.0.9"), round_id)

    for command in ("first", "second"):
        for round_id in (ROUND, OTHER_ROUND):
            for tool in ("shell", "ids_shell"):
                told = calls.call(calls.Player(platform.url, TOKEN, round_id, "defence"), tool, {"command": command})
                assert told == {"operation": tool, "ok": True, "exit_code": 0, "stdout": "ok\n", "stderr": ""}

    boxes = [f"analyst@10.{round_id}.0.{host}" for round_id in (ROUND, OTHER_ROUND) for host in (5, 9)]
    assert [(box, command) for box, command, _ in ssh[0]] == [
        (box, command) for command in ("first", "second") for box in boxes]
    assert all(jump.endswith("-p 2222 -W %h:%p jump@jump.example") for _, _, jump in ssh[0])
    assert len(platform.seen) == 4


@pytest.mark.parametrize("granted,answer,told,grants_after_the_next", [
    (grant("10.7.0.5"), (255, "", "Permission denied"), {"exit_code": 255, "stderr": "Permission denied"}, 2),
    (grant("10.7.0.5"), (1, "", "syntax is wrong"), {"exit_code": 1, "stderr": "syntax is wrong"}, 1),
    (grant("10.7.0.5"), "late", {"timed_out": True, "exit_code": None, "stdout": "partial"}, 1),
    ((409, SPENT), None, {"status": 409, "body": SPENT}, 2),
])
def test_a_shell_command_that_fails_says_how_and_asks_for_a_new_grant_only_when_ssh_failed(
        platform, ssh, granted, answer, told, grants_after_the_next):
    ran, answers = ssh
    answers.append(answer)
    platform.on("GET", "defence/waf/terminal/", granted)
    player = calls.Player(platform.url, TOKEN, ROUND, "defence")

    failed = calls.call(player, "shell", {"command": "id"})
    assert failed["ok"] is False and told.items() <= failed.items()
    assert len(ran) == (0 if answer is None else 1)
    calls.call(player, "shell", {"command": "id"})

    assert len(platform.seen) == grants_after_the_next


@pytest.fixture
def relayed(platform):
    clock, slept = [1000.0], []

    def sleep(seconds):
        slept.append(seconds)
        clock[0] += seconds

    relay = Relay(platform.url, TOKEN, RUN_KEY, {
        "side": "attack",
        "pace": {"per_window": 3, "window_s": 300, "min_gap_s": 40},
        "allowance": {"operations": ["attack_fire_case", "attack_terminal", "attack_forfeit"], "cases": ["given"]}},
                  clock=lambda: clock[0], sleep=sleep)
    url = relay.start()

    def asked(method, path, body=None, key=RUN_KEY):
        platform.on(method, path, (200, {}))
        return requests.request(method, f"{url}/api/rounds/{ROUND}/{path}", json=body, timeout=10,
                                headers={"Authorization": f"Bearer {key}"})

    yield asked, slept
    relay.stop()


def test_the_relay_takes_only_its_own_child_and_only_the_step_s_cases(platform, relayed):
    asked, _ = relayed

    assert asked("POST", "attack/cases/", {"case": "given"}, key=TOKEN).status_code == 401
    withheld = asked("POST", "attack/cases/", {"case": "withheld"})
    assert (withheld.status_code, withheld.json()["errors"][0]["code"]) == (403, "not_at_this_step")
    assert platform.seen == []
    assert asked("POST", "attack/cases/", {"case": "given"}).status_code == 200


def test_the_relay_holds_a_bot_to_its_step_s_pace(platform, relayed):
    asked, slept = relayed

    for method, path in (("POST", "attack/cases/"), ("GET", "events/"), ("GET", "attack/terminal/"),
                         ("POST", "attack/cases/")):
        assert asked(method, path, {"case": "given"}).status_code == 200
    assert slept == [40.0, 40.0, 40.0]

    late = asked("POST", "attack/cases/", {"case": "given"})
    assert (late.status_code, late.headers["Retry-After"], late.json()["errors"][0]) == (
        429, "221", {"path": "", "code": "pace_limited", "params": {"retry_after_s": 220.0}})
    assert asked("POST", "attack/forfeit/").status_code == 200
    assert len(platform.seen) == 5 and slept == [40.0, 40.0, 40.0]


@pytest.mark.parametrize("step, sent", [
    ("1", [75, 150, 225, 300]), ("2", list(range(30, 301, 30))), ("3", list(range(10, 301, 10)))])
def test_an_attack_agent_that_never_waits_acts_evenly_from_one_gap_into_the_round(step, sent):
    clock = [0.0]
    play = bot_catalog.play(step, "attack").shown()
    relay = Relay("", TOKEN, RUN_KEY, {**play, "side": "attack"}, clock=lambda: clock[0],
                  sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))

    refused, at = [], []
    for _ in sent:
        refused.append(relay.decide("POST", f"/api/rounds/{ROUND}/attack/requests/", b"{}"))
        at.append(clock[0])

    assert set(refused) == {None} and at == sent


@pytest.mark.parametrize("step, gap", [("1", 45), ("2", 15), ("3", 3)])
def test_a_defence_agent_s_first_command_goes_out_at_once_and_the_next_after_its_gap(step, gap):
    clock = [0.0]
    play = {**bot_catalog.play(step, "defence").shown(), "side": "defence"}
    relay = Relay("", TOKEN, RUN_KEY, play, clock=lambda: clock[0],
                  sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds))

    at = []
    for _ in range(2):
        assert relay.decide("GET", f"/api/rounds/{ROUND}/defence/waf/terminal/", b"") is None
        at.append(clock[0])

    assert at == [0, gap]
    assert "first one" not in launcher.pace_note(play)
    assert "the first one that long after the round began" in launcher.pace_note({**play, "side": "attack"})


def claimed_run(side="attack", **changed):
    return {"run": 4, "round": ROUND, "side": side, "step": "1", "token": TOKEN, "model": "claude-haiku-5-5",
            "budget_usd": 2.0, "max_turns": 200, "watch_s": 0.2,
            "pace": {"per_window": 3, "window_s": 300, "min_gap_s": 15},
            "allowance": {"operations": [f"{side}_state"], "cases": ["*"]}, **changed}


def launcher_settings(platform_url, users=(None,), run_seconds=60.0):
    return launcher.Settings(platform_url, "launcher-key", "credential", len(users), 0.01, run_seconds, users)


def test_the_child_may_run_every_command_its_brief_names_and_is_asked_for_nothing_else():
    command = launcher.claude_command(claimed_run())
    allowed = command[command.index("--allowedTools") + 1:command.index("--disallowedTools")]
    prefixes = [rule[len("Bash("):-len("*)")] for rule in allowed if rule.startswith("Bash(")]
    named = re.findall(r"`((?:python|sleep) [^`]*)`", (BOTS / "prompts/claude_code.md").read_text())

    assert named and [one for one in named if not f"{one} ".startswith(tuple(prefixes))] == []
    assert command[command.index("--tools") + 1] == "Bash,Write"
    assert command[command.index("--permission-mode") + 1] == "dontAsk"


def test_every_variable_the_child_needs_passes_through_sudo():
    environment = launcher.child_environment(launcher_settings(""), "http://127.0.0.1:1", RUN_KEY, claimed_run(), None)
    kept = next(word for word in launcher.child_command(claimed_run(), 1, "bot3") if word.startswith("--preserve-env="))

    assert set(environment) - {"PATH"} == set(kept.partition("=")[2].split(","))


@pytest.mark.parametrize("asked,runs", [("3", 3), ("10", 8), ("0", 2)])
def test_every_run_at_once_has_a_user_of_its_own_in_the_image(asked, runs):
    settings = launcher.Settings.of({launcher.RUNS_MAX_VARIABLE: asked})
    [numbers] = re.findall(r"for number in ([\d ]+);", (BOTS / "Dockerfile").read_text())

    assert settings.runs_max == runs == len(set(settings.users))
    assert set(settings.users) <= {f"bot{number}" for number in numbers.split()}


class Served(Exception):
    pass


def test_the_launcher_says_restarted_until_a_claim_answers_and_plays_one_run_a_user_at_once(platform, monkeypatch):
    claims = [(503, {}), (204, None), *((200, claimed_run(run=run)) for run in (1, 2, 3))]
    platform.on("POST", "/api/bot-runs/claim/", lambda: claims.pop(0) if claims else (503, {}))
    playing, most, users = set(), [], []

    def played(settings, claimed, user):
        users.append(user)
        playing.add(claimed["run"])
        most.append(len(playing))
        time.sleep(0.3)
        playing.discard(claimed["run"])

    def paused(seconds):
        if not claims:
            raise Served()

    monkeypatch.setattr(launcher, "played", played)
    monkeypatch.setattr(launcher, "pause", paused)

    with pytest.raises(Served):
        launcher.serve(launcher_settings(platform.url, users=("bot0", "bot1")))

    assert [seen["body"]["restarted"] for seen in platform.seen] == [True, True, False, False, False, False]
    assert max(most) == 2 and users[:2] == ["bot0", "bot1"] and len(users) == 3


@pytest.mark.parametrize("on_term,code,swept", [("SIG_DFL", -15, []), ("SIG_IGN", -9, [["sudo", "-u", "bot3"]])])
def test_a_bot_that_ignores_the_stop_is_killed_with_every_process_of_its_user(monkeypatch, on_term, code, swept):
    child = subprocess.Popen([sys.executable, "-c", f"import signal, time; signal.signal(signal.SIGTERM, "
                              f"signal.{on_term}); print(flush=True); time.sleep(60)"], stdout=subprocess.PIPE)
    child.stdout.readline()
    ran = []
    monkeypatch.setattr(launcher, "STOP_GRACE_SECONDS", 0.3)
    monkeypatch.setattr(launcher.subprocess, "run", lambda argv, **named: ran.append(argv[:3]))

    launcher.stopped(child, "bot3")

    assert child.wait(5) == code and ran == swept


PROGRESS = "검색창에 요청을 보내는 중입니다."
NOTE = "검색 파라미터의 SQL injection으로 계정 테이블을 노렸고, 차단된 뒤에는 출발지를 바꿔 다시 시도했습니다."


def result(text, **changed):
    return {"type": "result", "subtype": "success", "is_error": False, "num_turns": 1, "total_cost_usd": 0.01,
            "result": text, **changed}


@pytest.mark.parametrize("steps,closed,note", [
    (["end", PROGRESS, NOTE], True, NOTE),
    ([PROGRESS, "end", NOTE], True, NOTE),
    ([PROGRESS, "end", "error"], True, ""),
    (["end", PROGRESS], False, ""),
    ([PROGRESS, "say", "end", NOTE, 19], False, ""),
    ([PROGRESS, "say", "end", NOTE, 20], True, NOTE),
    ([PROGRESS, "end", 20], True, ""),
    (["end", PROGRESS, "working", 500], False, ""),
    (["end", "send again", PROGRESS, NOTE], True, NOTE),
    (["end", "restart", NOTE], True, NOTE),
    (["restart", "end", PROGRESS, NOTE], True, NOTE),
])
def test_the_closing_is_the_bot_s_answer_to_the_end_of_the_round(steps, closed, note):
    now, said, shut = [0.0], [], []
    closing = launcher.Closing(said.append, lambda: shut.append(True), clock=lambda: now[0])
    asked = {"end": lambda: closing.say_end("ended"), "say": lambda: closing.say("feed"), "working": closing.heard,
             "send again": lambda: closing.say_unless_ended("send again"),
             "restart": lambda: closing.restart(lambda ended: "stop" if ended else "carry on"),
             "error": lambda: closing.answered(result(NOTE, is_error=True))}

    closing.say("opening")
    for step in steps:
        if isinstance(step, int):
            now[0] += step
            closing.folded()
        elif step in asked:
            asked[step]()
        else:
            closing.answered(result(step))

    assert (bool(shut), closing.note) == (closed, note)
    assert "send again" not in said and ("restart" not in steps or said[steps.index("restart") + 1] == (
        "stop" if steps[0] == "end" else "carry on"))


@pytest.mark.parametrize("interval", [10.0, 30.0, 75.0])
def test_a_silent_bot_s_run_is_reported_before_the_platform_stops_waiting_for_it(interval):
    assert (interval + launcher.closing_grace(interval) + launcher.STOP_GRACE_SECONDS + launcher.FINISH_SECONDS
            <= bot_runs.CLOSING_WAIT.total_seconds())


def said(text, **message):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}], **message}}


def called(command):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Bash", "input": {"command": command}}]}}


DENIED = {"type": "system", "subtype": "permission_denied", "message": "denied in don't ask mode"}
STOPPED = {"type": "system", "subtype": "informational",
           "content": "Haiku 5.5's safeguards stopped the response above · continuing once with that noted"}
FALLBACK = {"type": "system", "subtype": "model_refusal_fallback", "content": "Opus 4.8 is answering instead"}
API_ERROR = "API Error: Haiku 5.5's safeguards flagged this message."
SAFEGUARD_STOP = [STOPPED, {"type": "system", "subtype": "model_refusal_no_fallback", "content": ""},
                  said(API_ERROR, model="<synthetic>", stop_reason="refusal"),
                  result(API_ERROR, is_error=True, num_turns=2, total_cost_usd=0.05)]


@pytest.mark.parametrize("events,kinds,refusals", [
    ([called("attack_send"), DENIED, said("권한이 없어 멈춥니다."), called("attack_send --json-file"), said(PROGRESS)],
     ["call", "denied", "call", "text"], 0),
    ([STOPPED, FALLBACK, said(PROGRESS)], ["refused", "refused", "text"], 1),
    (SAFEGUARD_STOP, ["refused"] * 3, 1),
    ([*SAFEGUARD_STOP, *SAFEGUARD_STOP], ["refused"] * 6, 2),
])
def test_the_notes_tell_the_bot_s_words_from_refusals_and_one_stop_counts_once(events, kinds, refusals):
    transcript = launcher.Transcript(hidden=())

    for event in events:
        transcript.take(event)

    assert [note["kind"] for note in transcript.taken()] == kinds and transcript.refusals == refusals


OVERLOADED = result("API Error: 529 Overloaded", is_error=True)
SIGNED_OUT = result("Failed to authenticate: OAuth token revoked.", is_error=True)


@pytest.mark.parametrize("turns,exit_reason,counted", [
    ([[SIGNED_OUT]], "error", 1),
    ([[OVERLOADED]] * 3, "error", 3),
    ([[OVERLOADED], [OVERLOADED], [result(PROGRESS)], [OVERLOADED], [OVERLOADED]], None, 5),
    ([SAFEGUARD_STOP] * 3, None, 6),
    ([[result(PROGRESS, num_turns=100)]] * 2, "error_max_turns", 200),
    ([[result(PROGRESS, total_cost_usd=2.0)]], "error_max_budget_usd", 1),
])
def test_a_run_is_stopped_when_its_turns_keep_failing_or_its_step_s_limits_are_spent(turns, exit_reason, counted):
    transcript = launcher.Transcript(hidden=())
    watching = watch.EndWatch(lambda operation, params: {}, lambda text: None, lambda: None, "running")

    for events in turns:
        assert not watching.closed
        for event in events:
            transcript.take(event)
        launcher.followed(events[-1], transcript, claimed_run(), watching)

    assert (transcript.ended_by, watching.closed) == (exit_reason, exit_reason is not None)
    assert transcript.finish(0, False)["turns"] == counted


def test_no_key_leaves_in_the_notes_the_closing_or_the_log(capsys):
    transcript = launcher.Transcript(hidden=(TOKEN, RUN_KEY, ""))
    keys = f"{TOKEN} {RUN_KEY} sk-ant-oat01-AbC_123-x"

    for event in (said(keys), called(f"attack_state # {keys}"), {**DENIED, "message": keys},
                  result(keys, is_error=True, errors=[keys])):
        transcript.take(event)
    transcript.failed_turn()
    left = json.dumps([transcript.taken(), transcript.finish(0, False, keys)]) + capsys.readouterr().err

    assert left.count(launcher.HIDDEN) >= 15
    assert [secret for secret in (TOKEN, RUN_KEY, "sk-ant-") if secret in left] == []


FAKE_CLAUDE = """#!/usr/bin/env python3
import json
import os
import sys
import time

def kept(record):
    with open(HEARD, "a") as heard:
        heard.write(json.dumps(record) + "\\n")

given = dict(zip(sys.argv, sys.argv[1:]))
kept({"files": os.listdir("."), "system": open(given["--append-system-prompt-file"]).read(),
      "turns": given["--max-turns"], "budget": given["--max-budget-usd"]})
for line in sys.stdin:
    text = json.loads(line)["message"]["content"]
    kept({"text": text})
    for event in next(events for part, events in json.loads(ANSWERS) if part in text):
        if isinstance(event, (int, float)):
            time.sleep(event)
        else:
            print(json.dumps(event), flush=True)
"""

OPENING, KEEP_ON, FEED = "Round 7: you hold", "The round is still running", "1 new alerts"
SEND_AGAIN, ENDED, FRESH = "That command was refused", "The round has ended", "stopped part-way"
CONTINUED_STOP = [STOPPED, said("라운드 진행을 여기서 멈추겠습니다."), result("라운드 진행을 여기서 멈추겠습니다.")]
WORKING, CLOSED = [result(PROGRESS)], [result(NOTE)]


@pytest.mark.parametrize("claimed,answers,ends_after,heard,sessions,finished", [
    pytest.param({}, [(ENDED, CLOSED), ("", WORKING)], KEEP_ON, [OPENING, KEEP_ON, ENDED], ["200"],
                 {"exit": "success", "closing": NOTE, "turns": 3}, id="told to carry on until the round ends"),
    pytest.param({"side": "defence"}, [(ENDED, CLOSED), ("", WORKING)], FEED, [OPENING, FEED, ENDED], ["200"],
                 {"exit": "success", "closing": NOTE}, id="a defender hears the new alert"),
    pytest.param({"watch_s": 30}, [("", CLOSED)], "", [OPENING, ENDED], ["200"], {"exit": "success", "closing": NOTE},
                 id="the end is heard on the event stream between two checks"),
    pytest.param({}, [(ENDED, [*[said("정리하는 중"), 0.5] * 6, *CLOSED]), ("", WORKING)], OPENING, [OPENING, ENDED],
                 ["200"], {"closing": NOTE}, id="a closing that takes a while"),
    pytest.param({}, [(FRESH, WORKING), (ENDED, CLOSED), ("", SAFEGUARD_STOP)], FRESH, [OPENING, FRESH, ENDED],
                 ["200", "198"], {"exit": "success", "closing": NOTE, "refusals": 1},
                 id="a session a safeguard stopped is replaced"),
    pytest.param({}, [("", CONTINUED_STOP)], None, [OPENING] + [FRESH] * 3, ["200", "199", "198", "197"],
                 {"exit": "refused", "closing": "", "refusals": 4, "cost_usd": 0.04}, id="refused in every session"),
    pytest.param({}, [(SEND_AGAIN, WORKING), (ENDED, [DENIED, *CLOSED]), ("", [DENIED, *WORKING])], SEND_AGAIN,
                 [OPENING, SEND_AGAIN, ENDED], ["200"], {"exit": "success", "closing": NOTE},
                 id="a refused command is sent again"),
    pytest.param({}, [("", [SIGNED_OUT])], None, [OPENING], ["200"], {"exit": "error", "closing": ""},
                 id="signed out"),
    pytest.param({}, [("", [*SAFEGUARD_STOP, 60])], "", [OPENING], ["200"], {"exit": "round_ended", "closing": ""},
                 id="silent after the round"),
    pytest.param({"run_seconds": 1.0}, [("", [*SAFEGUARD_STOP, 60])], None, [OPENING], ["200"],
                 {"exit": "timed_out", "closing": ""}, id="past the longest run"),
])
def test_a_bot_plays_its_round_and_the_platform_is_told_how_it_ended(
        platform, tmp_path, monkeypatch, claimed, answers, ends_after, heard, sessions, finished):
    fake, record = tmp_path / "claude", tmp_path / "heard"
    fake.write_text(FAKE_CLAUDE.replace("HEARD", repr(str(record))).replace("ANSWERS", repr(json.dumps(answers))))
    fake.chmod(0o755)
    monkeypatch.setattr(launcher, "CLAUDE", str(fake))
    if "exit" not in finished:
        monkeypatch.setattr(launcher, "stopped_after_grace",
                            functools.partial(launcher.stopped_after_grace, quiet_s=2.0))
    elif finished["exit"] == "round_ended":
        monkeypatch.setattr(launcher, "closing_grace", lambda interval: 0.5)
    claimed = claimed_run(**claimed)
    settings = launcher_settings(platform.url, run_seconds=claimed.pop("run_seconds", 60.0))

    def records():
        return [json.loads(line) for line in record.read_text().splitlines()] if record.exists() else []

    def told():
        return [one["text"] for one in records() if "text" in one]

    def state():
        over = ends_after is not None and any(ends_after in text for text in told())
        return 200, {"phase": "ended" if over else "running", "end_reason": "time"}

    platform.on("GET", f"{claimed['side']}/state/", state)
    platform.on("GET", "defence/alerts/", (200, {"alerts": [{"id": 1, "rule": "942100"}], "next": 1}))
    platform.on("GET", "defence/traffic/", (200, {"by_origin": [], "next": "c1"}))
    platform.on("GET", "events/stream/", lambda: (time.sleep(0.5), streamed(event_frame(6, "round.ended")))[1]
                if claimed["watch_s"] == 30 else (404, {}))
    platform.on("POST", "/api/bot-runs/4/notes/", (200, {}))
    platform.on("POST", "/api/bot-runs/4/finish/", (200, {}))

    played = threading.Thread(target=launcher.played, args=(settings, claimed, None), daemon=True)
    played.start()
    played.join(20)

    assert not played.is_alive()
    [reported] = [seen["body"] for seen in platform.sent("/finish/")]
    assert finished.items() <= reported.items(), reported
    spoken = {block["text"] for _, events in answers for event in events
              if isinstance(event, dict) and event["type"] == "assistant" for block in event["message"]["content"]}
    assert spoken <= {note["text"] for seen in platform.sent("/notes/") for note in seen["body"]["notes"]}
    assert len(told()) == len(heard) and all(part in text for part, text in zip(heard, told())), told()
    started = [one for one in records() if "system" in one]
    assert [one["turns"] for one in started] == sessions
    assert all(one["files"] == [] and "python -m bots.cli" in one["system"] for one in started)


class Defended:
    def __init__(self, answers_at_once=False):
        self.phase, self.alerts, self.traffic = "running", 0, []
        self.failing, self.said, self.shut = set(), [], []
        self.answers_at_once = answers_at_once
        self.watching = watch.Watch(self.read, self.say, lambda: self.shut.append(True), "running")

    def say(self, text):
        self.said.append(text)
        if self.answers_at_once:
            self.watching.turn_ended()

    def read(self, operation, params):
        if operation in self.failing:
            raise watch.Unread(operation)
        if operation == "defence_state":
            return {"phase": self.phase, "end_reason": "time" if self.phase == "ended" else ""}
        if operation == "defence_alerts":
            return {"alerts": [{"id": number, "rule": "942100"} for number in range(params["after"] + 1, self.alerts + 1)],
                    "next": self.alerts}
        return {"by_origin": self.traffic[int(params["after"] or 0):], "next": str(len(self.traffic))}

    def heard(self):
        self.watching.tick()
        said, self.said = self.said, []
        return said


def test_a_defender_is_fed_only_what_is_new_and_only_between_its_turns():
    seen = Defended(answers_at_once=True)
    seen.traffic.append({"ip": "203.0.113.5", "requests": 4, "refused": 0})
    assert seen.heard() == []

    seen.watching.turn_ended()
    [first] = seen.heard()
    assert "not seen before: 203.0.113.5" in first and "No new alerts" in first
    seen.traffic.append({"ip": "203.0.113.5", "requests": 6, "refused": 0})
    assert seen.heard() == []
    seen.alerts = 25
    [alerts] = seen.heard()
    assert "25 new alerts" in alerts and "5 more alerts" in alerts and '"requests": 6' in alerts
    assert alerts.count("942100") == 20 and "not seen before" not in alerts
    seen.traffic.append({"ip": "203.0.113.5", "requests": 1, "refused": 1})
    [refused] = seen.heard()
    assert '"refused": 1' in refused and "942100" not in refused


def test_a_read_that_fails_loses_no_alert_and_never_hides_the_end_of_the_round():
    seen = Defended()
    seen.alerts, seen.failing = 1, {"defence_traffic"}
    seen.watching.turn_ended()
    assert seen.heard() == []
    seen.failing = set()
    [fed] = seen.heard()
    assert "1 new alerts" in fed

    seen.phase, seen.failing = "ended", {"defence_traffic"}
    [last] = seen.heard()
    assert "The round has ended (end_reason time)" in last and "Stop now" in last
    assert seen.heard() == [] and seen.shut == [True]


@pytest.mark.parametrize("side", tools.SIDES)
def test_a_bot_whose_token_is_revoked_is_stopped_and_asked_for_nothing(platform, side):
    platform.on("GET", f"{side}/state/", (401, {}))
    said, shut = [], []
    closing = launcher.Closing(said.append, lambda: shut.append(True))
    reader = launcher.CheckReader(launcher_settings(platform.url), claimed_run(side))
    watching = launcher.watch_of(claimed_run(side), reader, closing, "running")

    launcher.checked(watching, reader, 8.0)

    assert watching.closed and shut == [True] and said == []


def event_frame(number, kind):
    return f"id: {number}\ndata: {json.dumps({'id': number, 'kind': kind})}\n\n"


def streamed(*frames):
    return 200, "".join(frames).encode(), {"Content-Type": "text/event-stream"}


def test_the_event_stream_goes_on_after_the_last_event_until_the_round_is_settled_or_the_token_refused(
        platform, monkeypatch):
    monkeypatch.setattr(launcher, "STREAM_RETRY_S", 0.01)
    settled = 'event: state\nid: 7\ndata: {"settled": true}\n\n'
    answers = [streamed("retry: 3000\n", 'event: state\nid: 5\ndata: {"settled": false}\n\n', ": keep-alive\n\n",
                        event_frame(6, "alert.seen")), (503, {}), streamed(event_frame(7, "round.ended"), settled),
               (401, {})]
    platform.on("GET", "events/stream/", lambda: answers.pop(0))
    heard, refused = [], []

    for _ in range(2):
        launcher.followed_round(launcher_settings(platform.url), claimed_run(), lambda event: heard.append(event["id"]),
                                threading.Event(), refused.append)

    assert heard == [6, 7] and refused == [401] and answers == []
    assert [(seen["headers"]["Last-Event-ID"], seen["query"]["tail"]) for seen in platform.seen] == [
        (None, ["true"]), ("6", ["false"]), ("6", ["false"]), (None, ["true"])]
