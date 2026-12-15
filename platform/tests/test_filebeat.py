import pathlib

import yaml

from sandbox import fabric
from telemetry import elastic

FILEBEAT = pathlib.Path(__file__).resolve().parents[2] / "deploy/filebeat/filebeat.yml"


def flattened(settings, prefix=""):
    flat = {}
    for key, value in settings.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict) and value:
            flat.update(flattened(value, f"{path}."))
        else:
            flat[path] = value
    return flat


def syslog_inputs():
    config = yaml.safe_load(FILEBEAT.read_text())
    return [each for each in config["filebeat.inputs"] if each.get("type") == "tcp"]

def test_the_range_vms_ship_by_syslog_to_one_tcp_input_on_the_collector_port_that_takes_a_4_mib_record():
    [heard] = syslog_inputs()
    config = yaml.safe_load(FILEBEAT.read_text())

    assert [each["type"] for each in config["filebeat.inputs"]] == ["tcp"]
    assert heard["host"] == f"0.0.0.0:{fabric.COLLECTOR_PORT}"
    assert heard["max_message_size"] == "4MiB"
    assert "read_buffer" not in heard
    assert next(iter(heard["processors"][0])) == "syslog"

def test_suricata_modsecurity_and_access_lines_are_decoded_and_the_error_log_is_kept_as_its_message():
    [heard] = syslog_inputs()
    decoded, kept = {}, {}
    for step in heard["processors"]:
        if "if" not in step:
            continue
        appname = next(c["equals"]["log.syslog.appname"] for c in step["if"]["and"] if "equals" in c)
        names = [next(iter(each)) for each in step["then"]]
        tagged = next(each["add_fields"]["fields"]["event"]["module"] for each in step["then"] if "add_fields" in each)
        if "decode_json_fields" in names:
            decoded[appname] = tagged
        else:
            moved = [field for each in step["then"] for field in each.get("rename", {}).get("fields", [])]
            assert moved in ([{"from": "message", "to": "error.message"}],
                             [{"from": "message", "to": "audit.record"}]), appname
            kept[appname] = tagged

    assert decoded == {"suricata": "suricata", "modsecurity": "modsecurity", "nginx-access": "nginx_access",
                       "edge-record": elastic.EDGE_MODULE}, (
        "ingest normalizes a document by event.module"
    )
    assert kept == {"nginx-error": "nginx_error", "kali-audit": elastic.AUDIT_MODULE}, (
        "nginx writes its error log as text, not JSON, and auditd its records as key=value lines")


def test_a_syslog_line_from_another_program_is_dropped_so_the_index_holds_only_the_engines_events():
    [heard] = syslog_inputs()

    assert heard["processors"][-1] == {"drop_event": {"when": {"not": {"has_fields": ["event.module"]}}}}, (
        "the learner's Discover shows every document of the index; the hosts' own system log lines are no events"
    )
    assert "cr_source" not in yaml.safe_dump(heard["processors"])


def test_the_data_stream_filebeat_makes_for_its_template_matches_the_template_s_pattern():
    from fnmatch import fnmatch

    config = yaml.safe_load(FILEBEAT.read_text())

    assert fnmatch(config["setup.template.name"], config["setup.template.pattern"]), (
        "Filebeat creates a data stream named after its template when it loads the template; on a fresh "
        "Elasticsearch a name outside the pattern failed the first connection with 'no matching index template'"
    )
    assert fnmatch("logs-1-2026.10.17", config["setup.template.pattern"])

def test_the_template_geolocates_every_document_by_default_not_only_when_filebeat_asks():
    config = yaml.safe_load(FILEBEAT.read_text())

    assert config["setup.template.settings"]["index.default_pipeline"] == "geoip", (
        "a per-request output pipeline was observed to not reach the data "
        "stream on one deployment; the template's default pipeline geolocates "
        "every write regardless, which is where src_ip -> country has to happen"
    )


def test_every_stream_filebeat_writes_takes_the_retention_policy_the_platform_registers():
    from fnmatch import fnmatchcase

    from cr.config import ElasticConfig

    config = flattened(yaml.safe_load(FILEBEAT.read_text()))
    output = yaml.safe_load(FILEBEAT.read_text())["output.elasticsearch"]
    elastic_config = ElasticConfig()
    template_patterns = (config["setup.template.pattern"], elastic.command_template(elastic_config)["index_patterns"][0])

    assert config["setup.template.settings.index.lifecycle.name"] == elastic_config.lifecycle
    assert config["setup.ilm.enabled"] is False, "Filebeat's own policy would roll over and keep, never delete"
    assert set(elastic_config.retained) == set(template_patterns)
    for routed in [output["index"], *(rule["index"] for rule in output["indices"])]:
        named = routed.replace("%{[cr_slot]}", "3").replace("${CR_SESSION:shared}", "shared")
        assert any(fnmatchcase(named, pattern) for pattern in template_patterns), (
            f"{routed} would grow for a year with no policy to delete it")


def test_a_small_batch_of_events_is_published_within_a_second():
    config = flattened(yaml.safe_load(FILEBEAT.read_text()))

    assert config["queue.mem.flush.timeout"] == "1s", (
        "the memory queue holds events until 1600 have gathered or 10s pass, so "
        "the few alerts one attack case draws waited up to 10s to reach the index"
    )


def test_the_template_maps_the_ecs_and_beat_fields_alone_and_a_record_is_searchable_within_a_second():
    import re
    config = flattened(yaml.safe_load(FILEBEAT.read_text()))
    compose = yaml.safe_load((FILEBEAT.parents[2] / "compose.yaml").read_text())
    [script] = [part for part in compose["services"]["collector"]["entrypoint"] if "awk" in part]
    kept = set(re.search(r"\^\((.*?)\)\$", script)[1].split("|"))

    assert config["setup.template.fields"].endswith("/" + script.split("> ")[1].split()[0])
    assert config["setup.template.overwrite"] is True
    assert kept == {"ecs", "beat", "cloud", "docker", "host", "kubernetes", "process", "log"}, (
        "filebeat's whole fields.yml mapped 7,575 fields, every module's among them; Discover asks for every "
        "field of 500 rows and took 2.4 s for WAF records against 0.7 s with these groups alone, the same mapping "
        "for each of the 171 fields the documents carry"
    )
    assert config["setup.template.settings.index.refresh_interval"] == "1s"


def test_a_slot_s_logs_go_to_that_slot_s_index_and_a_session_s_own_stack_to_its_own():
    config = yaml.safe_load(FILEBEAT.read_text())
    output = config["output.elasticsearch"]

    assert output["index"] == "logs-${CR_SESSION:shared}-sensors"
    assert output["indices"] == [{"index": "commands-%{[cr_slot]}", "when.equals": {"event.module": "kali_audit"}},
                                 {"index": "logs-edge-%{[cr_slot]}", "when.equals": {"event.module": "edge_record"}},
                                 {"index": "logs-%{[cr_slot]}-sensors",
                                  "when.has_fields": ["cr_slot"]}], (
        "two slots send from the same origin addresses at once; one index for both would "
        "score each session on the other's alerts"
    )


def test_a_document_does_not_carry_the_management_address_it_was_received_from():
    [heard] = syslog_inputs()
    [dropped] = [step["drop_fields"] for step in heard["processors"] if "drop_fields" in step]

    assert dropped["fields"] == ["log.source.address"] and dropped["ignore_missing"] is True


def test_a_refused_request_s_status_lands_where_the_ids_record_s_does_so_no_runtime_field_is_mapped_away():
    import json
    import re

    from sandbox import kibana
    root = FILEBEAT.parents[2]
    logged = re.search(r"log_format access escape=json '(\{.*\})';", (root / "deploy/roles/waf/sites.conf").read_text())
    shipped = set(re.findall(r'"([A-Za-z_]+)":', logged[1]))
    [heard] = syslog_inputs()
    [nginx] = [step["then"] for step in heard["processors"] if "if" in step
               and {"log.syslog.appname": "nginx-access"} in [each.get("equals") for each in step["if"]["and"]]]
    for moved in (each for step in nginx for each in step.get("rename", {}).get("fields", [])):
        shipped = shipped - {moved["from"]} | {moved["to"]}
    runtime = json.loads(kibana.session_view("logs-1-sensors", "cr-waf", kibana.shared_runtime(
        (root / "deploy/kibana/objects.ndjson").read_bytes()))["attributes"]["runtimeFieldMap"])

    assert "http.status" in shipped and "doc['http.status']" in runtime["status"]["script"]["source"]
    assert not shipped & set(runtime), (
        "Kibana 8.15 leaves a runtime field out of runtime_mappings once an index maps a field of the same name; "
        "one refused record mapped a top-level status in slots 1 and 8, and status : 404 then matched no IDS row")
