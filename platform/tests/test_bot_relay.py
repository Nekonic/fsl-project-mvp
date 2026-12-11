import http.client
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

import pytest

from bots import cli
from bots.relay import Relay

ROUND = 7
PLAYER_TOKEN = "player-token-placeholder"
RUN_KEY = "run-key-placeholder"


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
                content = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def on(self, method, path, body, status=200):
        self.answers[(method, path)] = (status, body)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def platform():
    listening = Listener()
    yield listening
    listening.close()


@pytest.fixture
def elsewhere():
    listening = Listener()
    yield listening
    listening.close()


def cli_run(argv, environment, stdin=""):
    out = io.StringIO()
    return cli.main(argv, stdin=io.StringIO(stdin), out=out, environment=environment), out.getvalue()


def child_variables(relay_url):
    return {cli.TOKEN_VARIABLE: RUN_KEY, cli.PLATFORM_VARIABLE: relay_url, cli.ROUND_VARIABLE: str(ROUND)}


@pytest.mark.parametrize("argv, stdin", [
    (["attack_state", "--base-url", "{elsewhere}/logs-1-*/_search?size=5&preference="], ""),
    (["call", "--side", "attack", "--base-url", "{elsewhere}/logs-1-*/_search?size=5&preference="],
     json.dumps({"name": "attack_state", "arguments": {}})),
])
def test_a_child_whose_platform_is_the_relay_cannot_send_the_cli_to_another_address(platform, elsewhere, argv,
                                                                                     stdin, capsys):
    asked = [word.replace("{elsewhere}", elsewhere.url) for word in argv]

    code, printed = cli_run(asked, child_variables(platform.url), stdin)

    assert code == cli.USAGE_ERROR and printed == ""
    assert elsewhere.seen == [] and platform.seen == [], (
        "a bot child ran bots.cli with --base-url at Elasticsearch on the compose network and read another slot's logs")
    assert "--base-url" in capsys.readouterr().err


def test_with_no_platform_in_the_environment_the_cli_still_goes_where_base_url_says(platform):
    platform.on("GET", f"/api/rounds/{ROUND}/attack/state/", {"phase": "running"})

    code, printed = cli_run(["attack_state", "--base-url", platform.url],
                            {cli.TOKEN_VARIABLE: PLAYER_TOKEN, cli.ROUND_VARIABLE: str(ROUND)})

    assert code == 0 and json.loads(printed)["body"] == {"phase": "running"}
    assert [(seen["path"], seen["authorization"]) for seen in platform.seen] == [
        (f"/api/rounds/{ROUND}/attack/state/", f"Bearer {PLAYER_TOKEN}")]


def step_play(operations=("attack_state", "attack_fire_case")):
    return {"pace": {"per_window": 10, "window_s": 300, "min_gap_s": 0},
            "allowance": {"operations": list(operations), "cases": ["*"]}}


def sent_as_written(url, path, key=RUN_KEY):
    connection = http.client.HTTPConnection(urlsplit(url).netloc, timeout=10)
    try:
        connection.request("GET", path, headers={"Authorization": f"Bearer {key}"})
        answer = connection.getresponse()
        return answer.status, json.loads(answer.read() or b"null")
    finally:
        connection.close()


@pytest.fixture
def relay(platform):
    refused = []
    running = Relay(platform.url, PLAYER_TOKEN, RUN_KEY, step_play(), report=refused.append)
    url = running.start()
    yield url, refused
    running.stop()


@pytest.mark.parametrize("path", [f"/api/rounds/{ROUND}/attack/terminal/", f"/api/rounds/{ROUND}/attack%2Fterminal/",
                                  f"/api/rounds/{ROUND}/attack%2fterminal/", f"/api/rounds/{ROUND}/%61ttack/terminal/"])
def test_the_relay_refuses_an_operation_the_step_withholds_however_its_path_is_encoded(platform, relay, path):
    url, refused = relay

    status, body = sent_as_written(url, path)

    assert status == 403 and body["errors"][0]["code"] == "not_at_this_step", (
        "waitress decodes %2F before Django routes the path, so an encoded attack/terminal reached the platform as "
        "the terminal grant the step withholds")
    assert platform.seen == [] and len(refused) == 1


def test_the_relay_forwards_an_allowed_call_with_its_path_as_the_child_wrote_it(platform, relay):
    url, _ = relay
    platform.on("GET", f"/api/rounds/{ROUND}/attack/state/", {"phase": "running"})

    status, body = sent_as_written(url, f"/api/rounds/{ROUND}/attack%2Fstate/?after=3")

    assert (status, body) == (200, {"phase": "running"})
    assert [(seen["raw_path"], seen["authorization"]) for seen in platform.seen] == [
        (f"/api/rounds/{ROUND}/attack%2Fstate/?after=3", f"Bearer {PLAYER_TOKEN}")]
