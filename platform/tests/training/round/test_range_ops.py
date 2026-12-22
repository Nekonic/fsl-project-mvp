import subprocess
from io import StringIO

import pytest
from django.core.management import call_command

from sandbox import edge, service, slot_builds
from telemetry import command_log
from testing import fakerange
from tests.shape import refused
from tests.training.round.conftest import build_failed, keep_ready, slot_build_timers_fired
from training.models import Allocation, Round, Wargame
from training.round import allocation as allocations
from training.round import due, lifecycle

FABRIC, LEFTOVERS, POOL = (f"/api/staff/range/{name}/" for name in ("fabric", "leftovers", "pool"))


def state(number: int) -> str:
    return slot_builds.standing(service.store(), number).state


def stood(cloud, *numbers: int) -> list[str | None]:
    return [cloud.in_slot(number).stood for number in numbers]


def built() -> None:
    slot_build_timers_fired()
    slot_build_timers_fired()


def test_staff_build_read_and_remove_the_networks_and_what_an_earlier_range_left(as_staff, cloud):
    cloud.fabric = fakerange.FabricPlan(present=("cr-attack",), networks=("cr-dmz",), keypair=True)
    cloud.leftovers = [("server", "srv-old")]

    assert as_staff.get(FABRIC).json() == {"present": ["cr-attack"], "clean": False, "created": []}
    assert as_staff.post(FABRIC).json()["created"] == ["cr-dmz", "cr-platform"]
    assert as_staff.delete(LEFTOVERS).json() == {"removed": [{"kind": "server", "id": "srv-old"}]}
    assert not cloud.fabric_removed
    assert as_staff.delete(FABRIC).json() == {"removed": [{"kind": "network", "id": "cr-attack"},
                                                         {"kind": "network", "id": "cr-dmz"}]}
    assert cloud.fabric_removed


@pytest.mark.parametrize("method, path", [
    ("get", FABRIC), ("post", FABRIC), ("delete", FABRIC), ("delete", LEFTOVERS), ("get", POOL), ("post", POOL),
    ("delete", POOL), ("get", "/api/staff/range/places/"), ("get", "/api/staff/range/stream/"),
    ("put", "/api/staff/wargames/w1/ready-ranges/"), ("post", "/api/staff/wargames/w1/check/"),
    ("get", "/api/staff/wargames/w1/check/"), ("post", "/api/staff/wargames/w1/range/"),
    ("get", "/api/staff/wargames/w1/range/"), ("delete", "/api/staff/wargames/w1/range/"),
    ("post", "/api/staff/wargames/w1/range/try/")])
def test_a_learner_reaches_none_of_the_range_operations(as_learner, cloud, method, path):
    refused(getattr(as_learner, method)(path, {"count": 0}, format="json"), 403, "not_staff")


def test_filling_the_pool_builds_what_is_short_deletes_what_is_over_and_leaves_what_is_in_use(as_staff, cloud,
                                                                                            allocation):
    built()
    cloud.slots = 6
    keep_ready({"w1": 1, "w2": 2})
    slot_builds.release(service.store(), 2)
    for number, wargame in {2: "w2", 3: "w1", 4: "w1", 5: "w1", 6: None}.items():
        cloud.in_slot(number).stood = wargame
    service.store().put(slot_builds.building(service.clock, 5, "w1"))
    cloud.planned.clear()

    shown = as_staff.post(POOL).json()["slots"]

    assert [one["slot"] for one in shown] == [1, 2, 3, 4, 5, 6] and shown[0]["allocation"] == allocation.pk
    assert cloud.planned[0] == (2, 3, 4), "the held slot and the one being built are not read from the cloud"
    assert [state(number) for number in range(1, 7)] == [slot_builds.IDLE, slot_builds.IDLE, slot_builds.IDLE,
                                                         slot_builds.DELETING, slot_builds.BUILDING, slot_builds.BUILDING]
    built()
    assert stood(cloud, 1, 2, 3, 4, 5, 6) == ["w1", "w2", "w1", None, None, "w2"]


def test_filling_the_pool_never_goes_past_a_lowered_max_ranges(cloud, db, make_user):
    keep_ready({})
    cloud.slots, cloud.standing_from_the_start = 5, False
    opened = [allocations.open_allocation(make_user(f"held{one}"), "w2") for one in range(5)]
    allocations.close_allocation(opened[3])
    built()
    cloud.slots = 4
    keep_ready({"w1": 1})

    allocations.fill_pool()
    empty = state(4)
    build_failed(4, "the stack was not created in time")
    service.store().put(slot_builds.SlotBuild(slot=4, state=slot_builds.FAILED, wargame="w1", reason="timed out"))
    allocations.fill_pool()

    assert (empty, state(4)) == (slot_builds.IDLE, slot_builds.FAILED)


def test_staff_read_each_slot_s_range_its_servers_and_their_states_as_words(as_staff, cloud, allocation, monkeypatch):
    held = as_staff.get("/api/staff/range/").json()["slots"]
    words = {"ACTIVE": "running", "SETTING_UP": "setting_up", "BUILDING": "building", "BUILD": "building",
             "SHUTOFF": "off", "ERROR": "failed", "SETUP_FAILED": "failed", "DELETING": "deleting", "PAUSED_X": "unknown"}
    planning = cloud.plan_slots
    monkeypatch.setattr(cloud, "plan_slots", lambda numbers=None: [
        fakerange.Plan(slot=1, wargame="w1", standing=tuple((f"kali-{at}", f"server-{at}", status)
                                                             for at, status in enumerate(words))), *planning([2])])

    first, second = as_staff.get(POOL).json()["slots"]

    assert [(one["slot"], one["wargame"], one["allocation"], one["refill"]["state"]) for one in held] == [
        (1, "w1", allocation.pk, "idle"), (2, "w2", None, "idle")]
    assert [(one["status"], one["state"]) for one in first["servers"]] == list(words.items())
    assert (second["wargame"], [one["state"] for one in second["servers"]]) == ("w2", ["running"])


@pytest.mark.parametrize("filled_by", ["a fill", "a count"])
def test_an_emptied_pool_stays_empty_until_staff_fill_it_or_set_a_count(as_staff, cloud, filled_by):
    service.store().put(slot_builds.building(service.clock, 1, "w1"))

    removed = as_staff.delete(POOL).json()["removed"]
    due.pool_checked()
    due.filled()
    built()
    emptied = stood(cloud, 1, 2), dict(Wargame.objects.values_list("pk", "ready_ranges"))
    if filled_by == "a fill":
        as_staff.post(POOL)
    else:
        as_staff.put("/api/staff/wargames/w2/ready-ranges/", {"count": 1}, format="json")
    built()

    assert removed == [{"kind": "stack", "id": "stack-1"}, {"kind": "stack", "id": "stack-2"}]
    assert emptied == ([None, None], {"w1": 1, "w2": 1}) and sorted(stood(cloud, 1, 2)) == ["w1", "w2"]


@pytest.mark.waits_for_the_range_s_logs
def test_emptying_the_pool_closes_every_held_range_first_and_deletes_each_stack_once_its_round_s_logs_are_in(
        as_staff, staff, cloud, running, beside, settings, monkeypatch):
    settings.READ_IN_BACKGROUND, settings.LOGS_WAIT_SECONDS = True, 300
    behind, paused, caught_up, before_the_teardown, emptying = [], [], [False], [], service.empty_pool

    class HeldThread:
        def __init__(self, target, args, daemon, **named):
            self.target, self.args = target, args

        def start(self):
            behind.append(self)

    monkeypatch.setattr(allocations.threading, "Thread", HeldThread)
    monkeypatch.setattr(command_log, "relayed_since", lambda slot, since: caught_up[0])
    monkeypatch.setattr(lifecycle, "pause_for_logs", lambda: (paused.append(True), caught_up.insert(0, True)))
    monkeypatch.setattr(service, "empty_pool", lambda: before_the_teardown.append(
        list(Allocation.objects.values_list("closed", flat=True))) or emptying())

    assert as_staff.delete(POOL).status_code == 200
    held = [state(one.allocation.slot) for one in (running, beside)], stood(cloud, 1, 2), paused[:]
    for one in behind:
        if one.target is allocations.finish_closing_behind:
            allocation_id, *rest = one.args
            allocations.finish_closing(Allocation.objects.get(pk=allocation_id), *rest)
    built()

    assert None not in before_the_teardown[0]
    assert held == ([slot_builds.REFILLING] * 2, ["w1", "w2"], []) and paused
    assert set(Allocation.objects.values_list("closed_reason", flat=True)) == {"ended_by_operator"}
    assert set(Round.objects.values_list("phase", "end_reason", "ended_by")) == {
        ("ended", "ended_by_operator", staff.username)}
    assert stood(cloud, 1, 2) == [None, None] and slot_builds.owed(service.store()) == []


def test_a_renewed_site_certificate_reaches_each_ready_range_once_and_one_still_building_when_it_is_ready(
        cloud, db, monkeypatch, tmp_path):
    monkeypatch.setenv("CR_RANGE_TLS_DIR", str(tmp_path))
    monkeypatch.setattr(service, "_handed_out", {})

    def issued(name: str) -> str:
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", f"/CN={name}",
                        "-keyout", str(tmp_path / edge.KEY), "-out", str(tmp_path / edge.CHAIN)],
                       capture_output=True, check=True, timeout=60)
        return edge.held_certificate(str(tmp_path)).fingerprint

    def handed_out() -> str:
        said = StringIO()
        call_command("hand_out_certificate", stdout=said)
        return said.getvalue()

    issued("first")
    service.store().put(slot_builds.building(lambda: 0.0, 2, "w2"))
    said = [handed_out(), handed_out()]
    slot_builds.release(service.store(), 2)
    said.append(handed_out())
    renewed = issued("renewed")
    said.append(handed_out())

    assert [line.rpartition("slots: ")[2].strip() for line in said] == ["1", "none", "2", "1, 2"]
    assert [cloud.in_slot(number).edge.served for number in (1, 2)] == [renewed, renewed]
