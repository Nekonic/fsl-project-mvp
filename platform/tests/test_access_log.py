import json
import re
from pathlib import Path

import yaml

from sandbox import crs, kibana
from telemetry import elastic

ROOT = Path(__file__).resolve().parents[2]
VHOSTS = ROOT / "deploy/roles/waf/sites.conf"
FILEBEAT = ROOT / "deploy/filebeat/filebeat.yml"
PIPELINE = ROOT / "deploy/elastic/ingest-pipeline.json"
OBJECTS = ROOT / "deploy/kibana/objects.ndjson"


def log_format() -> str:
    return re.search(r"log_format access escape=json '(\{.*\})';", VHOSTS.read_text())[1]


def refused_map() -> dict[str, str]:
    body = re.search(r"map \$status:\$upstream_status \$refused \{(.*?)\}", VHOSTS.read_text(), re.S)[1]
    return dict(re.findall(r"^\s*(\S+) (\S+);", body, re.M))


def refused_flag(status: int, upstream: str = "") -> str:
    given, found = f"{status}:{upstream}", refused_map()
    if given in found:
        return found[given]
    matched = [flag for key, flag in found.items() if key.startswith("~") and re.search(key[1:], given)]
    return matched[0] if matched else found["default"]


def marker_map() -> tuple[str, str, str]:
    body = re.search(r"map \$http_x_request_id \$logged_marker \{(.*?)\n\}", VHOSTS.read_text(), re.S)[1]
    [(pattern, value)] = re.findall(r'^\s*"~(.+)" (\S+);', body, re.M)
    [fallback] = re.findall(r'^\s*default (\S+);', body, re.M)
    return pattern, value, fallback


def logged_marker(given: str) -> bool:
    pattern, value, fallback = marker_map()
    assert (value, fallback) == ("$http_x_request_id", '""')
    return re.search(pattern, given) is not None


def logged(status: int, request_id: str = "", client: str = "5.188.10.10", upstream: str = "") -> dict:
    values = {"$time_iso8601": "2026-11-20T10:00:01+09:00", "$msec": "1795136401.237", "$remote_addr": client, "$host": "w1.range.fsl.aps.or.kr",
              "$request": "GET /posts/?q=1 HTTP/1.1", "$status": str(status),
              "$refused": refused_flag(status, upstream),
              "$logged_marker": request_id if logged_marker(request_id) else "",
              "$request_time": "0.012", "$upstream_response_time": upstream or "-"}
    line = log_format()
    for name in sorted(values, key=len, reverse=True):
        line = line.replace(name, values[name])
    return json.loads(line)


def filebeat_access_steps() -> list[dict]:
    config = yaml.safe_load(FILEBEAT.read_text())
    [heard] = [each for each in config["filebeat.inputs"] if each.get("type") == "udp"]
    [steps] = [step["then"] for step in heard["processors"] if "if" in step
               and {"log.syslog.appname": "nginx-access"} in [each.get("equals") for each in step["if"]["and"]]]
    return steps


def collected(document: dict) -> dict:
    found = dict(document)
    for step in filebeat_access_steps():
        for moved in step.get("rename", {}).get("fields", []):
            if moved["from"] in found:
                value = found.pop(moved["from"])
                head, _, tail = moved["to"].partition(".")
                found.setdefault(head, {})[tail] = value
        for name, value in step.get("add_fields", {}).get("fields", {}).items():
            found[name] = value
    return found


def test_every_request_is_logged_not_only_the_refused_ones():
    text = VHOSTS.read_text()

    assert re.findall(r"^access_log (\S+) (\S+);$", text, re.M) == [("/var/log/nginx/access.json", "access")]
    assert " if=" not in text


def test_the_one_refused_map_names_the_statuses_the_platform_counts_as_refused():
    statuses = [status for status in range(100, 600) if refused_flag(status) == "true"]

    assert statuses == list(elastic.REFUSED_STATUSES) == list(crs.REFUSED_STATUSES) == [400, 403]
    assert refused_map()["default"] == "false"


def test_a_refusal_the_site_itself_answered_is_not_counted_as_the_waf_s():
    assert all(refused_flag(status, str(status)) == "false" for status in crs.REFUSED_STATUSES)
    assert refused_flag(403, "200") == "true", "a response-phase CRS block comes after the site answered 200"
    assert all(refused_flag(status, str(status)) == str(crs.refused_by_waf(status, str(status))).lower()
               for status in (200, 400, 403, 404))

    site_made = collected(logged(403, "action-9", upstream="403"))

    assert elastic.access_record("es3", site_made)["refused"] is False
    assert elastic.normalize("es3", site_made) == []


def test_an_access_line_reaches_the_platform_as_one_access_event_with_its_marker():
    document = collected(logged(403, "action-9"))
    record = elastic.access_record("es1", document)

    assert document["event"] == {"module": elastic.ACCESS_MODULE}
    assert record["source_ip"] == "5.188.10.10" and record["status"] == 403 and record["refused"] is True
    assert record["marker"] == "action-9" and record["at"] is not None
    assert elastic.normalize("es1", document)[0]["marker"] == "action-9"


def test_only_a_marker_the_platform_could_have_made_is_logged_so_a_padded_header_cannot_break_the_line():
    made = ["0f3c" * 8, "1b4e28ba-2fa1-11d2-883f-0016d3cca427", "board-sqli-orderby-sqlmap"]
    forged = ["a1, a1", "x" * 129, "a1\x01", 'a1"}', "a1 a1", "\\" * 64]

    assert all(logged_marker(one) for one in made)
    assert not any(logged_marker(one) for one in forged), (
        "the learner sets X-Request-ID on kali; an access line past the shipper's 64 KiB loses its client_ip, "
        "and a request with no client_ip is charged to no origin")
    assert "$http_x_request_id" not in log_format()


def test_a_200_is_an_access_event_and_no_detection_and_an_unmarked_request_has_no_marker():
    document = collected(logged(200))

    assert elastic.access_record("es2", document)["marker"] is None
    assert elastic.access_record("es2", document)["refused"] is False
    assert elastic.normalize("es2", document) == []


def test_the_shipped_fields_stay_clear_of_the_template_s_object_fields():
    shipped = set(collected(logged(200)))

    assert not shipped & {"host", "log", "agent", "ecs", "process", "cloud"}, (
        "a top-level string under a name the template maps as an object fails the whole document")


def test_the_ingest_pipeline_dates_and_geolocates_an_access_record():
    processors = json.loads(PIPELINE.read_text())["processors"]
    dated = [step["date"] for step in processors if "date" in step and step["date"]["field"] == "time"]
    located = [step["geoip"] for step in processors if "geoip" in step and step["geoip"]["field"] == "client_ip"]

    assert dated and elastic.ACCESS_MODULE in dated[0]["if"] and dated[0]["target_field"] == "@timestamp"
    assert located and located[0]["target_field"] == "src_geo" and located[0]["ignore_missing"] is True


def alert_query():
    (search,) = [one for one in map(json.loads, OBJECTS.read_text().splitlines())
                 if one["type"] == "search" and one["id"] == kibana.ALERT_SEARCH]
    return json.loads(search["attributes"]["kibanaSavedObjectMeta"]["searchSourceJSON"])["query"]["query"]


def test_the_kibana_alert_search_shows_refused_access_records_only():
    assert '(event.module : "nginx_access" and refused : true)' in alert_query()
    saved = OBJECTS.read_text()
    sources = [json.loads(line)["attributes"].get("kibanaSavedObjectMeta", {}).get("searchSourceJSON", "{}")
               for line in saved.splitlines()]
    queries = [json.loads(source)["query"]["query"] for source in sources if "nginx_access" in source]

    assert queries and all(query == alert_query() for query in queries)
    assert saved.count("nginx_access") == len(queries), "nginx_access is named only in the saved objects' query"
    assert re.search(r"event\.module : \W*nginx\W", saved) is None


def test_the_ingest_pipeline_puts_the_client_the_edge_proxy_names_in_src_ip_and_keeps_the_proxy_in_proxy_ip():
    processors = json.loads(PIPELINE.read_text())["processors"]
    sets = [step["set"] for step in processors if "set" in step]
    located = next(index for index, step in enumerate(processors)
                   if "geoip" in step and step["geoip"]["field"] == "src_ip")
    moved = [index for index, step in enumerate(processors)
             if "set" in step and step["set"]["field"] == "src_ip"]

    assert {(one["field"], one["copy_from"]) for one in sets if "copy_from" in one} == {
        ("proxy_ip", "src_ip"), ("src_ip", "alert.xff"), ("src_ip", "xff")}
    assert all("suricata" in one["if"] for one in sets if "copy_from" in one)
    assert moved and max(moved) < located, "the client is located, not the proxy's internal address"
    copies = [step["set"] for step in processors if "set" in step and "copy_from" in step["set"]]
    assert [one["field"] for one in copies[:2]] == ["proxy_ip", "src_ip"], "the proxy address is kept before it is replaced"


def test_x_forwarded_for_names_the_client_only_when_the_range_s_edge_proxy_sent_the_request():
    processors = json.loads(PIPELINE.read_text())["processors"]
    trusted = [step["set"]["if"] for step in processors if "set" in step and "copy_from" in step["set"]]
    topology = yaml.safe_load((ROOT / "deploy/range/topology.yaml").read_text())
    [sensed] = [port["address"] for node in topology["nodes"].values() for port in node.get("ports") or ()
                if port.get("sensor")]

    assert elastic.PROXY_ADDRESSES == (sensed,), "the edge proxy stands on the NIC the sensor reads"
    assert trusted and all(f"ctx.src_ip == '{sensed}'" in condition for condition in trusted), (
        "on the leg the sensor reads, a client's own X-Forwarded-For would move its alerts to a forged address")


def test_every_waf_log_document_carries_an_event_type_so_event_type_alert_finds_the_waf_s_alerts():
    processors = json.loads(PIPELINE.read_text())["processors"]
    typed = {(step["set"]["value"], step["set"]["if"]) for step in processors
             if "set" in step and step["set"]["field"] == "event_type"}

    assert {value for value, condition in typed if "'modsecurity'" in condition} == {"alert", "http"}
    assert {value for value, condition in typed if elastic.ACCESS_MODULE in condition} == {"alert", "http"}


def test_a_modsecurity_record_with_no_rule_message_is_not_an_alert_in_kibana():
    processors = json.loads(PIPELINE.read_text())["processors"]
    typed = {step["set"]["value"]: step["set"]["if"] for step in processors
             if "set" in step and step["set"]["field"] == "event_type" and "modsecurity" in step["set"]["if"]}

    assert "messages" in typed["alert"] and "isEmpty" in typed["alert"], (
        "review r22 A7: a 500 answer logged with no rule matched showed as an alert with rule -")
    assert "http" in typed
    assert "modsecurity" not in alert_query()


def test_an_access_line_carries_its_log_time_to_the_millisecond_so_requests_of_one_second_keep_their_order():
    record = elastic.access_record("es4", collected(logged(200)))

    assert record["at"].isoformat() == "2026-11-20T10:00:01+09:00"
    assert record["logged"].isoformat(timespec="milliseconds") == "2026-11-20T01:00:01.237+00:00", (
        "review r43 R3: $time_iso8601 is to the second, so two requests of one second came out in either order")


def test_the_geoip_readme_names_every_field_the_pipeline_looks_up():
    looked_up = [processor["geoip"]["field"] for processor in json.loads(PIPELINE.read_text())["processors"]
                 if "geoip" in processor]
    said = (ROOT / "deploy/elastic/ingest-geoip/README.md").read_text(encoding="utf-8")

    assert looked_up and [field for field in looked_up if f"`{field}`" not in said] == []
