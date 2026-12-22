import ipaddress

import pytest
import requests
import yaml

from range import DECLARATION

ELASTIC = "http://localhost:9200"


def through_the_pipeline(documents: list[dict]) -> list[dict]:
    answered = requests.post(f"{ELASTIC}/_ingest/pipeline/geoip/_simulate",
                             json={"docs": [{"_source": document} for document in documents]}, timeout=60)
    assert answered.ok, answered.text
    return [one["doc"]["_source"] for one in answered.json()["docs"]]


def test_kibana_places_every_origin_in_the_country_it_is_declared_in():
    origins = [origin for segment in yaml.safe_load(DECLARATION.read_text())["segments"]
               for origin in segment.get("origins") or []]
    edges = [(origin, str(address)) for origin in origins
             for hosts in [list(ipaddress.ip_network(origin["subnet"]).hosts())] for address in (hosts[0], hosts[-1])]
    placed = through_the_pipeline([{"src_ip": address} for _, address in edges])

    assert origins and [(origin["id"], address, found.get("src_geo")) for (origin, address), found in zip(edges, placed)
                        if found.get("src_geo", {}).get("country_iso_code") != origin["country"]
                        or not found["src_geo"].get("location")] == []


@pytest.mark.parametrize("alert", [
    {"event": {"module": "suricata"}, "event_type": "alert", "timestamp": "2026-12-01T02:03:04.500000+0000",
     "src_ip": "10.30.0.1", "alert": {"xff": "73.0.0.9"}},
    {"event": {"module": "modsecurity"}, "transaction": {
        "time_stamp": "Tue Dec  1 02:03:04 2026", "client_ip": "73.0.0.9", "messages": [{"message": "SQL"}]}},
], ids=["ids", "waf"])
def test_kibana_shows_an_alert_at_the_time_its_engine_gave_and_at_the_attacker_s_place(alert):
    [shown] = through_the_pipeline([{**alert, "@timestamp": "2026-12-01T09:09:09.000Z"}])

    assert shown["@timestamp"].startswith("2026-12-01T02:03:04"), shown
    assert (shown["event_type"], shown["src_geo"]["country_iso_code"]) == ("alert", "US"), shown
