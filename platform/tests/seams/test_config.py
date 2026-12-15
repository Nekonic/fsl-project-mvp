import dataclasses
from pathlib import Path

import pytest

from cr import config, errors
from cr.config import RANGE_TEMPLATE
from sandbox.crs import WafRefused
from sandbox.runner import Drifted, RangeUnavailable
from sandbox.suricata import RuleApplyError, RulesUnreadable, RuleSyntax
from telemetry.elastic import ElasticUnavailable

ROOT = Path(__file__).resolve().parents[3]


def frozen_configs():
    return [value for value in vars(config).values()
            if isinstance(value, type) and dataclasses.is_dataclass(value) and value.__module__ == config.__name__]


@pytest.mark.parametrize("kind", frozen_configs(), ids=lambda kind: kind.__name__)
def test_every_seam_config_is_a_frozen_dataclass(kind):
    assert kind.__dataclass_params__.frozen


def test_the_config_is_built_from_the_common_range_and_the_environment():
    built = config.build({"ELASTIC_URL": "http://es.test:9200", "KIBANA_URL": "http://kb.test/kibana",
                          "CR_JUMP_PORT": "2200", "CR_SITE_DOMAIN": "range.example.org."}, ROOT)

    assert built.elastic.url == "http://es.test:9200" and built.elastic.index_of(3) == "logs-3-*"
    assert built.kibana.url == "http://kb.test/kibana" and Path(built.kibana.objects).is_file()
    assert built.jump.port == 2200
    assert (built.box.attacker, built.box.proxy, built.box.way_in) == ("cr-kali", "cr-kali", "cr-edge")
    assert built.box.default_origin == "ru"
    assert built.range.openstack.site_domain == "range.example.org" and config.build({}, ROOT).range.openstack.site_domain == (
        "range.fsl.aps.or.kr")
    assert config.site_name("board", "range.example.org") == "board.range.example.org"
    assert built.box.tool_image == "cr-kali"
    assert "/etc/nginx/modsecurity/crs/crs-setup.conf" in built.waf.files and built.waf.pid == "/run/nginx.pid"
    assert Path(built.range.declaration).is_file()


def test_the_slot_build_directory_is_read_from_its_own_name_and_from_the_name_a_running_vm_s_env_still_holds():
    assert config.build({"CR_SLOT_BUILD_DIR": "/data/slot-builds"}, ROOT).slot_builds.directory == "/data/slot-builds"
    assert config.build({"CR_REFILL_DIR": "/data/refill"}, ROOT).slot_builds.directory == "/data/refill"
    assert config.build({"CR_SLOT_BUILD_DIR": "/data/slot-builds", "CR_REFILL_DIR": "/data/refill"},
                        ROOT).slot_builds.directory == "/data/slot-builds"
    assert config.build({}, ROOT).slot_builds.directory.endswith("platform/slot-builds")


def test_a_check_s_range_is_its_own_but_serves_the_wargame_s_own_site_name():
    held = config.check_range("w3", 2)

    assert held not in ("w3",) and config.site_wargame(held) == "w3" and config.site_wargame("w3") == "w3"
    assert config.site_name(held, "range.example.org") == "w3.range.example.org"


def test_the_config_is_read_once_and_again_only_when_the_common_range_or_the_environment_changes(
        tmp_path, settings, monkeypatch):
    source = tmp_path / "source"
    topology = source / RANGE_TEMPLATE
    topology.parent.mkdir(parents=True)
    topology.write_text((ROOT / RANGE_TEMPLATE).read_text())
    settings.CR_SOURCE = str(source)
    built = []
    real = config.build
    monkeypatch.setattr(config, "build", lambda *given, **named: built.append(1) or real(*given, **named))

    first, second = config.configured(), config.configured()
    topology.write_text(topology.read_text() + "\n")
    third = config.configured()
    monkeypatch.setenv("ELASTIC_URL", "http://es.changed:9200")
    fourth = config.configured()

    assert first is second and third is not second and len(built) == 3
    assert fourth.elastic.url == "http://es.changed:9200"


def test_a_password_never_shows_in_a_repr():
    assert "hunter2" not in repr(config.OpenStackConfig(password="hunter2"))


def test_every_error_kind_has_a_status_and_its_own_code_among_its_codes():
    for kind in errors.KINDS:
        assert kind.code in kind.codes and 400 <= kind.status < 600
    assert len({kind.status for kind in errors.KINDS}) == len(errors.KINDS)


@pytest.mark.parametrize("raised, kind, code", [
    (RangeUnavailable("x"), errors.Unavailable, "range_unavailable"),
    (Drifted("x"), errors.Unavailable, "range_drifted"),
    (ElasticUnavailable("x"), errors.Unavailable, "elastic_unavailable"),
    (RulesUnreadable("x"), errors.Unavailable, "sensor_unavailable"),
    (RuleApplyError("x"), errors.EngineRefused, "apply_refused"),
    (RuleSyntax("x"), errors.EngineRefused, "suricata_syntax"),
    (WafRefused("x"), errors.EngineRefused, "crs_refused"),
])
def test_seam_errors_are_domain_errors_with_a_known_code(raised, kind, code):
    assert isinstance(raised, kind) and raised.code == code and code in errors.CODES


def test_the_error_shape_is_a_list_of_paths_and_codes():
    refused = errors.Conflict("stale", code="stale_version", params={"current_version": 4})

    assert refused.status == 409
    assert refused.shown() == {"errors": [{"path": "", "code": "stale_version", "params": {"current_version": 4}}]}
    assert refused.params == {"current_version": 4}

    invalid = errors.Invalid(errors=(errors.FieldError(path="steps[3].check.params.case", code="invalid"),
                                     errors.FieldError(path="text", code="suricata_syntax", line=2)))
    assert invalid.shown()["errors"][1] == {"path": "text", "code": "suricata_syntax", "line": 2}
