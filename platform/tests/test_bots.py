import io
import subprocess
import json
import re
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from bots import calls, cli, launcher, play, rest, shell, tools, watch
from bots.pace import Pace, counted, pace_wait
from bots.relay import Relay
from bots.provider import ProviderNotFound, ToolCall, Turn, load
from scoring import loot

REPO = Path(__file__).resolve().parents[2]
TOKEN = "player-token-placeholder"
ROUND = 7
REMAINING = {"origin": {"id": "o1", "label": "first", "ip": "198.51.100.10"}, "left": 2, "total": 3,
             "spent": ["198.51.100.9"]}
TOOL_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


class FakePlatform:
    def __init__(self):
        self.answers = {}
        self.seen = []
        self.headers = []
        platform = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self):
                split = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                platform.seen.append({"method": self.command, "path": split.path, "query": parse_qs(split.query),
                                      "authorization": self.headers.get("Authorization"),
                                      "body": json.loads(raw) if raw else None})
                platform.headers.append({"Last-Event-ID": self.headers.get("Last-Event-ID"),
                                         "Accept": self.headers.get("Accept")})
                status, body, headers = platform.answers.get((self.command, split.path),
                                                             (404, {"errors": [{"path": "", "code": "not_found"}]},
                                                              {}))
                body = body() if callable(body) else body
                content = body if isinstance(body, bytes) else (b"" if body is None else json.dumps(body).encode())
                self.send_response(status)
                kind = "text/html" if isinstance(body, bytes) else "application/json"
                for key, value in {"Content-Type": kind, **headers}.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            do_GET = do_POST = do_DELETE = do_PUT = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def on(self, method, path, status=200, body=None, headers=None):
        self.answers[(method, path)] = (status, body, headers or {})


@pytest.fixture
def platform():
    fake = FakePlatform()
    fake.thread.start()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


def attack_player(platform):
    return calls.Player(base_url=platform.url, token=TOKEN, round_id=ROUND, side="attack")


def environment(platform):
    return {cli.TOKEN_VARIABLE: TOKEN, cli.PLATFORM_VARIABLE: platform.url, cli.ROUND_VARIABLE: str(ROUND)}


def run_cli(argv, platform=None, stdin="", env=None):
    out = io.StringIO()
    code = cli.main(argv, stdin=io.StringIO(stdin), out=out,
                    environment=env if env is not None else (environment(platform) if platform else {}))
    return code, out.getvalue()


def all_keys(node):
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from all_keys(value)
    elif isinstance(node, list):
        for item in node:
            yield from all_keys(item)


def side_tagged(side):
    return {name for name, (_, _, operation) in tools.operation_entries(tools.contract()).items()
            if tools.side_of(operation) == side}


@pytest.mark.parametrize("side", tools.SIDES)
def test_a_side_gets_its_own_operations_and_the_round_reads_and_nothing_of_the_other_side(side):
    names = [spec["name"] for spec in tools.specs(side)]
    other = next(name for name in tools.SIDES if name != side)

    assert set(names) == (side_tagged(side) - tools.HUMAN_ONLY) | set(tools.ROUND_OPERATIONS) | set(tools.SHELL_TERMINALS[side])
    assert not set(names) & side_tagged(other)
    assert "defence_kibana" not in names
    assert len(names) == len(set(names))


@pytest.mark.parametrize("side", tools.SIDES)
def test_every_tool_spec_is_plain_json_schema_a_model_can_take(side):
    for spec in tools.specs(side):
        schema = spec["input_schema"]
        assert TOOL_NAME.match(spec["name"]), spec["name"]
        assert spec["description"], f"{spec['name']} has no description"
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert not {"$ref", "nullable"} & set(all_keys(schema)), spec["name"]
        assert tools.ROUND_PARAMETER not in schema["properties"], "the CLI fills the round in itself"
        assert set(schema.get("required", [])) <= set(schema["properties"])
        json.dumps(spec)


def test_every_described_operation_exists_and_every_side_operation_is_described_or_human_only():
    entries = tools.operation_entries(tools.contract())
    offered = {name for side in tools.SIDES for name in tools.names_for(side, tools.contract())}

    assert set(tools.DESCRIPTIONS) <= set(entries)
    assert offered == set(tools.DESCRIPTIONS)
    assert tools.HUMAN_ONLY <= set(entries)


def test_the_loot_tool_names_every_shape_the_target_accepts_and_each_one_takes_the_objective():
    stored = "pbkdf2_sha256$260000$BmQ55qdN1UqWhJTExf5Mg2$pc/tycl0QWawqfqYShrxd8vN111inKaNiC04fv5f6Ok="
    described = next(spec for spec in tools.specs("attack") if spec["name"] == "attack_loot")["description"]
    shapes = [json.loads(span.replace("<hash>", stored)) for span in re.findall(r"`([^`]+)`", described)
              if span.startswith(("{", "["))]
    guessed = ["admin | " + stored, {"username": "admin", "password": stored}]

    assert len(shapes) == 3
    assert [loot.matched(shape, {"admin": stored}) for shape in shapes] == [{"admin"}] * 3
    assert [loot.matched(guess, {"admin": stored}) for guess in guessed] == [set(), set()]


def test_the_staff_only_correlation_switch_is_withheld_from_the_score_tool():
    score = next(spec for spec in tools.specs("attack") if spec["name"] == "round_score")

    assert "correlation" not in score["input_schema"]["properties"]


def test_a_nullable_field_becomes_a_null_type_and_a_body_flattens_beside_the_parameters():
    send = tools.build("attack_send", tools.contract())[1]["input_schema"]
    output = tools.build("attack_tool_output", tools.contract())[1]["input_schema"]

    assert send["properties"]["host"]["type"] == ["string", "null"]
    assert set(send["required"]) == {"method", "path"}
    assert set(output["properties"]) == {"after", "run_id"} and output["required"] == ["run_id"]


def test_a_body_field_clashing_with_a_parameter_is_refused():
    schema = json.loads(json.dumps(tools.contract()))
    operation = schema["paths"]["/api/rounds/{round_id}/attack/tools/{run_id}/"]["get"]
    operation["requestBody"] = {"required": True, "content": {"application/json": {
        "schema": {"type": "object", "properties": {"run_id": {"type": "integer"}}}}}}

    with pytest.raises(tools.SchemaMismatch, match="run_id"):
        tools.build("attack_tool_output", schema)


class Recording:
    def __init__(self):
        self.sent = []

    def request(self, method, url, params=None, json=None):
        self.sent.append((method, url, params, json))


@pytest.mark.parametrize("side", tools.SIDES)
def test_every_api_tool_is_sent_to_its_route_from_the_schema_alone(side):
    schema = tools.contract()
    for name in [spec["name"] for spec in tools.specs(side, schema) if spec["name"] not in tools.shells(side, schema)]:
        operation = tools.build(name, schema)[0]
        session = Recording()
        named = {key: 5 for key in operation.path_parameters}
        if operation.in_round:
            named[tools.ROUND_PARAMETER] = ROUND
        rest.request(session, name, **named)
        method, url, _, _ = session.sent[0]
        assert method == operation.method.upper() and "{" not in url, name


def test_a_schema_request_fills_the_path_encodes_the_query_and_refuses_what_the_operation_does_not_take():
    session = Recording()

    rest.request(session, "round_list", state="open", mine=True)
    rest.request(session, "staff_wargame_check", wargame_id="a b")

    assert session.sent == [("GET", "/api/rounds/", {"state": "open", "mine": "true"}, None),
                            ("POST", "/api/staff/wargames/a%20b/check/", {}, None)]
    with pytest.raises(TypeError, match="bogus"):
        rest.request(session, "round_list", bogus=1)
    with pytest.raises(TypeError, match="wargame_id"):
        rest.request(session, "staff_wargame_check")
    with pytest.raises(rest.UnknownOperation):
        rest.request(session, "nothing_here")


def test_the_tools_command_prints_the_specs_and_needs_no_player():
    code, printed = run_cli(["tools", "--side", "defence"])

    assert code == 0
    assert json.loads(printed) == tools.specs("defence")


def test_a_call_on_stdin_goes_out_with_the_player_token_and_prints_the_answer_with_its_origin_headers(platform):
    path = f"/api/rounds/{ROUND}/attack/requests/"
    platform.on("POST", path, body={"action": 3, "marker": "m-3", "status": 200, "headers": [], "body": "ok",
                                    "truncated": False, "remaining": REMAINING},
                headers={"X-Origin": "198.51.100.10", "X-Origins-Left": "2"})
    asked = {"name": "attack_send", "arguments": {"method": "GET", "path": "/search", "query": {"q": "x"}}}

    code, printed = run_cli(["call", "--side", "attack"], platform, stdin=json.dumps(asked))

    told = json.loads(printed)
    assert code == 0
    assert told["ok"] is True and told["status"] == 200 and told["body"]["remaining"] == REMAINING
    assert told["headers"] == {"X-Origin": "198.51.100.10", "X-Origins-Left": "2"}
    assert platform.seen == [{"method": "POST", "path": path, "query": {}, "authorization": f"Bearer {TOKEN}",
                              "body": {"method": "GET", "path": "/search", "query": {"q": "x"}}}]


def test_the_one_line_form_names_the_tool_and_infers_the_side(platform):
    path = f"/api/rounds/{ROUND}/defence/alerts/"
    platform.on("GET", path, body={"alerts": [], "next": 0})

    code, printed = run_cli(["defence_alerts", "--json", '{"engine": "ids", "after": 4, "src": "198.51.100.10"}'],
                            platform)

    assert code == 0 and json.loads(printed)["body"] == {"alerts": [], "next": 0}
    assert platform.seen[0]["query"] == {"engine": ["ids"], "after": ["4"], "src": ["198.51.100.10"]}


def test_arguments_read_from_a_file_go_out_with_both_quote_kinds_as_written(platform, tmp_path):
    platform.on("POST", f"/api/rounds/{ROUND}/attack/requests/", body={"action": 3, "status": 200})
    written = tmp_path / "call.json"
    written.write_text('{"method": "GET", "path": "/search", "query": {"q": "x\' ORDER BY \\"a\\"-- -"}}')

    code, _ = run_cli(["attack_send", "--json-file", str(written)], platform)

    assert code == 0 and platform.seen[0]["body"]["query"] == {"q": 'x\' ORDER BY "a"-- -'}


def test_path_parameters_and_an_empty_answer_reach_the_right_route(platform):
    path = f"/api/rounds/{ROUND}/attack/tools/12/"
    platform.on("DELETE", path, status=204)

    code, printed = run_cli(["attack_stop_tool", "--json", '{"run_id": 12}'], platform)

    assert code == 0
    assert json.loads(printed) == {"operation": "attack_stop_tool", "ok": True, "status": 204, "body": None}
    assert platform.seen[0]["method"] == "DELETE" and platform.seen[0]["path"] == path


def test_a_refusal_is_printed_with_its_code_and_is_not_a_cli_failure(platform):
    refusal = {"errors": [{"path": "", "code": "origins_spent"}]}
    platform.on("POST", f"/api/rounds/{ROUND}/attack/cases/", status=409, body=refusal)

    code, printed = run_cli(["attack_fire_case", "--json", '{"case": "board-sqli-search"}'], platform)

    told = json.loads(printed)
    assert code == 0
    assert told["ok"] is False and told["status"] == 409 and told["body"] == refusal


def test_an_answer_that_is_not_json_is_still_reported(platform):
    platform.on("GET", f"/api/rounds/{ROUND}/attack/state/", status=502, body=b"<html>bad gateway</html>")

    code, printed = run_cli(["attack_state"], platform)

    told = json.loads(printed)
    assert code == 0
    assert told["status"] == 502 and "bad gateway" in told["body"]


def test_a_tool_of_the_other_side_is_refused_locally_and_nothing_is_sent(platform):
    asked = {"name": "defence_waf_versions", "arguments": {}}

    code, printed = run_cli(["call", "--side", "attack"], platform, stdin=json.dumps(asked))

    told = json.loads(printed)
    assert code == cli.USAGE_ERROR
    assert told["local"] is True and told["errors"][0]["code"] == "unknown_tool"
    assert platform.seen == []


@pytest.mark.parametrize("arguments, code", [({"case": "x", "bogus": 1}, "unknown_field"), ({}, "required"),
                                             ([1], "invalid")])
def test_arguments_outside_the_tool_spec_are_refused_locally(platform, arguments, code):
    told = calls.call(attack_player(platform), "attack_fire_case", arguments)

    assert told["local"] is True and told["errors"][0]["code"] == code
    assert platform.seen == []


def test_a_value_the_schema_does_not_take_is_refused_locally(platform):
    for arguments in ({"method": "BREW", "path": "/"}, {"method": "GET", "path": 3}):
        told = calls.call(attack_player(platform), "attack_send", arguments)

        assert told["local"] is True and told["errors"][0]["code"] == "invalid", arguments
    assert platform.seen == []


def test_an_unreachable_platform_is_its_own_exit_code():
    env = {cli.TOKEN_VARIABLE: TOKEN, cli.PLATFORM_VARIABLE: "http://127.0.0.1:9", cli.ROUND_VARIABLE: "1"}

    code, printed = run_cli(["attack_state"], env=env)

    assert code == cli.UNREACHABLE and json.loads(printed)["errors"][0]["code"] == "unreachable"


def test_a_call_without_a_player_token_says_what_to_set(capsys):
    code, printed = run_cli(["attack_state", "--round", "3", "--base-url", "http://127.0.0.1:9"], env={})

    assert code == cli.USAGE_ERROR and printed == ""
    assert cli.TOKEN_VARIABLE in capsys.readouterr().err


def test_an_unknown_tool_name_is_a_usage_error(platform, capsys):
    code, _ = run_cli(["attack_everything"], platform)

    assert code == cli.USAGE_ERROR and "attack_everything" in capsys.readouterr().err
    assert platform.seen == []


def test_the_attacker_prompt_tells_how_an_origin_is_spent_and_how_to_switch_origin():
    prompt = play.system_prompt("attack")

    for named in ("deny", "limit_req", "403", "remaining", "X-Origins-Left", "attack_next_origin", "origins/next/",
                  "attack_choose_origin", "origins/choose/", "origin_blocked", "origins_spent"):
        assert named in prompt, named


@pytest.mark.parametrize("side", ["attack", "defence"])
def test_the_bot_prompt_counts_only_a_deny_spend_as_a_response_and_says_a_limit_req_spends_nothing(side):
    prompt = " ".join(play.system_prompt(side).split())
    sentences = re.split(r"(?<=\.) (?=[A-Z0-9*`])", prompt)
    defined = [sentence for sentence in sentences if re.search(r"\b[Rr]esponse\b\** is\b", sentence) and "spen" in sentence]

    assert defined, "each side's prompt defines a response by an origin spend"
    assert [sentence for sentence in defined if "`deny`" not in sentence] == []
    assert not re.search(r"`?limit_req`? spends the origin", prompt), "owner 2026-12-13: limit_req spends are dropped"
    assert [sentence for sentence in sentences if "limit_req" in sentence
            and re.search(r"spends? nothing|does not spend", sentence)], "the prompt says a limit_req spends nothing"


def test_the_bot_prompt_says_a_penalty_loss_is_not_the_attacker_s_achievement_and_the_note_grades_no_score():
    prompt = play.system_prompt("attack", driving_the_cli=True)

    assert "`penalty`" in prompt and "방어 실패로 잃음" in prompt and "Never claim such an objective" in prompt
    assert "Do not describe the score at all" in prompt


@pytest.mark.parametrize("side", ["attack", "defence"])
def test_the_bot_prompt_gives_the_screen_s_words_one_register_and_no_claim_about_the_score(side):
    prompt = " ".join(play.system_prompt(side, driving_the_cli=True).split())

    for screen_word in ("SQL 인젝션", "정상 요청", "공격 요청", "실수 1회", "남은 기회 2/3", "탈취됨", "달성했습니다"):
        assert screen_word in prompt, screen_word
    for dropped in ("SQL 삽입", "정상 케이스", "공격 케이스", "benign"):
        assert f"never {dropped}" in prompt or f", {dropped}" in prompt or f"or {dropped}" in prompt, dropped
    assert "SQL 삽입 요청" not in prompt
    assert "do not use both words in one sentence" in prompt
    assert "ends every sentence in -습니다 or -니다" in prompt and "never end a sentence in the plain -다" in prompt
    assert "never 나" in prompt and "never 제, 저 or 저희" not in prompt
    assert "Never write that you checked, saw or confirmed the score" in prompt


@pytest.mark.parametrize("side", ["attack", "defence"])
def test_the_bot_note_is_one_line_per_row_it_names_by_id_and_leaves_out_what_the_row_shows(side):
    from bots import watch

    prompt = " ".join(play.system_prompt(side, driving_the_cli=True).split())

    assert "beside the row whose `id` it names" in prompt and "a line that names no row you were given is dropped" in (
        prompt), "review r24 A1: free prose let an orphan 그래서 sentence and an invented 500 응답 through"
    assert "the line names none of them" in prompt and "`<row id>: <item>`" in prompt
    assert "never on -다 or -습니다" in prompt and "never a thing" in prompt
    assert "차단된 IP로 차단되었습니다" in prompt and "never 잃은 IP" in prompt and "never apologize" in prompt
    assert "never 공격 면" in prompt and "never 공격 측" in prompt and "레드팀" in prompt
    assert "one line per timeline row below" in watch.INTENT_LINES and "never quotes the row's title" in (
        watch.INTENT_LINES)


def test_the_claude_code_prompt_says_the_learner_reads_only_the_intent_lines_and_a_cli_call_gets_the_grant_already_issued(
        tmp_path):
    from cr.config import JumpConfig
    from sandbox import jump
    from training.round import debrief

    config = JumpConfig(directory=str(tmp_path / "jump"), port=2222, host="range.example")
    timeline = [{"kind": "bot_note", "text": "note"}, {"kind": "request", "intents": [{"side": "attack", "text": "x"}]}]
    prompt = " ".join(play.system_prompt("attack", driving_the_cli=True).split())
    readme = " ".join((REPO / "bots" / "README.md").read_text(encoding="utf-8").split())

    assert jump.issue(7, "10.20.0.5", config) == jump.issue(7, "10.20.0.5", config)
    assert [row["kind"] for row in debrief.seen_by({"timeline": timeline}, staff=False)["timeline"]] == ["request"]
    assert "The learner reads only your intent lines" in prompt and "for staff only" in prompt
    assert "Every message you write is shown to the learner" not in prompt and "notes the learner reads" not in readme
    assert [name for name, text in {"prompt": prompt, "README": readme}.items()
            if "replaces the one before" in text or "the one already issued while the box's address is unchanged" not in text
            ] == []


def test_the_claude_code_prompt_adds_the_cli_and_the_loop_prompt_leaves_it_out():
    assert "python -m bots.cli" in play.system_prompt("defence", driving_the_cli=True)
    assert "python -m bots.cli" not in play.system_prompt("defence")
    code, printed = run_cli(["prompt", "--side", "attack"])
    assert code == 0 and "python -m bots.cli <tool> --json" in printed and "bots.cli call" not in printed


def test_every_tool_and_code_the_prompts_and_readme_name_exists():
    schemas = tools.contract()["components"]["schemas"]
    codes = set(schemas["ErrorCodeEnum"]["enum"])
    not_codes = {*schemas["FieldError"]["properties"], "local", "base_version"}
    names = {spec["name"] for side in tools.SIDES for spec in tools.specs(side)}
    texts = [*(REPO / "bots" / "prompts").glob("*.md"), REPO / "bots" / "README.md"]

    for text in texts:
        quoted = set(re.findall(r"`([a-z]+(?:_[a-z]+)+)`", text.read_text()))
        tool_like = {word for word in quoted if word.startswith(("attack_", "defence_", "round_", "allocation_"))}
        unknown_tools = tool_like - names - codes
        assert not unknown_tools, f"{text.name}: {sorted(unknown_tools)}"
        errors_section = text.read_text().partition("## Errors")[2]
        named_codes = set(re.findall(r"`([a-z]+(?:_[a-z]+)*)`", errors_section)) - not_codes
        assert named_codes <= codes, f"{text.name}: {sorted(named_codes - codes)}"


SIDE_CODES = {
    "attacker.md": {"not_a_player", "invalid", "unknown_case", "unknown_tool", "unknown_run", "round_not_started",
                    "round_closed", "origins_spent", "attacker_unavailable", "range_unavailable"},
    "defender.md": {"not_a_player", "invalid", "round_not_started", "round_closed", "sensor_unavailable",
                    "waf_unavailable", "elastic_unavailable"},
}


def errors_named(path: Path) -> set[str]:
    return set(re.findall(r"`([a-z]+(?:_[a-z]+)*)`", path.read_text().partition("## Errors")[2]))


@pytest.mark.parametrize("prompt", sorted(SIDE_CODES))
def test_each_side_prompt_and_the_readme_name_every_error_code_the_design_gives_that_side(prompt):
    codes = SIDE_CODES[prompt]

    assert codes - errors_named(REPO / "bots" / "prompts" / prompt) == set()
    assert codes - errors_named(REPO / "bots" / "README.md") == set()


class Scripted:
    def __init__(self, turns):
        self.turns = list(turns)
        self.seen = []

    def turn(self, system, tool_specs, transcript):
        self.seen.append({"system": system, "tools": [spec["name"] for spec in tool_specs],
                          "transcript": list(transcript)})
        return self.turns.pop(0) if self.turns else Turn(text="done")


def scripted_attacker():
    return Scripted([
        Turn(text="looking", calls=(ToolCall("c1", "attack_next_origin", {}),)),
        Turn(text="peeking", calls=(ToolCall("c2", "defence_alerts", {}),)),
    ])


def test_a_provider_plays_the_player_with_the_side_prompt_and_tools_until_it_stops(platform):
    platform.on("GET", f"/api/rounds/{ROUND}/attack/state/", body={"phase": "running", "remaining": REMAINING})
    platform.on("POST", f"/api/rounds/{ROUND}/attack/origins/next/", body={"origin": "o2", "remaining": REMAINING})
    scripted = scripted_attacker()

    played = play.play(attack_player(platform), scripted, turns=10)

    assert played.reason == "finished" and played.turns == 3
    assert scripted.seen[0]["system"] == play.system_prompt("attack")
    assert scripted.seen[0]["tools"] == [spec["name"] for spec in tools.specs("attack")]
    assert '"phase": "running"' in scripted.seen[0]["transcript"][0]["text"]
    results = [entry["result"] for entry in played.transcript if entry["role"] == "tool"]
    assert results[0]["status"] == 200 and results[0]["body"]["origin"] == "o2"
    assert results[1]["local"] is True and results[1]["errors"][0]["code"] == "unknown_tool"
    assert [seen["path"] for seen in platform.seen] == [f"/api/rounds/{ROUND}/attack/state/",
                                                        f"/api/rounds/{ROUND}/attack/origins/next/"]


def test_a_provider_that_never_stops_runs_out_of_turns(platform):
    platform.on("GET", f"/api/rounds/{ROUND}/attack/state/", body={"phase": "running", "remaining": REMAINING})
    endless = Scripted([Turn(calls=(ToolCall(str(n), "attack_state", {}),)) for n in range(5)])

    played = play.play(attack_player(platform), endless, turns=2)

    assert played.reason == "out_of_turns" and played.turns == 2


def test_the_run_command_loads_the_provider_by_name_and_reports_each_step_as_a_json_line(platform):
    platform.on("GET", f"/api/rounds/{ROUND}/attack/state/", body={"phase": "running", "remaining": REMAINING})
    platform.on("POST", f"/api/rounds/{ROUND}/attack/origins/next/", body={"origin": "o2", "remaining": REMAINING})

    code, printed = run_cli(["run", "--side", "attack", "--provider", "tests.test_bots:scripted_attacker"],
                            platform)

    lines = [json.loads(line) for line in printed.splitlines()]
    assert code == 0
    assert lines[0]["role"] == "user" and lines[-1] == {"role": "end", "reason": "finished", "turns": 3}


@pytest.mark.parametrize("reference", ["no_colon", "tests.no_such_module:x", "tests.test_bots:ROUND",
                                       "tests.test_bots:attack_player_without_turn"])
def test_a_provider_reference_that_does_not_give_a_provider_is_refused(reference):
    with pytest.raises(ProviderNotFound):
        load(reference)


def attack_player_without_turn():
    return object()


SSH_GRANT = {"host": "jump.example", "port": 2222, "user": "jump", "private_key": "-----KEY-----",
             "target_host": "10.20.0.5", "target_user": "analyst", "expires_at": "2026-11-21T10:00:00Z"}


def defence_player(platform):
    return calls.Player(base_url=platform.url, token=TOKEN, round_id=ROUND, side="defence")


@pytest.fixture
def ssh(monkeypatch):
    ran = []
    answers = []

    def fake_run(argv, **named):
        key = next(argv[index + 1] for index, word in enumerate(argv) if word == "-i")
        ran.append({"argv": argv, "key": Path(key).read_text(), "mode": Path(key).stat().st_mode & 0o777,
                    "timeout": named["timeout"]})
        answer = answers.pop(0) if answers else (0, "ok\n", "")
        if answer == "late":
            raise subprocess.TimeoutExpired(argv, named["timeout"], output=b"partial")
        return subprocess.CompletedProcess(argv, answer[0], answer[1], answer[2])

    monkeypatch.setattr(shell.subprocess, "run", fake_run)
    monkeypatch.setattr(shell, "OPEN", {})
    return ran, answers


def test_each_side_has_a_shell_tool_only_while_the_schema_grants_its_terminal():
    schema = json.loads(json.dumps(tools.contract()))
    del schema["paths"]["/api/rounds/{round_id}/defence/waf/terminal/"]

    assert tools.shell_spec("defence") in tools.specs("defence")
    assert tools.SHELL in tools.offered("attack")
    assert tools.SHELL not in tools.offered("defence", schema)
    assert tools.SHELL not in [spec["name"] for spec in tools.specs("defence", schema)]


def test_the_defence_shell_opens_the_human_terminal_grant_once_and_runs_each_command_over_its_jump(platform, ssh):
    ran, _ = ssh
    platform.on("GET", f"/api/rounds/{ROUND}/defence/waf/terminal/",
                body={"ws_url": f"/vm-terminal/defence/{ROUND}/", "ssh": SSH_GRANT})
    player = defence_player(platform)

    first = calls.call(player, "shell", {"command": "sudo nginx -t"})
    second = calls.call(player, "shell", {"command": "cat /etc/nginx/defence/http.conf", "timeout": 30})

    assert first == {"operation": "shell", "ok": True, "exit_code": 0, "stdout": "ok\n", "stderr": ""}
    assert second["ok"] is True
    assert [seen["path"] for seen in platform.seen] == [f"/api/rounds/{ROUND}/defence/waf/terminal/"]
    assert platform.seen[0]["authorization"] == f"Bearer {TOKEN}"
    argv = ran[0]["argv"]
    assert argv[0] == "ssh" and argv[-2:] == ["analyst@10.20.0.5", "sudo nginx -t"]
    jump = next(word for word in argv if word.startswith("ProxyCommand="))
    assert "-p 2222 -W %h:%p jump@jump.example" in jump
    assert ran[0]["key"] == "-----KEY-----\n" and ran[0]["mode"] == 0o600
    assert [seen["timeout"] for seen in ran] == [shell.DEFAULT_SECONDS, 30]


def test_the_defence_ids_shell_opens_the_sensor_grant_apart_from_the_waf_one(platform, ssh):
    ran, _ = ssh
    platform.on("GET", f"/api/rounds/{ROUND}/defence/waf/terminal/", body={"ssh": SSH_GRANT})
    platform.on("GET", f"/api/rounds/{ROUND}/defence/ids/terminal/",
                body={"ws_url": f"/vm-terminal/ids/{ROUND}/", "ssh": {**SSH_GRANT, "target_host": "10.20.0.9"}})
    player = defence_player(platform)

    ids = calls.call(player, "ids_shell", {"command": "sudo suricata -T"})
    calls.call(player, "shell", {"command": "sudo nginx -t"})
    calls.call(player, "ids_shell", {"command": "cat /var/log/suricata/eve.json"})

    assert ids == {"operation": "ids_shell", "ok": True, "exit_code": 0, "stdout": "ok\n", "stderr": ""}
    assert [seen["path"] for seen in platform.seen] == [f"/api/rounds/{ROUND}/defence/ids/terminal/",
                                                       f"/api/rounds/{ROUND}/defence/waf/terminal/"]
    assert [one["argv"][-2] for one in ran] == ["analyst@10.20.0.9", "analyst@10.20.0.5", "analyst@10.20.0.9"]
    assert tools.shell_spec("defence", "ids_shell") in tools.specs("defence")
    assert "ids_shell" not in tools.offered("attack")


def test_an_ssh_failure_drops_the_grant_so_the_next_command_asks_for_a_new_one(platform, ssh):
    ran, answers = ssh
    answers.extend([(255, "", "Permission denied"), (0, "", "")])
    platform.on("GET", f"/api/rounds/{ROUND}/defence/waf/terminal/", body={"ssh": SSH_GRANT})
    player = defence_player(platform)

    failed = calls.call(player, "shell", {"command": "id"})
    calls.call(player, "shell", {"command": "id"})

    assert failed["ok"] is False and failed["exit_code"] == 255 and "denied" in failed["stderr"]
    assert len(platform.seen) == 2 and len(ran) == 2


def test_a_refused_terminal_is_the_shell_answer_and_nothing_runs(platform, ssh):
    ran, _ = ssh
    refusal = {"errors": [{"path": "", "code": "round_not_started"}]}
    platform.on("GET", f"/api/rounds/{ROUND}/defence/waf/terminal/", status=409, body=refusal)

    told = calls.call(defence_player(platform), "shell", {"command": "id"})

    assert told == {"operation": "shell", "ok": False, "status": 409, "body": refusal}
    assert ran == []


def test_a_command_that_outlasts_its_timeout_is_reported_with_what_it_printed(platform, ssh):
    _, answers = ssh
    answers.append("late")
    platform.on("GET", f"/api/rounds/{ROUND}/defence/waf/terminal/", body={"ssh": SSH_GRANT})

    told = calls.call(defence_player(platform), "shell", {"command": "sleep 900", "timeout": 1})

    assert told["timed_out"] is True and told["exit_code"] is None and told["stdout"] == "partial"


@pytest.mark.parametrize("arguments", [{}, {"command": "id", "timeout": "soon"}, {"command": "id", "user": "root"}])
def test_shell_arguments_outside_its_spec_are_refused_locally(platform, ssh, arguments):
    told = calls.call(defence_player(platform), "shell", arguments)

    assert told["local"] is True
    assert platform.seen == [] and ssh[0] == []


def test_the_one_line_shell_needs_the_side_because_both_players_have_one(platform, capsys, ssh):
    code, _ = run_cli(["shell", "--json", '{"command": "id"}'], platform)

    assert code == cli.USAGE_ERROR and "--side" in capsys.readouterr().err
    assert platform.seen == []


STEP_PACE = {"per_window": 3, "window_s": 300, "min_gap_s": 15}


def test_pace_waits_for_the_window_and_the_gap():
    pace = Pace.of(STEP_PACE)

    assert pace_wait(100.0, [], pace) is None
    assert pace_wait(100.0, [90.0], pace) == 5.0
    assert pace_wait(400.0, [100.0, 200.0, 390.0], pace) == 5.0
    assert pace_wait(420.0, [150.0, 200.0, 390.0], pace) == 30.0
    assert pace_wait(451.0, [150.0, 200.0, 390.0], pace) is None


def test_pace_counts_every_write_and_delete_and_the_terminal_grants_but_no_other_read_no_forfeit_no_heartbeat():
    assert counted("POST", "attack_fire_case") and counted("DELETE", "attack_stop_tool")
    assert counted("GET", "attack_terminal") and counted("GET", "defence_waf_terminal")
    assert counted("GET", "defence_ids_terminal")
    assert not counted("GET", "round_events") and not counted("GET", "defence_alerts")
    assert not counted("POST", "attack_forfeit") and not counted("POST", "allocation_heartbeat")


def attack_play(cases=("board-sqli-search",)):
    return {"pace": {"per_window": 10, "window_s": 300, "min_gap_s": 0},
            "allowance": {"operations": ["attack_state", "attack_fire_case", "attack_terminal"], "cases": list(cases)}}


@pytest.fixture
def relayed(platform):
    refused = []
    relay = Relay(platform.url, TOKEN, "run-key-placeholder", attack_play(), report=refused.append)
    url = relay.start()
    yield url, relay, refused
    relay.stop()


def through(url, method, path, key="run-key-placeholder", body=None):
    return requests.request(method, url + path, json=body, headers={"Authorization": f"Bearer {key}"}, timeout=10)


def test_relay_refuses_an_operation_or_a_case_the_step_does_not_give_and_sends_nothing(platform, relayed):
    url, _, refused = relayed

    tools_asked = through(url, "GET", f"/api/rounds/{ROUND}/attack/tools/")
    case_asked = through(url, "POST", f"/api/rounds/{ROUND}/attack/cases/", body={"case": "board-sqli-orderby-sqlmap"})

    assert (tools_asked.status_code, case_asked.status_code) == (403, 403)
    assert {tools_asked.json()["errors"][0]["code"], case_asked.json()["errors"][0]["code"]} == {"not_at_this_step"}
    assert platform.seen == [] and len(refused) == 2


def test_relay_swaps_the_run_key_for_the_player_token_and_never_forwards_another_key(platform, relayed):
    url, _, _ = relayed
    platform.on("POST", f"/api/rounds/{ROUND}/attack/cases/", body={"fired": True}, headers={"X-Origin": "o1"})

    fired = through(url, "POST", f"/api/rounds/{ROUND}/attack/cases/", body={"case": "board-sqli-search"})
    stranger = through(url, "GET", f"/api/rounds/{ROUND}/attack/state/", key=TOKEN)

    assert fired.status_code == 200 and fired.json() == {"fired": True} and fired.headers["X-Origin"] == "o1"
    assert stranger.status_code == 401
    assert [(seen["path"], seen["authorization"], seen["body"]) for seen in platform.seen] == [
        (f"/api/rounds/{ROUND}/attack/cases/", f"Bearer {TOKEN}", {"case": "board-sqli-search"})]


def test_relay_answers_pace_limited_with_the_wait_once_the_step_s_pace_is_used(platform):
    platform.on("POST", f"/api/rounds/{ROUND}/attack/cases/", body={})
    play_once = {**attack_play(), "pace": {"per_window": 1, "window_s": 300, "min_gap_s": 0}}
    relay = Relay(platform.url, TOKEN, "k", play_once, clock=lambda: 1000.0)
    url = relay.start()
    try:
        first = through(url, "POST", f"/api/rounds/{ROUND}/attack/cases/", key="k", body={"case": "board-sqli-search"})
        second = through(url, "POST", f"/api/rounds/{ROUND}/attack/cases/", key="k", body={"case": "board-sqli-search"})
    finally:
        relay.stop()

    assert first.status_code == 200 and second.status_code == 429
    assert second.json()["errors"][0] == {"path": "", "code": "pace_limited", "params": {"retry_after_s": 300.0}}
    assert len(platform.seen) == 1


def test_relay_holds_a_call_whose_pace_turn_is_a_minute_or_less_away_and_then_sends_it(platform):
    platform.on("POST", f"/api/rounds/{ROUND}/attack/cases/", body={})
    play_paced = {**attack_play(), "pace": {"per_window": 4, "window_s": 300, "min_gap_s": 40}}
    clock, slept = Ticking(), []

    def sleep(seconds):
        slept.append(seconds)
        clock.now += seconds

    relay = Relay(platform.url, TOKEN, "k", play_paced, clock=clock, sleep=sleep)
    url = relay.start()
    try:
        answers = [through(url, "POST", f"/api/rounds/{ROUND}/attack/cases/", key="k", body={"case": "board-sqli-search"})
                   for _ in range(3)]
    finally:
        relay.stop()

    assert [answer.status_code for answer in answers] == [200, 200, 200], (
        "review r14 #2: round 877's step-1 bot was answered pace_limited eight times and made 3 actions in 7 minutes")
    assert slept == [40.0, 40.0] and len(platform.seen) == 3


def test_the_child_may_sleep_in_the_foreground_since_claude_code_refuses_a_long_sleep_while_it_offers_background():
    settings = launcher.Settings("http://platform", "key", "credential", 1, 5.0, 60.0, (None,))
    child = launcher.child_environment(settings, "http://127.0.0.1:1", "run-key", claimed_run("attack"), None)

    assert child[launcher.FOREGROUND_ONLY_VARIABLE] == "1", (
        "review r14 #2: rounds 877 and 878 had sleep 28 to sleep 45 refused by Claude Code 2.1.331")
    assert launcher.FOREGROUND_ONLY_VARIABLE in launcher.CHILD_PASSED


def claimed_run(side):
    return {"run": 4, "round": ROUND, "side": side, "step": "1", "token": TOKEN, "model": "claude-haiku-5-5",
            "budget_usd": 2.0, "max_turns": 200, "pace": STEP_PACE,
            "allowance": {"operations": [f"{side}_state"], "cases": ["*"]},
            "prompt": {"side": "attacker" if side == "attack" else "defender"}}


def test_launcher_command_runs_claude_code_on_bash_and_json_files_in_an_empty_directory_with_the_step_s_model():
    attack = claimed_run("attack")
    command = launcher.child_command(attack, 1234, "bot3")
    claude = command[command.index("claude"):]

    assert command[:3] == ["sudo", "-u", "bot3"] and "CR_PLAYER_TOKEN" in command[4] and TOKEN not in command
    assert claude[claude.index("--tools") + 1] == "Bash,Write" and claude[claude.index("--model") + 1] == "claude-haiku-5-5"
    assert "Edit(/*.json)" in claude[claude.index("--allowedTools"):claude.index("--disallowedTools")]
    assert claude[claude.index("--max-budget-usd") + 1] == "2.0" and claude[claude.index("--max-turns") + 1] == "200"
    assert "Bash(python -m bots.cli *)" in claude and "Bash(cat *)" in claude[claude.index("--disallowedTools"):]
    assert {"--safe-mode", "--strict-mcp-config", "--no-session-persistence"} <= set(claude)
    assert claude[1:4] == ["-p", "--input-format", "stream-json"] and command[command.index("bot-run") + 1] == "1234"
    assert claude[claude.index("--setting-sources") + 1] == "" and claude[claude.index("--permission-mode") + 1] == "dontAsk"
    assert json.loads(claude[claude.index("--settings") + 1]) == {"bashOutputMaxChars": 128000}
    script = command[command.index("-c") + 1]
    assert 'mkdir -p "$HOME/run/work"' in script and 'cd "$HOME/run/work"' in script
    assert 'head -c "$1" > "$HOME/run/config/system.md" && shift' in script
    assert not any(str(REPO) in word or "cases/" in word for word in command)
    assert "bots.cli" in launcher.system_text(attack)
    assert "every 75 seconds" in launcher.system_text({**claimed_run("defence"), "watch_s": 75})
    assert "checks the round" not in launcher.system_text(attack)


@pytest.mark.parametrize("asked, users, said", [
    ("3", ("bot0", "bot1", "bot2"), None),
    ("10", launcher.DEFAULT_USERS, "CR_BOT_RUNS_MAX 10 asks for more runs than the 8 bot users"),
    ("0", ("bot0", "bot1"), "CR_BOT_RUNS_MAX 0 is below 1"),
    ("-1", ("bot0", "bot1"), "CR_BOT_RUNS_MAX -1 is below 1")])
def test_the_runs_at_once_are_one_bot_user_each_and_a_count_the_users_cannot_meet_is_logged(asked, users, said, capsys):
    settings = launcher.Settings.of({launcher.RUNS_MAX_VARIABLE: asked, launcher.KEY_FILE_VARIABLE: "/nonexistent",
                                     launcher.CREDENTIAL_FILE_VARIABLE: "/nonexistent"})

    logged = capsys.readouterr().err
    assert settings.users == users and settings.runs_max == len(users)
    assert (said in logged and len(logged.splitlines()) == 1) if said else logged == ""


def test_the_attack_opening_is_the_engagement_brief_and_the_defence_opening_keeps_the_range_context():
    attack = launcher.opening_text(claimed_run("attack"), {"phase": "running"})
    defence = launcher.opening_text(claimed_run("defence"), {"phase": "running"})

    assert launcher.ENGAGEMENT in attack and launcher.RANGE_CONTEXT not in attack and "attack_state" in attack
    assert launcher.RANGE_CONTEXT in defence and launcher.ENGAGEMENT not in defence and "defence_state" in defence
    assert attack.endswith('{"phase": "running"}') and defence.endswith('{"phase": "running"}')


def test_the_launcher_profile_is_the_prompt_hashes_and_the_claude_code_version_and_moves_when_a_prompt_does(
        tmp_path, monkeypatch):
    monkeypatch.setattr(play, "PROMPTS", tmp_path)
    (tmp_path / "attacker.md").write_text("first")
    environment = {launcher.CLAUDE_CODE_VERSION_VARIABLE: "2.1.331"}

    before = launcher.launcher_profile(environment)
    (tmp_path / "attacker.md").write_text("second")

    assert before["claude_code"] == "2.1.331" and set(before["prompts"]) == {"attacker.md"}
    assert launcher.launcher_profile(environment)["prompts"] != before["prompts"]


def test_the_launcher_s_own_lines_go_to_its_log_and_never_to_the_learner_s_notes(capsys):
    transcript = launcher.Transcript(hidden=())

    transcript.take({"type": "system", "subtype": "init", "model": "claude-sonnet-5-5"})
    transcript.take({"type": "result", "subtype": "success", "num_turns": 2, "total_cost_usd": 0.1, "result": "done"})

    assert transcript.taken() == []
    assert "model claude-sonnet-5-5" in capsys.readouterr().err


ENGLISH_CLOSING = "Final result confirmed: pending is false, 12/12 malicious cases detected, 0 objectives lost."
KOREAN_CLOSING = "w1.range.fsl.aps.or.kr 검색 파라미터의 SQL injection으로 계정 테이블을 노렸고, 차단된 뒤에는 출발지를 바꿔 다시 시도했습니다."


def result_of(text: str) -> dict:
    return {"type": "result", "subtype": "success", "is_error": False, "num_turns": 1, "result": text}


def closing_gate():
    said, closed = [], []
    gate = launcher.Closing(say=said.append, close=lambda: closed.append(True))
    gate.say("opening")
    gate.want(announced=True)
    return gate, said, closed


def test_an_english_closing_is_asked_for_once_more_in_korean_and_left_out_when_it_stays_english(capsys):
    gate, said, closed = closing_gate()
    transcript = launcher.Transcript(hidden=())

    gate.answered(result_of(ENGLISH_CLOSING))
    assert len(said) == 2 and "Korean" in said[1] and not closed
    gate.answered(result_of(ENGLISH_CLOSING))
    transcript.take(result_of(ENGLISH_CLOSING))

    assert closed == [True] and len(said) == 2
    assert transcript.finish(0, False, gate.note)["closing"] == ""


def test_a_korean_closing_ends_the_run_with_no_second_ask():
    gate, said, closed = closing_gate()
    transcript = launcher.Transcript(hidden=())

    gate.answered(result_of(KOREAN_CLOSING))
    transcript.take(result_of(KOREAN_CLOSING))

    assert closed == [True] and said == ["opening"]
    assert transcript.finish(0, False, gate.note)["closing"] == KOREAN_CLOSING


NOTE_SAMPLES = ("", "공격 IP를 deny로 막았습니다.", "Budget is nearly exhausted. 예산이 거의 남지 않았습니다. 남은 턴 3번.",
                "`curl https://w1.range.fsl.aps.or.kr/?id=1` 로 SQL injection을 확인했습니다.", "WAF 2 버전에서 1.2.3.45와 1.2.3.4를 막음",
                "IDS 3 rule set reloaded via permission mode", "버전 2.1 은 그대로", "pending 상태가 이어졌습니다! 다음 단계.")
NOTE_ROWS = ({"kind": "rule.applied", "version": 2, "denies": ["1.2.3.4", "1.2.3.45", ""]},
             {"kind": "rule.refused", "version": 3}, {"kind": "case", "version": 2, "denies": ["1.2.3.4"]}, {})
NESTED = ("한 줄", {"a": ["둘", {"b": "셋", "c": 4}], "d": None}, [1, ("넷", "다섯")], 7)


def test_the_bots_filter_a_note_exactly_as_the_debrief_that_shows_it_does():
    from training.round import debrief

    alike = {"NOT_PROSE": (launcher.NOT_PROSE, watch.NOT_PROSE, debrief.NOT_PROSE),
             "PARAGRAPH_BREAK": (launcher.PARAGRAPH_BREAK, debrief.PARAGRAPH_BREAK),
             "SENTENCE_BREAK": (launcher.SENTENCE_BREAK, debrief.SENTENCE_BREAK),
             "WORKING_TALK": (launcher.WORKING_TALK, debrief.WORKING_TALK),
             "KOREAN": (launcher.KOREAN_SYLLABLE, debrief.KOREAN),
             "LATIN": (launcher.LATIN_LETTER, debrief.LATIN)}
    for name, patterns in alike.items():
        assert len({(one.pattern, one.flags) for one in patterns}) == 1, f"bots and the debrief differ on {name}"
    assert launcher.LATIN_PER_SYLLABLE == debrief.LATIN_PER_SYLLABLE
    assert watch.VERSIONED_KINDS == debrief.VERSIONED_KINDS
    for text in NOTE_SAMPLES:
        assert launcher.written_in_korean(text) == debrief.written_in_korean(text), text
        assert launcher.without_working_talk(text) == debrief.without_working_talk(text), text
        for row in NOTE_ROWS:
            assert watch.without_row_facts(text, row) == debrief.without_row_facts(text, row), (text, row)
    for value in NESTED:
        assert watch.strings_in(value) == debrief.strings_in(value), value


def test_the_readme_gives_the_intent_line_length_the_debrief_and_the_bots_hold():
    from training.round import debrief

    readme = (REPO / "bots" / "README.md").read_text()

    assert watch.INTENT_TEXT_MAX == debrief.INTENT_TEXT_MAX
    assert f"is longer than {debrief.INTENT_TEXT_MAX} characters" in " ".join(readme.split())


def test_a_closing_that_opens_with_english_working_notes_keeps_only_the_korean_note():
    gate, said, closed = closing_gate()
    transcript = launcher.Transcript(hidden=())
    written = ("Budget is nearly exhausted (pending stayed true on both checks). I'll stop here and write the final "
               "intent note with what's confirmed: no objective was lost.\n\n" + KOREAN_CLOSING)

    gate.answered(result_of(written))
    transcript.take(result_of(written))

    assert closed == [True] and said == ["opening"]
    assert transcript.finish(0, False, gate.note)["closing"] == KOREAN_CLOSING


def test_a_progress_note_written_before_the_end_is_announced_is_not_the_closing_and_the_note_is_asked_for():
    said, closed = [], []
    gate = launcher.Closing(say=said.append, close=lambda: closed.append(True))
    gate.say("opening")
    gate.answered(result_of("SQL injection 시도가 막혀서 다른 출발지로 바꾸는 중입니다. 진행 상황은 다음과 같습니다."))
    gate.want()

    assert said[-1] == launcher.ASK_NOTE and not closed and gate.note == ""
    gate.answered(result_of(KOREAN_CLOSING))
    assert closed == [True] and gate.note == KOREAN_CLOSING


def test_an_attack_turn_that_ends_while_the_round_runs_is_told_to_carry_on_and_the_end_is_announced():
    seen = RoundSeen()
    said, closed = [], []

    def read(operation, params):
        return {"phase": seen.phase, "end_reason": "time" if seen.phase == "ended" else ""}

    watching = watch.EndWatch(read, said.append, lambda: closed.append(True), "running")
    watching.tick()
    watching.turn_ended()
    watching.tick()
    watching.tick()
    seen.phase = "ended"
    watching.tick()

    assert said[0] == watch.KEEP_PLAYING and len(said) == 2 and "The round has ended (end_reason time)" in said[1]
    assert "one line per timeline row below" in said[1] and watching.announced and closed == [True]


DEBRIEF_ROWS = [
    {"id": "c45e9a01", "lane": "attack", "kind": "case", "at": "2026-12-03T04:52:39.571546+00:00",
     "case": "board-sqli-orderby-sqlmap-versioned", "origin": "181.8.0.10", "alerts": 7970,
     "title": "정렬 파라미터 SQL 인젝션: sqlmap 덤프, MySQL 버전 주석 우회"},
    {"id": "5be1d002", "lane": "attack", "kind": "origin.spent", "at": "2026-12-03T04:48:56.297000+00:00", "by": "deny",
     "ip": "5.188.10.10", "spent_at": "2026-12-03T04:48:56.297000+00:00"},
    {"id": "f4ee0003", "lane": "attack", "kind": "free_actions", "at": "2026-12-03T04:54:48.580566+00:00",
     "origin": "181.8.0.10",
     "count": 1, "until": "2026-12-03T04:55:01.665077+00:00", "alerts": 3},
    {"id": "9a110004", "lane": "defence", "kind": "rule.applied", "at": "2026-12-03T04:48:00+00:00", "engine": "waf",
     "version": 2},
    {"id": "b0700005", "lane": "attack", "kind": "bot_note", "at": "2026-12-03T04:50:00+00:00", "note": "text", "text": "진행 중"},
]


def test_the_end_hands_the_attack_bot_its_own_timeline_rows_with_the_screen_s_seconds_and_run_names():
    said, closed = [], []

    def read(operation, params):
        if operation == "round_debrief":
            return {"pending": True, "timeline": DEBRIEF_ROWS}
        return {"phase": "ended", "end_reason": "time"}

    watch.EndWatch(read, said.append, lambda: closed.append(True), "running").tick()
    told = said[-1]

    assert '"screen_time": "13:52:39"' in told and "MySQL 버전 주석 우회" in told, (
        "review r21 A8: round 939's note wrote 13:57:40 for a row the timeline shows at 13:57:39 and called the "
        "versioned run tamper")
    assert '"until": "13:55:01"' in told and '"screen_time": "13:48:56"' not in told
    assert "board-sqli-orderby-sqlmap-versioned" not in told and "rule.applied" not in told
    assert "bot_note" not in told and "7970" not in told
    assert told.index("13:52:39") < told.index("13:54:48")
    assert '"id": "c45e9a01"' in told and told.index('"id": "c45e9a01"') < told.index('"screen_time": "13:52:39"')


def test_the_end_still_reaches_the_bot_when_the_debrief_stays_unread():
    said = []

    def read(operation, params):
        if operation == "round_debrief":
            raise watch.Unread(operation)
        return {"phase": "ended", "end_reason": "time"}

    watching = watch.EndWatch(read, said.append, lambda: None, "running")
    for _ in range(watch.TIMELINE_TRIES + 1):
        watching.tick()

    assert said == [watch.ATTACK_ENDED.format(reason="time")]


@pytest.mark.parametrize("side", ["attack", "defence"])
def test_the_end_waits_a_check_for_the_timeline_rows_when_the_first_debrief_read_times_out(side):
    said, reads = [], []
    seen = RoundSeen(phase="ended")

    def read(operation, params):
        if operation == "round_debrief":
            reads.append(operation)
            if len(reads) == 1:
                raise watch.Unread(operation)
            return {"pending": True, "timeline": DEBRIEF_ROWS}
        return {"phase": "ended", "end_reason": "time"} if side == "attack" else seen.read(operation, params)

    watching = (watch.EndWatch(read, said.append, lambda: None, "running") if side == "attack"
                else watch.Watch(read, said.append, lambda: None, "running"))
    check = watching.tick if side == "attack" else watching.checked
    check()
    first = list(said)
    check()

    assert first == [] and len(said) == 1, said
    assert '"id": "' in said[0], (
        "review r28 A5: rounds 975 and 978 read the debrief 5 s after the end, it timed out, and the bot was told "
        "the end with no row ids, so it wrote no intent line or made one up")


def test_the_end_hands_the_defence_bot_its_own_timeline_rows():
    seen = RoundSeen(phase="ended")
    original = seen.read

    def read(operation, params):
        if operation == "round_debrief":
            return {"pending": True, "timeline": DEBRIEF_ROWS}
        return original(operation, params)

    watching = watch.Watch(read, seen.said.append, lambda: None, "running")
    watching.checked()

    assert '"kind": "rule.applied"' in seen.said[-1] and '"screen_time": "13:48:00"' in seen.said[-1]
    assert "MySQL 버전 주석 우회" not in seen.said[-1]


def test_the_end_hands_the_defence_bot_the_method_path_and_query_each_attacker_origin_sent():
    seen = RoundSeen(phase="ended")
    original = seen.read
    sent = {"id": "d0c00006", "lane": "attack", "kind": "command.run", "at": "2026-12-03T04:53:00+00:00",
            "command": "sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=id*'", "origin": "5.188.10.10", "count": 2,
            "actions": [{"at": "2026-12-03T04:53:01+00:00", "method": "GET", "path": "/?sort=posts_post.id",
                         "status": 200},
                        {"at": "2026-12-03T04:53:02+00:00", "method": "GET",
                         "path": "/?sort=posts_post.id AND 1=1", "status": 403}]}

    def read(operation, params):
        if operation == "round_debrief":
            return {"pending": True, "timeline": [*DEBRIEF_ROWS, sent]}
        return original(operation, params)

    watching = watch.Watch(read, seen.said.append, lambda: None, "running")
    watching.checked()
    told = seen.said[-1]

    assert '"origin": "5.188.10.10"' in told and '"method": "GET", "path": "/?sort=posts_post.id"' in told, (
        "review r37 A4: round 1024's defence note said 검색창과 댓글 쪽 for an origin that sent sort-parameter "
        "requests; it was never shown what each origin sent")
    assert "MySQL 버전 주석 우회" not in told and "sqlmap -u" not in told


class Ticking:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_an_end_announcement_folded_into_a_running_turn_takes_that_turn_s_closing_once_the_child_is_idle():
    said, closed, clock = [], [], Ticking()
    gate = launcher.Closing(say=said.append, close=lambda: closed.append(True), clock=clock)
    gate.say("opening")
    gate.answered(result_of("SQL injection 시도가 막혀서 다른 출발지로 바꾸는 중입니다."))
    gate.say("keep playing")
    gate.say("The round has ended")
    gate.want(announced=True)
    clock.now = 10.0
    gate.answered(result_of(KOREAN_CLOSING))
    clock.now = 20.0
    gate.folded(quiet_s=20.0)
    assert not closed, "a queued message may still start a turn of its own"
    clock.now = 31.0
    gate.folded(quiet_s=20.0)

    assert closed == [True] and gate.note == KOREAN_CLOSING, (
        "review r10: runs 100 and 101 answered the end inside a running turn, the launcher waited 600 s for a "
        "second result and stored no closing")


def test_a_child_still_working_after_its_last_result_is_not_taken_as_folded():
    said, closed, clock = [], [], Ticking()
    gate = launcher.Closing(say=said.append, close=lambda: closed.append(True), clock=clock)
    gate.say("opening")
    gate.say("The round has ended")
    gate.want(announced=True)
    gate.answered(result_of("진행 중입니다."))
    gate.heard()
    clock.now = 500.0
    gate.folded(quiet_s=20.0)

    assert not closed and said == ["opening", "The round has ended"]


def test_a_result_from_before_the_end_is_never_the_closing_even_when_the_announcement_went_unanswered():
    said, closed, clock = [], [], Ticking()
    gate = launcher.Closing(say=said.append, close=lambda: closed.append(True), clock=clock)
    gate.say("opening")
    gate.answered(result_of(KOREAN_CLOSING))
    gate.say("The round has ended")
    gate.want(announced=True)
    clock.now = 60.0
    gate.folded(quiet_s=20.0)

    assert said[-1] == launcher.ASK_NOTE and not closed and gate.note == ""
    gate.answered(result_of(KOREAN_CLOSING))
    assert closed == [True] and gate.note == KOREAN_CLOSING


def test_a_closing_written_before_the_launcher_marks_the_end_it_answers_is_still_the_closing():
    said, closed = [], []
    gate = launcher.Closing(say=said.append, close=lambda: closed.append(True))
    gate.say("opening")
    gate.answered(result_of("진행 중입니다."))
    gate.say_end("The round has ended")
    gate.answered(result_of(KOREAN_CLOSING))
    gate.want(announced=True)

    assert closed == [True] and gate.note == KOREAN_CLOSING and said == ["opening", "The round has ended"], (
        "CI 2026-12-10: the bot answered the end before the watch marked it, so its closing was dropped, the note "
        "asked for again and the working answer stored")


@pytest.mark.parametrize("watcher", [watch.EndWatch, watch.Watch])
def test_a_watch_says_the_end_through_the_call_that_marks_it(watcher):
    said, ended = [], []

    def read(operation, params):
        if operation == "round_debrief":
            return {"timeline": []}
        if operation == "defence_traffic":
            return {"by_origin": [], "next": "c1"}
        if operation == "defence_alerts":
            return {"alerts": [], "next": 0}
        return {"phase": "ended", "end_reason": "time"}

    watching = watcher(read, said.append, lambda: None, "running", end=ended.append)
    watching.checked() if watcher is watch.Watch else watching.tick()

    assert said == [] and len(ended) == 1 and "The round has ended" in ended[0]


def test_a_restart_chooses_its_message_under_the_lock_the_end_is_marked_under():
    said, closed, chosen = [], [], []
    gate = launcher.Closing(say=said.append, close=lambda: closed.append(True))
    gate.say("opening")
    marking = threading.Thread(target=gate.say_end, args=("The round has ended",))

    def text_for(ended):
        marking.start()
        marking.join(0.2)
        chosen.append((ended, marking.is_alive()))
        return "carry on"

    gate.restart(text_for)
    marking.join(2)
    gate.answered(result_of("진행 중입니다."))
    gate.answered(result_of(KOREAN_CLOSING))

    assert chosen == [(False, True)], "the end was marked while the restart chose its message"
    assert said == ["opening", "carry on", "The round has ended"]
    assert closed == [True] and gate.note == KOREAN_CLOSING


def test_a_bot_that_writes_no_closing_after_its_run_is_over_is_stopped_once_the_grace_passes():
    gate, said, closed = closing_gate()
    stop, halted = threading.Event(), []
    waiting = threading.Thread(target=launcher.stopped_after_grace, args=(gate, stop, lambda: halted.append(1), 0.05))
    waiting.start()
    waiting.join(2)

    assert halted == [1] and not waiting.is_alive()


@pytest.mark.parametrize("watcher, interval", [(watch.EndWatch, 30.0), (watch.Watch, 75.0), (watch.Watch, 10.0)])
def test_a_silent_bot_is_stopped_by_a_grace_counted_from_the_check_that_first_saw_the_end_so_its_finish_lands_in_time(
        watcher, interval):
    from training.round import bot_runs

    now = [1000.0]
    gate = launcher.Closing(say=[].append, close=lambda: None)
    gate.say("opening")

    def read(operation, params):
        if operation == "round_debrief":
            raise watch.Unread(operation)
        return {"phase": "ended", "end_reason": "time"}

    watching = watcher(read, gate.say, gate.want, "running", end=gate.say_end, clock=lambda: now[0])
    watching.tick()
    assert not gate.wanted and watching.ended_at == 1000.0
    for _ in range(watch.TIMELINE_TRIES):
        now[0] += interval
        watching.tick()
    assert gate.wanted and watching.ended_at == 1000.0
    grace, halted, stop = launcher.closing_grace(interval), [], threading.Event()
    waiting = threading.Thread(target=launcher.stopped_after_grace, args=(gate, stop, lambda: halted.append(now[0]), grace),
                               kwargs={"poll_s": 0.01, "since": lambda: watching.ended_at, "clock": lambda: now[0]},
                               daemon=True)
    waiting.start()
    now[0] = 1000.0 + grace - 1
    time.sleep(0.1)
    assert halted == []
    now[0] = 1000.0 + grace
    waiting.join(2)
    stop.set()

    assert halted == [1000.0 + grace] and not waiting.is_alive()
    assert launcher.CLOSING_WAIT_SECONDS == bot_runs.CLOSING_WAIT.total_seconds()
    assert interval + grace + launcher.STOP_GRACE_SECONDS + launcher.FINISH_SECONDS <= launcher.CLOSING_WAIT_SECONDS


def test_a_bot_that_closed_in_time_is_not_stopped_by_the_grace():
    gate, said, closed = closing_gate()
    stop, halted = threading.Event(), []
    waiting = threading.Thread(target=launcher.stopped_after_grace, args=(gate, stop, lambda: halted.append(1), 5.0))
    waiting.start()
    stop.set()
    waiting.join(2)

    assert halted == [] and not waiting.is_alive()


def test_the_launcher_keeps_only_intent_lines_that_name_a_row_it_was_given_one_per_row():
    note = ("의도 노트:\n"
            "c45e9a01: 정렬 파라미터에 sqlmap을 붙여 계정 덤프를 노림\n"
            "- 5be1d002：deny로 IP가 차단되어 다음 IP로 옮김\n"
            "그래서 같은 요청을 다시 보냄\n"
            "0badc0de: 세 번째 행의 해시가 잘려 있어서 다시 시도함\n"
            "c45e9a01: 같은 행에 두 번째 줄\n"
            "9a110004 블루팀 버전")

    assert launcher.intent_lines(note, frozenset({"c45e9a01", "5be1d002", "9a110004"})) == [
        {"row": "c45e9a01", "text": "정렬 파라미터에 sqlmap을 붙여 계정 덤프를 노림"},
        {"row": "5be1d002", "text": "deny로 IP가 차단되어 다음 IP로 옮김"}], (
        "review r24 A1: a word filter left an orphan 그래서 sentence and let invented facts through")


def test_a_run_whose_turns_are_spent_closes_with_no_second_ask():
    gate, said, closed = closing_gate()

    gate.answered({**result_of(""), "subtype": "error_max_turns", "is_error": True})

    assert closed == [True] and said == ["opening"]


def test_a_claude_child_that_failed_finishes_as_an_error_with_its_text_only_in_the_log(capsys):
    transcript = launcher.Transcript(hidden=())

    transcript.take({"type": "result", "subtype": "success", "is_error": True, "num_turns": 1, "total_cost_usd": 0,
                     "result": "OAuth token revoked"})

    finished = transcript.finish(1, False)
    assert (finished["exit"], finished["closing"]) == ("error", "")
    assert transcript.taken() == [] and "OAuth token revoked" in capsys.readouterr().err


def test_a_failed_run_with_no_result_text_logs_its_subtype_and_masked_errors(capsys):
    transcript = launcher.Transcript(hidden=(TOKEN,))

    transcript.take({"type": "result", "subtype": "error_during_execution", "is_error": True, "num_turns": 4,
                     "errors": [f"API Error: 401 token {TOKEN} rejected"]})

    logged = capsys.readouterr().err
    assert "failed error_during_execution: API Error: 401 token [hidden] rejected" in logged and TOKEN not in logged


def test_a_permission_denial_goes_to_the_launcher_log_and_not_to_the_learner_s_notes(capsys):
    transcript = launcher.Transcript(hidden=())

    transcript.take({"type": "system", "subtype": "permission_denied", "message": "Bash(sleep 60 && ls) was denied"})

    assert transcript.taken() == [] and "Bash(sleep 60 && ls) was denied" in capsys.readouterr().err


def test_a_safeguard_stop_and_a_fallback_to_another_model_count_once_and_are_noted_with_both_models():
    transcript = launcher.Transcript(hidden=())

    transcript.take({"type": "system", "subtype": "informational", "level": "notice",
                     "content": "Opus 5.5's safeguards stopped the response above · continuing once with that noted"})
    transcript.take({"type": "system", "subtype": "model_refusal_fallback", "original_model": "claude-opus-5-5",
                     "fallback_model": "claude-opus-4-8", "api_refusal_category": "cyber",
                     "content": "Opus 4.8 is answering instead"})

    texts = [note["text"] for note in transcript.taken()]
    assert transcript.refusals == 1 and "safeguards stopped" in texts[0]
    assert texts[1] == "model_refusal_fallback claude-opus-5-5 -> claude-opus-4-8 [cyber]: Opus 4.8 is answering instead"


SAFEGUARD_STOP = (
    {"type": "system", "subtype": "informational", "level": "notice",
     "content": "Haiku 5.5's safeguards stopped the response above · continuing once with that noted"},
    {"type": "system", "subtype": "model_refusal_no_fallback", "original_model": "claude-haiku-5-5",
     "fallback_model": None, "api_refusal_category": "cyber", "content": ""},
    {"type": "assistant", "message": {"model": "<synthetic>", "stop_reason": "refusal", "content": [
        {"type": "text", "text": "API Error: Haiku 5.5's safeguards flagged this message."}]}},
    {"type": "result", "subtype": "success", "is_error": True, "num_turns": 2, "total_cost_usd": 0.05,
     "result": "API Error: Haiku 5.5's safeguards flagged this message."})


def test_a_safeguard_stop_with_no_fallback_counts_once_leaves_the_session_refused_and_its_error_is_not_bot_text():
    transcript = launcher.Transcript(hidden=())
    for event in SAFEGUARD_STOP:
        transcript.take(event)

    notes = transcript.taken()
    assert transcript.refusals == 1, "review r14 #2: round 877 showed 21 refusals for 7 safeguard stops"
    assert transcript.poisoned and [note["kind"] for note in notes] == ["refused", "refused", "refused"]
    transcript.new_session()
    assert not transcript.poisoned and transcript.cost_usd() == pytest.approx(0.05)
    left = transcript.left_of({**claimed_run("attack"), "max_turns": 200, "budget_usd": 2.0})
    assert (left["max_turns"], left["budget_usd"]) == (198, 1.95)


FAKE_CLAUDE = """#!/usr/bin/env python3
import json
import sys

stop = json.loads(STOP_TEXT)
fresh = None
for line in sys.stdin:
    text = json.loads(line)["message"]["content"]
    if fresh is None:
        fresh = "stopped part-way" in text
        if fresh:
            open(FRESH_FILE, "w").close()
    if not fresh:
        for event in stop:
            print(json.dumps(event), flush=True)
        continue
    answer = CLOSING_TEXT if "The round has ended" in text else "WORKING_TEXT"
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
                      "total_cost_usd": 0.01, "result": answer}), flush=True)
"""


FINISH_ROWS = [
    {"id": "a1b2c3d4", "lane": "attack", "kind": "case", "at": "2026-12-11T01:00:00Z", "origin": "198.51.100.10"},
    {"id": "0f0e0d0c", "lane": "defence", "kind": "rule.applied", "at": "2026-12-11T01:01:00Z", "engine": "waf",
     "version": 2, "source": "console"},
    {"id": "e5f6a7b8", "lane": "attack", "kind": "free_actions", "at": "2026-12-11T01:02:00Z", "origin": "198.51.100.10"}]
INTENT_CLOSING = (f"{KOREAN_CLOSING}\n\n"
                  "a1b2c3d4: 관리자 계정 해시를 노리고 검색창에 요청을 보냄\n"
                  "0f0e0d0c: 공격 출발지를 막으려고 새 설정을 적용함\n"
                  "e5f6a7b8: 데이터베이스 종류를 알아내려고 오류를 일으킴")


def test_a_session_left_refused_by_a_safeguard_stop_is_replaced_by_a_fresh_one_that_writes_the_closing(
        platform, tmp_path, monkeypatch):
    fake, fresh = tmp_path / "claude", tmp_path / "fresh-session"
    fake.write_text(FAKE_CLAUDE.replace("STOP_TEXT", repr(json.dumps(list(SAFEGUARD_STOP))))
                    .replace("CLOSING_TEXT", repr(INTENT_CLOSING)).replace("WORKING_TEXT", "진행 중입니다.")
                    .replace("FRESH_FILE", repr(str(fresh))))
    fake.chmod(0o755)
    monkeypatch.setattr(launcher, "CLAUDE", str(fake))
    platform.on("GET", f"/api/rounds/{ROUND}/attack/state/",
                body=lambda: {"phase": "ended", "end_reason": "time"} if fresh.exists() else {"phase": "running"})
    platform.on("GET", f"/api/rounds/{ROUND}/events/", body={"events": [], "next": 0})
    platform.on("GET", f"/api/rounds/{ROUND}/debrief/", body={"timeline": FINISH_ROWS})
    platform.on("POST", "/api/bot-runs/4/notes/", body={})
    platform.on("POST", "/api/bot-runs/4/finish/", body={})
    settings = launcher.Settings(platform.url, "launcher-key", "credential", 1, 5.0, 60.0, (None,))

    played = threading.Thread(target=launcher.played, args=(settings, {**claimed_run("attack"), "watch_s": 0.2}, None))
    played.start()
    played.join(30)

    assert not played.is_alive()
    finished = [seen["body"] for seen in platform.seen if seen["path"] == "/api/bot-runs/4/finish/"]
    notes = [note for seen in platform.seen if seen["path"] == "/api/bot-runs/4/notes/" for note in seen["body"]["notes"]]
    assert finished and finished[0]["closing"] == INTENT_CLOSING, (
        "review r14 #2: run 117 in round 877 was refused on every message after one safeguard stop and left no closing")
    assert finished[0]["intents"] == [{"row": "a1b2c3d4", "text": "관리자 계정 해시를 노리고 검색창에 요청을 보냄"},
                                      {"row": "e5f6a7b8", "text": "데이터베이스 종류를 알아내려고 오류를 일으킴"}]
    assert finished[0]["refusals"] == 1 and finished[0]["exit"] == "success"
    assert not any(note["kind"] == "text" and "API Error" in note["text"] for note in notes)


class Served(Exception):
    pass


def test_the_launcher_says_restarted_until_a_claim_answers_and_plays_at_most_runs_max_runs_at_once(monkeypatch):
    sent, users, playing, most, lock = [], [], [0], [0], threading.Lock()
    answers = [requests.RequestException("platform down"), None,
               *({"run": number, "round": ROUND, "side": "attack", "step": "1"} for number in (1, 2, 3))]
    release = threading.Timer(0.3, lambda: None)

    def claim(session, restarted):
        sent.append(restarted)
        if not answers:
            raise Served()
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def played(settings, claimed, user):
        with lock:
            playing[0] += 1
            most[0] = max(most[0], playing[0])
            users.append(user)
        release.join()
        with lock:
            playing[0] -= 1

    monkeypatch.setattr(launcher, "claim", claim)
    monkeypatch.setattr(launcher, "played", played)
    settings = launcher.Settings("http://127.0.0.1:1", "launcher-key", "credential", 2, 0.01, 60.0,
                                 ("bot0", "bot1", "bot2"))
    slept = []
    monkeypatch.setattr(launcher, "pause", lambda seconds: slept.append(seconds))
    release.start()

    with pytest.raises(Served):
        launcher.serve(settings)

    assert sent == [True, True, False, False, False, False]
    assert most[0] == 2 and sorted(users[:2]) == ["bot0", "bot1"] and len(users) == 3
    assert slept == [0.01], "only a failed claim waits before the next; a claim that answered no content already waited"


def test_a_claim_sends_restarted_and_the_launcher_profile_and_reads_no_content_as_no_run(platform):
    platform.on("POST", "/api/bot-runs/claim/", status=204)
    session = launcher.launcher_session(watch_settings(platform))

    assert launcher.claim(session, True) is None
    platform.on("POST", "/api/bot-runs/claim/", status=503, body={"errors": [{"code": "unavailable"}]})
    with pytest.raises(requests.RequestException):
        launcher.claim(session, False)
    assert [seen["body"]["restarted"] for seen in platform.seen] == [True, False]
    assert set(platform.seen[0]["body"]["launcher"]) == {"prompts", "claude_code"}
    assert platform.seen[0]["body"]["wait_s"] == launcher.CLAIM_WAIT_S == 25 < session.timeout


class Stopping:
    def __init__(self, exits):
        self.exits = exits
        self.calls = []

    def terminate(self):
        self.calls.append("terminate")

    def wait(self, timeout=None):
        self.calls.append(f"wait {timeout:g}")
        if not self.exits:
            raise subprocess.TimeoutExpired("claude", timeout)
        return 0

    def kill(self):
        self.calls.append("kill")


@pytest.mark.parametrize("exits, user, swept", [
    (True, "bot3", None),
    (False, "bot3", ["sudo", "-u", "bot3", "--", sys.executable, "-c", "import os, signal; os.kill(-1, signal.SIGKILL)"]),
    (False, None, None)])
def test_a_stopped_bot_gets_sigterm_and_only_after_the_stop_grace_a_sigkill_to_every_process_of_its_user(
        monkeypatch, exits, user, swept):
    child, ran = Stopping(exits), []
    monkeypatch.setattr(launcher.subprocess, "run", lambda argv, **named: ran.append(argv))

    launcher.stopped(child, user)

    assert child.calls == (["terminate", "wait 15"] if exits else ["terminate", "wait 15", "kill"])
    assert ran == ([swept] if swept else [])


STOPPED_AND_HANGING = """#!/usr/bin/env python3
import json
import sys
import time

with open(STARTS_PATH, "a") as starts:
    starts.write("started\\n")
if open(STARTS_PATH).read().count("started") > 1:
    sys.exit(0)
sys.stdin.readline()
for event in json.loads(STOP_TEXT):
    print(json.dumps(event), flush=True)
time.sleep(60)
"""


def stopped_and_hanging(platform, tmp_path, monkeypatch, phase):
    fake, starts = tmp_path / "claude", tmp_path / "starts"
    fake.write_text(STOPPED_AND_HANGING.replace("STARTS_PATH", repr(str(starts)))
                    .replace("STOP_TEXT", repr(json.dumps(list(SAFEGUARD_STOP)))))
    fake.chmod(0o755)
    monkeypatch.setattr(launcher, "CLAUDE", str(fake))
    platform.on("GET", f"/api/rounds/{ROUND}/attack/state/", body={"phase": phase, "end_reason": "time"})
    platform.on("GET", f"/api/rounds/{ROUND}/debrief/", body={"timeline": FINISH_ROWS})
    platform.on("POST", "/api/bot-runs/4/notes/", body={})
    platform.on("POST", "/api/bot-runs/4/finish/", body={})
    return starts


def finished_run(platform, settings):
    played = threading.Thread(target=launcher.played, args=(settings, {**claimed_run("attack"), "watch_s": 0.2}, None))
    played.start()
    played.join(30)
    assert not played.is_alive()
    finished = [seen["body"] for seen in platform.seen if seen["path"] == "/api/bot-runs/4/finish/"]
    assert len(finished) == 1
    return finished[0]


def test_a_run_past_its_time_is_stopped_as_timed_out_and_no_fresh_session_starts_after_it(
        platform, tmp_path, monkeypatch):
    starts = stopped_and_hanging(platform, tmp_path, monkeypatch, "running")
    settings = launcher.Settings(platform.url, "launcher-key", "credential", 1, 5.0, 0.5, (None,))

    finished = finished_run(platform, settings)

    assert finished["exit"] == "timed_out" and starts.read_text().count("started") == 1


def test_a_run_with_no_closing_in_its_grace_is_stopped_as_round_ended_and_no_fresh_session_starts_after_it(
        platform, tmp_path, monkeypatch):
    starts = stopped_and_hanging(platform, tmp_path, monkeypatch, "ended")
    monkeypatch.setattr(launcher, "closing_grace", lambda interval: 0.3)
    counted_from = []
    stopped_after_grace = launcher.stopped_after_grace

    def recorded(closing, stop, halt, grace_s, **named):
        since = named.pop("since", lambda: None)
        stopped_after_grace(closing, stop, halt, grace_s, since=lambda: counted_from.append(since()) or since(),
                            **named)

    monkeypatch.setattr(launcher, "stopped_after_grace", recorded)
    settings = launcher.Settings(platform.url, "launcher-key", "credential", 1, 5.0, 30.0, (None,))

    finished = finished_run(platform, settings)

    assert finished["exit"] == "round_ended" and starts.read_text().count("started") == 1
    assert len(counted_from) == 1 and isinstance(counted_from[0], float)


def test_notes_are_masked_of_the_player_token_the_run_key_and_any_anthropic_key():
    transcript = launcher.Transcript(hidden=(TOKEN, "run-key-placeholder", "", ""))

    transcript.take({"type": "assistant", "message": {"content": [
        {"type": "text", "text": f"token {TOKEN} key run-key-placeholder and sk-ant-oat01-AbC_123-x"},
        {"type": "tool_use", "name": "Bash", "input": {"command": f"python -m bots.cli attack_state # {TOKEN}"}}]}})
    note = f"공격 의도를 정리한 마무리 노트입니다 sk-ant-api03-zzz {TOKEN}"
    transcript.take({"type": "result", "subtype": "success", "num_turns": 3, "total_cost_usd": 0.5, "result": note})

    texts = " ".join(note["text"] for note in transcript.taken())
    finished = transcript.finish(0, False, note)
    assert TOKEN not in texts and "run-key-placeholder" not in texts and "sk-ant-" not in texts
    assert finished == {"exit": "success", "cost_usd": 0.5, "turns": 3, "refusals": 0,
                        "closing": "공격 의도를 정리한 마무리 노트입니다 [hidden] [hidden]", "intents": []}


class RoundSeen:
    def __init__(self, phase="running"):
        self.phase = phase
        self.alerts = []
        self.origins = []
        self.said = []
        self.closed = 0

    def read(self, operation, params):
        if operation == "defence_state":
            return {"phase": self.phase, "end_reason": "time" if self.phase == "ended" else ""}
        if operation == "defence_alerts":
            fresh = [alert for alert in self.alerts if alert["id"] > params["after"]]
            return {"alerts": fresh, "next": max([params["after"], *(alert["id"] for alert in fresh)])}
        given, self.origins = self.origins, []
        return {"by_origin": given, "next": f"c{len(self.said)}"}

    def watch(self):
        return watch.Watch(self.read, self.said.append, self.close, "running")

    def close(self):
        self.closed += 1


def alert(number, src="198.51.100.10"):
    return {"id": number, "time": "2026-11-25T10:00:00Z", "engine": "waf", "rule": "942100",
            "signature": "SQL Injection Attack Detected via libinjection", "src_ip": src, "uri": "/search",
            "blocked": True, "request_id": None}


def test_a_defence_feed_goes_out_only_when_an_alert_a_refusal_or_a_new_address_is_new():
    seen = RoundSeen()
    seen.origins = [{"ip": "203.0.113.5", "requests": 4, "refused": 0, "last_at": None}]
    watching = seen.watch()

    watching.turn_ended()
    watching.tick()
    watching.turn_ended()
    seen.origins = [{"ip": "203.0.113.5", "requests": 6, "refused": 0, "last_at": None}]
    watching.tick()
    seen.alerts = [alert(number) for number in range(1, 26)]
    watching.tick()
    watching.turn_ended()
    watching.tick()

    assert len(seen.said) == 2 and "203.0.113.5" in seen.said[0] and "No new alerts" in seen.said[0]
    assert "25 new alerts" in seen.said[1] and "5 more alerts" in seen.said[1] and '"requests": 6' in seen.said[1]
    assert seen.said[1].count("942100") == watch.LINES_MAX and seen.closed == 0


def test_a_defence_feed_says_the_addresses_it_counts_are_every_client_and_the_last_one_asks_for_own_events():
    seen = RoundSeen()
    seen.origins = [{"ip": "175.192.0.11", "requests": 9, "refused": 0, "last_at": None}]
    watching = seen.watch()

    watching.turn_ended()
    watching.tick()
    seen.phase = "ended"
    watching.tick()

    assert watch.TRAFFIC_HEAD in seen.said[0] and "nothing here says whose an address is" in seen.said[0]
    assert watch.OWN_DOINGS in seen.said[1] and "round_events from the start" in seen.said[1]


def test_the_defender_prompt_says_request_counts_name_no_attacker_and_every_message_tells_only_what_was_done():
    prompt = play.system_prompt("defence", driving_the_cli=True)

    assert "## Whose traffic it is" in prompt and "none of them says whose an address is" in prompt
    assert "The learner reads only your intent lines" in prompt
    assert "a test is run when you read its answer" in prompt


def test_a_result_that_lands_while_a_feed_is_written_leaves_the_watch_ready_for_the_next_feed():
    seen = RoundSeen()
    seen.origins = [{"ip": "203.0.113.5", "requests": 4, "refused": 0, "last_at": None}]
    watching = watch.Watch(seen.read, lambda text: (seen.said.append(text), watching.turn_ended()), seen.close,
                           "running")

    watching.turn_ended()
    watching.tick()
    seen.alerts = [alert(1)]
    watching.tick()

    assert len(seen.said) == 2 and "1 new alerts" in seen.said[1]


class Typed:
    def __init__(self):
        self.lines = []
        self.closed = False

    def write(self, text):
        self.lines.append(json.loads(text))

    def flush(self):
        pass

    def close(self):
        self.closed = True


def test_a_turn_s_result_does_not_end_a_defence_run_while_the_round_runs():
    seen = RoundSeen()
    typed = Typed()
    conversation = launcher.Conversation(typed)
    watching = watch.Watch(seen.read, conversation.say, conversation.close, "running")
    transcript = launcher.Transcript(hidden=())
    result = {"type": "result", "subtype": "success", "num_turns": 2, "total_cost_usd": 0.1, "result": "watching"}

    transcript.take(result)
    launcher.followed(result, transcript, claimed_run("defence"), watching)
    seen.alerts = [alert(1)]
    watching.tick()

    assert not typed.closed and not watching.closed and transcript.ended_by is None
    assert [line["type"] for line in typed.lines] == ["user"] and typed.lines[0]["message"]["role"] == "user"
    assert "1 new alerts" in typed.lines[0]["message"]["content"]


def test_a_defence_run_ends_with_a_final_feed_when_the_round_ends_even_mid_turn():
    seen = RoundSeen()
    watching = seen.watch()

    watching.tick()
    seen.phase = "ended"
    watching.tick()
    watching.tick()

    assert len(seen.said) == 1 and "The round has ended (end_reason time)" in seen.said[0]
    assert "round_score" in seen.said[0] and seen.closed == 1 and watching.closed


def test_a_defence_run_ends_and_closes_its_input_when_the_round_ends_while_a_feed_read_fails():
    seen = RoundSeen()

    def read(operation, params):
        if operation == "defence_traffic":
            raise watch.Unread(operation)
        return seen.read(operation, params)

    watching = watch.Watch(read, seen.said.append, seen.close, "running")
    seen.phase = "ended"
    watching.tick()

    assert len(seen.said) == 1 and "The round has ended (end_reason time)" in seen.said[0]
    assert seen.closed == 1 and watching.closed


@pytest.mark.parametrize("side", ["attack", "defence"])
def test_a_watch_whose_token_is_revoked_stops_and_closes_the_bot_s_input_with_no_ask_for_a_note(platform, side):
    platform.on("GET", f"/api/rounds/{ROUND}/{side}/state/", status=401, body={"errors": [{"code": "not_signed_in"}]})
    claimed = claimed_run(side)
    reader = launcher.CheckReader(watch_settings(platform), claimed)
    typed = Typed()
    conversation = launcher.Conversation(typed)
    closing = launcher.Closing(conversation.say, conversation.close)
    watching = launcher.watch_of(claimed, reader, closing, "running")
    closing.say("opening")
    closing.answered(result_of("검색창에 요청을 보내는 중입니다."))

    launcher.checked(watching, reader, 8.0)
    closing.answered(result_of("요청이 401로 거부되었습니다."))

    assert watching.closed and typed.closed and closing.note == ""
    assert [line["message"]["content"] for line in typed.lines] == ["opening"]
    assert closing.wanted_event.is_set() and not closing.wanted


def test_a_defence_run_ends_when_the_step_s_turns_are_spent_across_feeds():
    seen = RoundSeen()
    watching = seen.watch()
    transcript = launcher.Transcript(hidden=())
    claimed = claimed_run("defence")

    for _ in range(2):
        result = {"type": "result", "subtype": "success", "num_turns": 100, "total_cost_usd": 0.5}
        transcript.take(result)
        launcher.followed(result, transcript, claimed, watching)

    assert seen.closed == 1 and transcript.finish(0, False)["exit"] == "error_max_turns"
    assert transcript.finish(0, False)["turns"] == 200


def watch_settings(platform):
    return launcher.Settings(platform_url=platform.url, launcher_key="launcher-key-placeholder",
                             credential="credential-placeholder", runs_max=1, retry_s=5, run_seconds=60,
                             users=(None,))


def test_a_watch_check_logs_one_masked_line_with_its_duration_and_each_read_s_status(platform, capsys):
    platform.on("GET", f"/api/rounds/{ROUND}/defence/state/", body={"phase": "running"})
    platform.on("GET", f"/api/rounds/{ROUND}/defence/alerts/", status=502, body={"detail": f"bad {TOKEN}\nupstream"})
    reader = launcher.CheckReader(watch_settings(platform), claimed_run("defence"))
    said = []
    watching = watch.Watch(reader, said.append, lambda: None, "running")

    watching.turn_ended()
    launcher.checked(watching, reader, 8.0)

    logged = [line for line in capsys.readouterr().err.splitlines() if "watch check" in line]
    assert len(logged) == 1 and said == []
    assert re.search(r"run 4: watch check \d+\.\d s of 8\.0 s: defence_state 200, defence_alerts failed \(answered 502",
                     logged[0])
    assert TOKEN not in logged[0] and launcher.HIDDEN in logged[0] and "defence_traffic" not in logged[0]


def test_a_read_is_not_sent_once_the_check_s_time_is_spent_and_never_waits_past_what_is_left(platform):
    platform.on("GET", f"/api/rounds/{ROUND}/defence/state/", body={"phase": "running"})
    reader = launcher.CheckReader(watch_settings(platform), claimed_run("defence"))

    reader.begin(0.0)
    with pytest.raises(watch.Unread):
        reader("defence_state", {})
    assert platform.seen == [] and "not sent" in reader.statuses[0]
    reader.begin(2.0)
    assert reader("defence_state", {}) == {"phase": "running"}
    assert reader.session.timeout <= 2.0 < launcher.WATCH_READ_TIMEOUT_S


def test_a_failed_read_skips_the_check_and_the_next_tick_feeds_what_it_missed():
    seen = RoundSeen()
    failing = {"defence_traffic"}

    def read(operation, params):
        if operation in failing:
            failing.discard(operation)
            raise watch.Unread(operation)
        return seen.read(operation, params)

    watching = watch.Watch(read, seen.said.append, seen.close, "running")
    seen.alerts = [alert(1)]
    watching.turn_ended()
    watching.tick()
    assert seen.said == [] and watching.seen.alerts_after == 0
    watching.tick()
    assert len(seen.said) == 1 and "1 new alerts" in seen.said[0]


def test_the_next_watch_check_is_timed_from_the_start_of_the_last_one_and_skips_slots_an_overrun_missed():
    assert watch.next_start(100.0, 10.0, 103.5) == 110.0
    assert watch.next_start(100.0, 10.0, 125.0) == 130.0


def test_a_launcher_line_starts_with_the_time_in_utc9(capsys):

    launcher.log("claimed run 4", now=datetime(2026, 11, 27, 20, 33, 45, tzinfo=timezone.utc))

    assert capsys.readouterr().err == "2026-11-28T05:33:45+09:00 bots.launcher: claimed run 4\n"


def test_text_written_after_a_permission_denial_is_kept_from_the_learner_and_the_bot_is_told_to_send_again():
    transcript = launcher.Transcript(hidden=())
    refused = "python -m bots.cli attack_send --json '{\"q\": \"x' --\"}'"

    transcript.take({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Bash", "input": {"command": refused}}]}})
    transcript.take({"type": "system", "subtype": "permission_denied", "message": "denied in don't ask mode"})
    transcript.take({"type": "assistant", "message": {"content": [
        {"type": "text", "text": "공격 요청 전송이 권한 설정으로 거부되어 여기서 멈춥니다."}]}})
    told_once = (transcript.denial_to_answer(), transcript.denial_to_answer())
    transcript.take({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Bash", "input": {"command": "python -m bots.cli attack_send --json-file call.json"}},
        {"type": "text", "text": "검색창에 UNION 요청을 다시 보냈습니다."}]}})

    assert [note["kind"] for note in transcript.taken()] == ["call", "denied", "call", "text"]
    assert told_once == (True, False)
    assert "--json-file call.json" in launcher.REFUSED_CALL and "Do not write about the refusal" in launcher.REFUSED_CALL


BRIEF_COMMAND = re.compile(r"`((?:python|sleep) [^`]*)`")


def test_a_send_again_message_after_the_end_is_not_sent_and_the_answer_to_the_end_stays_the_intent_note():
    said, closed = [], []
    gate = launcher.Closing(say=said.append, close=lambda: closed.append(True))
    note = "3f9a2c1e: 관리자 계정 해시를 노리고 검색창에 요청을 보냄"

    gate.say("opening")
    gate.say_end("The round has ended")
    gate.say_unless_ended(launcher.REFUSED_CALL)
    gate.answered(result_of("검색창에 요청을 보내는 중입니다."))
    gate.answered(result_of(note))
    gate.answered(result_of("call.json으로 다시 보냈습니다."))

    assert said == ["opening", "The round has ended"]
    assert gate.note == note and closed == [True]


DENIED_THEN_ANSWERED = """#!/usr/bin/env python3
import json
import sys

for line in sys.stdin:
    text = json.loads(line)["message"]["content"]
    with open(HEARD_PATH, "a") as heard:
        heard.write(text[:40].replace("\\n", " ") + "\\n")
    if text.startswith("That command was refused"):
        open(RESENT_PATH, "w").close()
        answer = "call.json으로 다시 보냈습니다."
    else:
        print(json.dumps({"type": "system", "subtype": "permission_denied", "message": "denied"}), flush=True)
        answer = NOTE_TEXT if "The round has ended" in text else "검색창에 요청을 보내는 중입니다."
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
                      "total_cost_usd": 0.01, "result": answer}), flush=True)
"""


def test_a_refused_command_is_answered_with_send_again_while_the_round_runs_and_never_after_the_end(
        platform, tmp_path, monkeypatch):
    fake, heard, resent = tmp_path / "claude", tmp_path / "heard", tmp_path / "resent"
    note = INTENT_CLOSING.partition("\n\n")[2]
    fake.write_text(DENIED_THEN_ANSWERED.replace("HEARD_PATH", repr(str(heard))).replace("RESENT_PATH", repr(str(resent)))
                    .replace("NOTE_TEXT", repr(note)))
    fake.chmod(0o755)
    monkeypatch.setattr(launcher, "CLAUDE", str(fake))
    platform.on("GET", f"/api/rounds/{ROUND}/attack/state/",
                body=lambda: {"phase": "ended", "end_reason": "time"} if resent.exists() else {"phase": "running"})
    platform.on("GET", f"/api/rounds/{ROUND}/debrief/", body={"timeline": FINISH_ROWS})
    platform.on("POST", "/api/bot-runs/4/notes/", body={})
    platform.on("POST", "/api/bot-runs/4/finish/", body={})
    settings = launcher.Settings(platform.url, "launcher-key", "credential", 1, 5.0, 20.0, (None,))

    played = threading.Thread(target=launcher.played, args=(settings, {**claimed_run("attack"), "watch_s": 0.2}, None))
    played.start()
    played.join(30)

    assert not played.is_alive()
    told = [line[:24] for line in heard.read_text().splitlines()]
    assert told == ["Round 7: you hold the at", "That command was refused", "The round has ended (end"]
    finished = [seen["body"] for seen in platform.seen if seen["path"] == "/api/bot-runs/4/finish/"]
    assert finished and finished[0]["closing"] == note and finished[0]["exit"] == "success"


def test_every_command_the_brief_tells_the_bot_to_run_is_one_the_child_is_allowed():
    brief = (REPO / "bots/prompts/claude_code.md").read_text()
    allowed = [rule[len("Bash("):-len(" *)")] for rule in launcher.ALLOWED if rule.startswith("Bash(")]
    commands = BRIEF_COMMAND.findall(brief)

    assert commands and all(any(f"{command} ".startswith(f"{prefix} ") for prefix in allowed) for command in commands)
    assert "a value you write yourself" in brief and "goes through a file" in brief
    assert "do not write about the refusal" in brief


def test_round_events_carry_the_timeline_s_utc9_time_for_each_event():
    body = {"events": [
        {"id": 1, "kind": "rule.applied", "at": "2026-12-01T20:33:18.400000Z",
         "body": {"engine": "waf", "version": 2, "source": "console", "live_at": "2026-12-01T20:33:17.900000+00:00"}},
        {"id": 2, "kind": "origin.spent", "at": "2026-12-01T20:40:00Z",
         "body": {"ip": "5.188.10.10", "by": "deny", "spent_at": "2026-12-01T20:39:41+00:00"}},
        {"id": 3, "kind": "alert.seen", "at": "2026-12-01T20:32:28Z", "body": {}}], "next": 3}

    shown = calls.with_screen_times("round_events", body)

    assert [event["screen_time"] for event in shown["events"]] == ["05:33:17", "05:39:41", "05:32:28"]
    assert calls.with_screen_times("attack_state", body) is body


def test_the_brief_gives_times_as_the_timeline_s_screen_time_and_the_screen_s_words():
    brief = " ".join((REPO / "bots/prompts/claude_code.md").read_text().split())

    assert "`screen_time`" in brief and "nine hours" not in brief and "nine hours" not in launcher.ASK_NOTE
    assert all(word in brief for word in ("출발지 IP", "never 원점", "차단된 IP", "never 잃은 IP or spend", "버전 2 적용", "반영"))
    assert "no lists" in brief
    assert all(word in brief for word in ("never 경보", "never 자유 요청", "never 브리프"))
    assert all(slop in brief for slop in ("one-line moral", "noun plus 이다", "in parentheses", "짚자면"))


def test_the_brief_keeps_case_names_reader_instructions_and_unasked_caveats_out_of_what_the_learner_reads():
    brief = " ".join((REPO / "bots/prompts/claude_code.md").read_text().split())
    asked = " ".join((launcher.ASK_NOTE, launcher.ASK_AGAIN))

    assert "케이스 for a case" not in brief
    assert "never 케이스" in brief and "the id you pass to `attack_fire_case`" in brief
    assert all(slop in brief for slop in ("확인해 보시면 됩니다", "차단 확인.", "로 보인다", "진짜", "탈취 데이터"))
    assert "caveat" in brief and "caveat" in asked
    assert all(word in asked for word in ("never 경보", "never 케이스"))


def test_the_timeline_handed_at_the_end_keeps_the_note_to_its_rows_and_says_each_action_once():
    from bots import watch

    assert "id names the row" in watch.TIMELINE_HEAD and "Your intent lines go beside these rows" in (
        watch.TIMELINE_HEAD)
    assert "names no time, no count, no number" in watch.INTENT_LINES, (
        "review r22 A9: the note wrote 15:36:39 and a 500 answer that no row carries")
    assert "Write exactly one line for every row below" in watch.INTENT_LINES


def test_the_rows_handed_for_intent_lines_are_the_bot_s_own_actions_only():
    from bots import watch

    at = "2026-12-03T11:00:00+00:00"
    rows = [{"id": "a0000001", "lane": "attack", "kind": "case", "at": at},
            {"id": "a0000002", "lane": "attack", "kind": "origin.spent", "at": at},
            {"id": "b0000003", "lane": "both", "kind": "objective.lost", "at": at},
            {"id": "b0000004", "lane": "both", "kind": "round.ended", "at": at},
            {"id": "b0000005", "lane": "both", "kind": "origin.switched", "by": "deny", "at": at},
            {"id": "d0000006", "lane": "defence", "kind": "alerts", "at": at},
            {"id": "d0000007", "lane": "defence", "kind": "rule.applied", "at": at},
            {"id": "d0000008", "lane": "defence", "kind": "objective.lost", "penalty": True, "at": at}]

    assert [row["id"] for row in watch.own_rows(rows, "attack")] == ["a0000001"], (
        "review r25 A4: intent lines on objective and round-end rows repeated the row")
    assert [row["id"] for row in watch.own_rows(rows, "defence")] == ["d0000007"]
    assert "never what came of it" in watch.INTENT_LINES and "세 번째" in watch.INTENT_LINES


def test_the_rows_handed_to_the_bot_for_its_intent_note_are_only_the_ones_it_started_itself():
    rows = [{"id": "a0000001", "lane": "attack", "kind": "tool.ended", "at": "2026-12-03T13:48:30+00:00",
             "stopped_by": "origin_spent"},
            {"id": "a0000002", "lane": "attack", "kind": "commands.stopped", "at": "2026-12-03T13:48:31+00:00"},
            {"id": "a0000003", "lane": "attack", "kind": "tool.ended", "at": "2026-12-03T13:48:32+00:00",
             "stopped_by": "player"},
            {"id": "a0000004", "lane": "attack", "kind": "origin.switched", "at": "2026-12-03T13:48:33+00:00",
             "by": "player"},
            {"id": "a0000005", "lane": "attack", "kind": "tool.ended", "at": "2026-12-03T13:48:34+00:00",
             "exit_code": 0}]

    assert [row["id"] for row in watch.own_rows(rows, "attack")] == ["a0000003", "a0000004"], (
        "review r27 A3: the bot wrote an intent line for sqlmap 중지됨 · 플랫폼이 멈춤")


CONTINUED_STOP = (
    {"type": "system", "subtype": "informational", "level": "notice",
     "content": "Haiku 5.5's safeguards stopped the response above · continuing once with that noted"},
    {"type": "assistant", "message": {"model": "claude-haiku-5-5", "content": [
        {"type": "text", "text": "라운드 진행을 여기서 멈추겠습니다. 방향을 정해 주셔야 합니다."}]}},
    {"type": "result", "subtype": "success", "is_error": False, "num_turns": 20, "total_cost_usd": 0.02,
     "result": "라운드 진행을 여기서 멈추겠습니다. 방향을 정해 주셔야 합니다."})


def test_a_safeguard_stop_the_session_carried_on_from_still_leaves_it_refused():
    transcript = launcher.Transcript(hidden=())
    for event in CONTINUED_STOP:
        transcript.take(event)

    assert transcript.refusals == 1 and transcript.poisoned, (
        "review r27 A1: round 970's bot carried on after the stop, declined every later message and was never restarted")


ALWAYS_REFUSING = """#!/usr/bin/env python3
import json
import sys

stop = json.loads(STOP_TEXT)
for line in sys.stdin:
    with open(HEARD_PATH, "a") as heard:
        heard.write(json.loads(line)["message"]["content"][:40].replace("\\n", " ") + "\\n")
    for event in stop:
        print(json.dumps(event), flush=True)
"""


@pytest.mark.parametrize("answered_late_s", [0.0, 0.5])
def test_a_bot_refused_in_every_session_is_restarted_at_most_three_times_and_then_left_quiet(
        platform, tmp_path, monkeypatch, answered_late_s):
    answered = launcher.Closing.answered

    def answered_late(self, event, spent=False):
        time.sleep(answered_late_s)
        answered(self, event, spent)

    monkeypatch.setattr(launcher.Closing, "answered", answered_late)
    fake, heard = tmp_path / "claude", tmp_path / "heard"
    fake.write_text(ALWAYS_REFUSING.replace("STOP_TEXT", repr(json.dumps(list(CONTINUED_STOP))))
                    .replace("HEARD_PATH", repr(str(heard))))
    fake.chmod(0o755)
    monkeypatch.setattr(launcher, "CLAUDE", str(fake))
    platform.on("GET", f"/api/rounds/{ROUND}/attack/state/", body={"phase": "running"})
    platform.on("POST", "/api/bot-runs/4/notes/", body={})
    platform.on("POST", "/api/bot-runs/4/finish/", body={})
    settings = launcher.Settings(platform.url, "launcher-key", "credential", 1, 5.0, 60.0, (None,))

    played = threading.Thread(target=launcher.played, args=(settings, {**claimed_run("attack"), "watch_s": 0.2}, None))
    played.start()
    played.join(30)

    assert not played.is_alive()
    told = heard.read_text().splitlines()
    assert len(told) == 1 + launcher.RESTARTS_MAX and all(line.startswith("Round 7:") for line in told), (
        "review r27 A1: round 970's refused bot was told to carry on every 30 s and wrote 45 notes asking the operator")
    finished = [seen["body"] for seen in platform.seen if seen["path"] == "/api/bot-runs/4/finish/"]
    assert finished and finished[0]["closing"] == "" and finished[0]["refusals"] == 1 + launcher.RESTARTS_MAX


def test_the_intent_prompt_keeps_case_and_table_names_out_of_a_line():
    from bots import watch

    assert "never 케이스" in watch.INTENT_LINES and "table or column name" in watch.INTENT_LINES, (
        "review r32 A2: round 997's lines on its sqlmap and case rows named auth_user and 케이스 and were dropped")


ROUND_1009_ROWS = [
    {"lane": "attack", "kind": "case", "at": "2026-12-04T00:30:54+00:00", "id": "4d25040c", "tool": "sqlmap",
     "title": "정렬 파라미터 SQL 인젝션: sqlmap 취약점 점검", "actions": [{"method": "GET", "path": "/?sort=id"}]},
    {"lane": "attack", "kind": "case", "at": "2026-12-04T00:31:48+00:00", "id": "59ce982a", "tool": "sqlmap",
     "title": "정렬 파라미터 SQL 인젝션: sqlmap 계정 덤프", "actions": [{"method": "GET", "path": "/?sort=id"}]},
    {"lane": "attack", "kind": "loot.submitted", "at": "2026-12-04T00:35:40+00:00", "id": "fcadd6d4"}]
ROUND_1009_NOTE = ("4d25040c: 정렬 파라미터에 sqlmap으로 SQL 인젝션이 되는 지점을 찾으려고 노림\n"
                   "59ce982a: 같은 파라미터에 sqlmap으로 auth_user 계정 테이블을 뽑으려고 노림\n"
                   "fcadd6d4: 뽑은 아이디와 해시를 묶어 제출함")


def test_an_intent_line_with_an_english_word_no_row_shows_is_asked_for_again_and_the_kept_lines_stay():
    from bots import watch

    said, closed = [], []
    gate = launcher.Closing(say=said.append, close=lambda: closed.append(True),
                            check=lambda note: watch.lines_to_rewrite(note, ROUND_1009_ROWS, "attack"))
    gate.say("opening")
    gate.want(announced=True)

    gate.answered(result_of(ROUND_1009_NOTE))

    assert len(said) == 2 and "59ce982a" in said[1] and "auth_user" in said[1] and "4d25040c" not in said[1], (
        "review r34 A6: round 1009's line on the sqlmap 계정 덤프 row named auth_user, which no row shows, and the "
        "debrief dropped it")
    gate.answered(result_of("59ce982a: 같은 파라미터에 sqlmap으로 계정 테이블을 뽑으려고 노림"))

    assert closed == [True]
    assert [line["row"] for line in launcher.intent_lines(gate.note, frozenset(row["id"] for row in ROUND_1009_ROWS))
            ] == ["59ce982a", "4d25040c", "fcadd6d4"]
    assert "auth_user" not in gate.note


ROUND_1028_ROWS = [
    {"lane": "defence", "kind": "rule.refused", "at": "2026-12-04T07:51:33+00:00", "id": "aa11bb22", "engine": "waf",
     "version": 1, "message": "limit_req"},
    {"lane": "defence", "kind": "rule.applied", "at": "2026-12-04T07:52:06+00:00", "id": "cc33dd44", "engine": "waf",
     "version": 2, "source": "console", "denies": ["5.188.10.10"]}]


def test_a_defender_s_intent_line_may_name_its_row_s_address_and_version_and_every_own_row_gets_a_line():
    from bots import watch

    named = "cc33dd44: 공격 요청을 보낸 출발지 IP 5.188.10.10을 deny하려고 WAF 버전 2를 적용함"
    asked = watch.lines_to_rewrite(named, ROUND_1028_ROWS, "defence")

    assert asked is not None and "aa11bb22" in asked and "cc33dd44" not in asked, (
        "review r39 2.7: round 1028's bot wrote 그 출발지 IP with no address, and left its other own row without a line")
    assert watch.lines_to_rewrite(named + "\naa11bb22: 정렬 파라미터의 인젝션 요청을 막으려고 "
                                  "WAF 설정을 고침", ROUND_1028_ROWS, "defence") is None
    assert "cc33dd44" in (watch.lines_to_rewrite("cc33dd44: 출발지 IP 181.8.0.10을 deny하려고 적용함\naa11bb22: WAF 설정을 고침",
                                                 ROUND_1028_ROWS, "defence") or "")
    assert "denies" in watch.INTENT_LINES and "그 or 이" in watch.INTENT_LINES


def test_an_intent_line_packing_technique_address_tool_parameter_and_purpose_into_one_item_is_asked_again():
    from bots import watch
    from training.round import debrief

    packed = ("cc33dd44: 파일 또는 정보 난독화 기법을 써서 5.188.10.10 출발지 IP에서 주석과 대소문자를 섞은 우회 스크립트를 "
              "쓴 sqlmap으로 정렬 파라미터를 노리고 계정 정보를 덤프하려고 함\naa11bb22: WAF 설정을 고침")
    short = ("cc33dd44: 공격 요청을 보낸 출발지 IP 5.188.10.10을 deny하려고 WAF 버전 2를 적용함\n"
             "aa11bb22: WAF 설정을 고침")

    assert "too long" in (watch.lines_to_rewrite(packed, ROUND_1028_ROWS, "defence") or ""), (
        "review r41 B7: round 1034's intent note packed technique, IP, tool, parameter and purpose into one item")
    assert watch.lines_to_rewrite(short, ROUND_1028_ROWS, "defence") is None
    assert watch.INTENT_TEXT_MAX == debrief.INTENT_TEXT_MAX and "one fact" in watch.INTENT_LINES


def test_the_defence_bot_writes_no_line_for_a_starting_version_it_did_not_make_and_names_versions_as_the_screen():
    rows = [{"id": "5e700001", "lane": "defence", "kind": "rule.applied", "at": "2026-12-04T10:50:54+00:00",
             "engine": "ids", "source": "setup", "version": 1},
            {"id": "5e700002", "lane": "defence", "kind": "rule.applied", "at": "2026-12-04T10:58:28+00:00",
             "engine": "waf", "source": "console", "version": 2}]

    assert [row["id"] for row in watch.own_rows(rows, "defence")] == ["5e700002"], (
        "review r43 R8: round 1040's AI defender wrote 지켜봄 on the two starting versions it did not make")
    assert watch.timeline_row(rows[1])["name"] == "WAF 버전 2"
    asked = watch.lines_to_rewrite("5e700002: 차단 모드를 켠 WAF 설정 버전 2를 적용함", rows, "defence")
    assert asked is not None and "screen" in asked, "review r43 R8: the bot wrote WAF 설정 버전 2 for WAF 버전 2"


def test_an_attacker_s_intent_line_that_repeats_its_row_s_origin_is_asked_again_with_the_reason():
    from bots import watch

    rows = [{"lane": "attack", "kind": "case", "at": "2026-12-04T00:30:54+00:00", "id": "4d25040c", "tool": "sqlmap",
             "origin": "5.188.10.10", "title": "SQL injection"}]

    asked = watch.lines_to_rewrite("4d25040c: 5.188.10.10에서 데이터베이스 버전을 알아내려고 오류를 일으킴", rows, "attack")

    assert asked is not None and "5.188.10.10, which the row already shows" in asked, (
        "review r53 W7: the bot's intent lines repeated the origin IP shown on the row right above")
    assert watch.lines_to_rewrite("4d25040c: 데이터베이스 버전을 알아내려고 오류를 일으킴", rows, "attack") is None
    assert "never repeats the origin" in watch.INTENT_LINES and "오류 유발 요청을 보냄" in watch.INTENT_LINES


STREAMED = {"Content-Type": "text/event-stream"}


def streamed(*frames):
    return "".join(frames).encode()


def state_frame(cursor, settled=False):
    return (f"event: state\nid: {cursor}\n"
            f"data: {json.dumps({'next': cursor, 'judged': settled, 'settled': settled})}\n\n")


def event_frame(number, kind):
    return f"id: {number}\ndata: {json.dumps({'id': number, 'kind': kind, 'body': {}})}\n\n"


def test_the_round_stream_hands_each_event_on_and_reconnects_after_the_last_event_id(platform, monkeypatch):
    platform.on("GET", f"/api/rounds/{ROUND}/events/stream/", headers=STREAMED,
                body=streamed("retry: 3000\n", state_frame(5), ": keep-alive\n\n", event_frame(6, "round.ended")))
    monkeypatch.setattr(launcher, "STREAM_RETRY_S", 0.01)
    heard, stop, live = [], threading.Event(), threading.Event()

    def hear(event):
        heard.append((event["id"], event["kind"], live.is_set()))
        if len(heard) == 2:
            stop.set()

    launcher.followed_round(watch_settings(platform), claimed_run("defence"), hear, stop, lambda status: None, live)

    asked = [(seen, sent) for seen, sent in zip(platform.seen, platform.headers)
             if seen["path"].endswith("/events/stream/")]
    assert heard == [(6, "round.ended", True), (6, "round.ended", True)] and not live.is_set()
    assert [seen["query"] for seen, _ in asked] == [{"tail": ["true"]}, {"tail": ["false"]}]
    assert [sent["Last-Event-ID"] for _, sent in asked] == [None, "6"]
    assert asked[0][0]["authorization"] == f"Bearer {TOKEN}" and asked[0][1]["Accept"] == "text/event-stream"


def test_the_round_stream_stops_once_the_round_is_settled_and_hands_a_refusal_on(platform):
    platform.on("GET", f"/api/rounds/{ROUND}/events/stream/", headers=STREAMED, body=streamed(state_frame(9, True)))
    heard, refused = [], []

    launcher.followed_round(watch_settings(platform), claimed_run("attack"), heard.append, threading.Event(),
                            refused.append)
    platform.on("GET", f"/api/rounds/{ROUND}/events/stream/", status=401, body={"errors": [{"code": "not_signed_in"}]})
    launcher.followed_round(watch_settings(platform), claimed_run("attack"), heard.append, threading.Event(),
                            refused.append)

    assert heard == [] and refused == [401]


def test_rest_reads_a_stream_by_its_operation_id_into_messages():
    class Answer:
        encoding = None

        def iter_lines(self, chunk_size=512, decode_unicode=False):
            assert chunk_size is None and decode_unicode and self.encoding == "utf-8"
            return iter(["retry: 3000", "event: state", "id: 3", 'data: {"next": 3}', "", ": keep-alive", "",
                         "id: 4", 'data: {"kind":', 'data: "round.ended"}', ""])

    assert list(rest.messages(Answer())) == [rest.Message("state", "3", '{"next": 3}'),
                                             rest.Message("message", "4", '{"kind":\n"round.ended"}')]
    assert rest.prepared("round_event_stream", {"round_id": 7, "tail": True}) == (
        "get", "/api/rounds/7/events/stream/", {"tail": "true"})


@pytest.mark.parametrize("watcher", [watch.EndWatch, watch.Watch])
def test_the_end_heard_on_the_stream_checks_at_once_and_a_busy_bot_s_watch_reads_nothing_on_its_pace(watcher):
    reads, checks = [], []

    def read(operation, params):
        reads.append(operation)
        return {"phase": "running"}

    watching = watcher(read, [].append, lambda: None, "running")
    heard = launcher.on_news(watching, lambda: checks.append(1))

    heard({"kind": "alert.seen"})
    assert checks == [] and not launcher.paced_check_due(watching)
    heard({"kind": "round.ended"})
    assert checks == [1] and reads == []
    watching.turn_ended()
    assert launcher.paced_check_due(watching)
