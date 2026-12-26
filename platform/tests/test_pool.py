import dataclasses
import threading
import time

import pytest

from sandbox import edge, openstack, pool, service, slot_builds, stack_plan, targets
from testing import fakecloud
from testing.fakes import MemoryStore
from tests.conftest import example_targets, site_certificate

SMALL = {"id": "flavor-small", "name": "dba.small", "disk": 20, "vcpus": 1, "ram": 2048}


@pytest.fixture
def cloud(monkeypatch):
    fake = fakecloud.Cloud()
    server = fakecloud.serving(fake)
    fake.runner = fakecloud.Runner()
    fake.runner.answer(stack_plan.READY, "ready\n")
    fake.runner.answer("reload-rules", '{"return":"OK"}')
    fake.runner.answer("cat /var/lib/suricata/rules/local.rules", targets.declared()["w1"].ids_rules)
    monkeypatch.setattr(openstack, "execute", fake.runner)
    openstack.forget()
    openstack._ranges_read.clear()
    yield fake
    openstack.forget()
    openstack._ranges_read.clear()
    server.shutdown()
    server.server_close()


def built(cloud, *wargames):
    pool_of = fakecloud.adapter(cloud, slots=len(wargames), wargame="")
    return [pool_of.in_slot(number, wargame).ensure_slot() for number, wargame in enumerate(wargames, 1)]


def reached(cloud, slot, slots=2):
    return fakecloud.adapter(cloud, slots=slots, wargame="").in_slot(slot)


def stacks(cloud):
    return {stack["stack_name"]: stack for stack in cloud.stacks}


def test_a_range_runs_the_wargame_it_was_built_for_whatever_its_number(cloud):
    built(cloud, "w1", "w2", "w1")

    assert fakecloud.adapter(cloud, slots=3).standing_stacks() == {
        1: ("w1", pool.READY), 2: ("w2", pool.READY), 3: ("w1", pool.READY)}
    assert [reached(cloud, slot, 3).wargame for slot in (1, 2, 3)] == ["w1", "w2", "w1"]


def test_a_command_reaches_the_vm_of_its_role_in_its_own_range_without_asking_the_cloud_again(cloud):
    built(cloud, "w1", "w2")
    openstack.forget()
    fakecloud.adapter(cloud, slots=2).plan_slots()
    nodes = {"attacker": "cr-kali", "waf": "cr-waf", "site": "cr-target"}

    for slot in (1, 2):
        held = reached(cloud, slot)
        held.runner("attacker")(["true"])
        asked = len(cloud.calls)
        for role, node in nodes.items():
            held.runner(role)(["echo", f"{role} of {slot}"])
            assert f"{role} of {slot}" in cloud.runner.sent_to(cloud.control_address(slot, node))[-1]
        assert held.terminal("cr-waf")[0] == cloud.control_address(slot, "cr-waf")
        assert len(cloud.calls) == asked, "a request to OpenStack for each command holds every page"
    assert len({cloud.control_address(slot, node) for slot in (1, 2) for node in nodes.values()}) == 6


def test_a_range_another_process_built_again_is_reached_at_its_new_address_under_a_new_host_key_name(cloud):
    built(cloud, "w1", "w2")
    old, alias, _ = reached(cloud, 2).terminal("cr-waf")[:3]
    held_here = dict(openstack._held)

    reached(cloud, 2).teardown_slot()
    assert reached(cloud, 1).terminal("cr-waf")[0] == cloud.control_address(1, "cr-waf")
    cloud.advance()
    cloud.ports.append({"id": "port-taken", "network_id": "net-mgmt", "device_id": "", "tags": [],
                        "fixed_ips": [{"subnet_id": "sub-mgmt", "ip_address": old}]})
    fakecloud.adapter(cloud, slots=2).in_slot(2, "w2").ensure_slot()
    openstack._held.clear()
    openstack._held.update(held_here)

    address, renamed, _ = reached(cloud, 2).terminal("cr-waf")[:3]
    reached(cloud, 2).runner("waf")(["nginx", "-t"])
    assert address == cloud.control_address(2, "cr-waf") != old and renamed != alias
    assert cloud.runner.sent_to(address)[-1].endswith("sh nginx -t")


@pytest.mark.parametrize("changed", ["the role image", "the wargame's name", "the wargame's version"])
def test_a_range_built_before_a_change_is_replaced_for_a_press_and_never_while_it_may_be_in_use(
        db, cloud, monkeypatch, tmp_path, changed):
    monkeypatch.setenv("CR_SLOT_BUILD_DIR", str(tmp_path))
    before, beside = built(cloud, "w1", "w2")
    images = {}
    if changed == "the role image":
        cloud.images.append({"id": "img-kali-2", "name": "cr-kali-2026.4", "status": "active"})
        images = {"images": {"kali": "cr-kali-2026.4"}}
    elif changed == "the wargame's name":
        stack = stacks(cloud)["cr-slot-1"]
        stack["tags"] = [tag.replace("cr.wargame=w1", "cr.wargame=renamed") for tag in stack["tags"]]
    else:
        cloud.images.append({"id": "img-w1-v2", "name": "w1-target-v2", "status": "active"})
        targets.provide(lambda: {**example_targets(), "w1": {**example_targets()["w1"], "image": "img-w1-v2"}})
    now = fakecloud.adapter(cloud, slots=2, **images)
    slot = now.in_slot(1, "w1")

    assert slot.plan_slot().stale == ("cr-slot-1",)
    if changed != "the wargame's name":
        assert service.opening(service.seen(now, "w1", set()), "w1", set()) == service.Opening(
            slot=1, build=True, replacing=True)
    slot.ensure_slot(renew=False)
    assert slot.plan_slot().stack_id == before.stack_id
    slot.ensure_slot()
    after = slot.ensure_slot()
    assert after.active and after.stack_id != before.stack_id and "cr.wargame=w1" in stacks(cloud)["cr-slot-1"]["tags"]
    if changed != "the role image":
        assert now.in_slot(2, "w2").plan_slot().stack_id == beside.stack_id


@pytest.mark.parametrize("again", ["teardown", "build"])
def test_a_range_openstack_failed_to_delete_is_deleted_again_and_the_one_beside_it_stands(cloud, again):
    failed, beside = built(cloud, "w1", "w2")
    stacks(cloud)["cr-slot-1"]["stack_status"] = "DELETE_FAILED"
    slot = fakecloud.adapter(cloud, slots=2).in_slot(1, "w1")

    if again == "teardown":
        assert slot.teardown_slot() == [("stack", failed.stack_id)]
        assert slot.teardown_slot() == [] and set(stacks(cloud)) == {"cr-slot-2"}
    else:
        slot.ensure_slot()
        assert slot.ensure_slot().active and stacks(cloud)["cr-slot-1"]["id"] != failed.stack_id
    assert stacks(cloud)["cr-slot-2"]["id"] == beside.stack_id


def test_a_cleanup_removes_what_no_slot_holds_and_never_a_range_standing_above_a_quota_that_shrank(cloud):
    others = len(cloud.servers)
    built(cloud, "w1", "w2")
    cloud.servers.append({"id": "srv-left", "name": "bake-w9-v1", "status": "ACTIVE", "metadata": {"cr_image": "w9-v1"},
                          "addresses": {}})
    cloud.limits = {"maxTotalInstances": others + 8}

    shrunk = fakecloud.adapter(cloud, slots=0)
    assert shrunk.slots == 1 and service.numbers(shrunk) == [1, 2]
    assert [kind for kind, _ in shrunk.clean_leftovers()] == ["server"] and set(stacks(cloud)) == {"cr-slot-1", "cr-slot-2"}

    assert [kind for kind, _ in fakecloud.adapter(cloud, slots=1).clean_leftovers()] == ["stack"]
    cloud.advance()
    assert set(stacks(cloud)) == {"cr-slot-1"}


@pytest.mark.parametrize("max_ranges, limits, slots, room", [
    (0, {"maxTotalInstances": 9}, 2, True),
    (0, {"maxTotalInstances": 3}, 1, False),
    (0, {"maxTotalInstances": -1}, openstack.UNLIMITED_RANGES, True),
    (4, {"maxTotalInstances": 40}, 4, True),
    (4, {"maxTotalInstances": 40, "maxTotalCores": 3, "totalCoresUsed": 0}, 4, False),
    (4, {"maxTotalInstances": 40, "maxTotalRAMSize": 10240, "totalRAMUsed": 2049}, 4, False),
])
def test_no_more_ranges_are_built_than_the_quota_and_the_operator_s_cap_leave_room_for(cloud, max_ranges, limits, slots, room):
    cloud.flavors = [SMALL]
    allowed = limits["maxTotalInstances"]
    cloud.limits = {**limits, "maxTotalInstances": allowed + len(cloud.servers) if allowed > 0 else allowed}

    adapter = fakecloud.adapter(cloud, slots=max_ranges)

    assert (adapter.slots, adapter.has_room()) == (slots, room)


def test_a_range_whose_role_image_is_gone_is_blocked_by_name_before_openstack_is_asked_for_it(cloud):
    cloud.images = [image for image in cloud.images if image["name"] != "cr-waf-bake1"]

    slot = fakecloud.adapter(cloud, slots=1)

    [said] = slot.plan_slot().blocked
    with pytest.raises(openstack.Drifted, match="cr-waf-bake1"):
        slot.ensure_slot()

    assert "cr-waf-bake1" in said and "compute.images.waf" in said and cloud.stacks == []


def test_a_range_s_edge_is_handed_the_site_certificate_on_stdin_and_the_build_says_which_one_it_serves(
        cloud, monkeypatch, tmp_path):
    held, given = site_certificate(tmp_path / "tls"), []
    cloud.runner.answer(edge.CERTIFICATE_TOOL, f"{held.fingerprint}\n")
    cloud.runner.answer(f"{edge.CERTIFICATE_TOOL} --fingerprint", "placeholder\n")

    def execute(host, command, stdin, timeout):
        given.append((command[-1], stdin or b""))
        return cloud.runner(host, command, stdin, timeout)

    def configured(slot, **build):
        one = fakecloud.adapter(cloud, slots=2, **build).in_slot(slot, "w1")
        one.ensure_slot()
        given.clear()
        said = " ".join(line for _, lines in one.configure_slot() for line in lines)
        return said, [stdin for sent, stdin in given if sent.endswith(edge.CERTIFICATE_TOOL)]

    monkeypatch.setattr(openstack, "execute", execute)
    said, [handed] = configured(1, range_tls=str(tmp_path / "tls"))
    assert f"serves the site certificate {held.fingerprint}" in said
    assert held.key in (handed.decode() if isinstance(handed, bytes) else handed)
    assert not [sent for sent, _ in given if held.key in sent], "every account on the edge reads a command line"
    with pytest.raises(openstack.Drifted, match="holds no site certificate in /nowhere"):
        configured(2, range_tls="/nowhere")


def test_a_box_that_does_not_answer_while_it_is_told_to_trust_the_ca_leaves_the_build_to_try_again(
        cloud, monkeypatch, tmp_path):
    def dropped(host, command, stdin, timeout):
        if "update-ca-certificates" in command[-1]:
            raise openstack.RangeUnavailable(f"could not reach {host}")
        return cloud.runner(host, command, stdin, timeout)

    cloud.runner.answer(edge.CERTIFICATE_TOOL, f"{site_certificate(tmp_path / 'tls').fingerprint}\n")
    cloud.runner.answer(f"{edge.CERTIFICATE_TOOL} --fingerprint", "placeholder\n")
    slot, kept = fakecloud.adapter(cloud, slots=1, range_tls=str(tmp_path / "tls")), MemoryStore()
    assert slot_builds.start(kept, time.time, 1, "w1")
    slot_builds.started(kept, time.time, 1)

    with monkeypatch.context() as patch:
        patch.setattr(openstack, "execute", dropped)
        cut_off = slot_builds.advance(kept, time.time, slot).state

    assert (cut_off, slot_builds.advance(kept, time.time, slot).state) == (slot_builds.CONFIGURING, slot_builds.IDLE)


def test_every_server_of_every_range_is_checked_at_once(cloud, monkeypatch):
    built(cloud, "w1", "w2")
    openstack.forget()
    together, checked = threading.Barrier(8, timeout=5), openstack.OpenStack._provisioned

    def meeting_the_others(self, server, *waiting):
        together.wait()
        return checked(self, server, *waiting)

    monkeypatch.setattr(openstack.OpenStack, "_provisioned", meeting_the_others)

    plans = fakecloud.adapter(cloud, slots=2).plan_slots()
    assert [(plan.wargame, plan.active) for plan in plans] == [("w1", True), ("w2", True)], (
        "one SSH check after another held the staff range page for 22.8 s")


def test_a_range_still_setting_up_is_ready_as_soon_as_its_servers_say_so(cloud):
    cloud.runner.answer(stack_plan.READY, "setting-up\n")
    slot = fakecloud.adapter(cloud, slots=1)
    plan = slot.ensure_slot()
    assert plan.setting_up and not plan.active
    cloud.runner.answer(f"sleep {openstack.SET_UP_EVERY}", "ready\n")
    asked = len(cloud.calls)

    assert slot.settled(plan, 2.0).active and len(cloud.calls) == asked

    building = dataclasses.replace(plan, standing=(("cr-kali", "s1", pool.ACTIVE), ("cr-target", "s2", pool.BUILDING)))
    assert slot.settled(building, 2.0) == building


def test_a_box_that_did_not_set_up_is_told_in_its_own_words(cloud):
    cloud.runner.answer(stack_plan.READY, "failed\n10.0.0.9:80 did not answer\n")
    plan = fakecloud.adapter(cloud, slots=1).ensure_slot()

    assert {status for _, _, status in plan.standing} == {pool.SETUP_FAILED}
    assert dict(plan.told) == {name: "10.0.0.9:80 did not answer" for name, _, _ in plan.standing}


def test_a_stack_openstack_cannot_create_ends_the_build_with_its_reason_and_the_next_build_makes_a_new_one(cloud, tmp_path):
    cloud.runner.answer(edge.CERTIFICATE_TOOL, f"{site_certificate(tmp_path / 'tls').fingerprint}\n")
    slot, kept = fakecloud.adapter(cloud, slots=1, range_tls=str(tmp_path / "tls")), MemoryStore()
    cloud.steps_to_complete, cloud.fail_next_stack = 2, "No valid host was found"

    def built():
        assert slot_builds.start(kept, time.time, 1, "w1")
        slot_builds.started(kept, time.time, 1)
        for _ in range(6):
            if not slot_builds.advance(kept, time.time, slot).running:
                break
        return kept.get(1)

    failed = built()

    assert failed.state == slot_builds.FAILED and "No valid host was found" in failed.reason
    assert built().state == slot_builds.IDLE and slot.plan_slot().active


def test_reads_of_the_pool_made_while_one_is_running_share_its_answer(monkeypatch):
    class SlowRange:
        slots, reads, release = 2, 0, threading.Event()

        def standing_stacks(self):
            return {}

        def in_slot(self, number):
            return type("Slot", (), {"wargame": "w1"})()

        def plan_slots(self, numbers=None):
            self.reads += 1
            self.release.wait(5)
            return [pool.Plan(slot=number, wargame="w1") for number in (1, 2)]

    slow, answers = SlowRange(), []
    monkeypatch.setattr(service, "cloud_range", lambda: slow)
    readers = [threading.Thread(target=lambda: answers.append(service.pool_standing())) for _ in range(3)]
    for reader in readers:
        reader.start()
    while not slow.reads:
        threading.Event().wait(0.01)
    threading.Event().wait(0.2)
    slow.release.set()
    for reader in readers:
        reader.join(5)

    assert slow.reads == 1 and len(answers) == 3 and answers[0] == answers[1] == answers[2]
    service.pool_standing()
    assert slow.reads == 2, "a read that starts after the shared one ended reads the cloud again"
