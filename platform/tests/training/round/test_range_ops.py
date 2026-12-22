import threading

import pytest
from drf_spectacular.generators import SchemaGenerator

from sandbox import service, slot_builds
from telemetry import command_log
from testing import fakerange
from tests.shape import refused
from tests.training.round.conftest import pvp, slot_build_timers_fired, keep_ready
from training.models import Allocation, Round, Wargame
from training.round import allocation as allocations
from training.round import due, lifecycle


def build_state(number: int) -> str:
    return slot_builds.standing(service.store(), number).state


def test_staff_build_the_fabric_and_read_what_already_stands(as_staff, cloud):
    built = as_staff.post("/api/staff/range/fabric/").json()

    assert built == {"present": ["cr-attack", "cr-dmz"], "clean": True, "created": []}


def test_staff_read_the_fabric_without_building_and_see_what_a_build_creates(as_staff, cloud):
    cloud.fabric = fakerange.FabricPlan(present=("cr-attack",), networks=("cr-dmz",), keypair=True)

    shown = as_staff.get("/api/staff/range/fabric/").json()
    built = as_staff.post("/api/staff/range/fabric/").json()

    assert shown == {"present": ["cr-attack"], "clean": False, "created": []}
    assert built["created"] == ["cr-dmz", "cr-platform"]


def test_staff_remove_the_fabric(as_staff, cloud):
    gone = as_staff.delete("/api/staff/range/fabric/").json()

    assert cloud.fabric_removed
    assert gone == {"removed": [{"kind": "network", "id": "cr-attack"}, {"kind": "network", "id": "cr-dmz"}]}


def test_staff_remove_what_an_earlier_range_left(as_staff, cloud):
    cloud.leftovers = [("server", "srv-old")]

    assert as_staff.delete("/api/staff/range/leftovers/").json() == {"removed": [{"kind": "server", "id": "srv-old"}]}


@pytest.mark.parametrize("path, operation", [("/api/staff/range/fabric/", "staff_fabric_remove"),
                                             ("/api/staff/range/leftovers/", "staff_leftovers_remove"),
                                             ("/api/staff/range/pool/", "staff_pool_empty")])
def test_a_staff_removal_answers_the_status_and_the_body_its_schema_documents(as_staff, cloud, path, operation):
    schema = SchemaGenerator().get_schema(request=None, public=True)
    documented = next(answer for item in schema["paths"].values() for answer in item.values()
                      if answer["operationId"] == operation)["responses"]

    answered = as_staff.delete(path)

    assert str(answered.status_code) in documented, (
        f"{operation} answered {answered.status_code} while its schema documents {sorted(documented)}")
    body = documented[str(answered.status_code)]["content"]["application/json"]["schema"]
    assert body == {"$ref": "#/components/schemas/RemovedList"} and "removed" in answered.json()


def test_filling_the_pool_owes_a_build_to_every_slot_no_allocation_holds_and_no_ready_stack_stands_in(
        as_staff, cloud, allocation):
    cloud.missing = {1, 2}
    keep_ready({"w2": 1})

    shown = as_staff.post("/api/staff/range/pool/").json()["slots"]

    assert [(one["slot"], one["refill"]["state"]) for one in shown] == [(1, "idle"), (2, "running")]
    assert slot_builds.standing(service.store(), 2).wargame == "w2"


def test_filling_the_pool_leaves_a_free_slot_whose_stack_stands_ready_as_it_is(as_staff, cloud):
    shown = as_staff.post("/api/staff/range/pool/").json()["slots"]

    assert [(one["slot"], one["refill"]["state"]) for one in shown] == [(1, "idle"), (2, "idle")]


def test_filling_the_pool_reads_only_the_free_slots_that_stand_idle_from_the_cloud(as_staff, cloud, allocation):
    service.store().put(slot_builds.building(service.clock, 2, "w2"))
    cloud.planned.clear()

    as_staff.post("/api/staff/range/pool/")

    assert cloud.planned == [()], (
        "review r19: the fill took 27 s reading every slot, including one held and one already being rebuilt")


def test_filling_the_pool_deletes_the_free_ready_ranges_above_each_wargame_s_count(as_staff, cloud):
    cloud.slots = 3
    keep_ready({"w1": 1})

    as_staff.post("/api/staff/range/pool/")
    slot_build_timers_fired()

    assert [cloud.in_slot(number).stood for number in (1, 2, 3)] == ["w1", None, None], (
        "review r190: moving compute.pool to 0 left every standing range")
    assert [build_state(number) for number in (1, 2, 3)] == [slot_builds.IDLE] * 3


def test_filling_a_pool_of_none_keeps_a_range_an_allocation_holds_and_one_being_built(as_staff, cloud, allocation):
    cloud.slots = 3
    keep_ready({})
    service.store().put(slot_builds.building(service.clock, 3, "w1"))

    as_staff.post("/api/staff/range/pool/")

    assert [build_state(number) for number in (1, 2, 3)] == [slot_builds.IDLE, slot_builds.DELETING, slot_builds.BUILDING]
    slot_build_timers_fired()
    assert [cloud.in_slot(number).stood for number in (1, 2, 3)] == ["w1", None, "w1"]


def test_the_rebuild_job_builds_and_configures_a_slot_the_pool_owes(as_staff, cloud):
    cloud.missing = {1, 2}
    as_staff.post("/api/staff/range/pool/")
    cloud.missing.clear()

    slot_build_timers_fired()

    assert [build_state(number) for number in (1, 2)] == [slot_builds.IDLE, slot_builds.IDLE]
    assert cloud.in_slot(1).configured == 1 and cloud.in_slot(2).ensured == ["w2"]


def test_staff_read_the_servers_each_slot_s_stack_holds(as_staff, cloud):
    shown = as_staff.get("/api/staff/range/pool/").json()["slots"]

    assert [(one["slot"], one["wargame"], [server["status"] for server in one["servers"]]) for one in shown] == [
        (1, "w1", ["ACTIVE"]), (2, "w2", ["ACTIVE"])]


def test_staff_read_each_server_s_state_as_one_of_a_closed_set_of_words(as_staff, cloud, monkeypatch):
    statuses = ("ACTIVE", "SETTING_UP", "BUILDING", "BUILD", "SHUTOFF", "ERROR", "SETUP_FAILED", "DELETING", "PAUSED_X")
    monkeypatch.setattr(cloud, "plan_slots", lambda numbers=None: [fakerange.Plan(slot=1, wargame="w1", standing=tuple(
        (f"cr-slot-1-{at}", f"server-{at}", status) for at, status in enumerate(statuses)))])

    shown = as_staff.get("/api/staff/range/pool/").json()["slots"][0]["servers"]

    assert [server["state"] for server in shown] == ["running", "setting_up", "building", "building", "off", "failed",
                                                     "failed", "deleting", "unknown"], (
        "review r29 A8: the staff range page showed the raw SETTING_UP")
    assert [server["status"] for server in shown] == list(statuses)


def test_emptying_the_pool_drops_owed_builds_and_deletes_every_slot_s_stack(as_staff, cloud):
    as_staff.post("/api/staff/range/pool/")

    gone = as_staff.delete("/api/staff/range/pool/").json()["removed"]

    assert gone == [{"kind": "stack", "id": "stack-1"}, {"kind": "stack", "id": "stack-2"}]
    slot_build_timers_fired()
    assert slot_builds.owed(service.store()) == [] and [cloud.in_slot(number).stood for number in (1, 2)] == [None, None]


def test_an_emptied_pool_stays_empty_through_every_later_fill_until_staff_fill_it(as_staff, cloud):
    as_staff.post("/api/staff/range/pool/")
    slot_build_timers_fired()
    assert [cloud.in_slot(number).stood for number in (1, 2)] == ["w1", "w2"]

    as_staff.delete("/api/staff/range/pool/")
    slot_build_timers_fired()
    due.pool_checked()
    due.filled()
    slot_build_timers_fired()

    assert [cloud.in_slot(number).stood for number in (1, 2)] == [None, None], (
        "the pool fill built each wargame's ready ranges again after the pool was emptied, so bin/cloud down "
        "waited its 1800 s for slot stacks the fill kept building")
    assert slot_builds.owed(service.store()) == []
    assert dict(Wargame.objects.values_list("pk", "ready_ranges")) == {"w1": 1, "w2": 1}

    as_staff.post("/api/staff/range/pool/")
    slot_build_timers_fired()

    assert [cloud.in_slot(number).stood for number in (1, 2)] == ["w1", "w2"]


def test_a_ready_count_set_after_the_pool_was_emptied_lets_the_fill_build_again(as_staff, cloud):
    as_staff.delete("/api/staff/range/pool/")
    slot_build_timers_fired()
    due.filled()
    slot_build_timers_fired()
    assert [cloud.in_slot(number).stood for number in (1, 2)] == [None, None]

    as_staff.put("/api/staff/wargames/w2/ready-ranges/", {"count": 1}, format="json")
    slot_build_timers_fired()

    assert sorted(stood for stood in (cloud.in_slot(number).stood for number in (1, 2)) if stood) == ["w1", "w2"]


def test_emptying_the_pool_closes_every_open_allocation_before_it_deletes_the_stacks_and_rebuilds_none(
        as_staff, cloud, allocation, learner, other, staff, monkeypatch, settings):
    settings.READ_IN_BACKGROUND = True
    keep_ready({"w1": 1})
    found = pvp(allocation, other, learner)
    assert allocations.ready(allocation)
    emptying = service.empty_pool
    before_the_teardown = []

    def looked_before_the_teardown():
        held = Allocation.objects.get(pk=allocation.pk)
        before_the_teardown.append((held.closed is not None, build_state(held.slot)))
        return emptying()

    monkeypatch.setattr(service, "empty_pool", looked_before_the_teardown)
    behind = []

    class HeldThread:
        def __init__(self, target, args, daemon, **named):
            self.target, self.args = target, args

        def start(self):
            behind.append((self.target, self.args))

    monkeypatch.setattr(allocations.threading, "Thread", HeldThread)

    as_staff.delete("/api/staff/range/pool/")
    allocation.refresh_from_db()

    assert before_the_teardown == [(True, slot_builds.REFILLING)], (
        "the stacks were deleted under open allocations, or the teardown took a slot its close still holds")
    assert allocation.closed_reason == "ended_by_operator" and not allocations.ready(allocation)
    ended = Round.objects.get(pk=found.pk)
    assert (ended.phase, ended.end_reason, ended.ended_by) == ("ended", "ended_by_operator", staff.username)
    [(allocation_id, closed, holding, rebuild)] = [
        args for target, args in behind if target is allocations.finish_closing_behind]
    allocations.finish_closing(Allocation.objects.get(pk=allocation_id), closed, holding, rebuild)
    assert build_state(allocation.slot) == slot_builds.DELETING, "the close returned the slot for deletion, not a rebuild"
    slot_build_timers_fired()
    assert cloud.in_slot(allocation.slot).stood is None and slot_builds.owed(service.store()) == []


@pytest.mark.waits_for_the_range_s_logs
def test_emptying_the_pool_closes_each_allocation_without_waiting_for_its_round_s_late_logs(
        as_staff, cloud, allocation, learner, other, settings, monkeypatch):
    keep_ready({})
    found = pvp(allocation, other, learner)
    lifecycle.start_round(found)
    lifecycle.end_round(Round.objects.get(pk=found.pk), "time_limit")
    settings.READ_IN_BACKGROUND, settings.LOGS_WAIT_SECONDS = True, 300
    caught_up, paused, behind = [False], [], []
    monkeypatch.setattr(command_log, "relayed_since", lambda slot, since: caught_up[0])

    def the_logs_arrive():
        paused.append(threading.current_thread().name)
        caught_up[0] = True

    class HeldThread:
        def __init__(self, target, args, daemon, **named):
            self.target, self.args = target, args

        def start(self):
            behind.append((self.target, self.args))

    monkeypatch.setattr(lifecycle, "pause_for_logs", the_logs_arrive)
    monkeypatch.setattr(allocations.threading, "Thread", HeldThread)

    emptied = as_staff.delete("/api/staff/range/pool/")

    assert emptied.status_code == 200, emptied.content
    assert Allocation.objects.get(pk=allocation.pk).closed is not None
    assert paused == [], (
        "user-orders #242 7a: emptying the pool closed each open allocation on its own request thread and waited "
        "there for its ended round's logs, up to CR_JUDGE_AFTER_SECONDS plus CR_LOGS_WAIT_SECONDS each")
    assert slot_builds.held_while_closing(service.store(), allocation.slot), (
        "the slot stays held until its close has read the round's logs")
    assert cloud.in_slot(allocation.slot).stood is not None, "the stack was deleted before its round's logs were read"
    [(allocation_id, closed, holding, rebuild)] = [
        args for target, args in behind if target is allocations.finish_closing_behind]
    allocations.finish_closing(Allocation.objects.get(pk=allocation_id), closed, holding, rebuild)
    assert paused == [threading.current_thread().name], "the close still waits for the logs, off the request"
    assert build_state(allocation.slot) == slot_builds.DELETING
    slot_build_timers_fired()
    assert cloud.in_slot(allocation.slot).stood is None and slot_builds.owed(service.store()) == [], (
        "the close returned the slot and its stack was deleted with no rebuild")


def test_a_learner_reaches_none_of_the_range_operations(as_learner, cloud):
    for answer in (as_learner.post("/api/staff/range/fabric/"), as_learner.delete("/api/staff/range/pool/"),
                   as_learner.delete("/api/staff/range/leftovers/")):
        refused(answer, 403, "not_staff")


def test_a_renewed_site_certificate_reaches_every_ready_range_once_and_a_range_still_building_once_it_is_ready(
        cloud, monkeypatch, tmp_path):
    import subprocess

    from sandbox import edge

    def issued(name):
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", f"/CN={name}",
                        "-keyout", str(tmp_path / edge.KEY), "-out", str(tmp_path / edge.CHAIN)],
                       capture_output=True, check=True, timeout=60)
        return edge.held_certificate(str(tmp_path)).fingerprint

    monkeypatch.setenv("CR_RANGE_TLS_DIR", str(tmp_path))
    service._handed_out.clear()
    first = issued("first")
    service.store().put(slot_builds.building(lambda: 0.0, 2, "w2"))

    assert service.hand_out_certificate() == [1]
    assert service.hand_out_certificate() == []
    assert len(cloud.in_slot(1).edge.matching("--fingerprint")) == 1, "a range that holds it is not asked again"
    slot_builds.release(service.store(), 2)
    assert service.hand_out_certificate() == [2]
    renewed = issued("renewed")

    assert service.hand_out_certificate() == [1, 2]
    assert (cloud.in_slot(1).edge.served, cloud.in_slot(2).edge.served) == (renewed, renewed) != (first, first)
    service._handed_out.clear()
