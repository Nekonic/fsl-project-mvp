import json
import re
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from pathlib import Path

import pytest
import yaml

from cr.config import ElasticConfig
from sandbox import crs, kibana
from telemetry import elastic

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = yaml.safe_load((ROOT / "deploy/filebeat/filebeat.yml").read_text())
EDGE = (ROOT / "deploy/roles/infra/edge.conf").read_text()
SITES = (ROOT / "deploy/roles/waf/sites.conf").read_text()
ORIGIN = "5.188.10.10"


def log_format(name, text):
    return re.search(rf"log_format {name} escape=json '(\{{.*\}})';", text)[1]


def collected(program, document):
    [heard] = SHIPPED["filebeat.inputs"]
    [steps] = [step["then"] for step in heard["processors"] if "if" in step
               and {"log.syslog.appname": program} in [each.get("equals") for each in step["if"]["and"]]]
    found = dict(document)
    for step in steps:
        for moved in step.get("rename", {}).get("fields", []):
            if moved["from"] in found:
                head, _, tail = moved["to"].partition(".")
                found.setdefault(head, {})[tail] = found.pop(moved["from"])
        found.update(step.get("add_fields", {}).get("fields", {}))
    return found


def edge_record(status, waf="", site="", request_id=""):
    [(pattern, kept)] = re.findall(r'map \$http_x_request_id \$edge_marker \{[^}]*?"~(.+)" (\S+);', EDGE)
    site_status = "$upstream_http_" + crs.UPSTREAM_HEADER.lower().replace("-", "_")
    line = log_format("edge_record", EDGE)
    values = {"$time_iso8601": "2026-12-13T14:00:01+09:00", "$msec": "1797138001.237", "$remote_addr": ORIGIN,
              "$host": "w1.range.fsl.aps.or.kr", "$request": "GET /posts/?q=1 HTTP/1.1", "$status": str(status),
              "$upstream_status": waf, site_status: site, "$request_time": "0.012", "$upstream_response_time": "0.010",
              "$edge_marker": kept.replace("$http_x_request_id", request_id) if re.search(pattern, request_id) else ""}
    for name in sorted(values, key=len, reverse=True):
        line = line.replace(name, values[name])
    return collected("edge-record", json.loads(line))


@pytest.mark.parametrize("status, waf, site, refused", [
    (200, "200", "200", False), (403, "403", "403", False), (403, "403", "", True), (403, "403", "200", True),
    (400, "", "", True), (429, "429", "", False), (503, "503", "", False), (503, "503", "503", False), (301, "", "", False),
])
def test_a_403_the_site_gave_is_not_a_refusal_by_the_waf_in_the_edge_s_record(status, waf, site, refused):
    document = edge_record(status, waf=waf, site=site)
    record = elastic.access_record("e1", document)

    assert (record["status"], record["refused"]) == (status, refused)
    assert crs.refused_by_waf(status, site) is refused, "the live record and the rule test judge alike"
    assert bool(elastic.normalize("e1", document)) is refused


def test_an_edge_record_reaches_the_platform_with_its_origin_its_marker_and_its_time_to_the_millisecond():
    document = edge_record(403, waf="403", request_id="action-9")
    record = elastic.access_record("e2", document)

    assert (record["source_ip"], record["marker"], record["host"]) == (ORIGIN, "action-9", "w1.range.fsl.aps.or.kr")
    assert record["at"] == datetime(2026, 12, 13, 5, 0, 1, tzinfo=timezone.utc)
    assert record["logged"].isoformat(timespec="milliseconds") == "2026-12-13T05:00:01.237+00:00"
    assert elastic.normalize("e2", document)[0]["marker"] == "action-9"
    assert edge_record(200, waf="200", site="200", request_id="a1, a1")["request_id"] == ""


def test_no_shipped_field_takes_a_name_the_index_maps_as_an_object_or_kibana_computes():
    waf = dict.fromkeys(re.findall(r'"(\w+)":', log_format("access", SITES)), "403")
    view = kibana.session_view("logs-1-sensors", "cr-waf",
                               kibana.shared_runtime((ROOT / "deploy/kibana/objects.ndjson").read_bytes()))
    computed = set(json.loads(view["attributes"]["runtimeFieldMap"]))

    assert "status" in computed
    for document in (edge_record(200, waf="200", site="200"), collected("nginx-access", waf)):
        assert not {*document} & {"host", "log", "agent", "ecs", "process", "cloud", *computed}
        assert "status" in document["http"]


def test_every_index_the_logs_go_to_is_deleted_by_the_platform_s_retention_policy():
    held, settings = ElasticConfig(), SHIPPED["setup.template.settings"]
    patterns = {SHIPPED["setup.template.pattern"], *elastic.command_template(held)["index_patterns"]}
    output = SHIPPED["output.elasticsearch"]

    assert settings["index.lifecycle.name"] == held.lifecycle and SHIPPED["setup.ilm.enabled"] is False
    assert set(held.retained) == patterns
    for index in (output["index"], *(rule["index"] for rule in output["indices"])):
        named = index.replace("%{[cr_slot]}", "3").replace("${CR_SESSION:shared}", "shared")
        assert any(fnmatchcase(named, pattern) for pattern in patterns), f"{index} would grow for a year"
