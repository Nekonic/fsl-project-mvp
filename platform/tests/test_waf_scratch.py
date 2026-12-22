import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from cr.config import WafConfig
from sandbox import crs
from sandbox.runner import Ran
from tests.shimmed import MOVED, Host

WAF = Path(__file__).resolve().parents[2] / "deploy/roles/waf"
LIVE = WafConfig()
SETUP, *_, SERVER = LIVE.files

SCRATCH_NGINX = """
import http.client, http.server, json, os, re, signal, sys
argv, root = sys.argv[1:], os.environ["ROOT"]
conf = open(argv[argv.index("-c") + 1]).read()
def named(directive, text=conf): return re.search(rf"^\\s*{directive} (\\S+?);?$", text, re.M)[1]
if "-t" in argv: raise SystemExit(0)
if "-s" in argv: raise SystemExit(os.kill(int(open(named("pid")).read()), signal.SIGTERM))
if os.path.exists(root + "/broken"): raise SystemExit("nginx: [emerg] bind() failed")
audit = named("SecAuditLog", open(named("modsecurity_rules_file")).read())
class Waf(http.server.BaseHTTPRequestHandler):
    def log_message(self, *said): pass
    def answer(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        with open(root + "/sent", "ab") as sent:
            sent.write(json.dumps([self.command, self.path, self.headers.get_all("Host"), self.headers.get_all("X-Request-ID"),
                                   body.decode()]).encode() + b"\\n")
        status, headers = 403, {}
        if "union" in self.path:
            with open(audit, "a") as told:
                told.write(json.dumps({"transaction": {"request": {"headers": dict(self.headers)}, "messages": [
                    {"message": "SQL Injection", "details": {"ruleId": "942100"}}]}}) + "\\n")
        else:
            site = http.client.HTTPConnection(re.search(r"proxy_pass http://([^;]+);", conf)[1])
            site.request(self.command, "/", headers={"X-Request-ID": self.headers["X-Request-ID"]})
            status = site.getresponse().status
            headers = {"%s": str(status)} if "%s" in conf else {}
        self.send_response(status)
        for name, value in {**headers, "Content-Length": "0"}.items(): self.send_header(name, value)
        self.end_headers()
    do_GET = do_POST = do_PUT = answer
address, _, port = re.search(r"listen (\\S+) default_server;", conf)[1].partition(":")
serving = http.server.ThreadingHTTPServer((address, int(port)), Waf)
if os.fork(): raise SystemExit(0)
os.setsid()
open(named("pid"), "w").write(str(os.getpid()))
[os.dup2(os.open(os.devnull, os.O_RDWR), stream) for stream in (0, 1, 2)]
serving.serve_forever()
""" % (crs.UPSTREAM_HEADER, crs.UPSTREAM_STATUS_LINE)
PROBES = [
    {"marker": "probe-1", "method": "GET", "host": "w1.range.fsl.aps.or.kr", "path": '/s/?q=1%27&x=a"b\\c',
     "headers": {"Host": "evil", "Content-Length": "9", "X-Request-ID": "recorded"},
     "response": {"status": 200, "body": "<p>hi</p>"}},
    {"marker": "probe-2", "method": "POST", "path": "/login/", "body": "@/etc/passwd\nnext", "response": {"status": 403}},
    {"marker": "probe-3", "method": "PUT", "path": "/../up", "body": "", "response": {"status": 302}},
    {"marker": "probe-4", "method": "GET", "path": "/t/{{7*7}}/[1-3]", "response": None},
    {"marker": "probe-5", "method": "GET", "path": "/?id=1+union+select", "response": {"status": 200}},
]


@pytest.fixture
def waf(tmp_path):
    host = Host(tmp_path)
    host.write("nginx.py", SCRATCH_NGINX)
    host.command("shims/nginx", f'exec {sys.executable} "$ROOT/nginx.py" "$@"')
    for path in LIVE.files:
        host.write(path, "# live\n")
    host.write(f"{LIVE.tree}/modsecurity.conf", MOVED.sub(f"{tmp_path}/", (WAF / "modsecurity.conf").read_text()))
    host.write(LIVE.probe_template, (WAF / "probe.conf").read_text())
    host.write(LIVE.probe_upstream, f"import time\ntime.sleep(0.5)\n{(WAF / 'probe-upstream.py').read_text()}")
    host.config = replace(LIVE, files=tuple(str(host.at(path)) for path in LIVE.files), **{
        name: str(host.at(getattr(LIVE, name))) for name in ("tree", "sites", "scratch", "probe_template", "probe_upstream")})

    def gateway(argv, stdin=None, timeout=60.0):
        ran = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout, env=host.env)
        return Ran(ran.returncode, ran.stdout + ran.stderr)

    host.gateway = gateway
    return host


def test_a_rule_test_replays_each_request_as_recorded_and_tells_the_site_s_own_403_from_the_waf_s(waf):
    found = crs.scratch_test({str(waf.at(SERVER)): "# tried\n"}, waf.gateway, waf.config, 1, PROBES)

    assert {marker: (answer["status"], answer["refused"]) for marker, answer in found.items()} == {
        "probe-1": (200, False), "probe-2": (403, False), "probe-3": (302, False), "probe-4": (200, False),
        "probe-5": (403, True)}
    assert {marker: answer["alerts"] for marker, answer in found.items()} == {
        **{probe["marker"]: [] for probe in PROBES}, "probe-5": [{"rule": "942100", "signature": "SQL Injection"}]}
    assert [json.loads(line) for line in waf.at("sent").read_text().splitlines()] == [
        ["GET", '/s/?q=1%27&x=a"b\\c', ["w1.range.fsl.aps.or.kr"], ["probe-1"], ""],
        ["POST", "/login/", ["localhost"], ["probe-2"], "@/etc/passwd\nnext"],
        ["PUT", "/../up", ["localhost"], ["probe-3"], ""], ["GET", "/t/{{7*7}}/[1-3]", ["localhost"], ["probe-4"], ""],
        ["GET", "/?id=1+union+select", ["localhost"], ["probe-5"], ""]]


def test_a_rule_test_leaves_the_live_waf_and_the_log_it_ships_as_they_were(waf):
    def live():
        return {path: path.read_text() for tree in ("etc", "var/log") for path in waf.at(tree).rglob("*") if path.is_file()}

    before = live()
    crs.scratch_test({str(waf.at(SETUP)): "# tried\n"}, waf.gateway, waf.config, 1, PROBES)

    assert live() == before and list(waf.at(LIVE.scratch).iterdir()) == []


def test_a_rule_test_whose_waf_does_not_start_is_refused_instead_of_marking_every_request(waf):
    waf.write("broken")

    with pytest.raises(crs.WafRefused, match="did not start"):
        crs.scratch_test({}, waf.gateway, waf.config, 1, PROBES)
    assert list(waf.at(LIVE.scratch).iterdir()) == []
