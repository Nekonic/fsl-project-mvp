import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from sandbox import crs
from telemetry import elastic
from tests import nginx_container
from tests.shimmed import Host

ROOT = Path(__file__).resolve().parents[2]
ROLES = ROOT / "deploy/roles"
SITE = 'server { listen 127.0.0.1:81; access_log off; if ($arg_site) { rewrite ^ /$arg_site last; } location / { return 200; }\n' \
       'location = /400 { return 400; } location = /403 { return 403; } location = /404 { return 404; } location = /418 { return 418; } }\n'


@pytest.fixture(scope="module")
def waf(tmp_path_factory):
    box = Host(tmp_path_factory.mktemp("box"), ip="", rsyslogd="", systemctl="")
    box.write("etc/slot.env", "GATEWAY=127.0.0.1\nLOG_SERVER=\nSITE=w1.range.test\nSITE_UPSTREAM=127.0.0.1:81\n")
    box.write("usr/local/share/slot/log-shipper.conf")
    box.at("etc/rsyslog.d").mkdir()
    booted = box.run((ROLES / "waf/slot-boot").read_text())
    assert booted.returncode == 0, booted.stderr
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                    "-subj", "/CN=edge", "-keyout", box.at("privkey.pem"), "-out", box.at("fullchain.pem")],
                   capture_output=True, check=True)
    edge = (ROLES / "infra/edge.conf").read_text().replace("@router@:443", "443").replace(
        "@router@:80", "127.0.0.1:8080").replace("@waf@", "127.0.0.1")
    files = {
        "conf.d/default.conf": re.sub(r"(?m)^modsecurity\S* .*;$", "", (ROLES / "waf/sites.conf").read_text()),
        "edge.conf": f"pid /run/edge.pid;\nevents {{}}\nhttp {{\n{edge}\n}}\n",
        **{f"edge-tls/{name}": box.at(name).read_text() for name in ("fullchain.pem", "privkey.pem")},
        **{f"slot/{one.name}": one.read_text() for one in box.at("etc/nginx/slot").iterdir()},
        "edge-customers.conf": "",
        "defence/http.conf": SITE + "limit_req_zone $arg_from zone=each:1m rate=1r/m;\n",
        "defence/server.conf": 'if ($arg_waf) { return 403; }\nproxy_intercept_errors on;\nerror_page 418 =403 /other;\n'
                               'limit_req zone=each burst=1 nodelay;\n',
    }
    start = "cp -r /given/* /etc/nginx/\nnginx -c /etc/nginx/edge.conf\nexec nginx -g 'daemon off;'"
    with nginx_container.running(tmp_path_factory.mktemp("waf"), files, start, [80, 443]) as served:
        yield served


def last_line(waf, log):
    return json.loads(nginx_container.docker("exec", waf.name, "tail", "-n1", f"/var/log/nginx/{log}.json"))


def logged(waf, path, **headers):
    return waf.read(path, port=80, **headers).status, last_line(waf, "access")


@pytest.mark.parametrize("path,status,upstream", [
    ("/", 200, "200"), ("/?site=404", 404, "404"), ("/?site=403", 403, "403"), ("/?site=400", 400, "400"),
    ("/?waf=1", 403, ""), ("/?site=418", 403, "418 : 200"), ('/?q="', 200, "200"),
])
def test_the_waf_s_access_log_calls_refused_only_what_the_waf_refused_as_the_platform_does(waf, path, status, upstream):
    answered, line = logged(waf, path)

    assert (answered, line["status"], line["request"]) == (status, status, f"GET {path} HTTP/1.1")
    assert line["refused"] is crs.refused_by_waf(status, upstream)
    assert elastic.normalize("es1", {**line, "event": {"module": "nginx_access"}}) == []


@pytest.mark.parametrize("sent,kept", [
    ("0f3c" * 8, True), ("1b4e28ba-2fa1-11d2-883f-0016d3cca427", True), ("x" * 128, True), ("x" * 129, False),
    ('a1"} {"', False), ("a1, a1", False), ("\\" * 64, False),
])
def test_a_marker_the_platform_could_not_have_made_is_left_out_of_the_waf_s_access_line(waf, sent, kept):
    assert logged(waf, "/", X_Request_ID=sent)[1]["request_id"] == (sent if kept else "")


@pytest.mark.parametrize("path, status, site_status", [("/", 200, "200"), ("/?site=403", 403, "403"), ("/?waf=1", 403, "")])
def test_the_edge_names_the_address_a_request_came_from_and_keeps_from_its_client_whether_the_waf_refused_it(
        waf, path, status, site_status):
    answer = waf.read(path, port=443, X_Forwarded_For="203.0.113.9")
    record, line = last_line(waf, "edge-record"), last_line(waf, "access")

    assert (answer.status, record["status"], record["site_status"]) == (status, status, site_status)
    assert record["client_ip"] == line["client_ip"] not in ("203.0.113.9", "127.0.0.1")
    assert "X-Upstream-Status" not in answer.headers
    assert waf.read(path, port=80).headers.get("X-Upstream-Status", "") == site_status


def test_a_request_the_waf_refused_before_its_limit_is_answered_403_and_never_by_the_limit_too(waf):
    refused = [logged(waf, "/?waf=1&from=a") for _ in range(4)]
    limited = [logged(waf, "/?from=b") for _ in range(4)]

    assert [(status, line["refused"]) for status, line in refused] == [(403, True)] * 4
    assert [(status, line["refused"]) for status, line in limited] == [(200, False)] * 2 + [(503, False)] * 2


def test_x_forwarded_for_names_the_client_only_when_the_range_s_edge_proxy_sent_the_request():
    processors = json.loads((ROOT / "deploy/elastic/ingest-pipeline.json").read_text())["processors"]
    moved = [step["set"]["if"] for step in processors if step.get("set", {}).get("field") == "src_ip"]
    topology = yaml.safe_load((ROOT / "deploy/range/topology.yaml").read_text())
    [edge] = [port["address"] for node in topology["nodes"].values() for port in node.get("ports") or ()
              if port.get("sensor")]

    assert elastic.PROXY_ADDRESSES == (edge,)
    assert moved and all(f"ctx.src_ip == '{edge}' &&" in condition and "||" not in condition for condition in moved)
