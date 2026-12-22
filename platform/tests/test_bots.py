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
import yaml

from bots import calls, cli, launcher, play, rest, shell, tools, watch
from bots.pace import Pace, counted, pace_wait
from bots.relay import Relay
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
def test_the_bot_prompt_says_a_limit_req_spends_nothing_and_names_no_response_mark(side):
    prompt = " ".join(play.system_prompt(side).split())
    sentences = re.split(r"(?<=\.) (?=[A-Z0-9*`])", prompt)

    assert not re.search(r"\b[Rr]esponse\b\** (?:is|mark)|detection and response", prompt), (
        "user-orders #257: 대응 제거해버려")
    assert not re.search(r"`?limit_req`? spends the origin", prompt), "owner 2026-12-13: limit_req spends are dropped"
    assert [sentence for sentence in sentences if "limit_req" in sentence
            and re.search(r"spends? nothing|does not spend", sentence)], "the prompt says a limit_req spends nothing"


def test_a_cli_call_gets_the_grant_already_issued_while_the_box_s_address_is_unchanged(tmp_path):
    from cr.config import JumpConfig
    from sandbox import jump

    config = JumpConfig(directory=str(tmp_path / "jump"), port=2222, host="range.example")
    prompt = " ".join(play.system_prompt("attack").split())
    readme = " ".join((REPO / "bots" / "README.md").read_text(encoding="utf-8").split())

    assert jump.issue(7, "10.20.0.5", config) == jump.issue(7, "10.20.0.5", config)
    assert [name for name, text in {"prompt": prompt, "README": readme}.items()
            if "replaces the one before" in text or "the one already issued while the box's address is unchanged" not in text
            ] == []


def test_the_claude_code_prompt_adds_the_cli_to_the_side_prompt_and_the_prompt_command_prints_it():
    side_alone = (play.PROMPTS / play.SIDE_PROMPTS["defence"]).read_text()
    assert "python -m bots.cli" in play.system_prompt("defence") and "python -m bots.cli" not in side_alone
    code, printed = run_cli(["prompt", "--side", "attack"])
    assert code == 0 and "python -m bots.cli <tool> --json" in printed and "bots.cli call" not in printed


def test_the_schema_reads_through_libyaml_where_it_is_built_in_and_the_same_as_the_pure_python_loader():
    if yaml.__with_libyaml__:
        assert tools.SAFE_LOADER is yaml.CSafeLoader
    assert tools.contract() == yaml.load(tools.SCHEMA.read_text(), Loader=yaml.SafeLoader)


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


def test_the_launcher_s_own_lines_go_to_its_log_and_never_to_the_run_s_notes(capsys):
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


@pytest.mark.parametrize("text", [ENGLISH_CLOSING, KOREAN_CLOSING])
def test_the_answer_to_the_end_is_the_closing_in_any_language_and_ends_the_run_with_no_second_ask(text):
    gate, said, closed = closing_gate()
    transcript = launcher.Transcript(hidden=())

    gate.answered(result_of(text))
    transcript.take(result_of(text))

    assert closed == [True] and said == ["opening"]
    assert transcript.finish(0, False, gate.note)["closing"] == text


def test_an_error_result_answering_the_end_is_no_closing_and_still_ends_the_run():
    gate, said, closed = closing_gate()

    gate.answered({**result_of("API Error: 401 OAuth token has been revoked"), "is_error": True})

    assert closed == [True] and said == ["opening"] and gate.note == ""


def test_a_progress_note_written_before_the_end_is_announced_is_not_the_closing_and_nothing_more_is_asked():
    said, closed = [], []
    gate = launcher.Closing(say=said.append, close=lambda: closed.append(True))
    gate.say("opening")
    gate.answered(result_of("SQL injection 시도가 막혀서 다른 출발지로 바꾸는 중입니다. 진행 상황은 다음과 같습니다."))
    gate.want()

    assert said == ["opening"] and closed == [True] and gate.note == ""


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
    assert "Stop now" in said[1] and watching.announced and closed == [True]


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

    assert said == ["opening", "The round has ended"] and closed == [True] and gate.note == ""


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


@pytest.mark.parametrize("side", ["attack", "defence"])
def test_a_session_restarted_after_the_end_is_told_to_stop_and_one_restarted_before_it_to_carry_on(side):
    state = {"phase": "running"}
    ended = launcher.resumed_text(claimed_run(side), state, True)
    running = launcher.resumed_text(claimed_run(side), state, False)

    assert ended.startswith(launcher.opening_text(claimed_run(side), state)), ended
    told = ended.split("\n\n")[-1]
    assert "The round has ended" in told and told.endswith("Stop now and make no further calls."), told
    assert not re.search(r"round_\w+|note|intent|pending", told), told
    assert running.split("\n\n")[-1] == launcher.RESUMED and "round_events" in launcher.RESUMED


def test_a_session_restarted_after_the_end_answers_the_stop_with_its_closing():
    said, closed, chosen = [], [], []
    gate = launcher.Closing(say=said.append, close=lambda: closed.append(True))
    gate.say("opening")
    gate.say_end(watch.ATTACK_ENDED.format(reason="time"))

    def text_for(ended):
        chosen.append(ended)
        return launcher.resumed_text(claimed_run("attack"), {"phase": "ended"}, ended)

    gate.restart(text_for)
    gate.answered(result_of(KOREAN_CLOSING))

    assert chosen == [True] and said[-1].endswith(launcher.RESUMED_ENDED)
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
        if operation == "defence_traffic":
            return {"by_origin": [], "next": "c1"}
        if operation == "defence_alerts":
            return {"alerts": [], "next": 0}
        return {"phase": "ended", "end_reason": "time"}

    watching = watcher(read, gate.say, gate.want, "running", end=gate.say_end, clock=lambda: now[0])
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


SIGNED_OUT = "Failed to authenticate: OAuth token revoked. Please log in again or contact your administrator."


def failed_result(text):
    return {"type": "result", "subtype": "success", "is_error": True, "num_turns": 1, "total_cost_usd": 0,
            "result": text}


def playing_attack():
    closed = []
    watching = watch.EndWatch(lambda operation, params: {"phase": "running"}, lambda text: None,
                              lambda: closed.append(True), "running")
    return watching, closed


def turned(transcript, watching, events):
    for event in events if isinstance(events, tuple) else (events,):
        transcript.take(event)
    launcher.followed(events[-1] if isinstance(events, tuple) else events, transcript, claimed_run("attack"), watching)


def kinds_and_texts(transcript):
    return [(note["kind"], note["text"]) for note in transcript.taken()]


def test_a_turn_that_fails_to_authenticate_stops_the_run_at_once_as_an_error_with_its_cause_in_the_notes():
    watching, closed = playing_attack()
    transcript = launcher.Transcript(hidden=(TOKEN,))

    turned(transcript, watching, failed_result(f"{SIGNED_OUT} {TOKEN}"))

    assert watching.closed and closed == [True], (
        "run 188 failed 61 turns on a revoked token while round 2007 ran on for 30 minutes")
    assert transcript.finish(0, False)["exit"] == "error"
    assert kinds_and_texts(transcript) == [("error", f"{SIGNED_OUT} [hidden]")]


def test_three_failed_turns_in_a_row_stop_the_run_and_a_turn_that_worked_starts_the_count_again():
    watching, closed = playing_attack()
    transcript = launcher.Transcript(hidden=())
    overloaded = failed_result("API Error: 529 Overloaded")

    for event in (overloaded, overloaded, result_of("Looking at the login form."), overloaded, overloaded):
        turned(transcript, watching, event)
    assert not watching.closed and transcript.ended_by is None, "one passing API error must not end a working round"

    turned(transcript, watching, overloaded)

    assert watching.closed and transcript.finish(0, False)["exit"] == "error"
    assert [kind for kind, _ in kinds_and_texts(transcript)] == ["error"] * 5


def test_turns_a_safeguard_stopped_are_refusals_and_never_stop_the_run_as_failed():
    watching, closed = playing_attack()
    transcript = launcher.Transcript(hidden=())

    for _ in range(3):
        turned(transcript, watching, SAFEGUARD_STOP)

    assert not watching.closed and transcript.ended_by is None
    assert "error" not in [kind for kind, _ in kinds_and_texts(transcript)]


def test_a_run_whose_last_session_a_safeguard_stopped_finishes_as_refused_and_not_as_a_failed_run():
    watching, closed = playing_attack()
    transcript = launcher.Transcript(hidden=())
    for restart in range(launcher.RESTARTS_MAX + 1):
        if restart:
            transcript.new_session()
        turned(transcript, watching, SAFEGUARD_STOP)

    finished = transcript.finish(0, False)

    assert finished["exit"] == "refused", "a bot refused in every session leaves its round running to its end"
    assert finished["refusals"] == launcher.RESTARTS_MAX + 1


def test_a_failed_turn_after_the_round_ended_notes_nothing_and_leaves_the_run_s_exit_to_the_round():
    watching, closed = playing_attack()
    watching.stop()
    transcript = launcher.Transcript(hidden=())

    turned(transcript, watching, failed_result(SIGNED_OUT))

    assert transcript.ended_by is None and transcript.taken() == []


def test_a_permission_denial_goes_to_the_launcher_log_and_not_to_the_run_s_notes(capsys):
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


def test_a_session_left_refused_by_a_safeguard_stop_is_replaced_by_a_fresh_one_that_writes_the_closing(
        platform, tmp_path, monkeypatch):
    fake, fresh = tmp_path / "claude", tmp_path / "fresh-session"
    fake.write_text(FAKE_CLAUDE.replace("STOP_TEXT", repr(json.dumps(list(SAFEGUARD_STOP))))
                    .replace("CLOSING_TEXT", repr(KOREAN_CLOSING)).replace("WORKING_TEXT", "진행 중입니다.")
                    .replace("FRESH_FILE", repr(str(fresh))))
    fake.chmod(0o755)
    monkeypatch.setattr(launcher, "CLAUDE", str(fake))
    platform.on("GET", f"/api/rounds/{ROUND}/attack/state/",
                body=lambda: {"phase": "ended", "end_reason": "time"} if fresh.exists() else {"phase": "running"})
    platform.on("GET", f"/api/rounds/{ROUND}/events/", body={"events": [], "next": 0})
    platform.on("POST", "/api/bot-runs/4/notes/", body={})
    platform.on("POST", "/api/bot-runs/4/finish/", body={})
    settings = launcher.Settings(platform.url, "launcher-key", "credential", 1, 5.0, 60.0, (None,))

    played = threading.Thread(target=launcher.played, args=(settings, {**claimed_run("attack"), "watch_s": 0.2}, None))
    played.start()
    played.join(30)

    assert not played.is_alive()
    finished = [seen["body"] for seen in platform.seen if seen["path"] == "/api/bot-runs/4/finish/"]
    notes = [note for seen in platform.seen if seen["path"] == "/api/bot-runs/4/notes/" for note in seen["body"]["notes"]]
    assert finished and finished[0]["closing"] == KOREAN_CLOSING, (
        "review r14 #2: run 117 in round 877 was refused on every message after one safeguard stop and left no closing")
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
                        "closing": "공격 의도를 정리한 마무리 노트입니다 [hidden] [hidden]"}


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


def test_a_defence_feed_says_the_addresses_it_counts_are_every_client_and_the_last_one_says_the_end():
    seen = RoundSeen()
    seen.origins = [{"ip": "175.192.0.11", "requests": 9, "refused": 0, "last_at": None}]
    watching = seen.watch()

    watching.turn_ended()
    watching.tick()
    seen.phase = "ended"
    watching.tick()

    assert watch.TRAFFIC_HEAD in seen.said[0] and "nothing here says whose an address is" in seen.said[0]
    assert "The round has ended" in seen.said[1] and "Stop now" in seen.said[1]


def test_the_defender_prompt_says_request_counts_name_no_attacker():
    prompt = play.system_prompt("defence")

    assert "## Whose traffic it is" in prompt and "none of them says whose an address is" in prompt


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
    assert "Stop now" in seen.said[0] and seen.closed == 1 and watching.closed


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


def test_a_send_again_message_after_the_end_is_not_sent_and_the_answer_to_the_end_stays_the_closing():
    said, closed = [], []
    gate = launcher.Closing(say=said.append, close=lambda: closed.append(True))
    note = KOREAN_CLOSING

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
    note = KOREAN_CLOSING
    fake.write_text(DENIED_THEN_ANSWERED.replace("HEARD_PATH", repr(str(heard))).replace("RESENT_PATH", repr(str(resent)))
                    .replace("NOTE_TEXT", repr(note)))
    fake.chmod(0o755)
    monkeypatch.setattr(launcher, "CLAUDE", str(fake))
    platform.on("GET", f"/api/rounds/{ROUND}/attack/state/",
                body=lambda: {"phase": "ended", "end_reason": "time"} if resent.exists() else {"phase": "running"})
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

    def answered_late(self, event):
        time.sleep(answered_late_s)
        answered(self, event)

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


ROUND_1009_NOTE = ("4d25040c: 정렬 파라미터에 sqlmap으로 SQL 인젝션이 되는 지점을 찾으려고 노림\n"
                   "59ce982a: 같은 파라미터에 sqlmap으로 auth_user 계정 테이블을 뽑으려고 노림\n"
                   "fcadd6d4: 뽑은 아이디와 해시를 묶어 제출함")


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
