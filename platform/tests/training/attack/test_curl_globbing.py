import http.server
import os
import shutil
import subprocess
import threading
from types import SimpleNamespace

import pytest

from training.attack import tools

GLOBBED_PATHS = ("/search/{{7*7}}", "/item[1-3]")
NO_PROXY = {name: value for name, value in os.environ.items() if not name.lower().endswith("_proxy")}


def every_curl_argv(url):
    prepared = SimpleNamespace(method="GET", headers={}, body=None, url=url)
    return {"request": tools.request_argv("GET", url, {}, False, 5),
            "case": tools.curl_argv(prepared, 5),
            "fetch": tools.fetch_argv(url, 5)}


@pytest.mark.parametrize("path", GLOBBED_PATHS)
def test_every_curl_the_platform_builds_turns_url_globbing_off_and_keeps_the_path_as_written(path):
    url = f"https://w1.range.fsl.aps.or.kr{path}"
    for name, argv in every_curl_argv(url).items():
        assert "--globoff" in argv, name
        assert argv[-1] == url, name


class Counted(http.server.BaseHTTPRequestHandler):
    seen: list[str] = []

    def do_GET(self):
        Counted.seen.append(self.path)
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.mark.skipif(shutil.which("curl") is None, reason="curl is not installed here")
@pytest.mark.parametrize("path", GLOBBED_PATHS)
def test_a_path_with_braces_or_brackets_leaves_curl_as_one_request_with_that_path(path):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Counted)
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    try:
        for name, argv in every_curl_argv(f"http://127.0.0.1:{server.server_address[1]}{path}").items():
            Counted.seen = []
            ran = subprocess.run(argv, capture_output=True, text=True, timeout=10, env=NO_PROXY)
            assert ran.returncode == 0, (name, ran.stderr)
            assert Counted.seen == [path], name
    finally:
        server.shutdown()
        server.server_close()
