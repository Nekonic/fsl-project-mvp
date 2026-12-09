import pathlib
import shlex
import shutil
import socket
import subprocess

import pytest
import yaml

from cr.config import RANGE_TEMPLATE, SITE_PORTS
from sandbox import declaration, openstack, stack_plan, targets, topology, vpn
from testing import fakecloud

ROOT = pathlib.Path(__file__).resolve().parents[3]
COLLECTOR = "10.31.0.2"
IMAGE_ID = "5b1f0c6e-8f0a-4c1e-9d7a-3f2a1e0b9c11"
RULES = 'alert http any any -> any any (msg:"shop sqli"; content:"UNION"; sid:9100001; rev:1;)\n'
UNCHANGED_DIGESTS = {(1, "w1"): "c70cfcfd1d228b54", (1, "w2"): "91e93488b56822c0",
                     (3, "w1"): "ef7901b299847a0a", (3, "w2"): "b8d64ba48356aac1"}


def source_with(tmp_path, wargame="w9", **declared):
    for name in ("wargames/w1/topology.yaml", "wargames/w2/topology.yaml", "deploy/suricata/rules/board.rules",
                 "deploy/suricata/rules/corp.rules", RANGE_TEMPLATE):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    (tmp_path / "wargames" / wargame).mkdir(parents=True)
    (tmp_path / "wargames" / wargame / "wargame.yaml").write_text(yaml.safe_dump(
        {"id": wargame, "target_image": IMAGE_ID, "port": 443, "ids_rules": RULES, **declared}))
    return tmp_path


def planned(source, wargame="w9", slot=2):
    declared = declaration.read(source=source)
    return stack_plan.plan(declared.definitions[wargame], slot, declared.origins, declared.default_origin, COLLECTOR)


def script_of(node):
    [_, [shell, flag, script]] = yaml.safe_load(node.user_data)["runcmd"]
    assert (shell, flag) == ("sh", "-c")
    return script


def slot_env(node):
    written = next(entry["content"] for entry in yaml.safe_load(node.user_data)["write_files"]
                   if entry["path"] == stack_plan.SLOT_ENV)
    return dict(line.split("=", 1) for line in shlex.split(written, posix=True))


def test_w1_and_w2_render_the_stack_they_rendered_before_a_wargame_could_name_its_own_image(old_path_source):
    spec = openstack.Cloud(keystone="k", neutron="n", nova="n", glance="g", heat="h", project="cr", user="cr",
                           ssh_user="ubuntu", ssh_key="/nonexistent")
    found = {}
    for slot, wargame in UNCHANGED_DIGESTS:
        built = openstack.Build(source=str(old_path_source), flavor="dba.small", slots=4, target_tag="dev",
                                site_domain="range.example.org")
        one = openstack.OpenStack(declaration.read(), spec, lambda *_: {}, build=built, slot=slot)
        found[(slot, wargame)] = one._rendered(wargame, COLLECTOR)[2]

    assert found == UNCHANGED_DIGESTS, (
        "a standing w1 or w2 slot whose digest changes is stale and is deleted and built again; the old path "
        "stays as it was until its wargame names an image")


def test_only_a_wargame_that_names_a_target_image_runs_on_the_common_range(tmp_path):
    source = source_with(tmp_path)
    (source / "wargames/w8").mkdir()
    (source / "wargames/w8/wargame.yaml").write_text(yaml.safe_dump({"id": "w8", "title": "no image"}))

    assert list(targets.declared(source)) == ["w9"]
    definitions = targets.definitions(source)
    assert list(definitions) == ["w1", "w2", "w9"]
    assert definitions["w1"].target is None and definitions["w1"] == stack_plan.read(source, "w1")
    assert definitions["w9"].target == stack_plan.Target(image_id=IMAGE_ID, port=443, ids_rules=RULES)


def test_the_common_range_fills_the_waf_upstream_with_the_site_address_and_the_wargame_s_port(tmp_path):
    definition = declaration.read(source=source_with(tmp_path)).definitions["w9"]

    assert definition.site_address == "10.30.128.59"
    assert definition.filling("waf").upstream == "10.30.128.59:443"
    assert definition.filling("sensor").baseline == ""
    assert definition.warm_up is None


def test_a_wargame_that_names_no_port_is_served_on_80(tmp_path):
    source = source_with(tmp_path)
    (source / "wargames/w9/wargame.yaml").write_text(yaml.safe_dump({"id": "w9", "target_image": IMAGE_ID}))

    definition = targets.definitions(source)["w9"]
    assert definition.target.port == 80 and definition.filling("waf").upstream == "10.30.128.59:80"
    assert definition.target.ids_rules == ""


@pytest.mark.parametrize("port", [22, 81, 3306, 65535])
def test_a_port_outside_the_allow_list_is_refused(tmp_path, port):
    with pytest.raises(ValueError, match=f"port {port} is none of"):
        targets.definitions(source_with(tmp_path, port=port))


@pytest.mark.parametrize("port", ["443", True, 443.0])
def test_a_port_that_is_no_whole_number_is_refused(tmp_path, port):
    with pytest.raises(ValueError, match="is no port number"):
        targets.definitions(source_with(tmp_path, port=port))


def test_a_target_image_with_no_id_is_refused(tmp_path):
    with pytest.raises(ValueError, match="no Glance image id"):
        stack_plan.from_template(source_with(tmp_path), "w9", stack_plan.Target(image_id="", port=80))


def test_the_allow_list_is_the_web_ports_the_guide_names():
    assert SITE_PORTS == (80, 443, 3000, 5000, 8000, 8080, 8443)


def test_the_target_vm_boots_with_no_wargames_service_and_is_ready_once_its_port_answers_on_the_site_address(
        tmp_path):
    plan = planned(source_with(tmp_path))
    script = script_of(plan.node("cr-target"))

    assert "wargames.service" not in plan.node("cr-target").user_data
    assert script.startswith(f"install -d -m 0755 {stack_plan.STATE}; steady=0; for _ in $(seq {stack_plan.SITE_WAIT}); ")
    assert "timeout 2 bash -c '</dev/tcp/10.30.128.59/443'" in script
    assert f"then touch {stack_plan.READY}; " in script and f"touch {stack_plan.FAILED}; fi" in script
    assert slot_env(plan.node("cr-target")) == {"WARGAME": "w9", "SITE_ADDRESS": "10.30.128.59", "SITE_PORT": "443",
                                                "SITE_NAME": "w9.range.fsl.aps.or.kr"}
    assert slot_env(plan.node("cr-waf"))["SITE_UPSTREAM"] == "10.30.128.59:443"


@pytest.mark.parametrize("role", ["kali", "waf", "infra"])
def test_the_other_nodes_boot_as_they_do_for_every_wargame(tmp_path, role):
    source = source_with(tmp_path)
    [mine] = [node for node in planned(source).nodes if node.role == role]
    [old] = [node for node in planned(source, "w1").nodes if node.role == role]

    assert script_of(mine) == script_of(old)


def shortened(script, tmp_path, tries=2, steady=1):
    return script.replace(f"$(seq {stack_plan.SITE_WAIT})", f"$(seq {tries})").replace(
        f"-ge {stack_plan.SITE_STEADY}", f"-ge {steady}").replace("sleep 1;", "sleep 0;").replace(
        stack_plan.STATE, str(tmp_path / "state"))


def ran(script, tmp_path, port):
    moved = shortened(script.replace("10.30.128.59/443", f"127.0.0.1/{port}"), tmp_path)
    subprocess.run(["sh", "-c", moved], check=True, timeout=30)
    return tmp_path / "state"


def test_the_ready_mark_follows_whether_the_site_port_answers(tmp_path):
    script = script_of(planned(source_with(tmp_path / "source")).node("cr-target"))
    with socket.create_server(("127.0.0.1", 0)) as listening:
        port = listening.getsockname()[1]
        answered = ran(script, tmp_path / "up", port)
    silent = ran(script, tmp_path / "down", port)

    assert (answered / "ready").exists() and not (answered / "failed").exists()
    assert (silent / "failed").exists() and not (silent / "ready").exists()
    assert "10.30.128.59:443 did not answer" in (silent / "failed").read_text()


def answers(tmp_path, said):
    (tmp_path / "said").write_text("".join(f"{one}\n" for one in said))
    probe = tmp_path / "probe.sh"
    probe.write_text(f"answer=$(head -n 1 {tmp_path}/said); sed -i 1d {tmp_path}/said; [ \"$answer\" = 1 ]\n")
    return f"sh {probe}"


@pytest.mark.parametrize("said, mark", [
    ((1, 0, 1, 1, 1), "ready"),
    ((1, 0, 1, 0, 1, 1), "failed"),
])
def test_the_site_is_ready_only_once_its_port_answers_steadily_so_a_restarting_container_is_waited_for(
        tmp_path, said, mark):
    script = script_of(planned(source_with(tmp_path / "source")).node("cr-target"))
    probe = stack_plan.answering("10.30.128.59", 443)
    moved = shortened(script.replace(probe, answers(tmp_path, said)), tmp_path, tries=len(said), steady=3)
    subprocess.run(["sh", "-c", moved], check=True, timeout=30)

    assert sorted(path.name for path in (tmp_path / "state").iterdir()) == [mark]


def test_the_site_is_ready_two_seconds_after_its_port_answers_since_its_start_unit_ends_before_cloud_final(
        tmp_path):
    script = script_of(planned(source_with(tmp_path / "source")).node("cr-target"))
    probe = stack_plan.answering("10.30.128.59", 443)
    said = (0, 1, 0, 1, 1)
    moved = script.replace(probe, answers(tmp_path, said)).replace(
        f"$(seq {stack_plan.SITE_WAIT})", f"$(seq {len(said)})").replace("sleep 1;", "sleep 0;").replace(
        stack_plan.STATE, str(tmp_path / "state"))
    subprocess.run(["sh", "-c", moved], check=True, timeout=30)

    assert sorted(path.name for path in (tmp_path / "state").iterdir()) == ["ready"]


def test_the_declaration_is_read_again_when_a_wargame_names_its_image(tmp_path):
    source = source_with(tmp_path)
    first = declaration.read(source=source)
    (source / "wargames/w9/wargame.yaml").write_text(yaml.safe_dump({"id": "w9", "target_image": IMAGE_ID,
                                                                     "port": 8080, "ids_rules": RULES + "\n"}))

    assert first.definitions["w9"].target.port == 443
    assert declaration.read(source=source).definitions["w9"].target.port == 8080


def test_the_common_range_adds_one_site_device_and_leaves_every_other_device_as_the_wargames_declare_it(
        old_path_source, tmp_path):
    together = declaration.read(source=source_with(tmp_path))
    alone = declaration.read()

    assert together.roles == {**alone.roles, "site": "site"}
    assert together.hosts == {**alone.hosts, "site": declaration.Host(node="cr-target")}


def test_the_vpn_profile_reaches_the_common_range_s_router_too(tmp_path):
    assert vpn.wargame_targets(source_with(tmp_path))["w9"] == ("121.134.88.42",)


def test_the_learner_map_names_the_site_device_by_the_site_when_the_wargame_names_no_app(tmp_path):
    declared = declaration.read(source=source_with(tmp_path))

    learner = topology.learner(declared, "w9", "", "w9.range.fsl.aps.or.kr")
    assert learner.hosts["site"] == ("w9.range.fsl.aps.or.kr",)
    assert learner.kinds["w9.range.fsl.aps.or.kr"] == "server"
    assert topology.learner(declared, "w1", "board", "w1.range.fsl.aps.or.kr").hosts.get("site") is None


def test_the_learner_map_draws_the_site_device_when_the_wargame_names_an_app_its_own_image_hides(tmp_path):
    declared = declaration.read(source=source_with(tmp_path))

    learner = topology.learner(declared, "w9", "shop", "w9.range.fsl.aps.or.kr")
    assert learner.hosts["site"] == ("w9.range.fsl.aps.or.kr",)
    assert learner.roles["site"] == "w9.range.fsl.aps.or.kr"


@pytest.fixture
def cloud(monkeypatch, tmp_path):
    fake = fakecloud.Cloud()
    fake.images.append({"id": IMAGE_ID, "name": "shop-v1", "status": "active", "min_disk": 20, "size": 3 << 30})
    server = fakecloud.serving(fake)
    runner = fakecloud.Runner()
    runner.answer(stack_plan.READY, "ready\n")
    runner.answer("reload-rules", '{"return":"OK"}')
    monkeypatch.setattr(openstack, "execute", runner)
    openstack.forget()
    fake.runner = runner
    fake.source = source_with(tmp_path)
    yield fake
    openstack.forget()
    server.shutdown()
    server.server_close()


def ranged(cloud, pool="w9=1"):
    here = f"http://127.0.0.1:{cloud.port}"
    spec = openstack.Cloud(keystone=here, neutron=here, nova=here, glance=here, heat=here, project="cr",
                           user="cr", ssh_user="ubuntu", ssh_key="/nonexistent")
    built = openstack.Build(source=str(cloud.source), flavor="dba.small", inside={"mgmt": fakecloud.MANAGEMENT_CIDR},
                            platform=fakecloud.PLATFORM, slots=1, pool=openstack._counts(pool))
    return openstack.OpenStack(declaration.read(source=cloud.source), spec, openstack.http_reader(spec, "secret"),
                               build=built)


def test_a_slot_of_the_wargame_boots_its_target_from_the_wargame_s_glance_image(cloud):
    slot = ranged(cloud)

    assert slot.ensure_slot().active
    [stack] = cloud.stacks
    assert "cr.wargame=w9" in stack["tags"]
    assert stack["parameters"]["image_target"] == IMAGE_ID
    assert stack["parameters"]["image_kali"] == "cr-kali-bake1"
    target = next(server for server in cloud.servers if server.get("metadata", {}).get("cr_node") == "cr-target")
    assert target["image"] == IMAGE_ID
    assert slot.plan_slot().stale == ()


def test_the_wargame_s_slot_does_not_need_the_baked_target_role_image(cloud):
    cloud.images = [image for image in cloud.images if image["name"] != "cr-target-bake1"]

    assert ranged(cloud).plan_slot().blocked == ()
    assert ranged(cloud, "w1=1").plan_slot().blocked != ()


def test_a_target_image_glance_does_not_hold_blocks_the_slot_naming_it(cloud):
    cloud.images = [image for image in cloud.images if image["id"] != IMAGE_ID]

    [reason] = ranged(cloud).plan_slot().blocked
    assert reason.startswith(f"w9's target image {IMAGE_ID} cannot be read from Glance") and "404" in reason
    assert cloud.stacks == []


def test_a_target_image_not_yet_active_blocks_the_slot(cloud):
    next(image for image in cloud.images if image["id"] == IMAGE_ID)["status"] = "queued"

    assert ranged(cloud).plan_slot().blocked == ("w9's target image shop-v1 is queued in Glance, not active",)


def test_a_target_image_whose_min_disk_exceeds_the_target_flavor_blocks_the_slot(cloud):
    next(image for image in cloud.images if image["id"] == IMAGE_ID)["min_disk"] = 40

    assert ranged(cloud).plan_slot().blocked == (
        "w9's target image shop-v1 needs a 40 GB disk (its min_disk) and the target flavor dba.small has 20 GB; "
        "build the image on a VM of that flavor or pick a larger one",)
    with pytest.raises(openstack.Drifted, match="min_disk"):
        ranged(cloud).ensure_slot()
    assert cloud.stacks == []


def test_a_target_flavor_nova_does_not_list_blocks_the_slot(cloud):
    cloud.flavors = []

    assert ranged(cloud).plan_slot().blocked == (
        "no flavor dba.small in Nova for the slot's target; name one in compute.flavors.target",)


def test_the_sensor_starts_on_the_wargame_s_own_rules(cloud):
    slot = ranged(cloud)
    slot.ensure_slot()

    assert slot.baseline_rules("sensor") == RULES
    slot.configure_slot()
    sent = [command for _, command in cloud.runner.ran if "local.rules" in command]
    assert sent, "configure writes the starting rules to the sensor's rule file"


def test_images_lists_the_active_images_by_name_for_the_staff_screen(cloud):
    cloud.images.append({"id": "img-new", "name": "shop-v2", "status": "queued", "min_disk": 20, "size": 1})

    found = ranged(cloud).images()
    names = [image.name for image in found]
    assert names == sorted(names) and "shop-v2" not in names
    assert {"cr-infra-bake1", "cr-kali-bake1", "cr-target-bake1", "cr-waf-bake1", "shop-v1"} <= set(names)
    assert [image for image in found if image.name == "shop-v1"] == [
        openstack.Image(id=IMAGE_ID, name="shop-v1", min_disk=20, size=3 << 30)]
