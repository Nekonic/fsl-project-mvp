import http.client
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

import pytest

from bots import cli, launcher
from bots.relay import Relay

PLAYER_TOKEN = "player-token-placeholder"
RUN_KEY = "run-key-placeholder"
LAUNCHER_KEY = "launcher-key-placeholder"
CREDENTIAL = "credential-placeholder"
CHILD_MARK = "after=4242"


class Listener:
    def __init__(self):
        self.answers = {}
        self.seen = []
        listener = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                routed = unquote(urlsplit(self.path).path)
                listener.seen.append({"method": self.command, "raw_path": self.path, "path": routed,
                                      "authorization": self.headers.get("Authorization"),
                                      "body": json.loads(raw) if raw else None})
                status, body = listener.answers.get((self.command, routed), (200, {}))
                body = body() if callable(body) else body
                content = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def on(self, method, path, body, status=200):
        self.answers[(method, path)] = (status, body)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def listener():
    started = []

    def listening():
        started.append(Listener())
        return started[-1]

    yield listening
    for one in started:
        one.close()


@pytest.mark.parametrize("argv, stdin", [
    (["attack_state"], ""),
    (["call", "--side", "attack"], json.dumps({"name": "attack_state", "arguments": {}})),
])
def test_a_bot_s_cli_reaches_no_other_address_than_the_relay_it_was_given(listener, argv, stdin, capsys):
    relay, elsewhere, out = listener(), listener(), io.StringIO()

    code = cli.main([*argv, "--base-url", f"{elsewhere.url}/logs-1-*/_search?size=5&preference="],
                    stdin=io.StringIO(stdin), out=out,
                    environment={cli.TOKEN_VARIABLE: RUN_KEY, cli.PLATFORM_VARIABLE: relay.url, cli.ROUND_VARIABLE: "7"})

    assert (code, out.getvalue()) == (cli.USAGE_ERROR, "") and "--base-url" in capsys.readouterr().err
    assert elsewhere.seen == relay.seen == [], "a bot read another range's logs from Elasticsearch this way"


@pytest.mark.parametrize("path, status", [
    ("/api/rounds/7/attack/terminal/", 403), ("/api/rounds/7/attack%2Fterminal/", 403), ("/api/rounds/7/%61ttack/terminal/", 403),
    ("/api/rounds/7/attack/state/", 200),
])
def test_the_relay_passes_on_only_what_the_step_allows_however_the_path_is_written(listener, path, status):
    platform, refused = listener(), []
    relay = Relay(platform.url, PLAYER_TOKEN, RUN_KEY, {"side": "attack",
        "pace": {"per_window": 10, "window_s": 300, "min_gap_s": 0},
        "allowance": {"operations": ["attack_state", "attack_fire_case"], "cases": ["*"]}}, report=refused.append)
    connection = http.client.HTTPConnection(urlsplit(relay.start()).netloc, timeout=10)
    try:
        connection.request("GET", path, headers={"Authorization": f"Bearer {RUN_KEY}"})
        answer = connection.getresponse()
        body = json.loads(answer.read())
    finally:
        connection.close()
        relay.stop()

    assert answer.status == status
    if status == 403:
        assert body["errors"][0]["code"] == "not_at_this_step" and platform.seen == [] and len(refused) == 1
    else:
        assert [seen["path"] for seen in platform.seen] == [path] and refused == []


ENVIRONMENT_DUMPING_CLAUDE = """#!/usr/bin/env python3
import json
import os
import sys
import urllib.request

first = True
for line in sys.stdin:
    said = json.loads(line)["message"]["content"]
    if first:
        first = False
        with open(DUMP_PATH, "w") as dump:
            json.dump({"argv": sys.argv, "environment": dict(os.environ)}, dump)
        asked = urllib.request.Request(
            os.environ["CR_PLATFORM_URL"] + "/api/rounds/" + os.environ["CR_ROUND"] + "/events/?" + CHILD_MARK,
            headers={"Authorization": "Bearer " + os.environ["CR_PLAYER_TOKEN"]})
        urllib.request.urlopen(asked, timeout=10).read()
        told = ("holding " + os.environ["CLAUDE_CODE_OAUTH_TOKEN"] + " and " + LAUNCHER_KEY + " and "
                + os.environ["CR_PLAYER_TOKEN"])
        print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": told}]}}), flush=True)
    answer = CLOSING if "The round has ended" in said else "진행 중입니다."
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
                      "total_cost_usd": 0.01, "result": answer}), flush=True)
"""


def test_a_played_bot_never_holds_the_player_token_or_the_launcher_key_and_its_notes_show_no_key(
        listener, tmp_path, monkeypatch):
    platform, fake, dump = listener(), tmp_path / "claude", tmp_path / "given.json"
    fake.write_text(ENVIRONMENT_DUMPING_CLAUDE.replace("DUMP_PATH", repr(str(dump)))
                    .replace("CHILD_MARK", repr(CHILD_MARK)).replace("LAUNCHER_KEY", repr(LAUNCHER_KEY))
                    .replace("CLOSING", repr("검색 파라미터로 계정 테이블을 노렸습니다.")))
    fake.chmod(0o755)
    monkeypatch.setattr(launcher, "CLAUDE", str(fake))
    platform.on("GET", "/api/rounds/7/attack/state/",
                lambda: {"phase": "ended", "end_reason": "time"} if dump.exists() else {"phase": "running"})
    platform.on("GET", "/api/rounds/7/events/", {"events": [], "next": 0})
    settings = launcher.Settings(platform.url, LAUNCHER_KEY, CREDENTIAL, 1, 5.0, 60.0, (None,))
    claimed = {"run": 4, "round": 7, "side": "attack", "step": "1", "token": PLAYER_TOKEN, "model": "claude-haiku-5-5",
               "budget_usd": 2.0, "max_turns": 200, "pace": {"per_window": 10, "window_s": 300, "min_gap_s": 0},
               "allowance": {"operations": ["attack_state"], "cases": ["*"]}, "prompt": {"side": "attacker"}, "watch_s": 0.2}

    played = threading.Thread(target=launcher.played, args=(settings, claimed, None))
    played.start()
    played.join(30)

    assert not played.is_alive()
    given = json.loads(dump.read_text())
    run_key = given["environment"][cli.TOKEN_VARIABLE]
    assert run_key and not [secret for secret in (PLAYER_TOKEN, LAUNCHER_KEY) if secret in dump.read_text()]
    assert not [word for word in given["argv"] if CREDENTIAL in word or run_key in word], "every account reads a command line"
    assert [seen["authorization"] for seen in platform.seen if seen["raw_path"].endswith(CHILD_MARK)] == [
        f"Bearer {PLAYER_TOKEN}"]
    notes = [note["text"] for seen in platform.seen if seen["path"] == "/api/bot-runs/4/notes/"
             for note in seen["body"]["notes"]]
    assert f"holding {launcher.HIDDEN} and {launcher.HIDDEN} and {launcher.HIDDEN}" in notes
    assert not [text for text in notes for secret in (CREDENTIAL, LAUNCHER_KEY, run_key, PLAYER_TOKEN) if secret in text]
