import ipaddress
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "compose.yaml"
FILES = (COMPOSE, *sorted(ROOT.glob("wargames/*/compose.yaml")))
WORKFLOWS = ROOT / ".github/workflows"


def composed():
    return yaml.safe_load(COMPOSE.read_text())


def services():
    merged = {}
    for path in FILES:
        merged.update(yaml.safe_load(path.read_text()).get("services") or {})
    return merged


def networks_of(name):
    return set(services()[name]["networks"])


def test_ci_publishes_exactly_the_images_compose_builds():
    [job] = yaml.safe_load((WORKFLOWS / "images.yml").read_text())["jobs"].values()
    published = {(entry["name"], entry["context"]) for entry in job["strategy"]["matrix"]["include"]}
    built = set()
    for path in FILES:
        for service in yaml.safe_load(path.read_text())["services"].values():
            if "build" in service:
                build = service["build"]
                context = (path.parent / (build if isinstance(build, str) else build["context"])).resolve().relative_to(ROOT)
                name = re.fullmatch(r"ghcr\.io/nekonic/cr-([a-z0-9-]+):\$\{CR_IMAGE_TAG:-dev\}", service["image"])[1]
                built.add((name, str(context)))

    assert published == built


def test_no_image_or_ci_action_can_move_under_the_repository():
    built = {service["image"] for service in services().values() if "build" in service}
    images = {service["image"] for service in services().values()} - built
    actions = {step["uses"] for path in WORKFLOWS.glob("*.yml")
               for job in yaml.safe_load(path.read_text())["jobs"].values() for step in job["steps"] if "uses" in step}

    assert images and not [image for image in images if not re.search(r":\d|@sha256:", image)]
    assert actions and not [action for action in actions if not re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action)]


def test_only_the_platform_and_the_log_collector_answer_outside_the_host_and_only_when_the_deploy_says_so():
    outside = {(name, str(entry)) for name, service in services().items() for entry in service.get("ports", ())
               if not str(entry).startswith("127.0.0.1:")}

    assert {name for name, _ in outside} == {"platform", "collector"}
    assert not [entry for _, entry in outside if not re.match(r"\$\{CR_(SYSLOG_)?PUBLISH:-127\.0\.0\.1\}:", entry)]
    assert not [name for name, service in services().items() if "network_mode" in service]


def test_a_bot_reaches_the_platform_but_neither_its_store_nor_the_logs():
    assert networks_of("bots") & networks_of("platform")
    for closed in ("postgres", "elasticsearch", "kibana", "collector"):
        assert not networks_of("bots") & networks_of(closed), closed
    assert [name for name, service in services().items() if "store" in service.get("networks", ())] == [
        "postgres", "platform"]


def test_the_platform_s_default_gateway_is_the_one_its_login_limits_spare():
    joined, networks = services()["platform"]["networks"], composed()["networks"]
    priority = {name: (joined[name] or {}).get("gw_priority", 0) for name in joined
                if not (networks[name] or {}).get("internal")}
    mgmt = ipaddress.ip_network(networks["mgmt"]["ipam"]["config"][0]["subnet"])
    gateway = next(mgmt.hosts())

    assert [name for name in priority if priority[name] == max(priority.values())] == ["mgmt"], (
        "the host's own requests come from the default network's gateway")
    assert f"        {gateway} 1;" in (ROOT / "platform/nginx.conf").read_text()
    assert f'"{gateway}/32"' in (ROOT / "platform/users/blocks.py").read_text()


def test_the_store_lies_in_a_volume_no_checkout_holds():
    [(source, _)] = [entry.split(":") for entry in services()["postgres"]["volumes"]]
    assert source in composed()["volumes"]


def test_elasticsearch_leaves_the_geoip_database_the_deploy_put_there():
    assert services()["elasticsearch"]["environment"]["ingest.geoip.downloader.enabled"] == "false"


def test_no_service_holds_a_secret_in_its_environment_and_the_platform_alone_is_given_the_store_s_password():
    given = {f"{service}.{name}": value for service, settings in services().items()
             if settings["image"].startswith(("postgres", "docker.elastic.co", "ghcr.io/nekonic/cr-platform",
                                              "ghcr.io/nekonic/cr-bots"))
             for name, value in settings.get("environment", {}).items()}
    mounts = [str(mount) for settings in services().values() for mount in settings.get("volumes", ())]

    assert [name for name in given if re.search("PASSWORD|SECRET|TOKEN|DJANGO_DEBUG", name)] == [
        "postgres.POSTGRES_PASSWORD_FILE"]
    assert not [mount for mount in mounts if "docker.sock" in mount]
    assert [name for name, service in services().items() if "store_password" in service.get("secrets", ())] == [
        "postgres", "platform"]


@pytest.mark.parametrize("path", [
    *(secret["file"].removeprefix("./") for secret in composed()["secrets"].values()),
    "openstack.env", ".env", "backups/store-20261222T120000+0900.pgdump", "deploy/openstack/cloud.yaml"])
def test_a_file_that_holds_a_secret_is_never_offered_to_git(path):
    assert subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT).returncode == 0


def test_every_setting_the_deploy_writes_for_compose_is_one_compose_reads():
    template = yaml.safe_load((ROOT / "deploy/openstack/platform.yaml").read_text())
    user_data = template["resources"]["server"]["properties"]["user_data"]["str_replace"]["template"]
    [written] = [entry["content"] for entry in yaml.safe_load(user_data.replace("%mtu%", "1500"))["write_files"]
                 if entry["path"] == "/root/compose.env"]

    names = re.findall(r"^(CR_\w+)=", written, re.M)
    assert names and not [name for name in names if f"${{{name}:-" not in COMPOSE.read_text()]
