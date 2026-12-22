import json
import re
from pathlib import Path

import pytest
import yaml

from sandbox import crs
from telemetry import elastic
from tests import nginx_container

ROOT = Path(__file__).resolve().parents[2]
SITE = 'server { listen 127.0.0.1:81; access_log off; if ($arg_site) { rewrite ^ /$arg_site last; } location / { return 200; }\n' \
       'location = /400 { return 400; } location = /403 { return 403; } location = /404 { return 404; } location = /418 { return 418; } }\n'


@pytest.fixture(scope="module")
def waf(tmp_path_factory):
    sites = (ROOT / "deploy/roles/waf/sites.conf").read_text()
    files = {
        "conf.d/sites.conf": re.sub(r"(?m)^modsecurity\S* .*;$", "", sites),
        "slot/edge.conf": "map $host $forwarded_for { default $remote_addr; }\nmap $host $forwarded_proto { default http; }\n",
        "slot/upstream.conf": SITE,
        "slot/server_name.conf": "",
        "slot/proxy.conf": "proxy_pass http://127.0.0.1:81;\n",
        "defence/http.conf": "",
        "defence/server.conf": 'if ($arg_waf) { return 403; }\nproxy_intercept_errors on;\nerror_page 418 =403 /other;\n',
    }
    start = ("cp -r /given/slot /given/defence /etc/nginx/; cp /given/conf.d/sites.conf /etc/nginx/conf.d/default.conf\n"
             "exec nginx -g 'daemon off;'")
    with nginx_container.running(tmp_path_factory.mktemp("waf"), files, start, [80]) as served:
        yield served


def logged(waf, path, **headers):
    status = waf.read(path, port=80, **headers).status
    line = nginx_container.docker("exec", waf.name, "tail", "-n1", "/var/log/nginx/access.json")
    return status, json.loads(line)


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


def test_x_forwarded_for_names_the_client_only_when_the_range_s_edge_proxy_sent_the_request():
    processors = json.loads((ROOT / "deploy/elastic/ingest-pipeline.json").read_text())["processors"]
    moved = [step["set"]["if"] for step in processors if step.get("set", {}).get("field") == "src_ip"]
    topology = yaml.safe_load((ROOT / "deploy/range/topology.yaml").read_text())
    [edge] = [port["address"] for node in topology["nodes"].values() for port in node.get("ports") or ()
              if port.get("sensor")]

    assert elastic.PROXY_ADDRESSES == (edge,)
    assert moved and all(f"ctx.src_ip == '{edge}' &&" in condition and "||" not in condition for condition in moved)
