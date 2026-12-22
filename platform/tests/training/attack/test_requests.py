import http.server
import os
import subprocess
import threading

import pytest
import requests

from testing.fakerange import RU
from tests.shape import refused
from training.attack import actions as service
from training.attack import tools
from training.models import Action

pytestmark = pytest.mark.django_db

SEARCH = {"method": "GET", "path": "/search/"}


def test_a_request_leaves_the_box_with_the_platform_s_marker_and_is_kept_whole(press, cloud):
    answer = press("requests/", {
        "method": "POST", "path": "/search/", "query": {"q": "it's"}, "body": "a=1",
        "headers": {"X-Request-ID": "forged", "Host": "evil.test", "Accept": "text/html"}})

    body = answer.json()
    action = Action.objects.get(pk=body["action"])
    [sent] = cloud.box.matching("cr.status=")
    given = {value for flag, value in zip(sent.argv, sent.argv[1:]) if flag == "-H"}
    assert given == {"Expect:", f"X-Request-ID: {action.marker}", "Host: w1.range.fsl.aps.or.kr", "Accept: text/html"}
    assert (sent.argv[-1], sent.stdin) == ("https://w1.range.fsl.aps.or.kr/search/?q=it%27s", "a=1")
    assert (answer.status_code, body["status"], body["body"], body["truncated"], body["marker"]) == (
        200, 200, "<p>hello</p>", False, action.marker)
    assert ["Server", "nginx"] in body["headers"]
    assert (action.kind, action.correlation, action.source_ip, action.malicious) == ("request", "marker", RU, None)
    assert action.meta == {"method": "POST", "path": "/search/", "host": "w1.range.fsl.aps.or.kr", "status": 200,
                           "query": {"q": "it's"}, "headers": {"Accept": "text/html"}, "body": "a=1"}


@pytest.mark.parametrize("changed, code, path", [
    ({"host": "w2.range.fsl.aps.or.kr"}, "invalid_choice", "host"),
    ({"path": "search/"}, "invalid", "path"),
    ({"path": "/search/ HTTP/1.1"}, "invalid", "path"),
    ({"path": "/search/\r\nX-Other: b"}, "invalid", "path"),
    ({"headers": {"X-Note": "a\r\nX-Other: b"}}, "invalid", "headers.X-Note"),
    ({"headers": {"X Note": "a"}}, "invalid", "headers.X Note"),
])
def test_a_request_that_would_not_go_out_as_written_is_refused_by_field_and_never_sent(press, cloud, changed, code,
                                                                                       path):
    refused(press("requests/", {**SEARCH, **changed}), 400, code, path)

    assert cloud.box.matching("cr.status=") == []


def test_a_request_that_never_reaches_the_target_is_the_box_s_fault_and_no_action(press, attacker, cloud):
    cloud.box.answer("cr.status=", "curl: (7) Failed to connect\ncr.status=000\n", 7)

    refused(press("requests/", SEARCH), 503, "attacker_unavailable")

    assert not Action.objects.filter(round=attacker.round).exists()


def test_a_long_answer_is_cut_and_says_so(press, cloud):
    cloud.box.answer("cr.status=", "HTTP/1.1 200 OK\r\n\r\n" + "x" * (service.BODY_LIMIT + 5) + "\ncr.status=200\n")

    body = press("requests/", SEARCH).json()

    assert (body["truncated"], len(body["body"])) == (True, service.BODY_LIMIT)


IMAGE = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\xfe\x80\r\n\r\n\xc3"
AS_WRITTEN = "/static/../item[1-3]/{{7*7}}?q=%27"
NO_PROXY = {name: value for name, value in os.environ.items() if not name.lower().endswith("_proxy")}


@pytest.fixture
def site():
    seen = []

    class Site(http.server.BaseHTTPRequestHandler):
        def answered(self):
            seen.append((self.command, self.path, self.rfile.read(int(self.headers.get("Content-Length") or 0))))
            self.send_response(302)
            self.send_header("Location", "/next/")
            self.send_header("Content-Length", str(len(IMAGE)))
            self.end_headers()
            self.wfile.write(IMAGE)

        do_GET = do_POST = answered

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", seen
    server.shutdown()
    server.server_close()


def ran(argv, folder, stdin=None) -> bytes:
    done = subprocess.run(argv, input=stdin, capture_output=True, timeout=10, env=NO_PROXY, cwd=folder)
    assert done.returncode == 0 and list(folder.iterdir()) == [], (done.stderr, list(folder.iterdir()))
    return done.stdout


def test_curl_sends_a_request_as_written_and_its_whole_answer_is_read_back(site, tmp_path):
    base, seen = site

    argv = tools.request_argv("POST", f"{base}{AS_WRITTEN}", {"X-Note": "a"}, True, 5)
    answer = tools.answered(ran(argv, tmp_path, b"@/etc/hostname"))

    assert seen == [("POST", AS_WRITTEN, b"@/etc/hostname")]
    assert (answer.status, answer.body) == (302, IMAGE) and ("Location", "/next/") in answer.headers


@pytest.mark.parametrize("keep_answer", [False, True])
def test_curl_sends_a_declared_case_as_written_and_tells_its_status(site, tmp_path, keep_answer):
    base, seen = site
    prepared = requests.Request("GET", base).prepare()
    prepared.url = f"{base}{AS_WRITTEN}"

    said = ran(tools.curl_argv(prepared, 5, keep_answer), tmp_path)

    assert seen == [("GET", AS_WRITTEN, b"")]
    assert (tools.status(said.decode("latin-1")), IMAGE in said) == (302, keep_answer)


def test_curl_fetches_a_form_page_with_the_path_as_written(site, tmp_path):
    base, seen = site

    ran(tools.fetch_argv(f"{base}/item[1-3]/{{a,b}}", 5), tmp_path)

    assert seen == [("GET", "/item[1-3]/{a,b}", b"")]
