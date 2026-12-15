import json
import re
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from pathlib import Path

import pytest
import yaml

from cr.config import ElasticConfig
from sandbox import crs
from telemetry import edge_log, elastic

ROOT = Path(__file__).resolve().parents[2]
EDGE = ROOT / "deploy/roles/infra/edge.conf"
SITES = ROOT / "deploy/roles/waf/sites.conf"
RELAY = ROOT / "deploy/roles/infra/log-relay.conf"
INSTALL = ROOT / "deploy/roles/infra/install.sh"
FILEBEAT = ROOT / "deploy/filebeat/filebeat.yml"
PIPELINE = ROOT / "deploy/elastic/ingest-pipeline.json"
RECORD = "/var/log/nginx/edge-record.json"
RECORD_LINE = f"access_log {RECORD} edge_record;"
EDGE_FRONT = "@router@:443 ssl default_server"
EDGE_REDIRECT = "@router@:80 default_server"
ORIGIN = "5.188.10.10"


def server_blocks(text: str) -> list[str]:
    return text.split("\nserver {")[1:]


def server(text: str, listen: str) -> str:
    return next(block for block in server_blocks(text) if f"listen {listen}" in block)


def without_locations(block: str) -> str:
    return re.sub(r"\n\s*location [^{]*\{.*?\n    \}", "", block, flags=re.S)


def record_format() -> str:
    return re.search(r"log_format edge_record escape=json '(\{.*\})';", EDGE.read_text())[1]


def marker_kept(given: str) -> str:
    body = re.search(r"map \$http_x_request_id \$edge_marker \{(.*?)\n\}", EDGE.read_text(), re.S)[1]
    [(pattern, value)] = re.findall(r'^\s*"~(.+)" (\S+);', body, re.M)
    assert value == "$http_x_request_id"
    return given if re.search(pattern, given) else ""


def site_status_variable() -> str:
    return "$upstream_http_" + crs.UPSTREAM_HEADER.lower().replace("-", "_")


def filebeat_record_steps() -> list[dict]:
    config = yaml.safe_load(FILEBEAT.read_text())
    [heard] = [each for each in config["filebeat.inputs"] if each.get("type") == "tcp"]
    [steps] = [step["then"] for step in heard["processors"] if "if" in step
               and {"log.syslog.appname": "edge-record"} in [each.get("equals") for each in step["if"]["and"]]]
    return steps


def collected(document: dict) -> dict:
    found = dict(document)
    for step in filebeat_record_steps():
        for moved in step.get("rename", {}).get("fields", []):
            if moved["from"] in found:
                value = found.pop(moved["from"])
                head, _, tail = moved["to"].partition(".")
                found.setdefault(head, {})[tail] = value
        for name, value in step.get("add_fields", {}).get("fields", {}).items():
            found[name] = value
    return found


def recorded(status: int, waf: str = "", site: str = "", request_id: str = "", client: str = ORIGIN) -> dict:
    values = {"$time_iso8601": "2026-12-13T14:00:01+09:00", "$msec": "1797138001.237", "$remote_addr": client,
              "$host": "w1.range.fsl.aps.or.kr", "$request": "GET /posts/?q=1 HTTP/1.1", "$status": str(status),
              "$upstream_status": waf, site_status_variable(): site, "$edge_marker": marker_kept(request_id),
              "$request_time": "0.012", "$upstream_response_time": "0.010" if waf else ""}
    line = record_format()
    for name in sorted(values, key=len, reverse=True):
        line = line.replace(name, values[name])
    return collected(json.loads(line))


def test_the_edge_records_every_request_on_both_its_ports_beside_the_lines_kibana_shows():
    text = EDGE.read_text()
    front, redirect = server(text, EDGE_FRONT), server(text, EDGE_REDIRECT)

    assert RECORD_LINE in front and RECORD_LINE in redirect, (
        "user-orders #210: the judge reads every request the edge passed or answered, from the edge, not the WAF")
    assert text.count(RECORD_LINE) == 2 and f"{RECORD} edge_record if=" not in text
    assert "access_log /var/log/nginx/edge-access.json edge if=$edge_answered;" in front
    assert "access_log /var/log/nginx/edge-access.json edge if=$edge_answered;" in redirect
    assert "access_log syslog:server=unix:/dev/log,tag=cr_notice,nohostname edge_notice if=$edge_notice;" in front
    assert "access_log off;" in server(text, "127.0.0.1:8443 ssl")


def test_the_waf_names_the_site_s_status_on_every_answer_at_the_level_the_defence_s_server_file_shares():
    text = SITES.read_text()
    [site] = server_blocks(text)
    level = without_locations(site)

    assert text.count(crs.UPSTREAM_STATUS_LINE) == 1
    assert crs.UPSTREAM_STATUS_LINE in level, (
        "an add_header in the defence's server.conf sits at this level and adds to it; one at the http level "
        "would be dropped by it, and a location's own would drop the defence's")
    assert "include /etc/nginx/defence/server.conf;" in level
    assert crs.UPSTREAM_STATUS_LINE.endswith(" always;"), "nginx adds a header to a 403 it makes only with always"


def test_the_edge_records_the_waf_s_upstream_header_and_keeps_it_from_the_client():
    front = server(EDGE.read_text(), EDGE_FRONT)

    assert f"proxy_hide_header {crs.UPSTREAM_HEADER};" in front
    assert f'"site_status":"{site_status_variable()}"' in record_format()
    assert '"waf_status":"$upstream_status"' in record_format()
    assert '"client_ip":"$remote_addr"' in record_format() and "set_real_ip_from" not in EDGE.read_text(), (
        "the edge takes the address the connection came from, the origin kali sent from, never a header")


@pytest.mark.parametrize(("status", "waf", "site", "refused", "upstream", "limited"), [
    (200, "200", "200", False, True, False),
    (403, "403", "403", False, True, False),
    (403, "403", "", True, False, False),
    (403, "403", "200", True, True, False),
    (400, "400", "", True, False, False),
    (400, "", "", True, False, False),
    (429, "429", "", False, False, True),
    (503, "503", "", False, False, True),
    (503, "503", "503", False, True, False),
    (301, "", "", False, False, False),
])
def test_an_edge_record_tells_the_waf_s_and_the_edge_s_own_answers_from_the_site_s(status, waf, site, refused,
                                                                                    upstream, limited):
    document = recorded(status, waf=waf, site=site)
    record = elastic.access_record("e1", document)
    request = edge_log.OriginRequest(id="e1", at=record["at"], ip=ORIGIN, method="GET", host=record["host"],
                                     path="/posts/?q=1", status=record["status"], upstream=record["upstream"])

    assert (record["status"], record["refused"], record["upstream"], request.limited) == (
        status, refused, upstream, limited)
    assert record["refused"] == crs.refused_by_waf(status, site), "the live record and the replay judge alike"
    assert bool(elastic.normalize("e1", document)) is refused


def test_an_edge_record_reaches_the_platform_with_the_origin_the_marker_and_its_time_to_the_millisecond():
    document = recorded(403, waf="403", request_id="action-9")
    record = elastic.access_record("e2", document)

    assert document["event"] == {"module": elastic.EDGE_MODULE}
    assert (record["source_ip"], record["marker"], record["host"]) == (ORIGIN, "action-9", "w1.range.fsl.aps.or.kr")
    assert record["at"] == datetime(2026, 12, 13, 5, 0, 1, tzinfo=timezone.utc)
    assert record["logged"].isoformat(timespec="milliseconds") == "2026-12-13T05:00:01.237+00:00"
    assert record["took"] == 0.012
    assert elastic.normalize("e2", document)[0]["marker"] == "action-9"
    assert recorded(200, waf="200", site="200", request_id="a1, a1")["request_id"] == ""


def test_the_shipped_record_keeps_clear_of_the_template_s_object_fields_and_the_runtime_status_field():
    shipped = set(recorded(200, waf="200", site="200"))

    assert not shipped & {"host", "log", "agent", "ecs", "process", "cloud", "status"}, (
        "a top-level string under a name the template maps as an object fails the whole document, and a mapped "
        "top-level status drops Kibana's runtime status field from every index of the pattern")
    assert recorded(200, waf="200", site="200")["http"] == {"status": 200}


def test_the_infra_ships_the_record_under_its_own_tag_to_the_slot_s_edge_index_outside_the_defender_s():
    install = INSTALL.read_text()
    relay = RELAY.read_text().replace("@slot@", "3").replace("@collector@", "10.31.0.2")
    config = yaml.safe_load(FILEBEAT.read_text())
    indices = config["output.elasticsearch"]["indices"]
    routed = next(index for index, rule in enumerate(indices) if rule["index"] == "logs-edge-%{[cr_slot]}")

    assert re.search(rf"^EDGE_RECORD_LOG={re.escape(RECORD)}$", install, re.M)
    assert '"$EDGE_RECORD_LOG"' in install.split("rsyslog_may_read_the_eve_log()")[1].split("}")[0]
    assert f'input(type="imfile" File="{RECORD}" Tag="edge-record"' in relay
    assert 'string="<%PRI%>1 %TIMESTAMP:::date-rfc3339% %$!cr_sender%-3 %$!cr_tag% ' in relay
    assert re.search(r'ruleset\(name="edge-record"\) \{\n    set \$!cr_sender = "edge";\n    set \$!cr_tag = '
                     r'"edge-record";\n    call collected\n', relay)
    assert re.search(r'ruleset\(name="collected"\) \{\n    action\(type="omfwd" Target="10\.31\.0\.2" Port="5140" '
                     r'Protocol="tcp" Template="collected" queue\.type="LinkedList"', relay)
    assert indices[routed]["when.equals"] == {"event.module": elastic.EDGE_MODULE}
    assert routed < next(index for index, rule in enumerate(indices) if rule["index"].startswith("logs-%"))
    assert ElasticConfig().edge_of(3) == "logs-edge-3" == indices[routed]["index"].replace("%{[cr_slot]}", "3")
    assert fnmatchcase(ElasticConfig().edge_of(3), config["setup.template.pattern"]), (
        "the record takes the template the sensors' index takes: its mapping, its pipeline, its refresh")
    assert not fnmatchcase(ElasticConfig().edge_of(3), ElasticConfig().index_of(3)), (
        "the defender's Kibana reads the slot's sensors; the edge's line of every request would double the WAF's")


def test_the_ingest_pipeline_dates_an_edge_record_by_its_log_time():
    processors = json.loads(PIPELINE.read_text())["processors"]
    [dated] = [step["date"] for step in processors if "date" in step and step["date"]["field"] == "time"]

    assert f"'{elastic.EDGE_MODULE}'" in dated["if"] and dated["target_field"] == "@timestamp"
