import json

import pytest
from django.utils import timezone

from cr.config import WafConfig
from sandbox import crs, pool, slot_builds
from sandbox import notices as wire
from sandbox import service as sandbox
from testing.fakes import JUDGE_CHECK, check_runner
from tests import examples
from tests.training.round.conftest import keep_ready, pvp, url
from training.defence import rules as defence
from training.models import Allocation, Mistake, Round, RuleSet, ToolRun
from training.round import allocation as allocations
from training.round import deadlines, lifecycle, notices, reloads

SETUP, *_, HTTP, SERVER = WafConfig().files
RULE = 'alert http any any -> any any (msg:"x"; sid:7001; rev:1;)\n'


def heard(role: str, found: Round | Allocation, kind: str, argument: str = "") -> None:
    slot = found.slot if isinstance(found, Allocation) else found.allocation.slot
    notices.heard(wire.Notice(role, slot, kind, argument))


def by_terminal(found, engine: str) -> list[dict]:
    return [version.files for version in RuleSet.objects.filter(round=found, engine=engine, source="terminal")]


@pytest.mark.parametrize("role, kind", [("waf", wire.WAF_RELOAD), ("infra", wire.IDS_RELOAD), ("infra", wire.EDGE_LOADED)])
def test_any_notice_of_a_range_records_each_engine_s_rules_loaded_from_its_terminal_once(cloud, running, beside, role,
                                                                                        kind):
    for found in (running, beside):
        slot = cloud.in_slot(found.allocation.slot)
        slot.defence.gateway.edited(SERVER, "deny 203.0.113.9;\n", reloaded=True)
        slot.defence.runner("sensor").edited(RULE, reloaded=True)

    heard(role, running, kind)
    heard(role, running, kind)

    assert [files[SERVER] for files in by_terminal(running, "waf")] == ["deny 203.0.113.9;\n"]
    assert [list(files.values()) for files in by_terminal(running, "ids")] == [[RULE]]
    assert not by_terminal(beside, "waf") and not by_terminal(beside, "ids")


def test_a_reload_asking_whether_its_limit_stops_a_customer_is_answered_through_the_waf_s_fifo(cloud, running):
    gateway = cloud.in_slot(running.allocation.slot).defence.gateway

    def answers() -> list[str]:
        return [sent.argv[4] for sent in gateway.sent if sent.argv[:3] == ["sh", "-c", crs.ANSWER_FLOOR]]

    heard("waf", running, wire.WAF_FLOOR)
    before_a_reload_asked = answers()
    gateway.files[HTTP] = "limit_req_zone $binary_remote_addr zone=perip:10m rate=1r/m;\n"
    gateway.files[SERVER] = "limit_req zone=perip burst=0;\n"
    gateway.asked = crs.loaded_sha(gateway.files)
    asked = gateway.asked
    heard("waf", running, wire.WAF_FLOOR)

    assert before_a_reload_asked == [] and answers() == [WafConfig().answers]
    assert gateway.reload_answer.splitlines()[:2] == [asked, "floor"]


def test_a_range_is_ready_when_kali_the_waf_and_the_infra_said_so_and_closed_when_one_says_it_failed(
        as_learner, cloud, make_user):
    keep_ready({})
    cloud.standing_from_the_start = False
    held = Allocation.objects.get(pk=as_learner.post("/api/allocations/", {"wargame": "w2"},
                                                     format="json").json()["allocation"])
    slot, ready = cloud.in_slot(held.slot), []
    slot.setup = dict.fromkeys(("kali", "waf", "infra"), pool.SETTING_UP)
    deadlines.advance_slot_build(held.slot)
    for role in ("kali", "waf", "infra"):
        ready.append(as_learner.get(f"/api/allocations/{held.pk}/").json()["ready"])
        slot.setup[role] = pool.ACTIVE
        heard(role, held, wire.READY)
    failing = allocations.open_allocation(make_user("second"), "w1")
    cloud.in_slot(failing.slot).setup = {"waf": pool.SETUP_FAILED}
    heard("waf", failing, wire.FAILED)

    assert ready == [False] * 3 and as_learner.get(f"/api/allocations/{held.pk}/").json()["ready"] is True
    assert slot.configured == 1
    assert Allocation.objects.get(pk=failing.pk).closed_reason == "range_build_failed"
    assert not slot_builds.standing(sandbox.store(), failing.slot).running


@pytest.fixture
def target_judged(cloud, learner, other):
    examples.judged_by_changes_alone("w2")
    held = allocations.open_allocation(learner, "w2")
    target = cloud.in_slot(held.slot).target = check_runner()
    found = lifecycle.start_round(pvp(held, other, learner))
    target.answer(JUDGE_CHECK, json.dumps({"lost": [
        {"objective": name, "at": timezone.now().isoformat(), "evidence": "changed"}
        for name in ("board_admin", "news_photo")]}))
    return found


def test_a_second_after_the_edge_s_first_notice_the_target_is_asked_and_the_players_reads_run(monkeypatch, target_judged):
    now, told = deadlines.timers.now(), notices.log.generation(target_judged.pk)
    clock = [now]
    monkeypatch.setattr(deadlines.timers, "now", lambda: clock[0])
    phases = []
    for clock[0] in (now, now + 0.9, now + 1.1):
        if clock[0] < now + 1:
            heard("infra", target_judged, wire.REQUEST_DONE)
        deadlines.timers.run_due()
        phases.append(Round.objects.get(pk=target_judged.pk).phase)

    assert phases == ["running", "running", "ended"]
    assert Round.objects.get(pk=target_judged.pk).end_reason == "all_objectives_lost"
    assert notices.log.generation(target_judged.pk) > told


def test_a_look_at_the_target_asked_while_another_runs_runs_once_more_after_it(monkeypatch, target_judged):
    looks, observe = [], lifecycle.losses.observe_effects

    def looked(*given, **named):
        looks.append(len(looks))
        if len(looks) == 1:
            lifecycle.observe(target_judged)
            lifecycle.observe(target_judged)
        return observe(*given, **named)

    monkeypatch.setattr(lifecycle.losses, "observe_effects", looked)
    lifecycle.observe(target_judged)

    assert looks == [0, 1], "a request that changed the target after the first look was never looked at"


def test_a_tool_run_that_exits_on_kali_is_marked_ended_with_its_exit_code(cloud, browser, running, other):
    browser.force_authenticate(other)
    fired = browser.post(url(running, "attack/cases/"), {"case": "board-sqli-orderby-sqlmap"}, format="json").json()
    cloud.in_slot(running.allocation.slot).box.answer("head -c 0", "cr.exit=3\ncr.output=\n")

    heard("kali", running, wire.RUN_EXITED, str(fired["run"]))

    run = ToolRun.objects.get(pk=fired["run"])
    assert run.ended is not None and run.exit_code == 3


def test_an_edge_loaded_notice_keeps_the_edge_s_addresses_of_the_round_running_on_that_range(monkeypatch, running,
                                                                                            beside):
    kept = []
    monkeypatch.setattr(notices.origins, "keep_edge", lambda found: kept.append(found.pk))

    heard("infra", beside, wire.EDGE_LOADED)
    notices.heard(wire.Notice("infra", 9, wire.EDGE_LOADED, ""))

    assert kept == [beside.pk]


@pytest.mark.parametrize("found_by", ["its deny", "its replay"])
def test_a_terminal_reload_found_to_refuse_a_customer_for_the_third_time_ends_the_round_apart_from_the_reload(
        monkeypatch, cloud, beside, running, found_by):
    customer, gateway = defence.customer_addresses(running)[0], cloud.in_slot(running.allocation.slot).defence.gateway
    apart, replays = [], []

    def mistaken(version: int) -> None:
        Mistake.objects.create(round=running, side="defence", kind="customer_denied", engine="waf", version=version,
                               sha="", addresses=[customer], at=timezone.now())

    def ran_apart() -> None:
        while apart:
            found, work = apart.pop(0)
            work(found)

    for version in (90, 91):
        mistaken(version)
    monkeypatch.setattr(lifecycle, "apart", lambda found, what, work: apart.append((found, work)))
    monkeypatch.setattr(reloads.replays, "run", lambda key, replay: replays.append(replay))
    gateway.edited(*((HTTP, f"deny {customer};\n") if found_by == "its deny" else (SETUP, "SecRuleEngine On\n")),
                   reloaded=True)

    heard("waf", running, wire.WAF_RELOAD)
    if found_by == "its replay":
        ran_apart()
        monkeypatch.setattr(reloads.defence, "replay_waf_versions", lambda found, waiting: mistaken(92))
        replays[0]()
    meanwhile = Round.objects.get(pk=running.pk).phase
    ran_apart()

    ended = Round.objects.get(pk=running.pk)
    assert Mistake.objects.filter(round=running).count() == 3
    assert (meanwhile, ended.phase, ended.end_reason) == ("running", "ended", "defender_failed")
