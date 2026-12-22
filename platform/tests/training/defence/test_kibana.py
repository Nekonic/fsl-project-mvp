import json
from datetime import timedelta

import pytest

from cr import strings
from sandbox import kibana
from tests import rounds
from training.models import Allocation, Round

GATE = "/kibana-gate/"
OWN_SPACE = "soc-logs-1"
SEARCH = {"params": {"index": "logs-1-*", "body": {"query": {"match_all": {}}}}}


class Forwarded(list):
    since: list


@pytest.fixture
def forwarded(monkeypatch):
    sent, held = Forwarded(), []

    def forward(method, uri, headers, body, config, since=None):
        sent.append((method, uri, body))
        held.append(since)
        return 200, [("Content-Type", "application/json"), ("kbn-name", "kibana")], b'{"rawResponse":{"hits":{}}}'

    monkeypatch.setattr(kibana, "forward", forward)
    sent.since = held
    return sent


def gated(client, uri, method="post", body=None):
    return getattr(client, method)(GATE, data=json.dumps(body) if body is not None else None,
                                   content_type="application/json", HTTP_X_KIBANA_URI=uri)


def test_the_gate_forwards_a_discover_search_of_the_player_s_own_space(as_defender, forwarded):
    answer = gated(as_defender, f"/kibana/s/{OWN_SPACE}/internal/search/ese", body=SEARCH)

    assert answer.status_code == 200
    assert answer.content == b'{"rawResponse":{"hits":{}}}'
    assert answer["kbn-name"] == "kibana"
    assert forwarded[0][:2] == ("POST", f"/kibana/s/{OWN_SPACE}/internal/search/ese")


def test_the_gate_shows_a_learner_only_the_logs_from_their_round_s_start_not_an_earlier_allocation_s(
        as_defender, forwarded, w1_round):
    gated(as_defender, f"/kibana/s/{OWN_SPACE}/internal/search/ese", body=SEARCH)

    assert forwarded.since == [w1_round.started.isoformat()]


def test_before_its_round_starts_a_learner_sees_no_log_of_the_allocation_s_earlier_round(as_defender, forwarded,
                                                                                         w1_round):
    opened = w1_round.started - timedelta(minutes=30)
    Allocation.objects.filter(pk=w1_round.allocation_id).update(opened=opened)
    ended = w1_round.started + timedelta(minutes=20)
    Round.objects.filter(pk=w1_round.pk).update(phase="ended", ended=ended)
    joined = Round.objects.create(allocation=w1_round.allocation, problem=w1_round.problem,
                                  matchup=w1_round.matchup, snapshot=w1_round.snapshot)
    rounds.playing(joined, "defence", user=w1_round.allocation.opened_by)

    gated(as_defender, f"/kibana/s/{OWN_SPACE}/internal/search/ese", body=SEARCH)

    assert forwarded.since == [ended.isoformat()]


def test_a_search_is_held_to_logs_from_the_given_time_and_keeps_its_own_query():
    sent = json.loads(kibana.from_time("POST", f"/kibana/s/{OWN_SPACE}/internal/search/ese",
                                       json.dumps(SEARCH).encode(), "2026-11-30T00:00:00+00:00"))

    assert sent["params"]["body"]["query"] == {"bool": {
        "must": [{"match_all": {}}], "filter": [{"range": {"@timestamp": {"gte": "2026-11-30T00:00:00+00:00"}}}]}}


def test_a_search_with_no_body_of_its_own_is_still_held_to_the_given_time():
    sent = json.loads(kibana.from_time("POST", f"/kibana/s/{OWN_SPACE}/internal/search/ese",
                                       json.dumps({"params": {"index": "logs-1-*"}}).encode(),
                                       "2026-11-30T00:00:00+00:00"))

    assert sent["params"]["body"]["query"]["bool"]["filter"] == [
        {"range": {"@timestamp": {"gte": "2026-11-30T00:00:00+00:00"}}}]


def test_a_value_suggestion_is_held_to_the_given_time_by_an_aggregation_that_keeps_its_own_filters():
    asked = {"field": "url", "query": "/", "method": "terms_enum",
             "filters": [{"term": {"event_type": "alert"}}], "fieldMeta": {"name": "url"}}
    sent = json.loads(kibana.from_time("POST", f"/kibana/s/{OWN_SPACE}/internal/kibana/suggestions/values/logs-1-*",
                                       json.dumps(asked).encode(), "2026-11-30T00:00:00+00:00"))

    assert sent == {**asked, "method": "terms_agg", "filters": [
        {"term": {"event_type": "alert"}}, {"range": {"@timestamp": {"gte": "2026-11-30T00:00:00+00:00"}}}]}, (
        "secure review 12-08: suggestions listed values from earlier allocations; terms_enum's index_filter only "
        "skips whole shards, so the aggregation method is what holds the filter to documents")


def test_the_gate_holds_a_learner_s_value_suggestions_to_their_round_s_start(as_defender, forwarded, w1_round):
    answer = gated(as_defender, f"/kibana/s/{OWN_SPACE}/internal/kibana/suggestions/values/logs-1-*",
                   body={"field": "url", "query": "/", "filters": [], "method": "terms_enum"})

    assert answer.status_code == 200
    assert forwarded.since == [w1_round.started.isoformat()]


def test_the_gate_refuses_a_global_aggregation_without_forwarding(as_defender, forwarded):
    answer = gated(as_defender, f"/kibana/s/{OWN_SPACE}/internal/search/ese", body={"params": {
        "index": "logs-1-*", "body": {"size": 0, "aggs": {"g": {"global": {}, "aggs": {"h": {"top_hits": {}}}}}}}})

    assert answer.status_code == 403
    assert forwarded == []


def test_the_gate_refuses_another_round_s_space_in_korean_without_forwarding(as_defender, forwarded):
    answer = gated(as_defender, "/kibana/s/soc-logs-2/internal/search/ese", body=SEARCH)

    assert answer.status_code == 403
    assert answer.json() == {"statusCode": 403, "error": "Forbidden", "message": strings.line("kibana.refused.space")}
    assert forwarded == []


def test_the_gate_refuses_a_call_discover_never_makes(as_defender, forwarded):
    answer = gated(as_defender, f"/kibana/s/{OWN_SPACE}/api/saved_objects/_find", method="get")

    assert answer.status_code == 403
    assert answer.json()["message"] == strings.line("kibana.refused.call")
    assert forwarded == []


INDEX_PROBE = {"params": {"ignore_unavailable": True, "expand_wildcards": "open", "index": "*",
                          "body": {"size": 0, "aggs": {"indices": {"terms": {"field": "_index", "size": 200}}}}}}


def test_discover_s_saved_query_count_and_index_probe_are_answered_empty_without_reaching_kibana(as_defender,
                                                                                                 forwarded):
    counted = gated(as_defender, f"/kibana/s/{OWN_SPACE}/internal/saved_query/_count", method="get")
    probed = gated(as_defender, f"/kibana/s/{OWN_SPACE}/internal/search/ese", body=INDEX_PROBE)

    assert (counted.status_code, counted.content) == (200, b"0")
    assert probed.status_code == 200
    assert probed.json()["rawResponse"]["aggregations"]["indices"]["buckets"] == []
    assert probed.json()["rawResponse"]["hits"]["hits"] == []
    assert forwarded == []


def test_kibana_s_user_profile_and_index_resolve_reads_are_answered_empty_without_reaching_kibana(as_defender,
                                                                                               forwarded):
    profile = gated(as_defender, f"/kibana/s/{OWN_SPACE}/internal/security/user_profile?dataPath=avatar%2CuserSettings",
                    method="get")
    resolved = gated(as_defender, f"/kibana/s/{OWN_SPACE}/internal/index-pattern-management/resolve_index/logs-*"
                                  "?expand_wildcards=all", method="get")
    elsewhere = gated(as_defender, "/kibana/s/soc-logs-2/internal/index-pattern-management/resolve_index/logs-*",
                      method="get")

    assert profile.status_code == 200 and profile.json()["data"] == {}
    assert resolved.status_code == 200 and resolved.json() == {"indices": [], "aliases": [], "data_streams": []}
    assert elsewhere.status_code == 403
    assert forwarded == []


def test_kibana_s_rule_types_read_is_answered_with_none_so_no_unable_to_load_toast_opens(as_defender, forwarded):
    read = gated(as_defender, f"/kibana/s/{OWN_SPACE}/api/alerting/rule_types", method="get")
    made = gated(as_defender, f"/kibana/s/{OWN_SPACE}/api/alerting/rule", body={"rule_type_id": ".es-query"})

    assert (read.status_code, read.json()) == (200, [])
    assert made.status_code == 403
    assert forwarded == []


def test_an_index_probe_that_also_reads_documents_is_still_refused(as_defender, forwarded):
    reading = json.loads(json.dumps(INDEX_PROBE))
    reading["params"]["body"]["size"] = 10
    answer = gated(as_defender, f"/kibana/s/{OWN_SPACE}/internal/search/ese", body=reading)
    elsewhere = gated(as_defender, "/kibana/s/soc-logs-2/internal/saved_query/_count", method="get")

    assert answer.status_code == 403 and elsewhere.status_code == 403
    assert forwarded == []


def test_a_search_that_reaches_past_the_round_s_index_is_refused(as_defender, forwarded):
    answer = gated(as_defender, f"/kibana/s/{OWN_SPACE}/internal/search/ese",
                   body={"params": {"index": "logs-*", "body": {}}})

    assert answer.status_code == 403
    assert forwarded == []


def test_a_user_with_no_defence_player_reaches_no_space(browser, w1_round, make_user, forwarded):
    attacker = make_user("attacker")
    rounds.playing(w1_round, "attack", user=attacker)
    browser.force_authenticate(attacker)

    answer = gated(browser, f"/kibana/s/{OWN_SPACE}/internal/search/ese", body=SEARCH)

    assert answer.status_code == 403
    assert forwarded == []


def test_staff_reach_every_space(browser, w1_round, staff, forwarded):
    browser.force_authenticate(staff)

    answer = gated(browser, "/kibana/s/soc-logs-2/internal/search/ese", body={"params": {"index": "logs-2-*"}})

    assert answer.status_code == 200
    assert forwarded[0][:2] == ("POST", "/kibana/s/soc-logs-2/internal/search/ese")


def test_a_signed_out_caller_is_refused_with_the_one_error_shape(browser, w1_round, forwarded):
    answer = gated(browser, f"/kibana/s/{OWN_SPACE}/internal/search/ese", body=SEARCH)

    assert answer.status_code == 401
    assert answer.json() == {"errors": [{"path": "", "code": "not_signed_in"}]}
    assert forwarded == []


def test_an_unanswering_kibana_is_a_bad_gateway(as_defender, monkeypatch):
    def down(*given, **named):
        raise OSError("connection refused")

    monkeypatch.setattr(kibana, "forward", down)

    answer = gated(as_defender, f"/kibana/s/{OWN_SPACE}/internal/search/ese", body=SEARCH)

    assert answer.status_code == 502
    assert answer.json()["message"] == strings.line("kibana.unanswered")


def test_the_player_gets_the_discover_url_of_its_space_once_the_view_is_ready(as_defender, w1_round, monkeypatch):
    monkeypatch.setenv("KIBANA_URL", "http://kibana:5601/kibana")
    monkeypatch.setattr(kibana, "VIEWS", {})
    asked = []
    monkeypatch.setattr(kibana, "send_json", lambda request: asked.append(request.full_url) or {"success": True})

    answer = as_defender.get(f"/api/rounds/{w1_round.pk}/defence/kibana/")

    assert answer.status_code == 200
    assert answer.json() == {"space_url": f"/kibana/s/{OWN_SPACE}/app/discover#/view/events-{OWN_SPACE}"}
    assert any(f"/s/{OWN_SPACE}/api/saved_objects/_import" in url for url in asked)


def test_an_ended_round_hands_out_no_kibana_space_the_gate_would_refuse(as_defender, w1_round, monkeypatch):
    monkeypatch.setattr(kibana, "VIEWS", {})
    w1_round.phase = "ended"
    w1_round.save(update_fields=["phase"])

    answer = as_defender.get(f"/api/rounds/{w1_round.pk}/defence/kibana/")

    assert answer.status_code == 409
    assert answer.json()["errors"][0]["code"] == "round_closed"


def test_a_kibana_that_cannot_make_the_view_is_unavailable(as_defender, w1_round, monkeypatch):
    monkeypatch.setattr(kibana, "VIEWS", {})

    answer = as_defender.get(f"/api/rounds/{w1_round.pk}/defence/kibana/")

    assert answer.status_code == 503
    assert answer.json()["errors"][0]["code"] == "kibana_unavailable"
