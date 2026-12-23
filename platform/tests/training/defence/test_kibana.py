import copy
import json
from datetime import datetime, timedelta, timezone
from functools import partial

import pytest

from cr import strings
from sandbox import kibana
from tests import rounds
from tests.shape import refused
from tests.training.defence.conftest import url
from training.models import Allocation, Round

OWN, OTHER = "/kibana/s/soc-logs-1/", "/kibana/s/soc-logs-2/"
SEARCHED, SUGGESTED = "internal/search/ese", "internal/kibana/suggestions/values/logs-1-*"
ALL = {"match_all": {}}
SEARCH = {"params": {"index": "logs-1-*", "body": {"query": ALL}}}
INDEX_PROBE = {"params": {"ignore_unavailable": True, "expand_wildcards": "open", "index": "*",
                          "body": {"size": 0, "aggs": {"indices": {"terms": {"field": "_index", "size": 200}}}}}}
READING_PROBE = copy.deepcopy(INDEX_PROBE)
READING_PROBE["params"]["body"]["size"] = 10


class Answered:
    headers = {"Content-Type": "application/json", "kbn-name": "kibana"}

    def __enter__(self):
        return self

    def __exit__(self, *raised):
        return False

    def getcode(self):
        return 200

    def read(self):
        return b'{"rawResponse":{"hits":{}}}'


@pytest.fixture
def sent(monkeypatch):
    reached = []

    def send(request, timeout):
        reached.append((request.method, request.full_url, json.loads(request.data)))
        return Answered()

    monkeypatch.setenv("KIBANA_URL", "http://kibana:5601/kibana")
    monkeypatch.setattr(kibana, "forward", partial(kibana.forward, send=send))
    return reached


@pytest.fixture
def ended(w1_round):
    at = w1_round.started + timedelta(minutes=20)
    Allocation.objects.filter(pk=w1_round.allocation_id).update(opened=w1_round.started - timedelta(minutes=30))
    Round.objects.filter(pk=w1_round.pk).update(phase="ended", ended=at)
    return at


@pytest.fixture
def next_round(w1_round, ended, make_user):
    made = Round.objects.create(allocation=w1_round.allocation, problem=w1_round.problem, matchup=w1_round.matchup,
                                snapshot=w1_round.snapshot)
    rounds.playing(made, "defence", user=make_user("next-defender"))
    return made


def gated(client, uri, body=None):
    if body is None:
        return client.get("/kibana-gate/", HTTP_X_KIBANA_URI=uri)
    return client.post("/kibana-gate/", data=json.dumps(body), content_type="application/json", HTTP_X_KIBANA_URI=uri)


def held_to(since, *filters):
    return [*filters, {"range": {"@timestamp": {"gte": since.isoformat()}}}]


@pytest.mark.parametrize("asked, must", [(SEARCH, [ALL]), ({"params": {"index": "logs-1-*"}}, [])])
def test_a_learner_s_search_reaches_kibana_held_to_the_logs_since_its_round_started(
        as_defender, w1_round, sent, asked, must):
    answer = gated(as_defender, OWN + SEARCHED, asked)

    assert (answer.status_code, answer.content, answer["kbn-name"]) == (200, b'{"rawResponse":{"hits":{}}}', "kibana")
    query = {"bool": {"must": must, "filter": held_to(w1_round.started)}}
    assert sent == [("POST", f"http://kibana:5601{OWN}{SEARCHED}",
                     {"params": {"index": "logs-1-*", "body": {"query": query}}})]


def test_a_value_suggestion_is_held_to_the_round_by_an_aggregation_that_keeps_its_own_filters(
        as_defender, w1_round, sent):
    alerts = {"term": {"event_type": "alert"}}

    gated(as_defender, OWN + SUGGESTED, {"field": "url", "query": "/", "method": "terms_enum", "filters": [alerts]})

    assert [body for _, _, body in sent] == [
        {"field": "url", "query": "/", "method": "terms_agg", "filters": held_to(w1_round.started, alerts)}]


def test_a_learner_waiting_for_the_start_sees_no_log_of_the_range_s_earlier_round(browser, next_round, ended, sent):
    browser.force_authenticate(next_round.players.get().user)
    gated(browser, OWN + SEARCHED, SEARCH)

    [(_, _, body)] = sent
    assert body["params"]["body"]["query"]["bool"]["filter"] == held_to(ended)


@pytest.mark.parametrize("uri, body, said", [
    (OTHER + SEARCHED, SEARCH, "space"), (OTHER + "internal/saved_query/_count", None, "space"),
    (OWN + SEARCHED, {"params": {"index": "logs-*", "body": {}}}, "call"),
    (OWN + SEARCHED, READING_PROBE, "call"),
    (OWN + "api/saved_objects/_find", None, "call"),
    (OWN + "api/alerting/rule", {"rule_type_id": ".es-query"}, "call"),
])
def test_a_learner_s_call_past_its_own_space_and_logs_is_refused_in_korean_and_never_reaches_kibana(
        as_defender, sent, uri, body, said):
    answer = gated(as_defender, uri, body)

    assert (answer.status_code, answer.json()) == (
        403, {"statusCode": 403, "error": "Forbidden", "message": strings.line(f"kibana.refused.{said}")})
    assert sent == []


@pytest.mark.parametrize("uri, body, key, empty", [
    ("internal/saved_query/_count", None, None, 0),
    ("api/alerting/rule_types", None, None, []),
    ("internal/security/user_profile?dataPath=avatar%2CuserSettings", None, "data", {}),
    ("internal/index-pattern-management/resolve_index/logs-*?expand_wildcards=all", None, "indices", []),
    (SEARCHED, INDEX_PROBE, "isRunning", False),
])
def test_a_read_discover_makes_beyond_the_logs_is_answered_empty_so_no_error_opens(
        as_defender, sent, uri, body, key, empty):
    answer = gated(as_defender, OWN + uri, body)

    assert answer.status_code == 200 and sent == []
    assert (answer.json()[key] if key else answer.json()) == empty


def test_staff_search_every_space_from_its_first_log(browser, w1_round, staff, sent):
    browser.force_authenticate(staff)
    asked = {"params": {"index": "logs-2-*", "body": {"query": ALL}}}

    assert gated(browser, OTHER + SEARCHED, asked).status_code == 200
    assert sent == [("POST", f"http://kibana:5601{OTHER}{SEARCHED}", asked)]


def test_a_staff_member_s_own_round_is_searched_from_its_start_as_any_defender_s_is(browser, w1_round, staff, sent):
    rounds.playing(w1_round, "defence", user=staff)
    browser.force_authenticate(staff)
    gated(browser, OWN + SEARCHED, SEARCH)

    [(_, _, body)] = sent
    assert body["params"]["body"]["query"]["bool"]["filter"] == held_to(w1_round.started)


@pytest.mark.parametrize("model, closing, code", [
    (Round, {"phase": "starting", "started": datetime(2026, 1, 1, tzinfo=timezone.utc)}, "round_closed"),
    (Allocation, {"closed": datetime(2026, 1, 1, tzinfo=timezone.utc)}, "allocation_closed"),
])
def test_a_defender_reads_its_ended_round_until_the_next_one_starts_or_the_range_is_returned(
        as_defender, w1_round, next_round, sent, monkeypatch, model, closing, code):
    monkeypatch.setattr(kibana, "session_view_ready", lambda *given, **named: True)
    gated(as_defender, OWN + SEARCHED, SEARCH)

    [(_, _, body)] = sent
    assert body["params"]["body"]["query"]["bool"]["filter"] == held_to(w1_round.started)
    assert as_defender.get(url(w1_round, "kibana/")).status_code == 200

    model.objects.filter(pk={Round: next_round.pk, Allocation: w1_round.allocation_id}[model]).update(**closing)
    refused(as_defender.get(url(w1_round, "kibana/")), 409, code)
    assert gated(as_defender, OWN + SEARCHED, SEARCH).status_code == 403 and len(sent) == 1


def test_an_attacker_and_a_signed_out_caller_reach_no_logs(browser, w1_round, make_user, sent):
    refused(gated(browser, OWN + SEARCHED, SEARCH), 401, "not_signed_in")

    attacker = make_user("attacker")
    rounds.playing(w1_round, "attack", user=attacker)
    browser.force_authenticate(attacker)

    assert gated(browser, OWN + SEARCHED, SEARCH).status_code == 403
    assert sent == []


def test_a_kibana_that_does_not_answer_is_told_as_a_bad_gateway(as_defender, monkeypatch):
    def down(request, timeout):
        raise OSError("connection refused")

    monkeypatch.setenv("KIBANA_URL", "http://kibana:5601/kibana")
    monkeypatch.setattr(kibana, "forward", partial(kibana.forward, send=down))

    answer = gated(as_defender, OWN + SEARCHED, SEARCH)

    assert (answer.status_code, answer.json()["message"]) == (502, strings.line("kibana.unanswered"))


def test_a_defender_is_handed_its_discover_page_once_kibana_can_make_it(
        as_defender, w1_round, monkeypatch):
    monkeypatch.setattr(kibana, "VIEWS", {})
    refused(as_defender.get(url(w1_round, "kibana/")), 503, "kibana_unavailable")

    asked = []
    monkeypatch.setenv("KIBANA_URL", "http://kibana:5601/kibana")
    monkeypatch.setattr(kibana, "VIEWS", {})
    monkeypatch.setattr(kibana, "send_json", lambda request: asked.append(request.full_url) or {"success": True})
    assert as_defender.get(url(w1_round, "kibana/")).json() == {
        "space_url": f"{OWN}app/discover#/view/events-soc-logs-1"}
    assert any(f"{OWN}api/saved_objects/_import" in made for made in asked)


def test_an_ended_round_s_discover_page_opens_with_its_refresh_paused(as_defender, w1_round, ended, monkeypatch):
    monkeypatch.setattr(kibana, "session_view_ready", lambda *given, **named: True)

    assert as_defender.get(url(w1_round, "kibana/")).json() == {
        "space_url": f"{OWN}app/discover#/view/events-soc-logs-1?_g=(refreshInterval:(pause:!t,value:10000))"}
