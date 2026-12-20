import dataclasses

import pytest
import yaml

from cr.config import OpenStackConfig
from sandbox import fabric
from sandbox import openstack, pool, service, stack_plan, targets
from testing import fakecloud
from tests.conftest import example_targets

BASELINE = targets.declared()["w1"].ids_rules


@pytest.fixture
def cloud(monkeypatch):
    fake = fakecloud.Cloud()
    server = fakecloud.serving(fake)
    runner = fakecloud.Runner()
    runner.answer(stack_plan.READY, "ready\n")
    runner.answer("reload-rules", '{"return":"OK"}')
    runner.answer("cat /var/lib/suricata/rules/local.rules", BASELINE)
    monkeypatch.setattr(openstack, "execute", runner)
    openstack.forget()
    fake.runner = runner
    yield fake
    openstack.forget()
    server.shutdown()
    server.server_close()


def stacks(cloud):
    return {stack["stack_name"]: stack for stack in cloud.stacks if openstack.STACK_TAG in stack["tags"]}


def lans(cloud):
    return {stack["stack_name"]: stack for stack in cloud.stacks if openstack.LAN_STACK_TAG in stack["tags"]}


def test_each_slot_is_one_stack_tagged_with_the_wargame_it_was_built_for(cloud):
    adapter = fakecloud.adapter(cloud, slots=3)

    for one in fakecloud.every_slot(adapter):
        assert one.ensure_slot().active

    assert {name: stack["tags"][2] for name, stack in stacks(cloud).items()} == {
        "cr-slot-1": "cr.wargame=w1", "cr-slot-2": "cr.wargame=w2", "cr-slot-3": "cr.wargame=w1"}
    assert [plan.wargame for plan in adapter.plan_slots()] == ["w1", "w2", "w1"]
    created = stacks(cloud)["cr-slot-2"]
    assert created["parameters"]["control_network"] == "net-mgmt"
    assert created["parameters"]["senders_group"] == "g-" + fabric.SENDERS_GROUP
    assert created["parameters"]["image_kali"] == "cr-kali-bake1" and created["parameters"]["flavor_waf"] == "dba.small"


def test_the_slots_are_read_side_by_side_so_one_slow_setup_check_does_not_hold_the_others(cloud, monkeypatch):
    import threading

    adapter = fakecloud.adapter(cloud, slots=3)
    for one in fakecloud.every_slot(adapter):
        one.ensure_slot()
    openstack.forget()
    together = threading.Barrier(3, timeout=5)
    checked = openstack.OpenStack._provisioned

    def meeting_the_other_slots(self, server):
        if self.slot not in met:
            met.add(self.slot)
            together.wait()
        return checked(self, server)

    met: set[int] = set()
    monkeypatch.setattr(openstack.OpenStack, "_provisioned", meeting_the_other_slots)

    assert [plan.wargame for plan in fakecloud.adapter(cloud, slots=3).plan_slots()] == ["w1", "w2", "w1"]


def test_the_servers_of_one_slot_are_checked_side_by_side_so_a_cold_read_waits_for_one_check_not_four(
        cloud, monkeypatch):
    import threading

    fakecloud.adapter(cloud, slots=1).ensure_slot()
    openstack.forget()
    mine = [server for server in cloud.servers if (server.get("metadata") or {}).get(openstack.SLOT_KEY) == "1"]
    together = threading.Barrier(len(mine), timeout=5)
    checked = openstack.OpenStack._provisioned

    def meeting_the_other_servers(self, server):
        together.wait()
        return checked(self, server)

    monkeypatch.setattr(openstack.OpenStack, "_provisioned", meeting_the_other_servers)

    assert len(mine) > 1
    assert fakecloud.adapter(cloud, slots=1).plan_slot().standing, (
        "review r37 A7: the staff range page read 서버 상태 읽는 중… for 22.8 s; a slot's servers were checked "
        "one after another over SSH")


def test_the_slots_share_three_lan_security_groups_and_the_fabric_teardown_removes_them(cloud):
    adapter = fakecloud.adapter(cloud, slots=3)
    for one in fakecloud.every_slot(adapter):
        one.ensure_slot()

    lan_groups = {group["id"]: group for group in cloud.groups if group["name"].startswith(fabric.LAN_GROUP_PREFIX)}
    assert len(lan_groups) == 3, "a pool of any size adds three groups, not four per slot"
    used = {group for port in cloud.ports for group in port.get("security_groups") or ()}
    assert set(lan_groups) <= used
    steps = fabric.teardown(adapter.declared, [], [], [], cloud.groups)
    assert {("group", ident) for ident in lan_groups} <= set(steps)


def test_a_stack_from_another_template_or_image_is_stale_and_replaced_only_when_asked(cloud):
    fakecloud.adapter(cloud, slots=1).ensure_slot()
    cloud.images.append({"id": "img-kali-2", "name": "cr-kali-2026.4", "status": "active"})
    newer = fakecloud.adapter(cloud, slots=1, images={"kali": "cr-kali-2026.4"})
    held = newer.plan_slot().stack_id

    assert newer.plan_slot().stale == ("cr-slot-1",)
    newer.ensure_slot(renew=False)
    assert newer.plan_slot().stack_id == held
    newer.ensure_slot()
    assert newer.ensure_slot().active and stacks(cloud)["cr-slot-1"]["parameters"]["image_kali"] == "cr-kali-2026.4"


def test_a_stack_built_for_a_wargame_no_topology_declares_any_more_is_stale_and_rebuilt(cloud):
    adapter = fakecloud.adapter(cloud, slots=1)
    adapter.ensure_slot()
    stack = stacks(cloud)["cr-slot-1"]
    stack["tags"] = [tag.replace("cr.wargame=w1", "cr.wargame=renamed") for tag in stack["tags"]]

    assert adapter.plan_slot().stale == ("cr-slot-1",), "a slot no topology names would be refused by every round"
    adapter.ensure_slot()
    assert adapter.ensure_slot().active and "cr.wargame=w1" in stacks(cloud)["cr-slot-1"]["tags"]


def test_a_command_for_the_site_runs_on_the_target_vm_itself(cloud):
    slot = fakecloud.adapter(cloud, slots=2).in_slot(2, "w2")
    slot.ensure_slot()

    slot.runner("site")(["docker", "exec", "corp-db", "mysql", "-e", "select 1"])
    target = cloud.control_address(2, "cr-target")

    assert cloud.runner.sent_to(target)[-1].startswith("sudo sh -c ")
    assert "docker exec corp-db mysql -e" in cloud.runner.sent_to(target)[-1]


def test_commands_reach_each_role_on_its_own_node(cloud):
    slot = fakecloud.adapter(cloud, slots=2).in_slot(2, "w2")
    slot.ensure_slot()

    slot.runner("attacker")(["curl", "https://w2.range.fsl.aps.or.kr/"])
    slot.runner("waf")(["nginx", "-t"])
    kali, waf = (cloud.control_address(2, node) for node in ("cr-kali", "cr-waf"))

    assert cloud.runner.sent_to(kali)[-1].startswith("sudo sh -c ") and "curl https://w2.range.fsl.aps.or.kr/" in cloud.runner.sent_to(kali)[-1]
    assert cloud.runner.sent_to(waf)[-1].endswith("sh nginx -t")
    assert slot.address("attacker") == kali
    assert slot.terminal("cr-waf")[0] == waf and slot.terminal("cr-waf")[2] == "cr-waf"


def test_a_session_slot_opens_only_on_a_stack_built_for_its_wargame(cloud):
    slot = fakecloud.adapter(cloud, slots=1)
    slot.ensure_slot()

    slot.play("w1")
    with pytest.raises(openstack.RangeUnavailable, match="slot 1 runs w1, not w2"):
        slot.play("w2")


def test_what_earlier_ranges_left_and_slots_beyond_the_pool_are_listed_and_removed(cloud):
    wide = fakecloud.adapter(cloud, slots=2)
    for one in fakecloud.every_slot(wide):
        one.ensure_slot()
    cloud.servers.append({"id": "srv-range", "name": "cr-range", "status": "ACTIVE",
                          "metadata": {"cr_host": "cr-range"}, "addresses": {}})
    narrow = fakecloud.adapter(cloud, slots=1)

    listed = {(kind, why.split(":")[0]) for kind, _, why in narrow.plan_leftovers()}
    assert listed == {("stack", "cr-slot-2"), ("stack", "cr-slot-2-lans"), ("server", "cr-range")}
    removed = narrow.clean_leftovers()
    assert [kind for kind, _ in removed] == ["stack", "stack", "server"]
    assert set(stacks(cloud)) == {"cr-slot-1"} and set(lans(cloud)) == {"cr-slot-1-lans"}


def test_a_slot_whose_role_image_glance_does_not_hold_is_blocked_naming_it(cloud):
    cloud.images = [image for image in cloud.images if image["name"] != "cr-waf-bake1"]

    assert fakecloud.adapter(cloud, slots=1).plan_slot().blocked == (
        "no active image cr-waf-bake1 in Glance for the slot's waf; bake it from deploy/roles/waf/ "
        "or name another in compute.images.waf",)
    assert not [stack for stack in cloud.stacks], "Heat is asked for nothing it would fail on"


def test_commands_to_a_ready_slot_ask_the_cloud_nothing_until_its_stack_is_created_again(cloud):
    fakecloud.adapter(cloud, slots=1).ensure_slot()
    asked = len(cloud.calls)
    request = fakecloud.adapter(cloud, slots=1)

    request.runner("attacker")(["true"])
    checked = [(verb, path) for verb, path, _, _ in cloud.calls[asked:] if path != "/v3/auth/tokens"]
    assert checked == [("GET", "/stacks")], "a new range object checks once that the held stack still stands"
    asked = len(cloud.calls)
    request.runner("waf")(["true"])
    request.terminal("cr-waf")
    assert request.host_key_alias(request.address("waf")).startswith("cr-")
    assert len(cloud.calls) == asked, "the node addresses are held per stack, not looked up per command"
    alias = request.terminal("cr-kali")[1]
    request.teardown_slot()
    assert openstack._held == {}, "a stack being deleted or created leaves no address behind"
    cloud.advance()
    request.ensure_slot()
    assert request.address("attacker") == cloud.control_address(1, "cr-kali")
    assert request.terminal("cr-kali")[1] != alias, "the new VM's host key is known under its own name"


def test_a_slot_rebuilt_by_another_process_is_reached_on_its_new_addresses(cloud):
    fakecloud.adapter(cloud, slots=1).ensure_slot()
    before = fakecloud.adapter(cloud, slots=1)
    old = before.address("waf")
    held_here = dict(openstack._held)

    refill_process = fakecloud.adapter(cloud, slots=1)
    refill_process.teardown_slot()
    cloud.advance()
    cloud.ports.append({"id": "port-taken", "network_id": "net-mgmt", "device_id": "", "tags": [],
                        "fixed_ips": [{"subnet_id": "sub-mgmt", "ip_address": old}]})
    refill_process.ensure_slot()
    openstack._held.clear()
    openstack._held.update(held_here)
    rebuilt = cloud.control_address(1, "cr-waf")
    assert rebuilt != old

    handed_over = fakecloud.adapter(cloud, slots=1)
    handed_over.runner("waf")(["nginx", "-t"])

    assert handed_over.address("waf") == rebuilt, (
        "the queue hands over a slot the refill process built again; this process reaches its new VMs")
    assert handed_over.terminal("cr-waf")[0] == rebuilt
    assert cloud.runner.sent_to(rebuilt)[-1].endswith("sh nginx -t")


def test_every_node_of_a_stack_takes_the_platform_s_own_public_key_for_its_management_user(cloud, tmp_path):
    (tmp_path / "id_ed25519").write_text("private")
    (tmp_path / "id_ed25519.pub").write_text("ssh-ed25519 AAAA cr-platform\n")
    adapter = fakecloud.adapter(cloud, slots=1)
    adapter.cloud = dataclasses.replace(adapter.cloud, ssh_key=str(tmp_path / "id_ed25519"))
    adapter.ensure_slot()

    servers = [resource["properties"] for resource in stacks(cloud)["cr-slot-1"]["template"]["resources"].values()
               if resource["type"] == "OS::Nova::Server"]
    assert len(servers) == 4
    for server in servers:
        [_, user] = yaml.safe_load(server["user_data"])["users"]
        assert user["name"] == "ubuntu" and user["ssh_authorized_keys"] == ["ssh-ed25519 AAAA cr-platform"]


def test_max_ranges_caps_the_slots(cloud):
    declared = fakecloud.adapter(cloud).declared
    signed = OpenStackConfig(keystone="http://127.0.0.1:1", user="u", password="p", project="cr",
                             ssh_key="/nonexistent", region="RegionOne", interface="public", domain="Default")
    adapter = openstack.connect(dataclasses.replace(signed, max_ranges="3"), declared)

    assert adapter.slots == 3 and adapter.reach.ssh_user == "ubuntu"
    with pytest.raises(openstack.RangeUnavailable, match="CR_OPENSTACK_MAX_RANGES"):
        openstack.connect(dataclasses.replace(signed, max_ranges="-2"), declared)


def test_a_range_s_size_is_the_vcpu_and_ram_of_the_four_roles_flavors(cloud):
    cloud.flavors = [{"id": "flavor-small", "name": "dba.small", "disk": 20, "vcpus": 1, "ram": 2048},
                     {"id": "flavor-large", "name": "dba.large", "disk": 40, "vcpus": 2, "ram": 4096}]

    adapter = fakecloud.adapter(cloud, flavors={"target": "dba.large"})

    assert adapter.range_size() == (5, 10240)


def test_with_no_max_ranges_the_quota_left_after_the_other_servers_sets_how_many_ranges_stand(cloud):
    openstack._ranges_read.clear()
    others = len([server for server in cloud.servers if not (server.get("metadata") or {}).get(openstack.SLOT_KEY)])
    cloud.limits = {"maxTotalInstances": others + 9}

    assert fakecloud.adapter(cloud, slots=0).slots == 2, "nine instances left hold two ranges of four VMs"
    openstack._ranges_read.clear()
    cloud.limits = {"maxTotalInstances": -1}
    assert fakecloud.adapter(cloud, slots=0).slots == openstack.UNLIMITED_RANGES
    openstack._ranges_read.clear()


def test_max_ranges_caps_the_ranges_below_what_nova_s_limits_would_hold(cloud):
    openstack._ranges_read.clear()
    others = len([server for server in cloud.servers if not (server.get("metadata") or {}).get(openstack.SLOT_KEY)])
    cloud.limits = {"maxTotalInstances": others + 20}

    capped = fakecloud.adapter(cloud, slots=4)

    assert capped.slots == 4, "the hypervisor places fewer ranges than the project's quota holds"
    assert [plan.slot for plan in capped.plan_slots()] == [1, 2, 3, 4]
    openstack._ranges_read.clear()


def test_a_range_is_built_only_while_nova_has_room_for_its_four_vms(cloud):
    adapter = fakecloud.adapter(cloud, slots=3)
    cloud.limits = {"maxTotalInstances": len(cloud.servers) + 4}
    assert adapter.has_room()

    cloud.limits = {"maxTotalInstances": len(cloud.servers) + 3}
    assert not adapter.has_room()
    cloud.limits = {"maxTotalInstances": 50, "maxTotalCores": 3, "totalCoresUsed": 0}
    cloud.flavors = [{"id": "flavor-small", "name": "dba.small", "disk": 20, "vcpus": 1, "ram": 2048}]
    assert not adapter.has_room(), "four VMs of one vCPU do not fit in three cores"


def test_a_stack_whose_delete_failed_is_deleted_again_and_one_being_deleted_is_left_to_finish(cloud):
    slot = fakecloud.adapter(cloud, slots=2).in_slot(1, "w1")
    made = slot.ensure_slot(wargame="w1")
    [stack] = stacks(cloud).values()
    stack["stack_status"] = "DELETE_FAILED"

    assert slot.teardown_slot() == [("stack", made.stack_id)], "fourth review r190: a DELETE_FAILED stack was never retried"
    assert stack["stack_status"] == fakecloud.DELETING
    assert slot.teardown_slot() == [] and stacks(cloud) == {}


def test_a_build_on_a_number_whose_stack_failed_to_delete_deletes_it_again_before_it_creates(cloud):
    slot = fakecloud.adapter(cloud, slots=2).in_slot(1, "w1")
    first = slot.ensure_slot(wargame="w1")
    stacks(cloud)["cr-slot-1"]["stack_status"] = "DELETE_FAILED"

    slot.ensure_slot(wargame="w1")
    again = slot.ensure_slot(wargame="w1")

    assert again.active and again.stack_id != first.stack_id


def test_a_number_given_a_new_press_after_its_stack_was_replaced_never_gets_the_old_stack_back(cloud):
    slot = fakecloud.adapter(cloud, slots=2).in_slot(1, "w1")
    first = slot.ensure_slot(wargame="w1")

    replaced = [ident for _, ident in slot.reset_slot()]
    again = fakecloud.adapter(cloud, slots=2).in_slot(1, "w1").ensure_slot(wargame="w1")

    assert replaced == [first.stack_id] and again.stack_id != first.stack_id


def test_a_range_standing_above_a_shrunk_quota_count_stays_reachable_and_deletable(cloud):
    from sandbox import service

    openstack._ranges_read.clear()
    others = len([one for one in cloud.servers if not (one.get("metadata") or {}).get(openstack.SLOT_KEY)])
    cloud.limits = {"maxTotalInstances": others + 8}
    assert fakecloud.adapter(cloud, slots=0).slots == 2
    made = fakecloud.adapter(cloud, slots=0).in_slot(2, "w1").ensure_slot()

    cloud.servers.append({"id": "builder", "name": "cr-bake-kali", "status": "ACTIVE", "metadata": {}, "addresses": {}})
    openstack._ranges_read.clear()
    later = fakecloud.adapter(cloud, slots=0)

    assert later.slots == 1 and service.numbers(later) == [1, 2], (
        "fourth review r190: a builder VM shrank the count and the range on slot 2 could no longer be reached")
    assert not [one for one in later.plan_leftovers() if one[1] == made.stack_id], "a range in use is no leftover"
    assert later.in_slot(2).teardown_slot() == [("stack", made.stack_id)]
    openstack._ranges_read.clear()


def test_a_slot_runs_the_wargame_its_stack_was_built_for_whatever_its_number(cloud):
    fakecloud.adapter(cloud, slots=3).in_slot(2, "w1").ensure_slot()

    reached = fakecloud.adapter(cloud, slots=3, wargame="").in_slot(2)
    assert reached.wargame == "w1", "the wargame comes from the stack's tag, not from the slot number"
    assert fakecloud.adapter(cloud, slots=3).standing_stacks() == {2: ("w1", pool.READY)}
    with pytest.raises(openstack.Drifted, match="no wargame"):
        fakecloud.adapter(cloud, slots=3, wargame="").in_slot(3).ensure_slot()


def test_a_slot_s_sensor_starts_on_the_rules_its_own_wargame_names(cloud):
    adapter = fakecloud.adapter(cloud, slots=2)
    declared = targets.declared()

    started = {one.wargame: one.baseline_rules("sensor") for one in fakecloud.every_slot(adapter)}

    assert started == {"w1": declared["w1"].ids_rules, "w2": declared["w2"].ids_rules}
    assert started["w1"] != started["w2"], "a w2 round would start on w1's signatures"


def a_newer_w1_version_passed(cloud, monkeypatch, tmp_path, slots: int, **build) -> openstack.OpenStack:
    monkeypatch.setenv("CR_SLOT_BUILD_DIR", str(tmp_path / "slot-builds"))
    fakecloud.adapter(cloud, slots=slots).in_slot(1, "w1").ensure_slot()
    cloud.images.append({"id": "img-w1-v2", "name": "w1-target-v2", "status": "active"})
    targets.provide(lambda: {**example_targets(), "w1": {**example_targets()["w1"], "image": "img-w1-v2"}})
    newer = fakecloud.adapter(cloud, slots=slots, **build)
    assert newer.in_slot(1).plan_slot().stale == ("cr-slot-1",)
    assert newer.standing_stacks() == {1: ("w1", pool.READY)}
    return newer


def test_a_ready_stack_built_before_a_newer_version_passed_is_replaced_for_a_press_not_handed_to_it(
        db, cloud, monkeypatch, tmp_path):
    newer = a_newer_w1_version_passed(cloud, monkeypatch, tmp_path, slots=1)

    chosen = service.opening(service.seen(newer, "w1", set()), "w1", set())

    assert chosen == service.Opening(slot=1, build=True, replacing=True), (
        "the press got the stack that still runs the target image of the version before")


def test_configuring_a_slot_hands_its_edge_the_site_certificate_the_platform_holds(cloud, tmp_path):
    import subprocess

    from sandbox import edge

    held_dir = tmp_path / "range-tls"
    held_dir.mkdir()
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj",
                    "/CN=*.range.fsl.aps.or.kr", "-keyout", str(held_dir / edge.KEY),
                    "-out", str(held_dir / edge.CHAIN)], capture_output=True, check=True, timeout=60)
    held = edge.held_certificate(str(held_dir))
    cloud.runner.answer(edge.CERTIFICATE_TOOL, f"{held.fingerprint}\n")
    cloud.runner.answer(f"{edge.CERTIFICATE_TOOL} --fingerprint", "placeholder\n")
    slot = fakecloud.adapter(cloud, slots=1, range_tls=str(held_dir)).in_slot(1, "w1")
    slot.ensure_slot()

    done = slot.configure_slot()
    router = cloud.control_address(1, "cr-infra")
    sent = [command for command in cloud.runner.sent_to(router) if edge.CERTIFICATE_TOOL in command]

    assert [command.endswith(f"{edge.CERTIFICATE_TOOL} --fingerprint") for command in sent] == [True, False]
    assert held.key not in " ".join(sent), "the key goes on stdin, not into a command line"
    assert any(f"serves the site certificate {held.fingerprint}" in said for _, lines in done for said in lines)


def test_a_slot_configured_with_no_held_certificate_keeps_the_edge_s_placeholder(cloud):
    from sandbox import edge

    slot = fakecloud.adapter(cloud, slots=1).in_slot(1, "w1")
    slot.ensure_slot()

    done = slot.configure_slot()

    assert not [command for _, command in cloud.runner.ran if edge.CERTIFICATE_TOOL in command]
    assert any("serves its boot placeholder" in said for _, lines in done for said in lines), (
        "a range whose sites answer with the placeholder says so where the build's steps are read")


def ports_of_slot(cloud, slot=1):
    return {port["name"]: port for port in cloud.ports if f"cr.slot={slot}" in port.get("tags", ())}


def test_a_slot_s_lans_stand_across_allocations_with_the_same_ports_detached_between_them(cloud):
    slot = fakecloud.adapter(cloud, slots=1).in_slot(1, "w1")
    first = slot.ensure_slot(wargame="w1")
    [standing] = lans(cloud).values()
    lan_ports = {name: port["id"] for name, port in ports_of_slot(cloud).items() if not name.endswith("-control")}

    slot.teardown_slot()
    slot.plan_slot()
    between = ports_of_slot(cloud)
    assert set(between) == set(lan_ports), "the control ports go with the servers; the LAN ports stay"
    assert all(port["device_id"] == "" and port["device_owner"] == "" for port in between.values())

    again = fakecloud.adapter(cloud, slots=1).in_slot(1, "w2").ensure_slot(wargame="w2")
    assert again.active and again.stack_id != first.stack_id and again.wargame == "w2"
    assert [stack["id"] for stack in lans(cloud).values()] == [standing["id"]]
    bound = ports_of_slot(cloud)
    assert {name: bound[name]["id"] for name in lan_ports} == lan_ports
    servers = {server["id"] for server in cloud.servers if server["metadata"].get(openstack.SLOT_KEY) == "1"}
    assert {bound[name]["device_id"] for name in lan_ports} <= servers


def test_a_press_on_a_slot_whose_lans_stand_creates_only_the_servers_stack(cloud):
    slot = fakecloud.adapter(cloud, slots=1).in_slot(1, "w1")
    slot.ensure_slot(wargame="w1")
    slot.teardown_slot()
    slot.plan_slot()
    asked = len(cloud.calls)

    slot.ensure_slot(wargame="w1")
    written = [(verb, path) for verb, path, _, _ in cloud.calls[asked:] if verb != "GET" and path != "/v3/auth/tokens"]
    assert written == [("POST", "/stacks")]


def test_lans_of_another_layout_or_a_failed_build_are_replaced_before_the_servers_boot(cloud):
    slot = fakecloud.adapter(cloud, slots=1).in_slot(1, "w1")
    slot.ensure_slot(wargame="w1")
    slot.teardown_slot()
    slot.plan_slot()
    [older] = lans(cloud).values()
    older["tags"] = [tag if not tag.startswith("cr.digest=") else "cr.digest=other" for tag in older["tags"]]

    assert slot.ensure_slot(wargame="w1").active
    [newer] = lans(cloud).values()
    assert newer["id"] != older["id"]

    slot.teardown_slot()
    slot.plan_slot()
    newer["stack_status"] = "CREATE_FAILED"
    assert slot.ensure_slot(wargame="w1").active
    assert [stack["id"] for stack in lans(cloud).values()] != [newer["id"]]


def test_the_fabric_teardown_takes_every_slot_s_lans_down_once_no_server_stands(cloud):
    adapter = fakecloud.adapter(cloud, slots=2)
    for one in fakecloud.every_slot(adapter):
        one.ensure_slot()

    with pytest.raises(openstack.RangeUnavailable, match="delete those servers first"):
        adapter.teardown_fabric()
    assert len(lans(cloud)) == 2
    for one in fakecloud.every_slot(adapter):
        one.teardown_slot()
    adapter.plan_slots()

    removed = adapter.teardown_fabric()
    assert lans(cloud) == {} and stacks(cloud) == {}
    assert [kind for kind, _ in removed[:2]] == ["stack", "stack"]
    assert not [group for group in cloud.groups if group["name"].startswith(fabric.LAN_GROUP_PREFIX)]
    assert not [network for network in cloud.networks if "cr.slot=1" in network.get("tags", ())]
