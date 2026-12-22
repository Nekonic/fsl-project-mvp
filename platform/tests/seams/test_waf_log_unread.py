import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from telemetry import alerts, command_log, edge_log, elastic
from telemetry.models import Detection
from testing.fakes import FakeElastic
from tests import rounds
from training.models import Action, Origin

PLATFORM = Path(__file__).resolve().parents[2]
KIBANA_DISPLAY = "sandbox/kibana.py"
WAF_LOG_NAMED = re.compile(r"\bnginx[_-](?:access|error)\b"
                           r"|/var/log/nginx/(?:access\.json|error\.log)")
WAF_LOG_MODULES = {"nginx_access", "nginx_error"}
START = datetime(2026, 12, 12, 5, 0, tzinfo=timezone.utc)
ORIGIN, CUSTOMER = "5.188.10.10", "203.0.113.50"


def platform_code() -> dict[str, str]:
    return {str(path.relative_to(PLATFORM)): path.read_text() for path in PLATFORM.rglob("*.py")
            if not str(path.relative_to(PLATFORM)).startswith(("tests/", "testing/")) and "__pycache__" not in path.parts}


def test_no_platform_code_but_kibana_s_display_names_the_waf_s_access_or_error_log():
    named = sorted(name for name, text in platform_code().items() if WAF_LOG_NAMED.search(text))

    assert named == [KIBANA_DISPLAY], (
        "user-orders #210: WAF로그를 왜읽어? 읽으면 안돼. The judge reads the edge's record; the WAF's logs go to "
        "Kibana for the defender, and only Kibana's own field scripts name them")
    shown = platform_code()[KIBANA_DISPLAY]
    assert not re.search(r"^\s*(?:from telemetry|import telemetry|import requests)", shown, re.M), (
        "Kibana's file sets up the defender's views; it reads no document for the platform")


def edge_record(seconds, ip, status=200, site="200", marker=None):
    at = (START + timedelta(seconds=seconds)).isoformat()
    return {"@timestamp": at, "time": at, "event": {"module": elastic.EDGE_MODULE}, "client_ip": ip,
            "http": {"status": status}, "waf_status": str(status), "site_status": site,
            "vhost": "w1.range.fsl.aps.or.kr", "request": "GET /search/?q=x HTTP/1.1",
            "upstream_time": "0.004", "request_time": 0.005, **({"request_id": marker} if marker else {})}


def waf_access(seconds, ip, status, marker=None):
    at = (START + timedelta(seconds=seconds)).isoformat()
    return {"@timestamp": at, "time": at, "event": {"module": "nginx_access"}, "client_ip": ip,
            "http": {"status": status}, "refused": status == 403, "vhost": "w1.range.fsl.aps.or.kr",
            "request": "GET /admin/ HTTP/1.1", **({"request_id": marker} if marker else {})}


def waf_error(seconds, ip):
    at = (START + timedelta(seconds=seconds)).isoformat()
    return {"@timestamp": at, "event": {"module": "nginx_error"},
            "error": {"message": f'access forbidden by rule, client: {ip}, server: _, request: "GET / HTTP/1.1"'}}


def module_filters(body: dict) -> list[set[str]]:
    held = []
    for clause in (body.get("query") or {}).get("bool", {}).get("filter") or ():
        if "terms" in clause and "event.module" in clause["terms"]:
            held.append(set(clause["terms"]["event.module"]))
        if "term" in clause and "event.module" in clause["term"]:
            held.append({clause["term"]["event.module"]})
    return held


@pytest.mark.django_db
def test_every_search_the_platform_sends_leaves_the_waf_s_logs_out_of_what_it_reads_and_keeps():
    found = rounds.opened(rounds.problem(), phase="ended", started=START, ended=START + timedelta(minutes=10))
    player = rounds.playing(found, "attack", bot_name="attack-bot")
    Origin.objects.create(round=found, origin_id="o1", ip=ORIGIN, label="current")
    Action.objects.create(round=found, player=player, kind="request", marker="m1", correlation="marker",
                          source_ip=ORIGIN, started=START, ended=START)
    es = FakeElastic()
    es.add("edge-free", edge_record(10, ORIGIN))
    es.add("edge-marked", edge_record(20, ORIGIN, status=403, site="", marker="m1"))
    es.add("waf-refused", waf_access(12, ORIGIN, 403))
    es.add("waf-marked", waf_access(21, ORIGIN, 403, marker="m1"))
    es.add("waf-error", waf_error(13, ORIGIN))
    with patch("telemetry.elastic.requests.post", es.post):
        alerts.ingest_alerts(found)
        alerts.Marked(1, START).read()
        edge_log.keep_requests(found)
        command_log.records(1, START, START + timedelta(minutes=10))
        [seen] = edge_log.traffic(found)["by_origin"]

    held = {url: set().union(*module_filters(body)) for url, body in es.posted}
    assert held and all(held.values()), "a search that names no module reads every one, the WAF's logs among them"
    assert not set().union(*held.values()) & WAF_LOG_MODULES
    assert list(Detection.objects.filter(round=found).values_list("detection_id", flat=True)) == ["edge-marked"]
    assert (seen["ip"], seen["requests"], seen["refused"]) == (ORIGIN, 2, 1)
