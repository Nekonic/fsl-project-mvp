import itertools
import json
import threading
from contextlib import contextmanager, nullcontext
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone

from sandbox import service as sandbox
from testing.fakerange import BR_CUSTOMERS, OK_PAGE, US_CUSTOMERS
from testing.fakes import BOARD_TRUTH, FakeElastic, FakeRunner, JUDGE_CHECK, NOTHING_LOST
from tests import examples
from tests.shape import refused
from training.content import checks, trials
from training.content import wargames as stored
from training.models import Allocation, Wargame
from training.round import allocation as allocations

DUMP = "| username | password |\n" + "".join(f"| {name} | {value} |\n" for name, value in BOARD_TRUTH.items())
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
    cloud.shares = {}
    ticks = itertools.count()
    monkeypatch.setattr(trials, "clock", lambda: float(next(ticks)))
    monkeypatch.setattr(trials, "pause", lambda seconds: None)
    monkeypatch.setattr(trials, "new_marker", lambda: MARKER)
    monkeypatch.setattr(trials, "beating", lambda allocation_id: nullcontext())
    monkeypatch.setattr(trials.defence, "detection_only", lambda held: {})
    for number in (1, 2):
        one = cloud.in_slot(number)
        one.customers.answer("cr.status=", OK_PAGE)
        one.box.answer("sqlmap", DUMP)
    return cloud


def opened(client, wargame: str = "w1") -> dict:
    answer = client.post(RANGE.format(wargame))
    assert answer.status_code == 201, answer.content
    sandbox.advance_refills()
    return client.get(RANGE.format(wargame)).json()


def ids_alert(signature: str, sid: int = 9000101) -> dict:
    now = timezone.now().isoformat()
    return {"@timestamp": now, "timestamp": now, "event": {"module": "suricata"}, "event_type": "alert",
            "flow_id": 1, "tx_id": 0, "alert": {"signature": signature, "signature_id": sid},
            "http": {"request_headers": [{"name": "X-Request-ID", "value": MARKER}]}}


def waf_alert(message: str, rule: str) -> dict:
    now = timezone.now().isoformat()
    return {"@timestamp": now, "event": {"module": "modsecurity"},
            "transaction": {"time_stamp": now, "request": {"headers": {"X-Request-ID": MARKER}},
                            "messages": [{"message": message, "details": {"ruleId": rule}}]}}


def test_a_staff_writing_range_is_built_from_the_wargame_s_latest_version_and_answers_its_state(as_staff, trying):
    made = as_staff.post(RANGE.format("w1"))
    shown = as_staff.get(RANGE.format("w1")).json()

    assert made.status_code == 201, made.content
    assert made.json()["state"] in ("building", "ready") and made.json()["version"] == 1
    assert shown["site"] == "https://w1.range.fsl.aps.or.kr" and shown["closed"] is None
    held = Allocation.objects.get(pk=shown["allocation"])
    assert held.purpose == "try" and held.checked_version == 1
    assert "w1.check1" in [wargame for one in trying.held.values() for wargame in one.ensured]


def test_an_unchecked_draft_is_what_the_writing_range_builds(as_staff, trying):
    found = Wargame.objects.get(pk="w1")
    stored.versioned(found, {**stored.latest(found).document, "port": 8080}, None)
    stored.forget()

    shown = opened(as_staff)

    assert shown["version"] == 2 and shown["state"] == "ready"
    assert stored.targets()["w1.check2"]["port"] == 8080


def saved(wargame: str = "w1", **changes) -> int:
    found = Wargame.objects.get(pk=wargame)
    made = stored.versioned(found, {**stored.latest(found).document, **changes}, None)
    stored.forget()
    return made.number


def test_a_try_after_a_save_that_leaves_the_range_s_build_alone_answers_from_the_saved_version(as_staff, trying):
    shown = opened(as_staff)
    document = stored.latest(Wargame.objects.get(pk="w1")).document
    renamed = [{**one, "name": f"{one['name']} renamed"} for one in document["objectives"]]
    number = saved(objectives=renamed)

    read = as_staff.get(RANGE.format("w1")).json()
    found = as_staff.post(TRY.format("w1"), {"kind": "attack", "entry": SQLMAP}, format="json")

    assert shown["version"] == 1 and read["outdated"] is False
    assert found.status_code == 200, found.content
    assert found.json()["version"] == number
    assert {one["name"] for one in found.json()["lost"]} == {one["name"] for one in renamed}


@pytest.mark.parametrize("change", [{"ids_rules": "alert http any any -> any any (msg:\"new\"; sid:9100001;)\n"},
                                    {"port": 8080}])
def test_a_save_that_changes_what_the_range_is_built_from_marks_it_outdated_and_a_try_on_it_is_refused(
        as_staff, trying, change):
    opened(as_staff)
    saved(**change)

    read = as_staff.get(RANGE.format("w1")).json()

    assert read["outdated"] is True and read["version"] == 1
    refused(as_staff.post(TRY.format("w1"), {"kind": "benign", "entry": SEARCH}, format="json"), 409,
            "range_outdated", "range")
    assert not any(one.customers.matching(MARKER) for one in trying.held.values())


def test_a_second_open_answers_409_with_the_range_already_open_and_builds_no_other(as_staff, trying):
    first = opened(as_staff)

    again = as_staff.post(RANGE.format("w1"))

    assert again.status_code == 409 and again.json()["allocation"] == first["allocation"]
    assert Allocation.objects.filter(purpose="try", closed=None).count() == 1


def test_a_read_renews_a_building_range_but_leaves_a_ready_one_to_its_idle_time(as_staff, trying, monkeypatch):
    shown = opened(as_staff)
    soon = timezone.now() + timedelta(seconds=5)
    Allocation.objects.filter(pk=shown["allocation"]).update(expires_at=soon)

    as_staff.get(RANGE.format("w1"))

    assert Allocation.objects.get(pk=shown["allocation"]).expires_at == soon
    monkeypatch.setattr(trials.allocations, "ready", lambda held: False)
    as_staff.get(RANGE.format("w1"))
    assert Allocation.objects.get(pk=shown["allocation"]).expires_at > timezone.now() + timedelta(
        seconds=trials.TRY_RANGE_IDLE_SECONDS - 60)


def test_idle_time_closes_the_range_and_returns_its_stack(as_staff, trying):
    shown = opened(as_staff)
    Allocation.objects.filter(pk=shown["allocation"]).update(expires_at=timezone.now() - timedelta(seconds=1))

    allocations.expire()

    closed = as_staff.get(RANGE.format("w1")).json()
    assert closed["state"] == "closed" and closed["closed_reason"] == "allocation_expired"
    assert not any(one.has_stack() and one.wargame == "w1.check1" for one in trying.held.values())


def test_closing_the_range_returns_its_stack_and_a_try_after_it_finds_none(as_staff, trying):
    shown = opened(as_staff)

    closed = as_staff.delete(RANGE.format("w1"))

    assert closed.status_code == 204
    assert Allocation.objects.get(pk=shown["allocation"]).closed is not None
    assert as_staff.get(RANGE.format("w1")).json()["state"] == "closed"
    refused(as_staff.post(TRY.format("w1"), {"kind": "benign", "entry": SEARCH}, format="json"), 404, "not_found",
            "range")
    refused(as_staff.delete(RANGE.format("w1")), 404, "not_found", "range")


def test_no_room_for_another_range_answers_range_quota_full(as_staff, cloud):
    refused(as_staff.post(RANGE.format("w1")), 503, "range_quota_full")
    assert not Allocation.objects.filter(purpose="try").exists()


def test_a_try_beats_its_allocation_while_it_runs_and_leaves_it_the_whole_idle_time_after(as_staff, trying,
                                                                                         monkeypatch):
    shown = opened(as_staff)
    beaten = []
    monkeypatch.setattr(trials, "beating", lambda allocation_id: beaten.append(allocation_id) or nullcontext())
    Allocation.objects.filter(pk=shown["allocation"]).update(expires_at=timezone.now() + timedelta(seconds=5))

    as_staff.post(TRY.format("w1"), {"kind": "benign", "entry": SEARCH}, format="json")

    assert beaten == [shown["allocation"]]
    assert Allocation.objects.get(pk=shown["allocation"]).expires_at > timezone.now() + timedelta(
        seconds=trials.TRY_RANGE_IDLE_SECONDS - 60)


def test_a_try_s_beat_holds_the_whole_idle_time_so_the_range_line_never_counts_down_under_a_running_try(
        monkeypatch):
    writing, written = threading.Event(), []

    class Rows:
        def filter(self, **given):
            return self

        def update(self, **given):
            written.append(given["expires_at"])
            writing.set()
            return 1

    monkeypatch.setattr(checks, "Allocation", SimpleNamespace(objects=Rows()))
    before = timezone.now()

    with trials.beating(7):
        assert writing.wait(5)

    assert written and min(written) >= before + timedelta(seconds=trials.TRY_RANGE_IDLE_SECONDS)


def test_a_try_stops_its_beat_before_it_renews_the_idle_time(as_staff, trying, monkeypatch):
    opened(as_staff)
    order = []

    @contextmanager
    def beat(allocation_id):
        yield
        order.append("beat stopped")

    kept = trials.kept_alive
    monkeypatch.setattr(trials, "beating", beat)
    monkeypatch.setattr(trials, "kept_alive", lambda held: order.append("kept alive") or kept(held))

    as_staff.post(TRY.format("w1"), {"kind": "benign", "entry": SEARCH}, format="json")

    assert order == ["beat stopped", "kept alive"]


def test_a_second_try_while_one_runs_on_the_range_answers_try_running_and_sends_nothing(as_staff, trying,
                                                                                        monkeypatch):
    opened(as_staff)
    nested = []
    fire = trials.attack.fire_probe

    def fire_and_try_again(held, hosts, entry, marker):
        if not nested:
            nested.append(None)
            nested[0] = as_staff.post(TRY.format("w1"), {"kind": "attack", "entry": SQLMAP}, format="json")
        return fire(held, hosts, entry, marker)

    monkeypatch.setattr(trials.attack, "fire_probe", fire_and_try_again)

    first = as_staff.post(TRY.format("w1"), {"kind": "attack", "entry": SQLMAP}, format="json")

    assert first.status_code == 200, first.content
    refused(nested[0], 409, "try_running", "range")
    slot = next(one for one in trying.held.values() if one.wargame == "w1.check1")
    assert len(slot.box.matching("sqlmap")) == 1
    later = as_staff.post(TRY.format("w1"), {"kind": "attack", "entry": SQLMAP}, format="json")
    assert later.status_code == 200, later.content


def test_a_try_on_a_range_still_building_answers_range_unavailable(as_staff, trying, monkeypatch):
    as_staff.post(RANGE.format("w1"))
    monkeypatch.setattr(trials.allocations, "ready", lambda held: False)

    refused(as_staff.post(TRY.format("w1"), {"kind": "benign", "entry": SEARCH}, format="json"), 503,
            "range_unavailable")


def test_a_benign_try_goes_out_from_the_customers_box_through_the_waf_and_answers_status_body_and_alerts(
        as_staff, trying, es):
    opened(as_staff)
    es.add("w", waf_alert("Inbound Anomaly Score Exceeded", "949110"))

    answer = as_staff.post(TRY.format("w1"), {"kind": "benign", "entry": {**SEARCH, "expected_status": 200,
                                                                          "expected_text": "hello"}}, format="json")

    assert answer.status_code == 200, answer.content
    found = answer.json()
    assert found["kind"] == "benign" and found["status"] == 200 and "<p>hello</p>" in found["body"]
    assert found["answered"] is True and found["marker"] == MARKER and found["lost"] == []
    assert found["alerts"] == [{"engine": "waf", "signature": "Inbound Anomaly Score Exceeded", "rule": "949110",
                                "count": 1}]
    assert found["alerts_waited_seconds"] >= trials.ALERTS_WAIT_SECONDS
    slot = next(one for one in trying.held.values() if one.wargame == "w1.check1")
    sent = slot.customers.matching(MARKER)
    assert sent and "--interface" in sent[-1].argv and sent[-1].argv[sent[-1].argv.index("--interface") + 1] in (
        *US_CUSTOMERS, *BR_CUSTOMERS)
    assert "w1.range.fsl.aps.or.kr/search/" in sent[-1].text and not slot.box.matching(MARKER)


def test_a_benign_try_off_its_expected_status_is_not_answered(as_staff, trying):
    opened(as_staff)

    found = as_staff.post(TRY.format("w1"), {"kind": "benign", "entry": {**SEARCH, "expected_status": 302}},
                          format="json").json()

    assert found["status"] == 200 and found["answered"] is False


def test_an_attack_try_goes_out_from_kali_and_names_the_objectives_the_target_s_reset_values_show_taken(
        as_staff, trying, es):
    opened(as_staff)
    es.add("i", ids_alert("BOARD SQL injection in sort"))
    es.add("w", waf_alert("SQL Injection Attack Detected via libinjection", "942100"))

    found = as_staff.post(TRY.format("w1"), {"kind": "attack", "entry": SQLMAP}, format="json").json()

    assert found["kind"] == "attack" and found["status"] is None and "| admin |" in found["body"]
    assert [one["key"] for one in found["lost"]] == ["board-auth-user-partial", "board-auth-user-admin",
                                                     "board-auth-user-full"]
    assert {(one["engine"], one["rule"]) for one in found["alerts"]} == {("ids", "9000101"), ("waf", "942100")}
    assert found["alerts_waited_seconds"] < trials.ALERTS_WAIT_SECONDS and found["judge_error"] == ""
    slot = next(one for one in trying.held.values() if one.wargame == "w1.check1")
    assert slot.box.matching("sqlmap") and not slot.customers.matching("sqlmap")


def test_an_attack_try_answers_its_alerts_grouped_by_engine_rule_and_signature_with_a_count_most_first(
        as_staff, trying, es, monkeypatch):
    opened(as_staff)
    monkeypatch.setattr(trials, "ALERTS_WAIT_SECONDS", 3.0)
    for number in range(1, 41):
        es.add(f"i{number}", {**ids_alert("SQLi attempt - URI"), "flow_id": number})
    for number in range(1, 4):
        es.add(f"x{number}", {**ids_alert("XSS attempt - script tag", 9000003), "flow_id": 100 + number})
    es.add("w", waf_alert("SQL Injection Attack Detected via libinjection", "942100"))

    found = as_staff.post(TRY.format("w1"), {"kind": "attack", "entry": SQLMAP}, format="json").json()

    assert found["alerts"] == [
        {"engine": "ids", "signature": "SQLi attempt - URI", "rule": "9000101", "count": 40},
        {"engine": "ids", "signature": "XSS attempt - script tag", "rule": "9000003", "count": 3},
        {"engine": "waf", "signature": "SQL Injection Attack Detected via libinjection", "rule": "942100", "count": 1}]


def test_an_attack_whose_answer_holds_no_value_loses_nothing(as_staff, trying):
    opened(as_staff)
    for one in trying.held.values():
        one.box.answer("sqlmap", "no rows")

    found = as_staff.post(TRY.format("w1"), {"kind": "attack", "entry": SQLMAP}, format="json").json()

    assert found["lost"] == [] and found["already_lost"] == []


class Judged(FakeRunner):
    def __init__(self, *said: str):
        super().__init__()
        self.said = list(said)
        self.answer("stat -c", "root 700")

    def __call__(self, argv, stdin=None, timeout=60.0):
        if JUDGE_CHECK in " ".join(argv) and self.said:
            self.answers.insert(0, (JUDGE_CHECK, self.said.pop(0), 0))
        return super().__call__(argv, stdin, timeout)


def lost(*names: str) -> str:
    return json.dumps({"lost": [{"objective": name, "at": "2026-12-10T05:00:00+00:00", "evidence": "row"}
                                for name in names]})


def test_an_attack_on_a_check_judged_wargame_names_what_check_printed_lost_after_it_apart_from_before(
        as_staff, trying):
    made = as_staff.post("/api/staff/wargames/import/", examples.exported("w2"), format="json").json()
    for one in trying.held.values():
        one.target = Judged(lost("rogue_admin"), lost("rogue_admin", "option_flip"))
    flip = {"name": "flip", "expect": "users_can_register", "objectives": ["corp-self-registration"],
            "request": {"method": "POST", "path": "/wp-admin/admin-ajax.php", "data": {"option": "users_can_register"}}}
    opened(as_staff, made["id"])

    found = as_staff.post(TRY.format(made["id"]), {"kind": "attack", "entry": flip}, format="json")

    assert found.status_code == 200, found.content
    assert [one["key"] for one in found.json()["lost"]] == ["corp-self-registration"]
    assert [one["key"] for one in found.json()["already_lost"]] == ["corp-rogue-admin"]


def test_a_tried_entry_is_checked_against_the_document_before_anything_is_sent(as_staff, trying):
    opened(as_staff)

    refused(as_staff.post(TRY.format("w1"), {"kind": "attack", "entry": {**SQLMAP, "objectives": ["gone"]}},
                          format="json"), 400, "invalid_choice", "entry.objectives[0]")
    refused(as_staff.post(TRY.format("w1"), {"kind": "probe", "entry": SEARCH}, format="json"), 400,
            "invalid_choice", "kind")
    assert not any(one.box.matching("sqlmap") for one in trying.held.values())


def test_a_learner_may_not_open_read_try_or_close_a_writing_range(as_learner):
    refused(as_learner.post(RANGE.format("w1")), 403, "not_staff")
    refused(as_learner.get(RANGE.format("w1")), 403, "not_staff")
    refused(as_learner.delete(RANGE.format("w1")), 403, "not_staff")
    refused(as_learner.post(TRY.format("w1"), {"kind": "benign", "entry": SEARCH}, format="json"), 403, "not_staff")
