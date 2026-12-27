import io
import json
import pathlib
import re
import urllib.error

import pytest

from cr.config import KibanaConfig
from sandbox import kibana

ROOT = pathlib.Path(__file__).resolve().parents[3]
OBJECTS = ROOT / "deploy/kibana/objects.ndjson"
CONFIG = KibanaConfig(url="http://kibana:5601/kibana", objects=str(OBJECTS))
PLATFORM_NAMED = re.compile(r"\bcr[-_.]|slot", re.IGNORECASE)


def shown(pattern="logs-2-*"):
    return kibana.session_view(pattern, "waf", kibana.shared_runtime(OBJECTS.read_bytes()))["attributes"]


def refused(code):
    return urllib.error.HTTPError(CONFIG.url, code, "x", {}, io.BytesIO(b""))


def test_each_slot_s_space_opens_on_a_saved_search_of_its_own_even_when_the_space_was_there_before():
    sent = []

    def send(request):
        sent.append(request)
        if request.get_method() == "POST" and request.full_url.endswith("/api/spaces/space") and b"logs-2" in request.data:
            raise refused(409)
        return {"success": True}

    assert [kibana.ensure_session_view(f"logs-{slot}-*", "waf", CONFIG, send) for slot in (1, 2)] == [
        "soc-logs-1", "soc-logs-2"]

    asked = [(request.get_method(), json.loads(request.data)["id"]) for request in sent if "/api/spaces/" in request.full_url]
    assert asked == [("POST", "soc-logs-1"), ("POST", "soc-logs-2"), ("PUT", "soc-logs-2")]
    searches = [found for request in sent if "_import" in request.full_url
                for found in re.findall(rb'"type": "search", "id": "([^"]+)"', request.data)]
    settings = [json.loads(request.data)["changes"] for request in sent if request.full_url.endswith("/settings")]
    assert len(set(searches)) == 2, "Kibana gives an imported object whose id another space holds a new id"
    assert [one["defaultRoute"] for one in settings] == [f"/app/discover#/view/{one.decode()}" for one in searches]
    for one in settings:
        assert one["bfetch:disable"] is True, "a batch of searches is one call the gate refuses"
        assert one["doc_table:highlight"] is False, "a rule query failed reading a runtime field's source to highlight"
        assert json.loads(one["timepicker:timeDefaults"]) == {"from": "now-1h", "to": "now"}, "a whole round"
        assert json.loads(one["timepicker:refreshIntervalDefaults"]) == {"pause": False, "value": 10_000}, "a list that stands still misses the attack"


def test_each_slot_s_space_has_a_map_of_its_own_that_draws_where_every_request_came_from():
    sent = []
    kibana.ensure_session_view("logs-2-*", "waf", CONFIG, lambda request: sent.append(request) or {"success": True})

    [space] = [json.loads(request.data) for request in sent if "/api/spaces/" in request.full_url]
    [imported] = [request.data.decode() for request in sent if "_import" in request.full_url]
    saved = {found["type"]: found for found in (json.loads(line) for line in imported.splitlines() if line.startswith("{"))}
    drawn = saved["map"]
    [source] = [layer["sourceDescriptor"] for layer in json.loads(drawn["attributes"]["layerListJSON"])
                if layer["sourceDescriptor"]["type"] == "ES_GEO_GRID"]
    fields = json.loads(saved["index-pattern"]["attributes"]["runtimeFieldMap"])

    assert "maps" not in space["disabledFeatures"] and "dev_tools" in space["disabledFeatures"]
    assert drawn["id"] == "source-map-soc-logs-2" and [one["id"] for one in drawn["references"]] == ["soc-logs-2"]
    assert drawn["references"][0]["name"] == source["indexPatternRefName"]
    assert fields[source["geoField"]]["type"] == "geo_point"
    assert source["requestType"] == "point", "a heatmap or hexagons are read by calls the gate refuses"
    assert json.loads(drawn["attributes"]["mapStateJSON"])["query"]["query"] == 'log_source : "nginx_access"'


def test_a_view_kibana_refuses_leaves_the_round_without_one_and_raises_nothing():
    assert kibana.ensure_session_view("logs-2-*", "waf", CONFIG, lambda request: {"success": False}) is None


@pytest.mark.parametrize("answers, said, pauses", [
    ([503, None], "kibana: 7 saved objects imported", 2),
    ([503] * kibana.ATTEMPTS, "Kibana still answered 503, not ready", kibana.ATTEMPTS),
    ([None] * kibana.ATTEMPTS, "could not reach Kibana", kibana.ATTEMPTS),
])
def test_a_starting_kibana_is_waited_for_before_anything_is_imported(answers, said, pauses):
    waiting, asked, paused = list(answers), [], []

    def send(request):
        asked.append(request.full_url)
        if waiting:
            code = waiting.pop(0)
            raise refused(code) if code else urllib.error.URLError("refused")
        return {"success": True, "successCount": 7}

    assert kibana.set_up(CONFIG, send, paused.append).startswith(said)
    assert len(paused) == pauses and set(asked[:len(answers)]) == {f"{CONFIG.url}/api/status"}


def test_a_learner_s_data_view_fills_its_columns_and_shows_neither_the_marker_nor_the_platform_s_names():
    attributes = shown()
    runtime = json.loads(attributes["runtimeFieldMap"])
    hidden = {entry["value"] for entry in json.loads(attributes["sourceFilters"])}
    shipped = [json.loads(line) for line in OBJECTS.read_text().splitlines()]

    assert set(kibana.SESSION_COLUMNS) - {"event_type"} <= set(runtime)
    scripts = {name: str(field["script"]["source"]) for name, field in runtime.items()}
    assert [name for name, script in scripts.items() if "emit(" not in script or "None" in script] == []
    assert {"_index", "message", "http.request_headers*", "transaction.*", "error.*"} <= hidden
    assert '"x-request-id"' in runtime["request_headers"]["script"]["source"]
    assert attributes["title"] == "logs-2-*" and not PLATFORM_NAMED.search(json.dumps(attributes))
    assert [one["id"] for one in shipped if re.search(r"\bcr[-_.]", one["id"] + one["attributes"].get("title", ""))] == []


def test_a_waf_record_s_rule_id_is_read_from_doc_values_never_from_its_source():
    source = json.loads(shown()["runtimeFieldMap"])["rule_id"]["script"]["source"]
    waf = source[source.index("module == 'modsecurity'"):source.index("alert.signature_id")]

    assert "params['_source']" not in waf and 'doc["transaction.messages.details.ruleId"]' in waf, (
        "rule_id : * failed with index_out_of_bounds_exception reading _source in round 965")


def test_a_waf_audit_record_holds_the_request_body_and_fits_the_log_path_that_carries_it():
    conf = (ROOT / "deploy/roles/waf/modsecurity.conf").read_text().replace("\\\n", " ")
    parts = re.search(r"^SecAuditLogParts (\S+)", conf, re.M)[1]
    longest, actions = re.search(r'^SecRule REQUEST_BODY_LENGTH "@gt (\d+)"\s+"([^"]+)"', conf, re.M).groups()
    carried = [re.findall(r'maxMessageSize="(\w+)"', (ROOT / f"deploy/roles/{role}/install.sh").read_text())
               for role in ("waf", "infra")]

    assert "C" in parts and "E" not in parts, "a response body pushed a 77,457-byte record past the log path"
    assert int(longest) <= 32 * 1024 and {"phase:2", "ctl:auditLogParts=-C"} <= set(actions.split(","))
    assert all(sizes and set(sizes) == {"4m"} for sizes in carried), "one SQL injection made a 430,610-byte record"
