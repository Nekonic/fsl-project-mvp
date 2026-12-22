import dataclasses
from pathlib import Path

from cr import config

ROOT = Path(__file__).resolve().parents[3]


def test_the_config_takes_the_deployment_s_addresses_folders_and_credentials_from_the_environment(tmp_path):
    (tmp_path / "password").write_text("hunter2\n")

    built = config.build({"ELASTIC_URL": "http://es.test:9200", "KIBANA_URL": "http://kb.test/kibana",
                          "CR_JUMP_PORT": "2200", "CR_SITE_DOMAIN": "range.example.org.",
                          "CR_SLOT_BUILD_DIR": "/data/slot-builds",
                          "CR_OPENSTACK_KEYSTONE": "https://keystone.example:5000",
                          "CR_OPENSTACK_PASSWORD_FILE": str(tmp_path / "password")}, ROOT)

    assert (built.elastic.url, built.kibana.url) == ("http://es.test:9200", "http://kb.test/kibana")
    assert (built.jump.port, built.slot_builds.directory) == (2200, "/data/slot-builds")
    cloud = built.range.openstack
    assert (cloud.keystone, cloud.site_domain, cloud.password) == (
        "https://keystone.example:5000", "range.example.org", "hunter2")
    assert "hunter2" not in repr(built), "a config printed in a traceback would show the cloud's password"
    assert set(config.OPENSTACK_VARIABLES) <= {field.name for field in dataclasses.fields(config.OpenStackConfig)}


def test_the_config_names_the_common_range_s_own_devices_and_the_files_they_load():
    built = config.build({}, ROOT)

    assert (built.box.attacker, built.box.proxy, built.box.way_in) == ("cr-kali", "cr-kali", "cr-edge")
    assert built.box.default_origin == "ru" and built.elastic.index_of(3) == "logs-3-*"
    assert "/etc/nginx/modsecurity/crs/crs-setup.conf" in built.waf.files and built.waf.pid == "/run/nginx.pid"
    assert [(one.name, one.reload) for one in built.sensors] == [("cr-ids", ("suricatasc", "-c", "reload-rules"))]
    assert Path(built.range.declaration).is_file() and Path(built.kibana.objects).is_file()


def test_a_check_s_range_is_its_own_but_serves_the_wargame_s_own_site_name():
    held = config.check_range("w3", 2)

    assert held not in ("w3", config.check_range("w3", 3)) and config.site_wargame(held) == "w3"
    assert config.site_name(held, "range.example.org") == config.site_name("w3", "range.example.org") == (
        "w3.range.example.org")
