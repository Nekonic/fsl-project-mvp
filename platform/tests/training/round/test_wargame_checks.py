import inspect
import itertools
import json
import time
from datetime import timedelta

import pytest
from django.utils import timezone

from sandbox import service as sandbox
from sandbox import targets
from sandbox.runner import Ran
from telemetry.elastic import ElasticUnavailable
from testing import factories
from testing.fakerange import OK_PAGE
from testing.fakes import W1_TRUTH
from tests import examples
from tests.shape import refused
from tests.training.round.conftest import build_failed, slot_build_timers_fired, keep_ready
from training.content import checks
from training.content import wargames as stored
from training.models import Allocation, Wargame, WargameVersion
from training.round import allocation as allocations
from training.round import deadlines

DUMP = "| username | password |\n" + "".join(f"| {name} | {value} |\n" for name, value in W1_TRUTH.items())


def recording_node(original):
    def answered(self, argv, stdin=None, timeout=60.0):
        text = " ".join(argv)
        if "tcpdump" in text:
            return Ran(0, "4242\n")
        if "base64 -w0" in text:
            return Ran(0, "cGNhcA==")
        return original(self, argv, stdin, timeout)

    return answered


def every_attack_alerted(allocation, ids_rules, folder, cases, live):
    return {case["case"]: {"survived": case["malicious"],
                           "alerts": [{"engine": "ids", "rule": "1", "signature": "SQL"}] if case["malicious"] else []}
            for case in cases}


def watching(raised=()):
    asked = []

    class Watch:
        def __init__(self, slot, since):
            self.slot = slot

        def read(self):
            return None

        def of(self, marker):
            asked.append((self.slot, marker))
            return [dict(one) for one in raised]

    Watch.asked = asked
    return Watch


def drafted(wargame: str = "w1", **changes) -> WargameVersion:
    found = Wargame.objects.get(pk=wargame)
    made = stored.versioned(found, {**stored.latest(found).document, **changes}, None)
    stored.forget()
    return made


@pytest.fixture
def checking(cloud, settings, tmp_path, monkeypatch):
    settings.CR_PROBES = tmp_path / "probes"
    keep_ready({})
    monkeypatch.setattr(checks, "threaded", lambda work: work())
    monkeypatch.setattr(checks, "pause", lambda seconds: slot_build_timers_fired())
    monkeypatch.setattr(checks, "range_wait", lambda slot, seen, seconds: slot_build_timers_fired())
    monkeypatch.setattr(checks.defence, "check_alerts", every_attack_alerted)
    monkeypatch.setattr(checks.marked_alerts, "Marked", watching())
    ticks = itertools.count()
    monkeypatch.setattr(checks, "ticking", lambda: float(next(ticks)))
    for one in (cloud.in_slot(1), cloud.in_slot(2)):
        one.target.answers.insert(0, ("date +%s.%N", f"{time.time():.6f}\n", 0))
        one.box.answer("cr.status=", OK_PAGE)
        one.box.answer("sqlmap", DUMP)
        node = one.defence.node_runner("sensor")
        monkeypatch.setattr(type(node), "__call__", recording_node(type(node).__call__))
    return cloud


def codes(progress: dict) -> list[tuple[str, str, bool]]:
    return [(one["code"], one["subject"], one["passed"]) for one in progress["lines"]]


def test_a_check_builds_its_own_range_from_the_draft_runs_every_criterion_and_passes_the_version(
        as_staff, checking, settings):
    drafted("w1")

    started = as_staff.post("/api/staff/wargames/w1/check/")
    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    assert started.status_code == 202, started.content
    assert started.json()["wargame"] == "w1" and started.json()["version"] == 2
    assert progress["state"] == "passed" and progress["check_state"] == "passed", codes(progress)
    found = codes(progress)
    assert found[:4] == [("range_ready", "", True), ("target_clock", "", True), ("judge_file", "reset", True),
                         ("reset_values", "", True)]
    assert {code for code, _, _ in found} == {"range_ready", "target_clock", "judge_file", "reset_values",
                                              "benign_answered", "attack_alerted", "objective_lost"}
    assert [subject for code, subject, _ in found if code == "objective_lost"] == [
        "board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full"]
    assert "w1.check2" in [wargame for one in checking.held.values() for wargame in one.ensured]
    assert stored.read("w1").version == 2
    allocation = Allocation.objects.get(pk=started.json()["allocation"])
    assert allocation.purpose == "check" and allocation.closed is not None


def notes(progress: dict, code: str) -> list[tuple[str, str, dict]]:
    return [(one["subject"], one["note"], one["params"]) for one in progress["lines"] if one["code"] == code]


def test_every_line_says_what_it_found_as_a_note_with_its_values_for_the_screen_to_word(as_staff, checking):
    drafted("w1")

    as_staff.post("/api/staff/wargames/w1/check/")
    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    assert notes(progress, "range_ready") == [("", "", {})]
    assert [(note, set(params)) for _, note, params in notes(progress, "target_clock")] == [("seconds", {"seconds"})]
    assert notes(progress, "judge_file") == [("reset", "owner_mode", {"owner": "root", "mode": "700",
                                                                      "expected_owner": "root", "expected_mode": "700"})]
    assert notes(progress, "reset_values") == [("", "values", {"count": len(W1_TRUTH), "accounts": ["admin"]})]
    assert {(note, params["status"]) for _, note, params in notes(progress, "benign_answered")} <= {
        ("answered", 200), ("answered", 302)}
    assert ("board-sqli-search", "alerted", {"expect": "SQL", "alerts": [
        {"engine": "ids", "rule": "1", "signature": "SQL", "count": 1}]}) in notes(progress, "attack_alerted")
    taken = notes(progress, "objective_lost")
    assert {note for _, note, _ in taken} == {"taken"}
    assert all("board-sqli-orderby-sqlmap" in params["requests"] for _, _, params in taken)


def test_an_old_line_with_no_note_reads_back_as_its_raw_detail(as_staff, checking):
    version = drafted("w1")
    WargameVersion.objects.filter(pk=version.pk).update(check_state="failed", check_result={
        "state": "failed", "allocation": None, "started": None, "finished": None,
        "lines": [{"code": "reset_values", "subject": "", "passed": False, "detail": "0 values"}]})

    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    assert progress["lines"] == [{"code": "reset_values", "subject": "", "passed": False, "detail": "0 values",
                                  "note": "raw", "params": {}}]


def test_a_check_records_the_probes_of_its_version_with_the_target_s_values_hidden(as_staff, checking, settings):
    drafted("w1")

    as_staff.post("/api/staff/wargames/w1/check/")

    folder = settings.CR_PROBES / "w1" / "v2"
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["version"] == 2 and "board-normal-search" in manifest["cases"]
    assert manifest["cases"]["board-sqli-search"]["malicious"] is True
    assert (folder / "board-sqli-search.pcap").read_bytes() == b"pcap"
    assert json.loads((folder / "board-sqli-search.response.json").read_text())["status"] == 200
    assert [path.name for path in folder.parent.iterdir()] == ["v2"]


def test_a_failing_criterion_fails_the_version_and_the_wargame_stays_out_of_published_problems(as_staff, checking):
    made = as_staff.post("/api/staff/wargames/import/", examples.exported("w2"), format="json").json()
    for one in checking.held.values():
        one.target.answer("stat -c", "app 755")

    as_staff.post(f"/api/staff/wargames/{made['id']}/check/")
    progress = as_staff.get(f"/api/staff/wargames/{made['id']}/check/").json()

    assert progress["state"] == "failed" and progress["check_state"] == "failed"
    assert ("judge_file", "check", False) in codes(progress)
    assert next(one for one in progress["lines"] if one["code"] == "judge_file")["detail"] == "app 755"
    refused(as_staff.post("/api/staff/problems/", factories.round_problem({"wargame": made["id"], "published": True}),
                          format="json"), 400, "wargame_not_checked", "problem.wargame")


def test_an_attack_whose_chosen_alert_was_not_raised_fails_its_line(as_staff, checking, monkeypatch):
    drafted("w1")
    monkeypatch.setattr(checks.defence, "check_alerts", lambda allocation, ids_rules, folder, cases, live: {
        case["case"]: {"survived": False, "alerts": []} for case in cases})

    as_staff.post("/api/staff/wargames/w1/check/")
    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    assert ("attack_alerted", "board-sqli-search", False) in codes(progress)
    assert progress["check_state"] == "failed" and stored.read("w1").version == 1


def test_an_attack_line_names_each_alert_once_with_how_many_times_it_was_raised(as_staff, checking, monkeypatch):
    drafted("w1")
    monkeypatch.setattr(checks.defence, "check_alerts", lambda allocation, ids_rules, folder, cases, live: {
        case["case"]: {"survived": True, "alerts": [URI_SQLI] * 2080 + [XSS, URI_SQLI]} for case in cases})

    as_staff.post("/api/staff/wargames/w1/check/")
    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    detail = next(one for one in progress["lines"] if one["code"] == "attack_alerted")["detail"]
    assert detail == "expect 'SQL': ids 9000001 SQLi attempt - URI x2081; ids 9000003 XSS attempt"
    assert notes(progress, "attack_alerted")[0][2] == {"expect": "SQL", "alerts": [
        {**URI_SQLI, "count": 2081}, {**XSS, "count": 1}]}


def test_every_alert_a_check_line_carries_is_its_engine_code_rule_signature_and_count_never_display_text(
        as_staff, checking, monkeypatch):
    drafted("w1")
    monkeypatch.setattr(checks.defence, "check_alerts", lambda allocation, ids_rules, folder, cases, live: {
        case["case"]: {"survived": case["malicious"], "alerts": [URI_SQLI, {**XSS, "engine": "waf"}]} for case in cases})

    as_staff.post("/api/staff/wargames/w1/check/")
    lines = as_staff.get("/api/staff/wargames/w1/check/").json()["lines"]

    carried = [alert for line in lines if line["note"] in ("answered", "alerted") for alert in line["params"]["alerts"]]
    assert carried and all(set(alert) == {"engine", "rule", "signature", "count"} and alert["engine"] in ("ids", "waf")
                           and isinstance(alert["count"], int) for alert in carried), carried


def test_a_stored_check_whose_alerts_were_written_as_one_line_reads_back_split_into_engine_rule_and_signature(
        as_staff, checking):
    version = drafted("w1")
    WargameVersion.objects.filter(pk=version.pk).update(check_state="passed", check_result={
        "state": "passed", "allocation": None, "started": None, "finished": None,
        "lines": [{"code": "attack_alerted", "subject": "board-sqli-search", "passed": True, "detail": "", "note": "alerted",
                   "params": {"expect": "SQL", "alerts": [{"alert": "ids 9000001 SQLi attempt - URI", "count": 2}]}}]})

    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    assert progress["lines"][0]["params"]["alerts"] == [{**URI_SQLI, "count": 2}]


def test_a_target_ssh_refusal_fails_the_range_line_with_its_exit_code(as_staff, checking):
    drafted("w1")
    for one in checking.held.values():
        one.target.answer("true", "", 255)

    as_staff.post("/api/staff/wargames/w1/check/")
    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    assert notes(progress, "range_ready") == [("", "ssh_exit", {"exit_code": 255})]


URI_SQLI = {"engine": "ids", "rule": "9000001", "signature": "SQLi attempt - URI"}
XSS = {"engine": "ids", "rule": "9000003", "signature": "XSS attempt"}
LIBINJECTION = {"engine": "waf", "rule": "942100", "signature": "SQL Injection Attack Detected via libinjection"}


def tool_requests() -> set[str]:
    return {entry["name"] for entry in stored.latest(Wargame.objects.get(pk="w1")).document["attack_requests"]
            if "tool" in entry}


def test_a_tool_attack_hands_the_check_the_waf_alerts_its_range_raised_under_its_marker(as_staff, checking, settings,
                                                                                        monkeypatch):
    drafted("w1")
    watch = watching([LIBINJECTION, {"engine": "ids", "rule": "9000101", "signature": "SQLi attempt - URI"}])
    monkeypatch.setattr(checks.marked_alerts, "Marked", watch)
    handed = {}

    def alerted(allocation, ids_rules, folder, cases, live):
        handed.update(live)
        return every_attack_alerted(allocation, ids_rules, folder, cases, live)

    monkeypatch.setattr(checks.defence, "check_alerts", alerted)

    started = as_staff.post("/api/staff/wargames/w1/check/")

    assert set(handed) == tool_requests() and len(handed) == 6
    assert all(alerts == [{"rule": "942100", "signature": LIBINJECTION["signature"]}] for alerts in handed.values())
    manifest = json.loads((settings.CR_PROBES / "w1" / "v2" / "manifest.json").read_text())
    slot = Allocation.objects.get(pk=started.json()["allocation"]).slot
    assert set(watch.asked) == {(slot, manifest["cases"][name]["marker"]) for name in tool_requests()}


def test_a_tool_attack_whose_live_alerts_could_not_be_read_fails_its_line_with_the_reason(as_staff, checking,
                                                                                          monkeypatch):
    drafted("w1")

    class Unread(watching()):
        def read(self):
            raise ElasticUnavailable("could not reach Elasticsearch: refused")

    monkeypatch.setattr(checks.marked_alerts, "Marked", Unread)
    monkeypatch.setattr(checks.defence, "check_alerts", lambda allocation, ids_rules, folder, cases, live: {
        case["case"]: {"survived": not case["tool_case"] or case["case"] in live, "alerts": []} for case in cases})

    as_staff.post("/api/staff/wargames/w1/check/")
    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    tools = [one for one in progress["lines"] if one["code"] == "attack_alerted" and one["subject"] in tool_requests()]
    assert len(tools) == 6 and not any(one["passed"] for one in tools)
    assert all("elastic_unavailable" in one["detail"] and one["note"] == "raw" for one in tools)


def expecting(**given):
    return [{**entry, **given} for entry in stored.latest(Wargame.objects.get(pk="w1")).document["benign_requests"]]


def benign_lines(progress: dict) -> list[tuple[bool, str]]:
    return [(one["passed"], one["detail"]) for one in progress["lines"] if one["code"] == "benign_answered"]


def test_a_benign_request_with_an_expected_status_and_text_passes_only_on_that_answer(as_staff, checking):
    drafted("w1", benign_requests=expecting(expected_status=200, expected_text="hello"))

    as_staff.post("/api/staff/wargames/w1/check/")
    held = benign_lines(as_staff.get("/api/staff/wargames/w1/check/").json())

    assert held and all(passed for passed, _ in held)


def test_a_benign_answer_off_its_expected_status_or_missing_its_text_fails_and_says_which(as_staff, checking):
    drafted("w1", benign_requests=expecting(expected_status=201, expected_text="goodbye"))

    as_staff.post("/api/staff/wargames/w1/check/")
    held = benign_lines(as_staff.get("/api/staff/wargames/w1/check/").json())

    assert held and not any(passed for passed, _ in held)
    assert all(detail.startswith("200, expected 201; missing 'goodbye'") for _, detail in held)
    assert all(params == {"status": 200, "expected_status": 201, "missing": "goodbye", "alerts": []}
               for _, note, params in notes(as_staff.get("/api/staff/wargames/w1/check/").json(), "benign_answered"))


def test_an_objective_no_aimed_attack_takes_fails_its_line(as_staff, checking):
    drafted("w1")
    for one in checking.held.values():
        one.box.answer("sqlmap", "no rows")

    as_staff.post("/api/staff/wargames/w1/check/")
    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    assert ("objective_lost", "board-auth-user-admin", False) in codes(progress)
    assert ("board-auth-user-admin", "not_taken", {}) in notes(progress, "objective_lost")


def test_a_second_check_of_one_wargame_is_refused_while_the_first_runs(as_staff, cloud, monkeypatch):
    keep_ready({})
    monkeypatch.setattr(checks, "threaded", lambda work: None)

    assert as_staff.post("/api/staff/wargames/w1/check/").status_code == 202
    refused(as_staff.post("/api/staff/wargames/w1/check/"), 409, "check_running")
    assert as_staff.get("/api/staff/wargames/w1/check/").json()["state"] == "running"


def test_a_check_with_no_range_left_to_build_answers_range_quota_full(as_staff, cloud, monkeypatch):
    monkeypatch.setattr(checks, "threaded", lambda work: None)

    refused(as_staff.post("/api/staff/wargames/w1/check/"), 503, "range_quota_full")
    assert not Allocation.objects.filter(purpose="check").exists()


def test_the_draft_under_check_is_built_on_its_own_range_and_never_offered_to_a_learner(as_staff, cloud,
                                                                                        monkeypatch):
    keep_ready({})
    monkeypatch.setattr(checks, "threaded", lambda work: None)
    targets.provide(stored.targets)
    drafted("w1", port=8080)

    as_staff.post("/api/staff/wargames/w1/check/")

    assert targets.declared()["w1.check2"].port == 8080 and targets.declared()["w1"].port == 80
    assert stored.read("w1").version == 1


def test_a_check_the_platform_stopped_fails_cleanly_once_its_allocation_expired(as_staff, cloud, monkeypatch):
    keep_ready({})
    monkeypatch.setattr(checks, "threaded", lambda work: None)
    allocation_id = as_staff.post("/api/staff/wargames/w1/check/").json()["allocation"]
    Allocation.objects.filter(pk=allocation_id).update(expires_at=timezone.now() - timedelta(seconds=1))

    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    assert progress["state"] == "failed" and codes(progress) == [("check_interrupted", "", False)]
    assert Allocation.objects.get(pk=allocation_id).closed is not None


def test_a_progress_read_while_the_check_returns_its_own_range_leaves_the_result_to_the_check(
        as_staff, checking, monkeypatch):
    drafted("w1")
    closing = checks.allocations.close_allocation

    def read_while_returning(held, *args, **named):
        closed = closing(held, *args, **named)
        checks.settle()
        return closed

    monkeypatch.setattr(checks.allocations, "close_allocation", read_while_returning)

    as_staff.post("/api/staff/wargames/w1/check/")
    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    assert progress["state"] == "passed" and progress["check_state"] == "passed", codes(progress)
    assert "check_interrupted" not in {code for code, _, _ in codes(progress)}


def test_a_check_whose_allocation_has_not_expired_is_left_running(as_staff, cloud, monkeypatch):
    keep_ready({})
    monkeypatch.setattr(checks, "threaded", lambda work: None)
    as_staff.post("/api/staff/wargames/w1/check/")

    assert checks.settle() == [] and as_staff.get("/api/staff/wargames/w1/check/").json()["state"] == "running"


def test_a_check_whose_range_did_not_build_fails_with_the_build_s_reason_and_closes_its_allocation(
        as_staff, checking, monkeypatch):
    drafted("w1")
    monkeypatch.setattr(checks, "range_wait", lambda slot, seen, seconds: build_failed(1, "no active image in Glance"))

    allocation_id = as_staff.post("/api/staff/wargames/w1/check/").json()["allocation"]
    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    assert codes(progress) == [("range_ready", "", False)] and "no active image in Glance" in progress["lines"][0][
        "detail"]
    assert Allocation.objects.get(pk=allocation_id).closed_reason == "range_build_failed"


def test_a_check_whose_build_failed_on_its_build_timer_keeps_the_build_s_reason(as_staff, checking, monkeypatch):
    drafted("w1")

    def build_timer_fired(slot, seen, seconds):
        build_failed(1, "no active image in Glance")
        deadlines.advance_slot_build(1)

    monkeypatch.setattr(checks, "range_wait", build_timer_fired)

    allocation_id = as_staff.post("/api/staff/wargames/w1/check/").json()["allocation"]
    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    assert Allocation.objects.get(pk=allocation_id).closed_reason == "range_build_failed"
    assert codes(progress) == [("range_ready", "", False)], progress["lines"]
    assert "no active image in Glance" in progress["lines"][0]["detail"]


def test_a_progress_read_while_the_failed_range_is_returned_keeps_the_build_s_reason(
        as_staff, checking, monkeypatch):
    drafted("w1")
    monkeypatch.setattr(checks, "range_wait", lambda slot, seen, seconds: build_failed(1, "no active image in Glance"))
    slot = checking.in_slot(1)
    deleting = type(slot).reset_slot

    def polled_while_deleting(self):
        checks.progress("w1")
        return deleting(self)

    monkeypatch.setattr(type(slot), "reset_slot", polled_while_deleting)

    as_staff.post("/api/staff/wargames/w1/check/")
    progress = as_staff.get("/api/staff/wargames/w1/check/").json()

    assert codes(progress) == [("range_ready", "", False)], progress["lines"]
    assert "no active image in Glance" in progress["lines"][0]["detail"]


def test_a_check_whose_allocation_closed_without_it_ends_once_the_grace_has_passed(as_staff, cloud, monkeypatch):
    keep_ready({})
    monkeypatch.setattr(checks, "threaded", lambda work: None)
    allocation_id = as_staff.post("/api/staff/wargames/w1/check/").json()["allocation"]
    checks.allocations.close_allocation(Allocation.objects.get(pk=allocation_id), "allocation_expired")

    assert checks.settle() == []
    assert checks.settle(timezone.now() + checks.CLOSE_GRACE + timedelta(seconds=1)) != []
    progress = as_staff.get("/api/staff/wargames/w1/check/").json()
    assert progress["state"] == "failed" and codes(progress) == [("check_interrupted", "", False)]


def test_a_learner_may_not_start_or_read_a_check(as_learner):
    refused(as_learner.post("/api/staff/wargames/w1/check/"), 403, "not_staff")
    refused(as_learner.get("/api/staff/wargames/w1/check/"), 403, "not_staff")


def test_a_check_another_process_opened_is_in_the_range_plan_at_once_so_its_stack_is_never_stale(as_staff, cloud,
                                                                                                monkeypatch):
    keep_ready({})
    monkeypatch.setattr(checks, "threaded", lambda work: None)
    drafted("w1")
    assert "w1.check2" not in stored.targets()
    monkeypatch.setattr(stored, "forget", lambda: None)
    monkeypatch.setattr(checks.allocations.content, "forget_wargames", lambda: None)

    as_staff.post("/api/staff/wargames/w1/check/")

    assert "w1.check2" in stored.targets()



def test_a_check_waits_for_its_range_on_the_slot_s_change_with_no_interval_of_its_own():
    asked = inspect.signature(allocations.wait_until_ready).parameters

    assert "every" not in asked and "pause" not in asked and list(asked)[:2] == ["held", "wait"]
