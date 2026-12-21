import json
import logging
import re
import time
from contextlib import contextmanager
from datetime import timedelta

import pytest
from django.utils import timezone

from cr.config import WafConfig
from sandbox import crs, pool, slot_builds
from sandbox import notices as wire
from sandbox import service as sandbox
from testing.fakes import JUDGE_CHECK, check_runner
from tests.training.round.conftest import pvp, url, keep_ready
from training.models import Allocation, Round, RuleSet, ToolRun
from training.round import allocation as allocations
from training.round import deadlines
from training.round import due
from training.round import lifecycle as service
from training.round import notices

SETUP, EXCLUSIONS, AFTER, HTTP, SERVER = WafConfig().files
CHECKED = ("rogue_admin", "option_flip", "content_write")


@pytest.fixture
def running(allocation, learner, other):
    return service.start_round(pvp(allocation, other, learner))


def heard(role, slot, kind, argument=""):
    notices.heard(wire.Notice(role, slot, kind, argument))


def terminal(found, engine):
    return list(RuleSet.objects.filter(round=found, engine=engine, source="terminal").order_by("version"))


def at(monkeypatch, seconds_from_now):
    moved = timezone.now().timestamp() + seconds_from_now
    monkeypatch.setattr(deadlines.timers, "now", lambda: moved)


def test_a_waf_reload_notice_records_the_version_once_under_the_engine_lock(monkeypatch, cloud, running):
    holding, recorded_while = set(), []
    held = notices.defence.engine_held
    record = notices.defence.record_waf_terminal_reload

    @contextmanager
    def watched(found, engine):
        with held(found, engine):
            holding.add(engine)
            try:
                yield
            finally:
                holding.discard(engine)

    def recorded(found):
        recorded_while.append(set(holding))
        return record(found)

    monkeypatch.setattr(notices.defence, "engine_held", watched)
    monkeypatch.setattr(notices.defence, "record_waf_terminal_reload", recorded)
    cloud.in_slot(running.allocation.slot).defence.gateway.edited(SETUP, "SecRuleEngine On\n", reloaded=True)

    heard("waf", running.allocation.slot, wire.WAF_RELOAD)
    heard("waf", running.allocation.slot, wire.WAF_RELOAD)

    assert [version.files[SETUP] for version in terminal(running, "waf")] == ["SecRuleEngine On\n"]
    assert recorded_while and all("waf" in one for one in recorded_while), (
        "Part 1 E8: a posture apply's own reload records its version inside engine_held")


def test_any_notice_of_a_slot_rereads_both_snapshots(cloud, running):
    slot = cloud.in_slot(running.allocation.slot)
    slot.defence.gateway.edited(SERVER, "deny 203.0.113.9;\n", reloaded=True)
    slot.defence.runner("sensor").edited('alert http any any -> any any (msg:"x"; sid:7001; rev:1;)\n', reloaded=True)

    heard("infra", running.allocation.slot, wire.EDGE_LOADED)

    assert [version.files[SERVER] for version in terminal(running, "waf")] == ["deny 203.0.113.9;\n"]
    assert len(terminal(running, "ids")) == 1, "a lost reload notice heals at the next notice of the slot"


def test_an_ids_reload_notice_records_the_ids_version(cloud, running):
    cloud.in_slot(running.allocation.slot).defence.runner("sensor").edited(
        'alert http any any -> any any (msg:"y"; sid:7002; rev:1;)\n', reloaded=True)

    heard("infra", running.allocation.slot, wire.IDS_RELOAD)

    [version] = terminal(running, "ids")
    assert "sid:7002" in next(iter(version.files.values()))


def test_the_floor_notice_writes_the_floor_lines_into_the_fifo(cloud, running):
    gateway = cloud.in_slot(running.allocation.slot).defence.gateway
    gateway.files[HTTP] = "limit_req_zone $binary_remote_addr zone=perip:10m rate=1r/m;\n"
    gateway.files[SERVER] = "limit_req zone=perip burst=0;\n"
    gateway.asked = crs.loaded_sha(gateway.files)
    asked = gateway.asked
    floor = (running.snapshot.get("round") or {}).get("limit_floor_rpm")

    heard("waf", running.allocation.slot, wire.WAF_FLOOR)

    [written] = [one for one in gateway.sent if one.argv[:3] == ["sh", "-c", crs.ANSWER_FLOOR]]
    assert written.argv[4] == WafConfig().answers
    sha, verdict, *rest = (gateway.reload_answer or "").splitlines()
    assert sha == asked
    assert verdict == ("floor" if floor else "pass")
    assert not [one for one in gateway.sent if "claimed" in " ".join(one.argv) or "waf.result" in " ".join(one.argv)]


def test_a_floor_notice_with_nothing_asked_writes_nothing(cloud, running):
    gateway = cloud.in_slot(running.allocation.slot).defence.gateway

    heard("waf", running.allocation.slot, wire.WAF_FLOOR)

    assert not [one for one in gateway.sent if one.argv[:3] == ["sh", "-c", crs.ANSWER_FLOOR]]


def test_kali_waf_and_infra_ready_configure_the_slot_and_failed_closes_its_allocation(as_learner, cloud, make_user):
    keep_ready({})
    cloud.standing_from_the_start = False
    shown = as_learner.post("/api/allocations/", {"wargame": "w2"}, format="json").json()
    number = shown["slot"]
    slot = cloud.in_slot(number)
    slot.setup = {"kali": pool.SETTING_UP, "waf": pool.SETTING_UP, "infra": pool.SETTING_UP}
    deadlines.advance_slot_build(number)
    stood = slot_builds.standing(sandbox.store(), number)
    assert stood.state == slot_builds.BUILDING and stood.stood
    assert deadlines.timers.armed_at(deadlines.slot_build_timer(number)) == stood.deadline, (
        "once Heat stands the stack, the boxes' ready notices advance the build; nothing polls them")

    for role in ("kali", "waf"):
        slot.setup[role] = pool.ACTIVE
        heard(role, number, wire.READY)
        assert slot_builds.standing(sandbox.store(), number).state == slot_builds.BUILDING
    slot.setup["infra"] = pool.ACTIVE
    heard("infra", number, wire.READY)

    assert slot_builds.standing(sandbox.store(), number).state == slot_builds.IDLE and slot.configured == 1
    assert as_learner.get(f"/api/allocations/{shown['allocation']}/").json()["ready"] is True

    other = allocations.open_allocation(make_user("second"), "w1")
    cloud.in_slot(other.slot).setup = {"waf": pool.SETUP_FAILED}
    heard("waf", other.slot, wire.FAILED)

    assert Allocation.objects.get(pk=other.pk).closed_reason == allocations.BUILD_FAILED
    assert not slot_builds.standing(sandbox.store(), other.slot).running, "the failed range is returned, not waited on"


def test_the_last_ready_before_the_slot_stands_retries_shortly_until_it_does(monkeypatch, as_learner, cloud):
    keep_ready({})
    cloud.standing_from_the_start = False
    number = as_learner.post("/api/allocations/", {"wargame": "w2"}, format="json").json()["slot"]
    slot = cloud.in_slot(number)
    slot.setup = {"target": pool.SETTING_UP}

    for role in ("kali", "waf", "infra"):
        heard(role, number, wire.READY)
    held = slot_builds.standing(sandbox.store(), number)
    armed = deadlines.timers.armed_at(deadlines.slot_build_timer(number))

    assert held.state == slot_builds.BUILDING
    assert armed is not None and armed <= deadlines.timers.now() + deadlines.READY_RETRY_SECONDS < held.deadline, (
        "Part 1 E2: the last ready can come before the slot stands, and Heat tells nothing")
    holds = int(deadlines.TARGET_WAIT_SECONDS / slot_builds.TARGET_HOLD)
    assert slot.waited == [slot_builds.TARGET_HOLD] * holds and slot.configured == 1, (
        "the last of kali, the WAF and the infra configures the slot and waits on the target's ready file")
    slot.setup = {}
    monkeypatch.setattr(deadlines.timers, "now", lambda: armed)
    deadlines.timers.run_due()
    assert slot_builds.standing(sandbox.store(), number).state == slot_builds.IDLE
    assert slot.configured == 1, "a slot configured while its target set up is not configured again"


def test_a_build_logs_each_ready_notice_heard_each_step_s_start_and_end_and_when_its_next_step_is_due(
        as_learner, cloud, caplog):
    keep_ready({})
    cloud.standing_from_the_start = False
    number = as_learner.post("/api/allocations/", {"wargame": "w2"}, format="json").json()["slot"]
    slot = cloud.in_slot(number)
    slot.setup = {"kali": pool.SETTING_UP, "waf": pool.SETTING_UP, "infra": pool.SETTING_UP}
    for name in ("training.round.deadlines", "training.round.due", "training.round.notices"):
        caplog.set_level(logging.INFO, logger=name)
    caplog.clear()

    deadlines.advance_slot_build(number)
    for role in ("kali", "waf", "infra"):
        slot.setup[role] = pool.ACTIVE
        notices.heard(wire.Notice(role, number, wire.READY, stamped=time.time() - 2.5 if role == "waf" else None))

    told = [message.removeprefix(f"slot {number}: ") for message in caplog.messages
            if message.startswith(f"slot {number}: ")]
    step = r"the step ended after \d+\.\d\d s, "
    later = r"next step in 1[78]\d\d\.\d s, building, stood, "
    expected = [
        r"a step starts, building, ready said by none, holding up to 0 s on the target",
        step + "building, stood, ready said by none", later + "ready said by none",
        "the kali said ready",
        r"a step starts, building, stood, ready said by kali, holding up to 0 s on the target",
        step + "building, stood, ready said by kali", later + "ready said by kali",
        r"the waf said ready, 2\.[5-9]\d s after its box stamped it",
        r"a step starts, building, stood, ready said by kali, waf, holding up to 0 s on the target",
        step + "building, stood, ready said by kali, waf", later + "ready said by kali, waf",
        "the infra said ready",
        r"a step starts, building, stood, ready said by infra, kali, waf, holding up to 30 s on the target",
        step + "idle, ready said by infra, kali, waf",
    ]
    assert len(told) == len(expected) and all(re.fullmatch(pattern, line) for pattern, line in zip(expected, told)), (
        "a gap between a box's ready notice and the step it starts, a step that runs long, or a next step armed "
        f"far ahead shows in the platform's log: {told}")


def test_a_request_done_notice_observes_and_ends_the_round_when_the_last_check_objective_fell(
        monkeypatch, cloud, learner, other):
    held = allocations.open_allocation(learner, "w2")
    target = cloud.in_slot(held.slot).target = check_runner()
    found = service.start_round(pvp(held, other, learner))
    target.answer(JUDGE_CHECK, json.dumps({"lost": [
        {"objective": name, "at": timezone.now().isoformat(), "evidence": "changed"} for name in CHECKED]}))

    heard("infra", held.slot, wire.REQUEST_DONE)
    heard("infra", held.slot, wire.REQUEST_DONE)
    found.refresh_from_db()
    assert found.phase == service.RUNNING, "the edge's notices wait a trailing second"
    assert [key for key in deadlines.timers.keys() if key[0] == "notice"] == [("notice", held.slot, wire.REQUEST_DONE)]

    at(monkeypatch, notices.TRAILING_SECONDS + 1)
    deadlines.timers.run_due()
    found.refresh_from_db()

    assert (found.phase, found.end_reason) == (service.ENDED, "all_objectives_lost")


def test_a_request_done_notice_wakes_the_round_s_event_streams_so_the_attacker_s_reads_run(
        monkeypatch, cloud, running):
    seen = notices.log.generation(running.pk)

    heard("infra", running.allocation.slot, wire.REQUEST_DONE)
    at(monkeypatch, notices.TRAILING_SECONDS + 1)
    deadlines.timers.run_due()

    assert notices.log.generation(running.pk) == seen + 1


def test_an_observe_asked_while_another_runs_runs_once_more_after_it(monkeypatch, cloud, learner, other):
    held = allocations.open_allocation(learner, "w2")
    cloud.in_slot(held.slot).target = check_runner()
    found = service.start_round(pvp(held, other, learner))
    looks = []
    observe = service.losses.observe_effects

    def looked(*given, **named):
        looks.append(1)
        if len(looks) == 1:
            service.observe(found)
        return observe(*given, **named)

    monkeypatch.setattr(service.losses, "observe_effects", looked)
    service.observe(found)

    assert len(looks) == 2, "a request whose answer changed the target after the first look was never looked at"


def test_a_run_exited_notice_marks_the_run_finished(cloud, browser, running, other):
    browser.force_authenticate(other)
    fired = browser.post(url(running, "attack/cases/"), {"case": "board-sqli-orderby-sqlmap"}, format="json").json()
    cloud.in_slot(running.allocation.slot).box.answer("head -c 0", "cr.exit=3\ncr.output=\n")

    heard("kali", running.allocation.slot, wire.RUN_EXITED, str(fired["run"]))

    ended = ToolRun.objects.get(pk=fired["run"])
    assert ended.ended is not None and ended.exit_code == 3


def test_an_edge_loaded_notice_keeps_the_round_s_edge_sets(monkeypatch, cloud, running):
    kept = []
    monkeypatch.setattr(notices.origins, "keep_edge", lambda found: kept.append(found.pk))

    heard("infra", running.allocation.slot, wire.EDGE_LOADED)
    heard("infra", 9, wire.EDGE_LOADED)

    assert kept == [running.pk], "a slot with no round running has no edge sets to keep"


def test_a_notice_whose_work_starts_its_own_kind_again_runs_once_more_after_it_not_inside_it():
    ran, inside = [], []

    def work():
        inside.append(len(ran))
        ran.append(1)
        if len(ran) == 1:
            notices.jobs.run((4, "test"), work)
            notices.jobs.run((4, "test"), work)

    notices.jobs.run((4, "test"), work)

    assert ran == [1, 1] and inside == [0, 1]


def test_the_startup_sweep_advances_every_owed_build_once(cloud, as_learner):
    keep_ready({})
    cloud.standing_from_the_start = False
    number = as_learner.post("/api/allocations/", {"wargame": "w2"}, format="json").json()["slot"]
    assert slot_builds.standing(sandbox.store(), number).state == slot_builds.BUILDING
    deadlines.timers.clear()

    due.arm_from_store()

    assert slot_builds.standing(sandbox.store(), number).state == slot_builds.IDLE, (
        "the boxes said ready while the platform was down, and no notice comes again")


def test_a_slot_change_wakes_whoever_waits_on_it():
    seen = deadlines.slot_generation(5)
    deadlines.slot_changed(5)

    assert deadlines.wait_for_slot(5, seen, 0.01) is True
    assert deadlines.wait_for_slot(5, deadlines.slot_generation(5), 0.01) is False


class HeldThread:
    held: list = []

    def __init__(self, target, args=(), daemon=False, name=None):
        self.target, self.args, self.name = target, args, name or ""

    def start(self):
        if self.name.startswith("round-"):
            HeldThread.held.append(self)
        else:
            self.target(*self.args)


class KeptConnection:
    @staticmethod
    def close():
        return None


def test_the_third_mistake_ends_the_round_on_another_thread_than_the_reload_worker(monkeypatch, settings, cloud,
                                                                                    running):
    from training.defence import rules as defence
    from training.models import Mistake
    from training.round import reloads

    customer = defence.customer_addresses(running)[0]
    for version in (90, 91):
        Mistake.objects.create(round=running, side="defence", kind="customer_denied", engine="waf", version=version,
                               sha="", addresses=[customer], at=timezone.now())
    settings.READ_IN_BACKGROUND = True
    HeldThread.held = []
    monkeypatch.setattr(service.threading, "Thread", HeldThread)
    for module in (service, deadlines):
        monkeypatch.setattr(module, "connection", KeptConnection)
    cloud.in_slot(running.allocation.slot).defence.gateway.edited(HTTP, f"deny {customer};\n", reloaded=True)

    heard("waf", running.allocation.slot, wire.WAF_RELOAD)

    assert Mistake.objects.filter(round=running).count() == 3
    assert Round.objects.get(pk=running.pk).phase == service.RUNNING, (
        "Part 1 E4: the reload worker ended the round on its own thread")
    assert HeldThread.held, "nothing was handed to another thread to end the round"
    while HeldThread.held:
        apart = HeldThread.held.pop(0)
        apart.target(*apart.args)
    ended = Round.objects.get(pk=running.pk)
    assert (ended.phase, ended.end_reason) == (service.ENDED, "defender_failed")
