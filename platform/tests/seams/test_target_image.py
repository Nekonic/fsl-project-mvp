import pathlib
import shlex
import shutil
import socket
import subprocess

import pytest
import yaml

from cr.config import RANGE_TEMPLATE
from sandbox import declaration, edge, openstack, stack_plan, targets
from testing import fakecloud
from tests import examples
from tests.conftest import site_certificate

ROOT = pathlib.Path(__file__).resolve().parents[3]
COLLECTOR = "10.31.0.2"
IMAGE_ID = "5b1f0c6e-8f0a-4c1e-9d7a-3f2a1e0b9c11"
RULES = 'alert http any any -> any any (msg:"shop sqli"; content:"UNION"; sid:9100001; rev:1;)\n'


@pytest.fixture
def source(tmp_path):
    held = tmp_path / "source"
    (held / RANGE_TEMPLATE).parent.mkdir(parents=True)
    shutil.copy(ROOT / RANGE_TEMPLATE, held / RANGE_TEMPLATE)
    examples.with_target("w9", {"image": IMAGE_ID, "port": 443, "ids_rules": RULES})
    return held


def user_data(source, role):
    declared = declaration.read(source=source)
    plan = stack_plan.plan(declared.definitions["w9"], 2, declared.origins, declared.default_origin, COLLECTOR)
    return yaml.safe_load(next(node.user_data for node in plan.nodes if node.role == role))


def test_a_stored_wargame_that_names_its_image_has_a_range_on_its_own_port(source):
    examples.with_target("w8", {"name": "no image"})

    found = targets.definitions(source)

    assert list(found) == ["w1", "w2", "w9"]
    assert found["w9"].target == stack_plan.Target(image_id=IMAGE_ID, port=443, ids_rules=RULES)
    assert found["w9"].filling("waf").upstream == "10.30.128.59:443" != found["w1"].filling("waf").upstream
    env = dict(line.split("=", 1) for line in shlex.split(next(
        entry["content"] for entry in user_data(source, "target")["write_files"] if entry["path"] == stack_plan.SLOT_ENV)))
    assert (env["WARGAME"], env["SITE_PORT"], env["SITE_NAME"]) == ("w9", "443", "w9.range.fsl.aps.or.kr")

    examples.with_target("w9", {"image": IMAGE_ID})
    changed = declaration.read(source=source).definitions["w9"].target
    assert (changed.port, changed.ids_rules) == (80, ""), "a change on the staff page is read without a restart"


@pytest.mark.parametrize("port, said", [
    *((port, "is none of") for port in (22, 81, 65535)), *((port, "is no port number") for port in ("443", True, 443.0))])
def test_a_port_that_is_not_one_of_the_web_ports_is_refused(source, port, said):
    examples.with_target("w9", {"image": IMAGE_ID, "port": port})

    with pytest.raises(ValueError, match=said):
        targets.definitions(source)


@pytest.mark.parametrize("answers, mark", [((0, 1, 0, 1, 1), "ready"), ((1, 0, 1, 0, 1), "failed")])
def test_the_site_is_ready_once_its_port_answers_twice_running_so_a_restarting_container_is_waited_for(
        source, tmp_path, answers, mark):
    script = user_data(source, "target")["runcmd"][1][2]
    (tmp_path / "said").write_text("".join(f"{one}\n" for one in answers))
    (tmp_path / "probe").write_text(
        f"answer=$(head -n 1 {tmp_path}/said); sed -i 1d {tmp_path}/said; [ \"$answer\" = 1 ]\n")
    for old, new in ((stack_plan.answering("10.30.128.59", 443), f"sh {tmp_path}/probe"), ("sleep 1;", "sleep 0;"),
                     (stack_plan.clock_synced(COLLECTOR), "true"), (stack_plan.STATE, str(tmp_path / "state")),
                     (f"$(seq {stack_plan.SITE_WAIT})", f"$(seq {len(answers)})")):
        assert old in script
        script = script.replace(old, new)

    subprocess.run(["sh", "-c", script], check=True, timeout=30)

    assert [path.name for path in (tmp_path / "state").iterdir()] == [mark]


def test_the_probe_of_the_site_follows_whether_its_port_answers():
    def answered(port):
        return subprocess.run(["sh", "-c", stack_plan.answering("127.0.0.1", port)], timeout=30,
                              capture_output=True).returncode == 0

    with socket.create_server(("127.0.0.1", 0)) as listening:
        port = listening.getsockname()[1]
        assert answered(port)
    assert not answered(port)


@pytest.fixture
def cloud(monkeypatch, source, tmp_path):
    fake = fakecloud.Cloud()
    next(image for image in fake.images if image["id"] == IMAGE_ID).update(name="shop-v1", min_disk=20, size=3 << 30)
    fake.images.append({"id": "img-new", "name": "shop-v2", "status": "queued", "min_disk": 20, "size": 1})
    server = fakecloud.serving(fake)
    fake.runner = fakecloud.Runner()
    fake.runner.answer(stack_plan.READY, "ready\n")
    fake.runner.answer("reload-rules", '{"return":"OK"}')
    fake.runner.answer(edge.CERTIFICATE_TOOL, f"{site_certificate(tmp_path / 'tls').fingerprint}\n")
    monkeypatch.setattr(openstack, "execute", fake.runner)
    openstack.forget()
    here = f"http://127.0.0.1:{fake.port}"
    spec = openstack.Cloud(keystone=here, neutron=here, nova=here, glance=here, heat=here, project="cr",
                           user="cr", ssh_user="ubuntu", ssh_key="/nonexistent")
    fake.ranged = lambda slot=1, wargame="w9": openstack.OpenStack(
        declaration.read(source=source), spec, openstack.http_reader(spec, "secret"), wargame=wargame, slot=slot,
        build=openstack.Build(source=str(source), flavor="dba.small", inside={"mgmt": fakecloud.MANAGEMENT_CIDR},
                              platform=fakecloud.PLATFORM, slots=2, range_tls=str(tmp_path / "tls")))
    yield fake
    openstack.forget()
    server.shutdown()
    server.server_close()


def test_each_slot_boots_its_own_wargame_s_image_and_its_sensor_starts_on_that_wargame_s_rules(cloud):
    other, mine = cloud.ranged(1, "w1"), cloud.ranged(2)

    assert other.ensure_slot().active and mine.ensure_slot().active

    booted = {server["metadata"]["cr_wargame"]: server["image"] for server in cloud.servers
              if server.get("metadata", {}).get("cr_node") == "cr-target"}
    assert booted["w9"] == IMAGE_ID != booted["w1"]
    assert mine.plan_slot().stale == () and mine.baseline_rules("sensor") == RULES != other.baseline_rules("sensor")
    mine.configure_slot()
    assert [command for _, command in cloud.runner.ran if "local.rules" in command]


@pytest.mark.parametrize("change, said", [
    (lambda fake, image: fake.images.remove(image), f"w9's target image {IMAGE_ID} cannot be read from Glance"),
    (lambda fake, image: image.update(status="queued"), "shop-v1 is queued in Glance, not active"),
    (lambda fake, image: image.update(min_disk=40), "shop-v1 needs a 40 GB disk"),
    (lambda fake, image: fake.flavors.clear(), "no flavor dba.small in Nova for the slot's target")])
def test_a_slot_whose_target_cannot_boot_is_not_built_and_says_why(cloud, change, said):
    change(cloud, next(image for image in cloud.images if image["id"] == IMAGE_ID))

    [reason] = cloud.ranged().plan_slot().blocked

    assert said in reason
    with pytest.raises(openstack.Drifted):
        cloud.ranged().ensure_slot()
    assert cloud.stacks == []


def listed(cloud) -> list[str]:
    return [image.name for image in cloud.ranged().images()]


def test_staff_choose_among_the_active_images_newest_first(cloud):
    cloud.images += [
        {"id": "img-old", "name": "a-raw", "status": "active", "min_disk": None, "size": None, "created_at": "2026-11-01T00:00:00Z"},
        {"id": "img-last", "name": "win-ad-dc", "status": "active", "created_at": "2026-12-24T07:05:50Z"},
        {"id": "img-coming", "name": "shop-v3", "status": "queued", "created_at": "2026-12-24T08:00:00Z"}]

    found = cloud.ranged().images()

    assert [image.name for image in found][:2] == ["win-ad-dc", "a-raw"]
    assert not {"shop-v2", "shop-v3"} & {image.name for image in found}
    assert [image for image in found if image.name in ("a-raw", "shop-v1")] == [
        openstack.Image(id="img-old", name="a-raw", min_disk=0, size=0),
        openstack.Image(id=IMAGE_ID, name="shop-v1", min_disk=20, size=3 << 30)]


@pytest.mark.parametrize("name", ["cr-infra-bake18", "cr-target-bake2", "waf-20261101-101500"])
def test_a_role_s_image_now_or_earlier_is_no_target_to_choose(cloud, name):
    cloud.images += [{"id": f"img-{one}", "name": one, "status": "active"} for one in (name, "waf-bypass-20261224-101500")]
    build = openstack.Build(images={"waf": "waf-20261224-155839"})
    ranged = cloud.ranged()
    ranged.build = build

    assert (name in [image.name for image in ranged.images()], "waf-bypass-20261224-101500" in [
        image.name for image in ranged.images()]) == (False, True)


def test_an_image_another_one_was_made_from_and_one_of_another_project_are_no_target_to_choose(cloud):
    cloud.images += [
        {"id": "img-base", "name": "ubuntu-22.04", "status": "active"},
        {"id": "img-made", "name": "w9-20261224-155839", "status": "active", "base_image_ref": "img-base"},
        {"id": "img-public", "name": "cirros-0.6.3", "status": "active", "owner": "admin"}]

    assert {"ubuntu-22.04", "w9-20261224-155839", "cirros-0.6.3"} & set(listed(cloud)) == {"w9-20261224-155839"}
