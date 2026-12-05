import pytest

from cr import errors
from training.defence import rules as service
from tests.training.defence.conftest import BASELINE, LOGIN_RULE, SEARCH_RULE

SETUP_FILE = "/etc/nginx/modsecurity/crs/crs-setup.conf"
EXCLUSIONS = "/etc/nginx/modsecurity/crs/rules/REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf"
HTTP = "/etc/nginx/defence/http.conf"
EXCLUDE_Q = ('SecRule REQUEST_FILENAME "@beginsWith /search/" '
             '"id:10001,phase:1,pass,nolog,ctl:ruleRemoveTargetById=942100;ARGS:q"\n')

BASE = "/api/rounds/{round}/defence/"


def url(found, tail):
    return BASE.format(round=found.pk) + tail


@pytest.mark.parametrize("method, tail", [("post", "ids/rules/apply/"), ("post", "ids/rules/check/"),
                                          ("get", "ids/disabled/"), ("post", "ids/disabled/"),
                                          ("delete", "ids/disabled/9000001/"), ("get", "ids/rules/"),
                                          ("post", "ids/rules/test/"), ("get", "waf/"), ("post", "waf/check/"),
                                          ("post", "waf/test/"), ("post", "waf/apply/"), ("get", "probes/")])
def test_the_rules_are_changed_in_the_terminal_not_through_the_api(as_defender, board_round, cyber_range, method,
                                                                     tail):
    answer = getattr(as_defender, method)(url(board_round, tail), {"text": SEARCH_RULE, "base_version": 0},
                                          format="json")

    assert answer.status_code == 404
    assert cyber_range.sensors["sensor"].rules == BASELINE


def test_a_posture_a_second_sensor_refuses_rolls_the_first_back_and_records_nothing(board_round, two_sensors):
    service.apply_ids(board_round, SEARCH_RULE, 0)
    two_sensors.sensors["sensor2"].reload_fails = True

    with pytest.raises(errors.EngineRefused) as refused:
        service.apply_ids(board_round, LOGIN_RULE, 1)

    assert refused.value.code == "apply_refused"
    assert [(sensor["name"], sensor["ok"]) for sensor in refused.value.params["sensors"]] == [
        ("cr-ids", False), ("cr-ids2", False)]
    assert two_sensors.sensors["sensor"].rules == SEARCH_RULE == two_sensors.sensors["sensor2"].rules
    assert [one.version for one in service.versions(board_round, "ids")] == [1]


def test_the_waf_files_are_written_reloaded_and_recorded_as_a_version_with_their_text_and_hash(as_defender,
                                                                                               board_round,
                                                                                               cyber_range):
    applied = service.apply_waf(board_round, {EXCLUSIONS: EXCLUDE_Q}, 0)

    assert applied.rule_set.version == 1
    assert cyber_range.gateway.files[EXCLUSIONS] == EXCLUDE_Q
    assert cyber_range.gateway.workers == 2
    stored = as_defender.get(url(board_round, "waf/versions/1/")).json()
    assert stored["source"] == "setup" and stored["sha"] == applied.rule_set.sha
    assert {one["path"]: one["text"] for one in stored["files"]}[EXCLUSIONS] == EXCLUDE_Q


def test_a_stale_waf_apply_is_refused(board_round, cyber_range):
    service.apply_waf(board_round, {EXCLUSIONS: EXCLUDE_Q}, 0)

    with pytest.raises(errors.Conflict) as refused:
        service.apply_waf(board_round, {EXCLUSIONS: ""}, 0)

    assert refused.value.errors[0].params == {"current_version": 1}
    assert cyber_range.gateway.files[EXCLUSIONS] == EXCLUDE_Q


def test_files_nginx_refuses_on_reload_are_rolled_back_and_refused_with_the_file_and_line(as_defender, board_round,
                                                                                        cyber_range):
    before = dict(cyber_range.gateway.files)
    cyber_range.gateway.reload_fails = 'unknown directive "denyy"'

    with pytest.raises(errors.EngineRefused) as refused:
        service.apply_waf(board_round, {HTTP: "denyy all;\n"}, 0)

    assert [one.shown() for one in refused.value.errors] == [{"path": HTTP, "code": "crs_refused", "line": 2,
                                                             "params": {"message": 'unknown directive "denyy"'}}]
    assert cyber_range.gateway.files == before
    assert as_defender.get(url(board_round, "waf/versions/")).json() == []


@pytest.mark.parametrize("files, path, named", [
    ({"/etc/nginx/nginx.conf": "events {}\n"}, "/etc/nginx/nginx.conf", "not one the defence edits"),
    ({HTTP: "access_log off;\n"}, HTTP, "access_log"),
    ({SETUP_FILE: "SecAuditEngine Off\n"}, SETUP_FILE, "SecAuditEngine"),
])
def test_a_file_the_defence_does_not_edit_or_the_platform_s_logging_never_reaches_the_waf(board_round, cyber_range,
                                                                                        files, path, named):
    before = dict(cyber_range.gateway.files)

    with pytest.raises(errors.EngineRefused) as refused:
        service.apply_waf(board_round, files, 0)

    assert [(one.path, one.code) for one in refused.value.errors] == [(path, "crs_refused")]
    assert named in refused.value.errors[0].params["message"]
    assert cyber_range.gateway.files == before


def test_the_rule_engine_may_be_turned_off(board_round, cyber_range):
    service.apply_waf(board_round, {SETUP_FILE: "SecRuleEngine Off\n"}, 0)

    assert cyber_range.gateway.files[SETUP_FILE] == "SecRuleEngine Off\n"
