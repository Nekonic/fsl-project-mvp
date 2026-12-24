import json
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from cr.config import WafConfig
from sandbox import crs
from sandbox.runner import Ran
from tests import nginx_container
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
            sent.write(json.dumps([self.command, self.path, *map(self.headers.get_all, ("Host", "X-Request-ID", "X-Forwarded-For")),
                                   body.decode()]).encode() + b"\\n")
        status, site = 403, ""
        if "union" in self.path:
            with open(audit, "a") as told:
                told.write(json.dumps({"transaction": {"request": {"headers": dict(self.headers)}, "messages": [
                    {"message": "SQL Injection", "details": {"ruleId": "942100"}}]}}) + "\\n")
        else:
            site = http.client.HTTPConnection(re.search(r"proxy_pass http://([^;]+);", conf)[1])
            site.request(self.command, "/", headers={"X-Request-ID": self.headers["X-Request-ID"]})
            status = site = site.getresponse().status
        line = re.search(r'log_format answers escape=json "(.*)";', conf)[1]
        said = {"$realip_remote_port": self.client_address[1], "$status": status, "$upstream_status": site}
        with open(re.search(r"access_log (\\S+) answers;", conf)[1], "a") as answers:
            answers.write(re.sub(r"\\$\\w+", lambda name: str(said.get(name[0], "")), line) + "\\n")
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()
    do_GET = do_POST = do_PUT = answer
address, _, port = re.search(r"listen (\\S+) default_server;", conf)[1].partition(":")
serving = http.server.ThreadingHTTPServer((address, int(port)), Waf)
if os.fork(): raise SystemExit(0)
os.setsid()
open(named("pid"), "w").write(str(os.getpid()))
[os.dup2(os.open(os.devnull, os.O_RDWR), stream) for stream in (0, 1, 2)]
serving.serve_forever()
"""
PROBES = [
    {"marker": "probe-1", "method": "GET", "host": "w1.range.fsl.aps.or.kr", "path": '/s/?q=1%27&x=a"b\\c',
     "source": "73.0.0.11", "headers": {"Host": "evil", "Content-Length": "9", "X-Request-ID": "recorded",
                                        "x-forwarded-for": "127.0.0.1"},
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
        ["GET", '/s/?q=1%27&x=a"b\\c', ["w1.range.fsl.aps.or.kr"], ["probe-1"], ["73.0.0.11"], ""],
        ["POST", "/login/", ["localhost"], ["probe-2"], None, "@/etc/passwd\nnext"],
        ["PUT", "/../up", ["localhost"], ["probe-3"], None, ""],
        ["GET", "/t/{{7*7}}/[1-3]", ["localhost"], ["probe-4"], None, ""],
        ["GET", "/?id=1+union+select", ["localhost"], ["probe-5"], None, ""]]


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


SITE = """events {}
http { limit_req_zone $server_port zone=late:1m rate=1r/m;
server { listen 127.0.0.1:@port@; location / { return 200; } location /gone { return 404; } location /out { return 444; }
location /late { limit_req zone=late burst=1; try_files /none =404; } } }
"""
DEFENCE = """location /waf/404 { return 404; } location /waf/444 { return 444; } location /waf/503 { return 503; }
location /waf/302 { return 302 /; } location /waf/200 { return 200 blocked; }
location /waf/499 { return 499; } location /waf/499/said { return 499 said; }
location /waits { limit_req zone=two burst=1; limit_conn all 1; proxy_pass http://site; }
location /waf/empty { } location /waf/allow { allow all; } location /waf/methods { limit_except GET { allow 127.0.0.1; } }
client_header_buffer_size 512; large_client_header_buffers 2 512;
location /slow { limit_req zone=one; limit_req_status 444; proxy_pass http://site; }
if ($http_x_forwarded_proto != https) { return 301 https://$host$request_uri; }
location /gone/headed { add_header X-Mine 1; proxy_pass http://site; }
location /kept/office { allow 10.30.0.0/24; allow 127.0.0.1; deny all; proxy_pass http://site; }
location /kept/customer { allow 73.0.0.11; deny all; proxy_pass http://site; }
location /kept/loopback { if ($remote_addr != 127.0.0.1) { return 404; } proxy_pass http://site; }
"""
LIMIT = "".join(f"limit_req_zone $binary_remote_addr zone={zone}:1m rate=1r/m;\n" for zone in ("one", "two", "site"))
LIMIT += "limit_conn_zone $server_name zone=all:1m;\nlimit_req_dry_run off;\nlimit_conn_dry_run on;\n"
FLOOD = "limit_req zone=site burst=1 nodelay;\n", "limit_req zone=site;\nlimit_req_dry_run \"OFF\";\nlimit_conn all 1;\n"
MARKER_LOST = 'map $args $http_x_request_id { default ""; }\n', "set $http_x_request_id x;\n"
LONG = "/?q=" + "%EC%84%9C" * 80
ANSWERED = {
    "/": (200, False), "/gone": (404, False), "/gone/headed": (404, False), "/out": (502, False), "/slow": (200, False),
    "/slow/again": (200, False), "/waf/404": (404, True), "/waf/444": (444, True), "/waf/503": (503, True),
    "/waf/302": (302, True), "/waf/200": (200, True), "/waf/empty/": (404, True), "/waf/allow/": (404, True),
    "/waf/methods/": (404, True), LONG: (414, True), "/waf/499": (499, True), "/waf/499/said": (499, True),
    "/waits": (200, False), "/waits/again": (200, False), "/late": (404, False), "/late/again": (499, False),
    "/kept/office": (403, True), "/kept/customer": (200, False), "/kept/loopback": (404, True)}


def test_real_nginx_tells_the_waf_s_own_answers_from_the_site_s_behind_any_limit_and_whatever_the_files_set(tmp_path, monkeypatch):
    monkeypatch.setattr(crs, "PROBE_TIMEOUT", 2)
    template = re.sub(r"(?m)^\s*(?:load_module|modsecurity\S*) .*;$", "", (WAF / "probe.conf").read_text())
    config = replace(LIVE, files=("/cr/sites/http.conf", "/cr/sites/server.conf"), tree="/cr/tree", sites="/cr/sites",
                     scratch="/cr/scratch", probe_template="/cr/probe.conf")
    given = {"cr/tree/modsecurity.conf": "", "cr/sites/http.conf": "", "cr/sites/server.conf": "",
             "cr/probe.conf": template, "cr/site.conf": SITE,
             "python3": '#!/bin/sh\nsed "s/@port@/$3/" /cr/site.conf > /cr/laid.conf\nexec nginx -g "daemon off;" -c /cr/laid.conf\n'}
    start = "cp -r /given/cr /cr\ninstall -m 0755 /given/python3 /usr/local/bin/python3\nexec nginx -g 'daemon off;'"
    with nginx_container.running(tmp_path, given, start, [80]) as box:
        def gateway(argv, stdin=None, timeout=60.0):
            ran = subprocess.run(["docker", "exec", "-i", box.name, *argv], input=stdin or "", capture_output=True, text=True)
            return Ran(ran.returncode, ran.stdout + ran.stderr)

        for number, (http, server) in enumerate((("", ""), MARKER_LOST, ("", FLOOD[0]), ("", FLOOD[1])), start=1):
            found = crs.scratch_test(dict(zip(config.files, (http + LIMIT, server + DEFENCE))), gateway, config, number,
                                     [{"marker": path, "path": path, "source": "73.0.0.11"} for path in ANSWERED])

            assert {path: (one["status"], one["refused"]) for path, one in found.items()} == ANSWERED
        with pytest.raises(crs.WafRefused, match='duplicate "realip_remote_port" variable'):
            crs.scratch_test({config.files[1]: "set $realip_remote_port 1;\n"}, gateway, config, 9, [])


def test_two_requests_from_one_source_port_keep_their_own_answers_in_the_order_they_were_sent():
    heard = "0 40000 404 0\n1 40000 403 0\n2 40002 200 0\n3 40000 200 0\n"
    logged = "40000|404|404\n40000|403|\n40002|200|200\n40000|200|200\n"

    found = crs.replayed_answers(heard, logged, [{"marker": name} for name in ("late", "blocked", "other", "last")])

    assert {name: (one["status"], one["refused"]) for name, one in found.items()} == {
        "late": (404, False), "blocked": (403, True), "other": (200, False), "last": (200, False)}
