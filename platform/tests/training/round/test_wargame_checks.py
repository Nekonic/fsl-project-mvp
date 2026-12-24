import itertools
import json
import time
from datetime import timedelta

import pytest
from django.utils import timezone

from sandbox.runner import Ran
from telemetry.elastic import ElasticUnavailable
from testing import factories
from testing.fakerange import OK_PAGE
from testing.fakes import W1_TRUTH
from tests import examples
from tests.shape import refused
from tests.training.round.conftest import build_failed, keep_ready, slot_build_timers_fired
from training import background
from training.content import checks
from training.content import wargames as stored
from training.models import Allocation, Round, Wargame, WargameVersion
from training.round import deadlines

CHECK = "/api/staff/wargames/{}/check/"
DUMP = "| username | password |\n" + "".join(f"| {name} | {value} |\n" for name, value in W1_TRUTH.items())
URI_SQLI = {"engine": "ids", "rule": "9000001", "signature": "SQLi attempt - URI"}
XSS = {"engine": "ids", "rule": "9000003", "signature": "XSS attempt"}
LIBINJECTION = {"engine": "waf", "rule": "942100", "signature": "SQL Injection Attack Detected via libinjection"}


def recording_node(original):
    def answered(self, argv, stdin=None, timeout=60.0):
        text = " ".join(argv)
        if "tcpdump" in text:
            return Ran(0, "4242\n")
        if "base64 -w0" in text:
            return Ran(0, "cGNhcA==")
        return original(self, argv, stdin, timeout)

    return answered


def replayed(survived, alerts):
    return lambda allocation, ids_rules, folder, cases, live: {
        case["case"]: {"survived": survived(case, live), "alerts": list(alerts) if case["malicious"] else []}
        for case in cases}


class Watch:
    def __init__(self, slot, since):
        self.slot = slot

    def read(self):
        return None

    def of(self, marker):
        return []


@pytest.fixture
def checking(cloud, settings, tmp_path, monkeypatch):
    settings.CR_PROBES = tmp_path / "probes"
    keep_ready({})
    monkeypatch.setattr(checks, "pause", lambda seconds: slot_build_timers_fired())
    monkeypatch.setattr(checks, "range_wait", lambda slot, seen, seconds: slot_build_timers_fired())
    monkeypatch.setattr(checks.defence, "check_alerts", replayed(lambda case, live: case["malicious"], [URI_SQLI]))
    monkeypatch.setattr(checks.marked_alerts, "Marked", Watch)
    ticks = itertools.count()
    monkeypatch.setattr(checks, "ticking", lambda: float(next(ticks)))
    now = time.time()
    monkeypatch.setattr(checks, "clock", lambda: now)
    for one in (cloud.in_slot(1), cloud.in_slot(2)):
        one.target.answers.insert(0, ("date +%s.%N", f"{now:.6f}\n", 0))
        one.box.answer("cr.status=", OK_PAGE)
        one.box.answer("sqlmap", DUMP)
        node = one.defence.node_runner("sensor")
        monkeypatch.setattr(type(node), "__call__", recording_node(type(node).__call__))
    return cloud


def drafted(**changes) -> WargameVersion:
    found = Wargame.objects.get(pk="w1")
    made = stored.versioned(found, {**stored.latest(found).document, **changes}, None)
    stored.forget()
    return made


def checked(client, wargame: str = "w1") -> dict:
    started = client.post(CHECK.format(wargame))
    assert started.status_code == 202, started.content
    return client.get(CHECK.format(wargame)).json()


def shown(progress: dict, code: str) -> list[tuple[str, bool, str, dict]]:
    return [(one["subject"], one["passed"], one["note"], one["params"]) for one in progress["lines"]
            if one["code"] == code]


def codes(progress: dict) -> list[tuple[str, bool]]:
    return [(one["code"], one["passed"]) for one in progress["lines"]]


def test_a_draft_that_meets_every_criterion_on_a_range_of_its_own_becomes_the_version_learners_get(
        as_staff, checking, settings):
    drafted()
    before = stored.read("w1").version
    for one in (checking.in_slot(1), checking.in_slot(2)):
        one.box.answer("cr.status=", OK_PAGE.replace("hello", f"hello {W1_TRUTH['admin']}"))

    progress = checked(as_staff)

    assert (before, stored.read("w1").version) == (1, 2)
    assert (progress["wargame"], progress["version"], progress["state"], progress["check_state"]) == (
        "w1", 2, "passed", "passed")
    assert codes(progress)[:5] == [
        (code, True) for code in ("range_ready", "ids_rules", "target_clock", "judge_file", "reset_values")]
    assert {code for code, _ in codes(progress)[5:]} == {"benign_answered", "attack_alerted", "objective_lost"}
    assert shown(progress, "judge_file") == [("reset", True, "owner_mode", {
        "owner": "root", "mode": "700", "expected_owner": "root", "expected_mode": "700"})]
    assert shown(progress, "reset_values") == [("", True, "values", {"count": len(W1_TRUTH), "accounts": ["admin"]})]
    assert [(key, note) for key, _, note, _ in shown(progress, "objective_lost")] == [
        (key, "taken") for key in ("board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full")]
    held = Allocation.objects.get(pk=progress["allocation"])
    assert held.purpose == "check" and held.closed is not None
    assert "w1.check2" in [wargame for one in checking.held.values() for wargame in one.ensured]
    folder = settings.CR_PROBES / "w1" / "v2"
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["version"] == 2 and manifest["cases"]["board-sqli-search"]["malicious"] is True
    assert (folder / "board-sqli-search.pcap").read_bytes() == b"pcap"
    assert "<p>hello " in (folder / "board-sqli-search.response.json").read_text()
    assert not any(value in one.read_text() for one in folder.glob("*.json") for value in W1_TRUTH.values())
    assert [path.name for path in folder.parent.iterdir()] == ["v2"]


@pytest.mark.parametrize("passes, kept", [(True, ["v1", "v5", "v6"]), (False, ["v1", "v4", "v5", "v6"])])
def test_a_check_leaves_only_the_recordings_an_unjudged_round_or_the_last_two_passed_versions_can_read(
        as_staff, checking, settings, monkeypatch, passes, kept):
    held = Allocation.objects.create(wargame_id="w1", purpose="round", slot=9, expires_at=timezone.now() + timedelta(days=1))
    for version, phase, judged in ((1, "running", None), (2, "ended", timezone.now())):
        Round.objects.create(allocation=held, matchup="pvp", phase=phase, judged_at=judged,
                             snapshot={"wargame": {"id": "w1", "version": version}})
    for number in (2, 3, 4, 5):
        WargameVersion.objects.filter(pk=drafted().pk).update(check_state="passed")
    recorded = [settings.CR_PROBES / name for name in (
        "w1/probes", "w1/v1", "w1/v2", "w1/v3", "w1/v3.old-9", "w1/v4", "w1/v5", "w2/v1")]
    for folder in recorded:
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text("{}")
    drafted()
    if passes:
        for one in (checking.in_slot(1), checking.in_slot(2)):
            one.box.answer("cr.status=", OK_PAGE.replace("hello", f"hello {W1_TRUTH['admin']}"))
    else:
        clock_off(checking, monkeypatch)

    assert checked(as_staff)["state"] == ("passed" if passes else "failed")

    assert sorted(folder.name for folder in (settings.CR_PROBES / "w1").iterdir()) == kept
    assert (settings.CR_PROBES / "w2/v1/manifest.json").exists()


def answered_on_the_box(asked: str, *answer):
    def broken(cloud, monkeypatch):
        for one in cloud.held.values():
            (one.box if asked == "sqlmap" else one.target).answer(asked, *answer)

    return broken


def clock_off(cloud, monkeypatch):
    monkeypatch.setattr(checks, "clock", lambda: 1000.0)
    answered_on_the_box("date +%s.%N", "1002.5\n")(cloud, monkeypatch)


def alerts_off(cloud, monkeypatch):
    monkeypatch.setattr(checks.defence, "check_alerts", replayed(lambda case, live: False, []))


def live_alerts_unread(cloud, monkeypatch):
    class Unread(Watch):
        def read(self):
            raise ElasticUnavailable("could not reach Elasticsearch: refused")

    monkeypatch.setattr(checks.marked_alerts, "Marked", Unread)
    monkeypatch.setattr(checks.defence, "check_alerts",
                        replayed(lambda case, live: not case["tool_case"] or case["case"] in live, []))


def nothing_broken(cloud, monkeypatch):
    return None


def benign_expecting(status: int, text: str) -> dict:
    return {"benign_requests": [{**entry, "expected_status": status, "expected_text": text}
                                for entry in examples.exported("w1")["document"]["benign_requests"]]}


@pytest.mark.parametrize("broken, changes, code, subject, note, params", [
    (answered_on_the_box("true", "", 255), {}, "range_ready", "", "ssh_exit", {"exit_code": 255}),
    (clock_off, {}, "target_clock", "", "seconds", {"seconds": "+2.5"}),
    *((answered_on_the_box("stat -c", f"{owner} {mode}"), {}, "judge_file", "reset", "owner_mode",
       {"owner": owner, "mode": mode, "expected_owner": "root", "expected_mode": "700"})
      for owner, mode in (("app", "700"), ("root", "755"))),
    (alerts_off, {}, "attack_alerted", "board-sqli-search", "alerted", {"expect": "SQL", "alerts": []}),
    (live_alerts_unread, {}, "attack_alerted", "board-sqli-orderby-sqlmap", "raw", {}),
    (answered_on_the_box("sqlmap", "no rows"), {}, "objective_lost", "board-auth-user-admin", "not_taken", {}),
    (nothing_broken, benign_expecting(201, "goodbye"), "benign_answered", "board-normal-search", "answered",
     {"status": 200, "expected_status": 201, "missing": "goodbye", "alerts": []})])
def test_a_criterion_that_is_not_met_fails_its_line_and_keeps_the_draft_from_learners_and_problems(
        as_staff, checking, monkeypatch, broken, changes, code, subject, note, params):
    drafted(**changes)
    broken(checking, monkeypatch)

    progress = checked(as_staff)

    assert (subject, False, note, params) in shown(progress, code)
    assert (progress["state"], progress["check_state"], stored.read("w1").version) == ("failed", "failed", 1)


def test_a_wargame_with_no_attack_request_passes_and_every_objective_says_it_was_not_tried(as_staff, checking):
    drafted(attack_requests=[])

    progress = checked(as_staff)

    assert progress["state"] == "passed" and shown(progress, "objective_lost") == [
        (key, True, "not_tried", {}) for key in ("board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full")]


def test_a_wargame_that_never_passed_its_check_publishes_no_problem(as_staff, checking):
    made = as_staff.post("/api/staff/wargames/import/", examples.exported("w2"), format="json").json()["id"]
    checking.in_slot(1).target.answer("stat -c", "app 755")
    checked(as_staff, made)

    refused(as_staff.post("/api/staff/problems/", factories.round_problem({"wargame": made, "published": True}),
                          format="json"), 400, "wargame_not_checked", "problem.wargame")


def test_a_benign_request_that_answers_as_it_expects_passes_and_each_alert_is_listed_once_with_its_count(
        as_staff, checking, monkeypatch):
    drafted(**benign_expecting(200, "hello"))
    monkeypatch.setattr(checks.defence, "check_alerts",
                        replayed(lambda case, live: True, [URI_SQLI] * 2080 + [XSS, URI_SQLI]))

    progress = checked(as_staff)

    benign = shown(progress, "benign_answered")
    assert benign and all(passed for _, passed, _, _ in benign)
    assert shown(progress, "attack_alerted")[0][3] == {"expect": "SQL", "alerts": [
        {**URI_SQLI, "count": 2081}, {**XSS, "count": 1}]}


def test_a_tool_attack_is_judged_with_the_waf_alerts_its_own_marker_raised_on_its_range(as_staff, checking, settings,
                                                                                       monkeypatch):
    drafted()
    asked, handed = [], {}

    class Raised(Watch):
        def of(self, marker):
            asked.append((self.slot, marker))
            return [dict(LIBINJECTION), dict(URI_SQLI)]

    def judged(allocation, ids_rules, folder, cases, live):
        handed.update(live)
        return replayed(lambda case, live: case["malicious"], [])(allocation, ids_rules, folder, cases, live)

    monkeypatch.setattr(checks.marked_alerts, "Marked", Raised)
    monkeypatch.setattr(checks.defence, "check_alerts", judged)

    progress = checked(as_staff)

    tools = {one["name"] for one in examples.exported("w1")["document"]["attack_requests"] if "tool" in one}
    manifest = json.loads((settings.CR_PROBES / "w1" / "v2" / "manifest.json").read_text())
    assert handed == {name: [{"rule": "942100", "signature": LIBINJECTION["signature"]}] for name in tools} != {}
    slot = Allocation.objects.get(pk=progress["allocation"]).slot
    assert set(asked) == {(slot, manifest["cases"][name]["marker"]) for name in tools}


def test_a_check_stored_before_its_lines_had_notes_or_split_alerts_still_reads(as_staff, checking):
    old = {"code": "attack_alerted", "subject": "board-sqli-search", "passed": True, "detail": "0 values"}
    WargameVersion.objects.filter(pk=drafted().pk).update(check_state="passed", check_result={
        "state": "passed", "allocation": None, "started": None, "finished": None,
        "lines": [old, {**old, "note": "alerted", "params": {"expect": "SQL", "alerts": [
            {"alert": "ids 9000001 SQLi attempt - URI", "count": 2}]}}]})

    assert as_staff.get(CHECK.format("w1")).json()["lines"] == [
        {**old, "note": "raw", "params": {}},
        {**old, "note": "alerted", "params": {"expect": "SQL", "alerts": [{**URI_SQLI, "count": 2}]}}]


@pytest.fixture
def left(cloud, monkeypatch):
    keep_ready({})
    monkeypatch.setattr(background, "run", lambda name, work: name == "cr-check" or work())


def test_one_check_of_a_wargame_runs_at_a_time_and_only_while_a_range_can_be_built(as_staff, left, make_user):
    first = as_staff.post(CHECK.format("w1"))
    slot_build_timers_fired()
    checks.allocations.open_allocation(make_user("first"), "w1")

    assert first.status_code == 202
    refused(as_staff.post(CHECK.format("w1")), 409, "check_running")
    refused(as_staff.post(CHECK.format("w2")), 503, "range_quota_full")
    assert [as_staff.get(CHECK.format(wargame)).json()["state"] for wargame in ("w1", "w2")] == ["running", None]


def test_a_check_whose_range_was_closed_holds_neither_the_next_press_nor_a_deletion(as_staff, left):
    held = Allocation.objects.get(pk=as_staff.post(CHECK.format("w1")).json()["allocation"])
    checks.allocations.close_allocation(held, "allocation_expired")
    slot_build_timers_fired()
    assert as_staff.get(CHECK.format("w1")).json()["state"] == "running"

    again = as_staff.post(CHECK.format("w1"))

    assert again.status_code == 202
    checks.allocations.close_allocation(Allocation.objects.get(pk=again.json()["allocation"]), "allocation_expired")
    assert as_staff.get(CHECK.format("w1")).json()["state"] == "running"
    assert as_staff.delete("/api/staff/wargames/w1/").status_code == 204


@pytest.mark.parametrize("stopped_by", ["its range expiring", "its range being closed"])
def test_a_check_nothing_runs_any_more_ends_as_interrupted_and_gives_its_range_back(as_staff, left, stopped_by):
    Allocation.objects.create(wargame_id="w2", purpose="round", slot=9, expires_at=timezone.now() + timedelta(days=1))
    held = Allocation.objects.get(pk=as_staff.post(CHECK.format("w1")).json()["allocation"])
    if stopped_by == "its range being closed":
        checks.allocations.close_allocation(held, "allocation_expired")
    due_at = held.expires_at if held.closed is None else held.closed + checks.CLOSE_GRACE

    before = checks.settle(due_at - timedelta(seconds=1)), as_staff.get(CHECK.format("w1")).json()["state"]
    checks.settle(due_at + timedelta(seconds=1))
    progress = as_staff.get(CHECK.format("w1")).json()
    held.refresh_from_db()

    assert before == ([], "running") and held.closed is not None
    assert progress["state"] == "failed" and codes(progress) == [("check_interrupted", False)]


def test_a_read_while_a_check_gives_its_range_back_leaves_the_result_to_the_check(as_staff, checking, monkeypatch):
    drafted()
    closing = checks.allocations.close_allocation

    def read_meanwhile(held, *args, **named):
        closed = closing(held, *args, **named)
        checks.settle()
        return closed

    monkeypatch.setattr(checks.allocations, "close_allocation", read_meanwhile)

    progress = checked(as_staff)

    assert progress["state"] == "passed" and "check_interrupted" not in dict(codes(progress))


def test_a_version_whose_ids_rules_suricata_cannot_read_fails_with_its_line_before_any_request_is_sent(as_staff, checking):
    drafted(ids_rules="alert http any any -> any any (msg:\"one\"; sid:1;)\n"
                      "alert http any any -> any any (msg:\"two\"; http.ur; sid:2;)\n")
    for one in (checking.in_slot(1), checking.in_slot(2)):
        one.defence.sensors["sensor"].syntax = {2: "unknown rule keyword 'http.ur'."}

    progress = checked(as_staff)

    assert codes(progress) == [("range_ready", True), ("ids_rules", False)]
    assert shown(progress, "ids_rules") == [("", False, "at_line", {"line": 2})]
    assert "unknown rule keyword 'http.ur'" in progress["lines"][1]["detail"] and progress["check_state"] == "failed"
    assert not any("cr.status=" in text for one in checking.held.values() for text in one.box.texts())


def build_fails(monkeypatch, checking):
    monkeypatch.setattr(checks, "range_wait", lambda slot, seen, seconds: build_failed(1, "no active image in Glance"))


def build_fails_on_its_timer(monkeypatch, checking):
    monkeypatch.setattr(checks, "range_wait", lambda slot, seen, seconds: (
        build_failed(1, "no active image in Glance"), deadlines.advance_slot_build(1)))


def build_fails_and_is_read_while_it_is_deleted(monkeypatch, checking):
    build_fails(monkeypatch, checking)
    slot = checking.in_slot(1)
    deleting = type(slot).reset_slot
    monkeypatch.setattr(type(slot), "reset_slot", lambda self: (checks.progress("w1"), deleting(self))[1])


@pytest.mark.parametrize("failing", [build_fails, build_fails_on_its_timer, build_fails_and_is_read_while_it_is_deleted])
def test_a_check_whose_range_did_not_build_says_why_the_build_failed(as_staff, checking, monkeypatch, failing):
    drafted()
    failing(monkeypatch, checking)

    progress = checked(as_staff)

    assert codes(progress) == [("range_ready", False)]
    assert "no active image in Glance" in progress["lines"][0]["detail"]
    assert Allocation.objects.get(pk=progress["allocation"]).closed_reason == "range_build_failed"
