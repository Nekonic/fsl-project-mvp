import ipaddress
import json
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone

from cr import errors
from scoring import baseline as referee
from scoring.models import ObjectiveLoss
from telemetry import events as log
from testing import factories, fakerange
from testing.fakes import JUDGE_CHECK, check_runner
from tests import examples
from tests.shape import refused
from tests.training.round.conftest import pvp, url
from training.attack import origins
from training.content import problems as content
from training.content import wargames
from training.defence import rules
from training.models import Allocation, Mistake, Origin, Player, Round, RoundRecord
from training.round import allocation as allocations
from training.round import deadlines, due, lifecycle, records

CRS_SETUP = "/etc/nginx/modsecurity/crs/crs-setup.conf"


def kinds(found) -> list[str]:
    return [event["kind"] for event in log.after(found.pk, 0, log.Viewer(staff=True)).events]


def at(shown: str) -> datetime:
    return datetime.fromisoformat(shown.replace("Z", "+00:00"))


def driven(allocation, problem, defender) -> Round:
    return lifecycle.create_round(allocation, problem.pk, "def_vs_bot", {
        "attack": {"bot": {"name": "driven"}}, "defence": {"username": defender.username}}).round


def closed_under_it(found, problem):
    Allocation.objects.filter(pk=found.allocation_id).update(closed=timezone.now())


def moved_to_an_unchecked_wargame(found, problem):
    unchecked = wargames.create(examples.exported("w2"))
    content.save_document(factories.round_problem({"wargame": unchecked.pk}), problem.revision, problem_id=problem.pk)


def its_seat_opened(found, problem):
    Player.objects.filter(round=found, side="defence").update(user=None)


@pytest.mark.parametrize("meanwhile, status, code", [
    (closed_under_it, 409, "allocation_closed"), (moved_to_an_unchecked_wargame, 400, "wargame_not_checked"),
    (its_seat_opened, 409, "players_open")])
def test_a_round_that_can_no_longer_be_played_does_not_start_and_stays_created(as_staff, allocation, problem, learner,
                                                                              meanwhile, status, code):
    found = driven(allocation, problem, learner)
    meanwhile(found, problem)

    refused(as_staff.post(url(found, "start/")), status, code)

    assert Round.objects.get(pk=found.pk).phase == "created"


def test_a_start_sets_up_the_range_from_the_problem_as_it_is_then(as_learner, cloud, allocation, problem, learner):
    found = driven(allocation, problem, learner)
    slot = cloud.in_slot(1)

    answer = as_learner.post(url(found, "start/"))
    document = content.export(problem.pk)
    document["problem"]["title"] = "Edited later"
    content.save_document(document, base_revision=problem.revision, problem_id=problem.pk)
    found.refresh_from_db()

    assert answer.json() == {"phase": "running"} and found.baseline
    assert (found.snapshot["problem"]["title"], found.snapshot["problem"]["revision"]) == (
        "Placeholder round", problem.revision)
    assert found.ends_at - found.started == timedelta(seconds=900)
    drawn = found.traffic["addresses"]
    pool = sorted(drawn["attacker"].values(), key=ipaddress.ip_address)
    [loaded] = slot.edge.matching("nft -f -")
    assert loaded.stdin.splitlines()[2] == f"add element ip edge pool {{ {', '.join(pool)} }}"
    assert all(ipaddress.ip_address(drawn["attacker"][origin]) in ipaddress.ip_network(f"{fixed}/24", strict=False)
               for origin, fixed in (("ru", fakerange.RU), ("us", fakerange.US), ("br", fakerange.BR)))
    assert fakerange.RU not in pool, "the fixed next hop is never an origin"
    served = [one for placed in drawn["customers"].values() for one in placed]
    assert len(served) == 3 and not set(served) & set(pool)
    assert all(slot.box.matching(f"{one}/32") for one in pool)
    assert all(slot.customers.matching(f"{one}/32") for one in served)
    assert slot.defence.gateway.files[CRS_SETUP] == factories.WAF_FILES[CRS_SETUP] + "SecRuleEngine DetectionOnly\n"
    assert [(one.version, one.source) for one in rules.versions(found, "waf")] == [(1, "setup")]
    assert kinds(found).index("round.starting") < kinds(found).index("round.started")
    refused(as_learner.post(url(found, "start/")), 409, "round_started")


def test_a_round_without_a_problem_takes_its_objectives_cases_and_time_from_its_wargame(cloud, allocation, learner,
                                                                                        other, settings):
    settings.PVP_TIME_LIMIT_SECONDS = 1800
    found = lifecycle.start_round(pvp(allocation, other, learner))
    declared = content.read_wargame("w1")

    assert [one["key"] for one in found.snapshot["objectives"]] == [one.key for one in declared.objectives]
    assert found.snapshot["round"]["benign_cases"] == list(declared.benign_cases)
    assert found.ends_at - found.started == timedelta(seconds=1800)


def test_a_start_that_failed_can_be_pressed_again_and_keeps_the_addresses_it_drew(as_learner, cloud, allocation,
                                                                                 problem, learner, beside, monkeypatch):
    found = driven(allocation, problem, learner)
    Round.objects.filter(pk=beside.pk).update(phase="starting")
    filling = origins.fill_pool

    def filled_then_failed(one):
        filling(one)
        raise errors.Unavailable(code="range_unavailable")

    with monkeypatch.context() as broken:
        broken.setattr(origins, "fill_pool", filled_then_failed)
        refused(as_learner.post(url(found, "start/")), 503, "range_unavailable")
    found.refresh_from_db()
    drawn = dict(found.traffic["addresses"]["attacker"])
    after_the_failure = found.phase, found.started, kinds(found)[-1]
    again = as_learner.post(url(found, "start/"))
    found.refresh_from_db()

    assert after_the_failure == ("created", None, "round.start_refused")
    assert Round.objects.get(pk=beside.pk).phase == "starting"
    assert again.json() == {"phase": "running"} and found.traffic["addresses"]["attacker"] == drawn
    assert sorted(Origin.objects.filter(round=found).values_list("ip", flat=True)) == sorted(drawn.values())


def test_a_start_cut_by_a_restart_goes_back_to_created_after_fifteen_minutes(allocation, learner, other, beside,
                                                                            monkeypatch):
    found = pvp(allocation, other, learner)

    def process_died(one):
        raise SystemExit("platform container recreated")

    with monkeypatch.context() as cut, pytest.raises(SystemExit):
        cut.setattr(lifecycle.defence, "apply_posture", process_died)
        lifecycle.start_round(found)
    pressed = lifecycle.starting_since(lifecycle.round_of(found.pk))
    Allocation.objects.update(expires_at=pressed + timedelta(hours=1))
    Round.objects.filter(pk=beside.pk).update(started=pressed, ends_at=pressed + timedelta(hours=1), snapshot={})
    phases = []
    for waited in (timedelta(minutes=15, seconds=-1), timedelta(minutes=15, seconds=1)):
        monkeypatch.setattr(timezone, "now", lambda: pressed + waited)
        due.arm_from_store()
        phases.append(Round.objects.get(pk=found.pk).phase)
    beside.refresh_from_db()

    assert deadlines.timers.armed_at(deadlines.start_abandoned(found.pk)) is not None
    assert phases == ["starting", "created"] and beside.phase == "running"
    assert kinds(found)[-1] == "round.start_refused"
    assert lifecycle.start_round(lifecycle.round_of(found.pk)).phase == "running"


def test_a_start_answers_before_kibana_is_ready_and_the_thread_waiting_for_it_lets_its_connection_go(
        allocation, learner, other, monkeypatch, settings):
    order, ready, let_go = [], threading.Event(), threading.Event()
    monkeypatch.setattr(lifecycle.kibana_gate, "prepare_kibana", lambda one: (ready.wait(5), order.append(
        threading.current_thread().name)))
    monkeypatch.setattr(lifecycle, "connection", SimpleNamespace(close=lambda: (order.append("closed"), let_go.set())))
    settings.READ_IN_BACKGROUND = True

    found = lifecycle.start_round(pvp(allocation, other, learner))
    order.append("started")
    ready.set()

    assert let_go.wait(5) and order == ["started", f"kibana-{found.pk}", "closed"]


def test_the_round_s_time_runs_from_the_range_being_set_up_and_the_starting_count_from_the_press(
        as_learner, allocation, problem, learner, monkeypatch):
    found = driven(allocation, problem, learner)
    pressed, counted, taking = timezone.now(), [], referee.take_baseline

    def a_minute_long(*given, **named):
        monkeypatch.setattr(lifecycle.timezone, "now", lambda: pressed + timedelta(seconds=60))
        counted.append(at(as_learner.get(url(found)).json()["starting_since"]))
        return taking(*given, **named)

    monkeypatch.setattr(lifecycle.timezone, "now", lambda: pressed)
    monkeypatch.setattr(referee, "take_baseline", a_minute_long)
    lifecycle.start_round(found)
    found.refresh_from_db()

    assert counted == [pressed] and as_learner.get(url(found)).json()["starting_since"] is None
    assert (found.started, found.ends_at) == (pressed + timedelta(seconds=60), pressed + timedelta(seconds=960))


def test_a_round_ended_while_it_starts_stays_ended_with_no_customers_left_running(cloud, allocation, learner, other,
                                                                                 monkeypatch):
    found, filling = pvp(allocation, other, learner), origins.fill_pool

    def ended_meanwhile(one):
        filling(one)
        lifecycle.end_round(lifecycle.round_of(one.pk), "ended_by_operator")

    monkeypatch.setattr(origins, "fill_pool", ended_meanwhile)

    started = lifecycle.start_round(found)

    assert (started.phase, started.end_reason) == ("ended", "ended_by_operator") and "round.started" not in kinds(found)
    infra = cloud.in_slot(1).customers
    moves = [one.text.split()[-2] for one in infra.sent if one.text.endswith("cr-customers.service")
             and one.text.split()[-2] in ("start", "stop")]
    assert not moves or moves[-1] == "stop"


def test_both_consoles_read_the_same_objectives_while_the_round_waits_to_start(browser, allocation, other, make_user):
    defender = make_user("waiting-defender")
    waiting = pvp(allocation, other, defender)

    browser.force_authenticate(defender)
    blue = browser.get(url(waiting, "defence/state/")).json()["objectives"]
    browser.force_authenticate(other)
    red = browser.get(url(waiting, "attack/state/")).json()

    assert [one["name"] for one in blue] == [one["name"] for one in red["objectives"]] != [] and red["takes_loot"] is True
    assert all(set(one) <= {"key", "name", "state", "penalty", "seen"} for one in blue + red["objectives"])


@pytest.mark.parametrize("wargame, another, objective, fallen", [("w1", "w2", "board-auth-user-admin", False),
                                                                 ("w2", "w1", "corp-rogue-admin", True)])
def test_a_range_whose_secrets_never_rotate_takes_no_round_after_an_objective_fell(
        as_learner, cloud, learner, other, staff, wargame, another, objective, fallen):
    held, elsewhere = (allocations.open_allocation(*one) for one in ((learner, wargame), (staff, another)))
    ObjectiveLoss.objects.create(round=pvp(elsewhere, staff, learner), key=objective, name="admin",
                                 achieved_at=timezone.now())
    assert as_learner.get(f"/api/allocations/{held.pk}/").json()["objective_fallen"] is False
    found = lifecycle.start_round(pvp(held, other, learner))
    ObjectiveLoss.objects.create(round=found, key=objective, name="admin", achieved_at=timezone.now())
    lifecycle.end_round(found, "ended_by_operator")

    assert as_learner.get(f"/api/allocations/{held.pk}/").json()["objective_fallen"] is fallen
    again = as_learner.post(f"/api/allocations/{held.pk}/rounds/", {"matchup": "sandbox", "players": {}}, format="json")
    assert refused(again, 409, "objective_fallen") if fallen else again.status_code == 201, again.content


@pytest.mark.parametrize("side", ["attack", "defence"])
def test_a_player_forfeits_a_running_round_once_and_it_ends_by_their_side(browser, running, learner, other, beside,
                                                                         side):
    browser.force_authenticate({"attack": other, "defence": learner}[side])

    answer = browser.post(url(running, f"{side}/forfeit/"))
    again = browser.post(url(running, f"{side}/forfeit/"))
    beside.refresh_from_db()

    assert answer.status_code == 200 and answer.json()["reason"] == f"forfeit_{side}"
    refused(again, 409, "round_closed")
    read = browser.get(url(running)).json()
    assert (read["phase"], read["end_reason"]) == ("ended", f"forfeit_{side}")
    assert log.last_body(running.pk, "round.ended") == {"reason": f"forfeit_{side}"} and beside.phase == "running"


def test_a_round_ended_by_hand_ends_once_and_names_who_ended_it_on_the_round_and_its_record(browser, allocation,
                                                                                          learner, other, staff):
    said = {}
    for user, role in ((staff, "staff"), (learner, "opener")):
        found = lifecycle.start_round(pvp(allocation, other, learner))
        browser.force_authenticate(user)
        first, second = (browser.post(url(found, "end/")).json() for _ in range(2))
        shown = browser.get(url(found)).json()
        Round.objects.filter(pk=found.pk).update(judged_at=timezone.now())
        records.keep(Round.objects.get(pk=found.pk))
        kept = RoundRecord.objects.get(round_number=found.pk)
        assert first == second and first["reason"] == "ended_by_operator" and kinds(found).count("round.ended") == 1
        said[role] = {(shown["ended_by"], shown["ended_by_role"]), (kept.ended_by, kept.ended_by_role)}

    assert said == {"staff": {(staff.username, "staff")}, "opener": {(learner.username, "opener")}}


def test_an_end_pressed_while_the_platform_ends_the_round_is_refused_and_the_first_reason_stays(
        as_learner, running, monkeypatch):
    landed, cutting = [], lifecycle.cut_attacker
    limit = timezone.now() - timedelta(seconds=1)
    Round.objects.filter(pk=running.pk).update(started=limit - timedelta(seconds=900), ends_at=limit)

    def landing_meanwhile(one):
        landed.append((as_learner.post(url(running, "end/")),
                       lifecycle.end_if_due(Round.objects.select_related("allocation").get(pk=one.pk)).phase))
        cutting(one)

    monkeypatch.setattr(lifecycle, "cut_attacker", landing_meanwhile)
    due.end_at_limit(running.pk)
    running.refresh_from_db()

    [(pressed, second_timer)] = landed
    refused(pressed, 409, "round_closed")
    assert second_timer == "running" and (running.phase, running.end_reason) == ("ended", "time_limit")
    assert kinds(running).count("round.ending") == 1


@pytest.mark.parametrize("closed_by", ["the opener", "expiry"])
@pytest.mark.parametrize("ending_for, awaited", [(timedelta(0), 1), (timedelta(minutes=1), 0)])
def test_closing_a_range_waits_for_an_end_under_way_and_not_for_one_its_process_left(
        as_learner, allocation, running, monkeypatch, closed_by, ending_for, awaited):
    waited = []
    Round.objects.filter(pk=running.pk).update(ending_since=timezone.now() - ending_for)

    def the_platform_finishes(one, since, until):
        waited.append(one.pk)
        lifecycle.finish(Round.objects.get(pk=one.pk), "defender_failed", ending=True)

    monkeypatch.setattr(lifecycle, "wait_for_change", the_platform_finishes)
    if closed_by == "expiry":
        Allocation.objects.filter(pk=allocation.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
        allocations.expire()
    else:
        assert as_learner.post(f"/api/allocations/{allocation.pk}/close/").status_code == 200
    running.refresh_from_db()
    allocation.refresh_from_db()

    assert (waited, running.phase) == ([running.pk] * awaited, "ended") and allocation.closed is not None
    assert (running.end_reason == "defender_failed") is bool(awaited)


def test_a_round_reads_as_ending_until_its_last_reads_are_done_and_not_until_the_terminals_are_gone(
        as_learner, allocation, running, monkeypatch):
    seen = []

    def look(*given) -> None:
        line = as_learner.get(f"/api/allocations/{allocation.pk}/").json()["rounds"][0]
        shown = as_learner.get(url(running)).json()
        assert (line["phase"], line["ending"]) == (shown["phase"], shown["ending"])
        seen.append((shown["phase"], shown["ending"]))

    for name in ("cut_attacker", "revoke_access"):
        monkeypatch.setattr(lifecycle, name, look)
    monkeypatch.setattr(lifecycle.customers, "stop", look)
    as_learner.post(url(running, "end/"))

    assert seen == [("running", True), ("ended", True), ("ended", False)]


def test_a_round_says_when_it_is_judged_from_the_moment_its_time_is_up(as_learner, running, settings):
    settings.JUDGE_AFTER_SECONDS = 45
    now, said = timezone.now().replace(microsecond=0), []
    limit, asked, ended = (now - timedelta(seconds=one) for one in (5, 3, 1))
    for changes in ({}, {"ends_at": limit}, {"ends_at": now + timedelta(minutes=10), "ending_since": asked},
                    {"phase": "ended", "ended": ended, "ending_since": None}):
        Round.objects.filter(pk=running.pk).update(**changes)
        said.append(as_learner.get(url(running)).json()["judge_at"])

    assert said[0] is None
    assert [at(one) for one in said[1:]] == [one + timedelta(seconds=45) for one in (limit, asked, ended)]


def test_what_the_target_lost_before_the_third_mistake_stays_the_attacker_s_loss_beside_the_penalties(
        cloud, learner, other, monkeypatch):
    held = allocations.open_allocation(learner, "w2")
    target = cloud.in_slot(held.slot).target = check_runner()
    found = lifecycle.start_round(pvp(held, other, learner))

    def three_mistakes_while_the_target_changes(one):
        target.answer(JUDGE_CHECK, json.dumps({"lost": [
            {"objective": "rogue_admin", "at": timezone.now().isoformat(), "evidence": "user 2 became administrator"}]}))
        for version in range(Mistake.objects.filter(round=one).count() + 1, 4):
            Mistake.objects.create(round=one, side="defence", kind="customer_denied", engine="waf", version=version,
                                   sha="", addresses=["73.0.0.11"], at=timezone.now())
        return False

    monkeypatch.setattr(lifecycle, "terminal_reloads", three_mistakes_while_the_target_changes)
    lifecycle.read_logs(lifecycle.round_of(found.pk))
    lifecycle.end_if_due(lifecycle.round_of(found.pk))
    found.refresh_from_db()

    assert (found.phase, found.end_reason, found.ending_since) == ("ended", "defender_failed", None)
    assert dict(ObjectiveLoss.objects.filter(round=found).values_list("key", "penalty")) == {
        "corp-rogue-admin": False, "corp-self-registration": True, "corp-content-overwrite": True}


def test_reads_of_one_score_at_once_work_it_out_once_and_share_it(monkeypatch):
    waiting, all_waiting = [], threading.Condition()

    class Counted(threading.Event):
        def wait(self, timeout=None):
            with all_waiting:
                waiting.append(True)
                all_waiting.notify_all()
            return super().wait(timeout)

    flight = lifecycle.Flight
    monkeypatch.setattr(lifecycle, "Flight", lambda: flight(done=Counted()))
    ended = SimpleNamespace(pk=9301, phase="ended", ending_since=None, ended=timezone.now(), read_at=None, judged_at=None)
    made, answers = [], []

    def make():
        made.append(True)
        with all_waiting:
            all_waiting.wait_for(lambda: len(waiting) == 3, timeout=5)
        return "worked out"

    readers = [threading.Thread(target=lambda: answers.append(lifecycle.kept_while_settled(ended, "score", make)))
               for _ in range(4)]
    for reader in readers:
        reader.start()
    for reader in readers:
        reader.join(10)

    assert (len(made), answers) == (1, ["worked out"] * 4) and not lifecycle.making
