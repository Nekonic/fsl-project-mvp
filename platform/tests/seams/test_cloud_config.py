import copy
import dataclasses

import pytest
import yaml

from sandbox import cloud_config as cloud
from sandbox import openstack

DOCUMENT = yaml.safe_load(cloud.EXAMPLE.read_text())
ENTRY = {
    "auth": {"auth_url": "http://10.10.10.10:5000/v3/", "username": "fsl-range", "password": "secret",
             "project_name": "fsl-range", "user_domain_name": "Default", "project_domain_name": "Default"},
    "region_name": "RegionOne",
}


@pytest.fixture
def clouds(tmp_path):
    path = tmp_path / "clouds.yaml"
    path.write_text(yaml.safe_dump({"clouds": {"kolla-admin": {"auth": {"password": "admin-secret"}}, "fsl-range": ENTRY}}))
    return path


def changed(**edits):
    document = copy.deepcopy(DOCUMENT)
    for dotted, value in edits.items():
        section, _, key = dotted.partition("__")
        held = document[section] if key else document
        if value is None:
            held.pop(key or section, None)
        else:
            held[key or section] = value
    return document


def test_the_identity_comes_from_the_clouds_yaml_entry_and_never_shows_its_password(clouds):
    signed_in = cloud.signed_in("fsl-range", clouds)

    assert (signed_in.keystone, signed_in.user_domain, signed_in.interface) == (
        "http://10.10.10.10:5000", "Default", "public")
    assert signed_in.cli_environment() == {"OS_CLOUD": "fsl-range", "OS_CLIENT_CONFIG_FILE": str(clouds)}
    assert "secret" not in repr(signed_in), "an Identity printed in a traceback would show the password"
    for name, path in (("missing", clouds), ("fsl-range", clouds.with_name("absent.yaml"))):
        with pytest.raises(cloud.Invalid, match=f"has no entry {name}, so nothing was changed"):
            cloud.signed_in(name, path)


@pytest.mark.parametrize("key, given, said", [
    ("identity", {"password": "hunter2"}, "identity: not a section this file has"),
    ("network__mgmt", "172.17.5.0/24", "overlaps docker's default address pool 172.17.0.0/16"),
    ("network__mgmt", "192.168.50.0/24", "overlaps docker's default address pool 192.168.0.0/16"),
    ("network__mgmt", "172.31.0.0/24", "overlaps the compose network mgmt 172.31.0.0/24"),
    ("compute__flavors", {"kali": "m1.large", "edge": "m1.medium"}, "compute.flavors: names edge"),
    ("compute__images", {"platform": "ubuntu-24.04"}, "compute.images: names platform"),
    ("compute__max_ranges", -1, "compute.max_ranges: must be a whole number"),
    *(("platform__public_url", given, "public http:// or https:// address")
      for given in ("range.example.org", "https://range.example.org/console", "ftp://range.example.org")),
    *(("platform__site_domain", given, "platform.site_domain: must be a domain name")
      for given in ("range", "https://range.example.org", "*.range.example.org", "192.0.2.10", "range.example.org.", 7)),
    *(("platform__bot_runs", given, "platform.bot_runs") for given in (0, "5", True, 9)),
    *(("platform__trusted_proxies", given, "platform.trusted_proxies")
      for given in ("192.0.2.10", ["not-an-address"], ["192.0.2.1/24"], ["2001:db8::1"])),
])
def test_a_setting_that_cannot_work_stops_bin_cloud_before_anything_runs(key, given, said):
    with pytest.raises(cloud.Invalid) as refused:
        cloud.parse(changed(**{key: given}))

    assert said in str(refused.value) and "hunter2" not in str(refused.value)


def test_a_cloud_yaml_an_older_version_wrote_still_parses_with_the_defaults():
    older = changed(backups=None, platform__public_url=None, platform__bot_runs=None,
                    platform__trusted_proxies=None, compute__max_ranges=None, compute__slots=8, compute__pool={"w1": 2},
                    compute__target_tag="cf8d735e", compute__images={"kali": "cr-kali-bake11", "target": "cr-target-bake6"},
                    compute__flavors={"platform": "m1.large", "range": "dba.range"}, network__estate="10.30.0.0/16",
                    network__address="203.0.113.7", platform__ref="dev", keys={"key_name": "mine"})

    found = cloud.parse(older)

    assert (found.backups_keep, found.public_url, found.trusted_proxies, found.bot_runs, found.max_ranges) == (
        1, "", (), cloud.BOT_RUNS, 0)
    assert found.flavors == {role: "dba.small" for role in cloud.ROLES}
    assert found.images == {"kali": "cr-kali-bake11", "waf": "cr-waf-bake1", "infra": "cr-infra-bake1"}
    assert set(found.retired) == {
        "network.estate", "network.address", "compute.slots", "compute.pool", "compute.target_tag", "platform.ref",
        "compute.flavors.platform", "compute.flavors.range", "compute.images.target", "keys"}
    assert cloud.parse(DOCUMENT).retired == ()


def test_every_setting_reaches_the_platform(clouds):
    found = dataclasses.replace(cloud.parse(changed(
        platform__public_url="https://range.example.org/", platform__bot_runs=8, platform__site_domain="range.example.org",
        platform__trusted_proxies=["192.0.2.10", "198.51.100.0/24"], compute__max_ranges=3)),
        signed_in=cloud.signed_in("fsl-range", clouds))

    composed = found.compose_settings("10.20.0.9", "1" * 40)
    carried = found.platform_settings("srv-1", "p-1", "203.0.113.7")

    assert composed == {
        "CR_PUBLISH": "10.20.0.9", "CR_SYSLOG_PUBLISH": "0.0.0.0", "CR_PUBLIC_URL": "https://range.example.org",
        "CR_TRUSTED_PROXIES": "192.0.2.10/32,198.51.100.0/24", "CR_BOT_RUNS_MAX": "8", "CR_IMAGE_TAG": "1" * 40}
    assert (carried["CR_SITE_DOMAIN"], carried["CR_OPENSTACK_MAX_RANGES"]) == ("range.example.org", "3")
    assert openstack.pairs(carried["CR_OPENSTACK_SUBNETS"]) == {"mgmt": "10.31.0.0/24"}
    assert openstack.pairs(carried["CR_OPENSTACK_IMAGES"]) == {role: f"cr-{role}-bake1" for role in cloud.IMAGE_ROLES}
    assert openstack.pairs(carried["CR_OPENSTACK_FLAVORS"]) == {role: "dba.small" for role in cloud.ROLES}
