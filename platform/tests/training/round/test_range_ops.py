from sandbox import refill, service
from testing import fakerange
from tests.shape import refused


def refill_state(number: int) -> str:
    return refill.standing(service.store(), number).state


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


def test_filling_the_pool_owes_a_refill_to_every_slot_no_allocation_holds_and_no_ready_stack_stands_in(
        as_staff, cloud, allocation):
    cloud.missing = {1, 2}
    cloud.shares = {"w2": 1}

    shown = as_staff.post("/api/staff/range/pool/").json()["slots"]

    assert [(one["slot"], one["refill"]["state"]) for one in shown] == [(1, "idle"), (2, "running")]
    assert refill.standing(service.store(), 2).wargame == "w2"


def test_filling_the_pool_leaves_a_free_slot_whose_stack_stands_ready_as_it_is(as_staff, cloud):
    shown = as_staff.post("/api/staff/range/pool/").json()["slots"]

    assert [(one["slot"], one["refill"]["state"]) for one in shown] == [(1, "idle"), (2, "idle")]


def test_filling_the_pool_reads_only_the_free_slots_that_stand_idle_from_the_cloud(as_staff, cloud, allocation):
    service.store().put(refill.building(service.clock, 2, "w2"))
    cloud.planned.clear()

    as_staff.post("/api/staff/range/pool/")

    assert cloud.planned == [()], (
        "review r19: the fill took 27 s reading every slot, including one held and one already being rebuilt")


def test_filling_the_pool_deletes_the_free_ready_ranges_above_each_wargame_s_count(as_staff, cloud):
    cloud.slots = 3
    cloud.shares = {"w1": 1}

    as_staff.post("/api/staff/range/pool/")
    service.advance_refills()

    assert [cloud.in_slot(number).stood for number in (1, 2, 3)] == ["w1", None, None], (
        "review r190: moving compute.pool to 0 left every standing range")
    assert [refill_state(number) for number in (1, 2, 3)] == [refill.IDLE] * 3


def test_filling_a_pool_of_none_keeps_a_range_an_allocation_holds_and_one_being_built(as_staff, cloud, allocation):
    cloud.slots = 3
    cloud.shares = {}
    service.store().put(refill.building(service.clock, 3, "w1"))

    as_staff.post("/api/staff/range/pool/")

    assert [refill_state(number) for number in (1, 2, 3)] == [refill.IDLE, refill.DELETING, refill.BUILDING]
    service.advance_refills()
    assert [cloud.in_slot(number).stood for number in (1, 2, 3)] == ["w1", None, "w1"]


def test_the_rebuild_job_builds_and_configures_a_slot_the_pool_owes(as_staff, cloud):
    cloud.missing = {1, 2}
    as_staff.post("/api/staff/range/pool/")

    service.advance_refills()

    assert [refill_state(number) for number in (1, 2)] == [refill.IDLE, refill.IDLE]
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


def test_emptying_the_pool_drops_owed_refills_and_deletes_every_slot_s_stack(as_staff, cloud):
    as_staff.post("/api/staff/range/pool/")

    gone = as_staff.delete("/api/staff/range/pool/").json()["removed"]

    assert gone == [{"kind": "stack", "id": "stack-1"}, {"kind": "stack", "id": "stack-2"}]
    assert service.advance_refills() == []


def test_a_range_not_built_through_openstack_refuses_the_cloud_operations(as_staff, cloud, monkeypatch):
    monkeypatch.delattr(fakerange.FakeCloud, "ensure_fabric")

    refused(as_staff.post("/api/staff/range/fabric/"), 409, "range_not_cloud")


def test_a_learner_reaches_none_of_the_range_operations(as_learner, cloud):
    for answer in (as_learner.post("/api/staff/range/fabric/"), as_learner.delete("/api/staff/range/pool/"),
                   as_learner.delete("/api/staff/range/leftovers/")):
        refused(answer, 403, "not_staff")
