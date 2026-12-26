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
        with pytest.raises(cloud.Invalid, match=f"has no entry {name}, so nothing was changed; run bin/cloud init"):
            cloud.signed_in(name, path)


def test_the_entry_is_merged_into_clouds_yaml_without_touching_the_others_and_kept_private(clouds):
    renewed = {**ENTRY, "region_name": "RegionTwo"}

    cloud.write_clouds(clouds, "fsl-range", renewed)

    assert yaml.safe_load(clouds.read_text())["clouds"] == {
        "kolla-admin": {"auth": {"password": "admin-secret"}}, "fsl-range": renewed}
    assert clouds.stat().st_mode & 0o777 == 0o600


def test_init_finds_the_one_external_network_or_stops_with_the_list():
    provider, public = {"name": "provider", "external": True}, {"name": "public", "external": True}
    demo = {"name": "demo-net", "external": False}

    assert cloud.external_network([demo, provider]) == "provider"
    assert cloud.external_network([provider, public], "public") == "public", "one cloud.yaml already names is kept"
    for networks, said in (([demo], "no external network .*: demo-net"),
                           ([provider, public], "more than one external network .*: provider, public")):
        with pytest.raises(cloud.Invalid, match=said):
            cloud.external_network(networks)


FLAVORS = [{"name": "m1.small", "ram": 2048, "vcpus": 1, "disk": 20}, {"name": "m1.xlarge", "ram": 16384, "vcpus": 8, "disk": 160},
           {"name": "m1.large", "ram": 8192, "vcpus": 4, "disk": 80}, {"name": "dba.platform", "ram": 8192, "vcpus": 2, "disk": 40}]


def test_init_takes_the_smallest_flavor_that_fits_and_counts_the_ranges_the_quota_holds():
    assert [cloud.fitting_flavor(FLAVORS, "platform", kept)["name"] for kept in ("", "m1.large", "m1.small")] == [
        "dba.platform", "m1.large", "dba.platform"]
    with pytest.raises(cloud.Invalid, match="no flavor fits the platform VM"):
        cloud.fitting_flavor(FLAVORS[:1], "platform")

    roles = {role: {"name": "dba.small", "ram": 2048, "vcpus": 1, "disk": 20} for role in cloud.ROLES}
    limits = {"instances": 17, "cores": 24, "ram": 57344, "floating_ips": 1}
    assert cloud.quota_shortfall(limits, FLAVORS[2], roles, 4) == []
    assert cloud.quota_shortfall(limits, FLAVORS[2], roles, 5) == [
        "instances: the quota is 17, the platform and 5 ranges of 4 VMs need 21"]
    assert cloud.ranges_in_quota(limits, FLAVORS[2], roles) == 4
    assert cloud.ranges_in_quota({"instances": -1}, FLAVORS[2], roles) is None


def test_init_sets_only_its_own_keys_in_cloud_yaml_and_keeps_the_comments():
    text = cloud.EXAMPLE.read_text().replace("cloud: fsl-range", "")

    written = cloud.with_settings(text, {("cloud",): "fsl-range", ("network", "external"): "public",
                                         ("compute", "flavors", "platform"): "m1.xlarge"})

    document = yaml.safe_load(written)
    assert document["cloud"] == "fsl-range" and document["network"]["external"] == "public"
    assert document["compute"]["flavors"] == {"platform": "m1.xlarge", **{role: "dba.small" for role in cloud.ROLES}}
    assert "public                      # the external network floating IPs come from" in written
    assert cloud.with_settings(written, {("network", "external"): "public"}) == written


@pytest.mark.parametrize("key, given, said", [
    ("identity", {"password": "hunter2"}, "identity: not a section this file has"),
    ("network__mgmt", "10.20.0.0/24", "overlaps mgmt 10.20.0.0/24"),
    ("network__mgmt", "172.17.5.0/24", "overlaps docker's default address pool 172.17.0.0/16"),
    ("network__platform", "192.168.50.0/24", "overlaps docker's default address pool 192.168.0.0/16"),
    ("network__mgmt", "172.31.0.0/24", "overlaps the compose network mgmt 172.31.0.0/24"),
    *(("network__allowed", given, "network.allowed")
      for given in ([], "0.0.0.0/0", ["203.0.113.1/24"], ["not-a-network"], ["::/0"])),
    ("compute__flavors", {"platform": "m1.large", "edge": "m1.medium"}, "compute.flavors: names edge"),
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
    older = changed(backups=None, network__allowed=None, platform__public_url=None, platform__bot_runs=None,
                    platform__trusted_proxies=None, compute__max_ranges=None, compute__slots=8, compute__pool={"w1": 2},
                    compute__target_tag="cf8d735e", compute__images={"kali": "cr-kali-bake11", "target": "cr-target-bake6"},
                    compute__flavors={"platform": "m1.large", "range": "dba.range"}, network__estate="10.30.0.0/16")

    found = cloud.parse(older)

    assert (found.backups_keep, found.public_url, found.trusted_proxies, found.bot_runs, found.max_ranges) == (
        1, "", (), cloud.BOT_RUNS, 0)
    assert list(found.allowed) == ["0.0.0.0/0"]
    assert found.flavors == {"platform": "m1.large", **{role: "dba.small" for role in cloud.ROLES}}
    assert found.images == {"kali": "cr-kali-bake11", "waf": "cr-waf-bake1", "infra": "cr-infra-bake1"}


def test_every_setting_reaches_the_platform_s_stack(clouds):
    found = dataclasses.replace(cloud.parse(changed(
        network__allowed=["203.0.113.0/24", "198.51.100.7/32"], platform__public_url="https://range.example.org/",
        platform__bot_runs=8, platform__site_domain="range.example.org",
        platform__trusted_proxies=["192.0.2.10", "198.51.100.0/24"], compute__max_ranges=3)),
        signed_in=cloud.signed_in("fsl-range", clouds))

    carried = found.heat_parameters()

    expected = {
        "allowed": "203.0.113.0/24,198.51.100.7/32", "public_url": "https://range.example.org", "bot_runs": "8",
        "site_domain": "range.example.org",
        "trusted_proxies": "192.0.2.10/32,198.51.100.0/24", "max_ranges": "3"}
    assert {name: carried[name] for name in expected} == expected
    assert openstack.pairs(carried["subnets"]) == {"mgmt": "10.31.0.0/24"}
    assert openstack.pairs(carried["images"]) == {role: f"cr-{role}-bake1" for role in cloud.IMAGE_ROLES}
    assert openstack.pairs(carried["flavors"]) == {role: "dba.small" for role in cloud.ROLES}
