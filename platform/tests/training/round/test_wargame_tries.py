import itertools
import json
from datetime import timedelta

import pytest
from django.utils import timezone

from testing.fakerange import BR_CUSTOMERS, OK_PAGE, US_CUSTOMERS
from testing.fakes import JUDGE_CHECK, JUDGE_RESET, W1_TRUTH, W2_TRUTH, FakeElastic, FakeRunner
from tests import examples
from tests.shape import refused
from tests.training.round.conftest import keep_ready, slot_build_timers_fired
from training.content import trials
from training.content import wargames as stored
from training.models import Allocation, Wargame
from training.round import allocation as allocations

DUMP = "| username | password |\n" + "".join(f"| {name} | {value} |\n" for name, value in W1_TRUTH.items())
MARKER = "try-000000000001"
RANGE = "/api/staff/wargames/{}/range/"
TRY = "/api/staff/wargames/{}/range/try/"
SEARCH = {"name": "normal-search", "request": {"method": "GET", "path": "/search/", "params": {"q": "it's"}}}
SQLMAP = {"name": "dump", "expect": "SQL", "tool": "sqlmap", "args": ["-u", "{target}/?sort=title", "-p", "sort",
                                                                     "--dump"], "objectives": []}


@pytest.fixture
def es(monkeypatch):
    made = FakeElastic()
    monkeypatch.setattr("telemetry.elastic.requests.post", made.post)
    return made


@pytest.fixture
def trying(cloud, es, monkeypatch):
    keep_ready({})
    ticks = itertools.count()
    monkeypatch.setattr(trials, "clock", lambda: float(next(ticks)))
    monkeypatch.setattr(trials, "pause", lambda seconds: None)
    monkeypatch.setattr(trials, "new_marker", lambda: MARKER)
    monkeypatch.setattr(trials.defence, "detection_only", lambda held: {})
    for number in (1, 2):
        one = cloud.in_slot(number)
        one.customers.answer("cr.status=", OK_PAGE)
        one.box.answer("sqlmap", DUMP)
    return cloud


def opened(client, wargame: str = "w1") -> dict:
    answer = client.post(RANGE.format(wargame))
    assert answer.status_code == 201, answer.content
    slot_build_timers_fired()
    return client.get(RANGE.format(wargame)).json()


def tried(client, kind: str, entry: dict, wargame: str = "w1"):
    return client.post(TRY.format(wargame), {"kind": kind, "entry": entry}, format="json")


def slot_of(shown: dict, cloud):
    return cloud.in_slot(Allocation.objects.get(pk=shown["allocation"]).slot)


def saved(**changes) -> int:
    found = Wargame.objects.get(pk="w1")
    made = stored.versioned(found, {**stored.latest(found).document, **changes}, None)
    stored.forget()
    return made.number


def ids_alert(signature: str, sid: int = 9000101, flow: int = 1) -> dict:
    now = timezone.now().isoformat()
    return {"@timestamp": now, "timestamp": now, "event": {"module": "suricata"}, "event_type": "alert",
            "flow_id": flow, "tx_id": 0, "alert": {"signature": signature, "signature_id": sid},
            "http": {"request_headers": [{"name": "X-Request-ID", "value": MARKER}]}}


def waf_alert(message: str, rule: str) -> dict:
    now = timezone.now().isoformat()
    return {"@timestamp": now, "event": {"module": "modsecurity"},
            "transaction": {"time_stamp": now, "request": {"headers": {"X-Request-ID": MARKER}},
                            "messages": [{"message": message, "details": {"ruleId": rule}}]}}


def test_a_wargame_has_one_writing_range_built_from_its_unchecked_draft_until_staff_close_it(as_staff, trying):
    number = saved(port=8080)

    shown = opened(as_staff)
    planned = stored.targets()["w1.check2"]["port"]
    again = as_staff.post(RANGE.format("w1"))
    beside = opened(as_staff, "w2")
    full = as_staff.post(RANGE.format(as_staff.post("/api/staff/wargames/import/", examples.exported("w2"),
                                                    format="json").json()["id"]))
    closed = as_staff.delete(RANGE.format("w1"))

    assert (shown["version"], shown["state"], shown["site"]) == (number, "ready", "https://w1.range.fsl.aps.or.kr")
    assert slot_of(shown, trying).ensured[0] == "w1.check2" and planned == 8080
    assert again.status_code == 409 and again.json()["allocation"] == shown["allocation"] != beside["allocation"]
    refused(full, 503, "range_quota_full")
    assert closed.status_code == 204 and as_staff.get(RANGE.format("w1")).json()["state"] == "closed"
    refused(tried(as_staff, "benign", SEARCH), 404, "not_found", "range")
    refused(as_staff.delete(RANGE.format("w1")), 404, "not_found", "range")
    assert as_staff.get(RANGE.format("w2")).json()["state"] == "ready"


def test_a_try_answers_from_the_saved_version_while_the_range_was_built_from_the_same_parts(as_staff, trying):
    opened(as_staff)
    renamed = [{**one, "name": f"{one['name']} renamed"} for one in examples.exported("w1")["document"]["objectives"]]
    number = saved(objectives=renamed)

    found = tried(as_staff, "attack", SQLMAP).json()

    assert as_staff.get(RANGE.format("w1")).json()["outdated"] is False
    assert found["version"] == number and {one["name"] for one in found["lost"]} == {one["name"] for one in renamed}


@pytest.mark.parametrize("change", [{"ids_rules": "alert http any any -> any any (msg:\"new\"; sid:9100001;)\n"},
                                    {"port": 8080}])
def test_a_save_that_changes_what_the_range_is_built_from_marks_it_outdated_and_a_try_on_it_sends_nothing(
        as_staff, trying, change):
    shown = opened(as_staff)
    saved(**change)

    assert as_staff.get(RANGE.format("w1")).json()["outdated"] is True
    refused(tried(as_staff, "benign", SEARCH), 409, "range_outdated", "range")
    assert not slot_of(shown, trying).customers.matching(MARKER)


def test_a_writing_range_stays_open_while_it_builds_or_is_tried_and_closes_after_its_idle_time(as_staff, trying,
                                                                                              monkeypatch):
    held = Allocation.objects.filter(pk=opened(as_staff)["allocation"])
    beside = Allocation.objects.get(pk=opened(as_staff, "w2")["allocation"])

    def expiring(seconds: int):
        held.update(expires_at=timezone.now() + timedelta(seconds=seconds))
        return held.get().expires_at

    renewed = timezone.now() + timedelta(seconds=trials.TRY_RANGE_IDLE_SECONDS - 60)
    soon = expiring(5)
    as_staff.get(RANGE.format("w1"))
    read_when_ready = held.get().expires_at
    with monkeypatch.context() as building:
        building.setattr(trials.allocations, "ready", lambda held: False)
        refused(tried(as_staff, "benign", SEARCH), 503, "range_unavailable")
        as_staff.get(RANGE.format("w1"))
    read_while_building = held.get().expires_at
    served, meanwhile = trials.served, []

    def expired_meanwhile(*given):
        meanwhile.append(held.get().expires_at)
        expiring(-1)
        allocations.expire()
        return served(*given)

    monkeypatch.setattr(trials, "served", expired_meanwhile)
    expiring(5)
    tried(as_staff, "benign", SEARCH)
    after_the_try = held.get()
    expiring(-1)
    allocations.expire()

    assert read_when_ready == soon and read_while_building > renewed
    assert Allocation.objects.get(pk=beside.pk).expires_at == beside.expires_at
    assert meanwhile[0] > renewed and after_the_try.closed is None and after_the_try.expires_at > renewed
    assert as_staff.get(RANGE.format("w1")).json()["closed_reason"] == "allocation_expired"


def test_a_second_try_while_one_runs_on_the_range_is_refused_and_sends_nothing(as_staff, trying, monkeypatch):
    shown, nested, firing = opened(as_staff), [], trials.attack.fire_probe

    def tried_meanwhile(*given):
        if not nested:
            nested.append(None)
            nested[0] = tried(as_staff, "attack", SQLMAP)
        return firing(*given)

    monkeypatch.setattr(trials.attack, "fire_probe", tried_meanwhile)

    first = tried(as_staff, "attack", SQLMAP)
    sent = len(slot_of(shown, trying).box.matching("sqlmap"))

    refused(nested[0], 409, "try_running", "range")
    assert (first.status_code, sent, tried(as_staff, "attack", SQLMAP).status_code) == (200, 1, 200)


def test_a_benign_try_goes_out_from_a_customer_s_address_and_says_what_came_back_and_what_it_alerted(as_staff, trying,
                                                                                                     es):
    shown = opened(as_staff)
    es.add("w", waf_alert("Inbound Anomaly Score Exceeded", "949110"))

    found = tried(as_staff, "benign", {**SEARCH, "expected_status": 200, "expected_text": "hello"}).json()
    off = tried(as_staff, "benign", {**SEARCH, "expected_status": 302}).json()

    assert (found["kind"], found["status"], found["answered"], found["marker"]) == ("benign", 200, True, MARKER)
    assert "<p>hello</p>" in found["body"] and found["lost"] == [] and (off["status"], off["answered"]) == (200, False)
    assert found["alerts"] == [{"engine": "waf", "signature": "Inbound Anomaly Score Exceeded", "rule": "949110",
                                "count": 1}]
    assert found["alerts_waited_seconds"] >= trials.ALERTS_WAIT_SECONDS
    slot = slot_of(shown, trying)
    sent = slot.customers.matching(MARKER)[0]
    assert sent.argv[sent.argv.index("--interface") + 1] in (*US_CUSTOMERS, *BR_CUSTOMERS)
    assert "w1.range.fsl.aps.or.kr/search/" in sent.text and not slot.box.matching(MARKER)


def test_an_attack_try_goes_out_from_kali_and_names_what_it_took_and_its_alerts_the_most_frequent_first(
        as_staff, trying, es):
    shown = opened(as_staff)
    for flow in range(1, 44):
        es.add(f"i{flow}", ids_alert("SQLi attempt - URI", flow=flow) if flow > 3 else
               ids_alert("XSS attempt - script tag", 9000003, flow=flow))
    es.add("w", waf_alert("SQL Injection Attack Detected via libinjection", "942100"))
    slot = slot_of(shown, trying)

    found = tried(as_staff, "attack", SQLMAP).json()
    slot.box.answer("sqlmap", "no rows")
    empty = tried(as_staff, "attack", SQLMAP).json()

    assert (found["kind"], found["status"], found["judge_error"]) == ("attack", None, "") and "| admin |" in found["body"]
    assert [one["key"] for one in found["lost"]] == ["board-auth-user-partial", "board-auth-user-admin",
                                                     "board-auth-user-full"]
    assert (empty["lost"], empty["already_lost"]) == ([], [])
    assert [(one["engine"], one["rule"], one["count"]) for one in found["alerts"]] == [
        ("ids", "9000101", 40), ("ids", "9000003", 3), ("waf", "942100", 1)]
    assert found["alerts_waited_seconds"] < trials.ALERTS_WAIT_SECONDS
    assert slot.box.matching("sqlmap") and not slot.customers.matching("sqlmap")


def test_a_try_on_a_wargame_its_target_judges_names_what_fell_after_it_apart_from_what_had_fallen_before(as_staff,
                                                                                                        trying):
    def lost(*names: str) -> str:
        return json.dumps({"lost": [{"objective": name, "at": "2026-12-10T05:00:00+00:00", "evidence": "row"}
                                    for name in names]})

    class Judged(FakeRunner):
        said = [lost("board_admin"), lost("board_admin", "news_photo")]

        def __call__(self, argv, stdin=None, timeout=60.0):
            if JUDGE_CHECK in " ".join(argv) and self.said:
                self.answers.insert(0, (JUDGE_CHECK, self.said.pop(0), 0))
            return super().__call__(argv, stdin, timeout)

    shown = opened(as_staff, "w2")
    target = slot_of(shown, trying).target = Judged()
    target.answer("stat -c", "root 700").answer(JUDGE_RESET, json.dumps({"values": W2_TRUTH}))

    found = tried(as_staff, "attack", {
        "name": "delete", "expect": "kboard_media_delete", "objectives": ["club-news-photo"],
        "request": {"method": "POST", "path": "/", "data": {"action": "kboard_media_delete"}}},
                  "w2").json()

    assert [one["key"] for one in found["lost"]] == ["club-news-photo"]
    assert [one["key"] for one in found["already_lost"]] == ["club-board-admin"]


@pytest.mark.parametrize("kind, entry, path", [("attack", {**SQLMAP, "objectives": ["gone"]}, "entry.objectives[0]"),
                                               ("probe", SEARCH, "kind")])
def test_a_tried_entry_the_wargame_could_not_hold_is_refused_before_anything_is_sent(as_staff, trying, kind, entry,
                                                                                    path):
    shown = opened(as_staff)

    refused(tried(as_staff, kind, entry), 400, "invalid_choice", path)
    assert not slot_of(shown, trying).box.matching("sqlmap") and not slot_of(shown, trying).customers.matching(MARKER)
