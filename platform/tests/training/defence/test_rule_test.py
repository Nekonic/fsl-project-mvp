import json

from telemetry.models import Event
from testing.fakerange import BR_CUSTOMERS, US_CUSTOMERS
from tests import examples
from tests.training.defence.conftest import HTTP, LOGIN_RULE
from training.content import problems as content
from training.defence import rules
from training.models import RuleTest

LOGIN, SEARCH, NORMAL, SQLMAP = ("board-sqli-login-bypass", "board-sqli-search", "board-normal-post-list",
                                 "board-sqli-orderby-sqlmap")


def test_a_replayed_attack_survives_only_on_an_alert_that_names_what_it_expects(w1_round, cyber_range, settings):
    found_live = {"rule": "942100", "signature": "Detected via libinjection"}
    waf_alert = {"engine": "waf", **found_live}
    cyber_range.node_runner("sensor").fires = {LOGIN: {"1002": "SQL login bypass"}, NORMAL: {"1001": "not loaded"}}
    cyber_range.gateway.blocks = {f"probe-{SEARCH}": "Detected via libinjection"}
    cases = [{"case": case, "malicious": case != NORMAL, "tool_case": case == SQLMAP, "expect": expect,
              "marker": f"probe-{case}"}
             for case, expect in ((LOGIN, "SQL"), (SEARCH, "traversal"), (SQLMAP, "libinjection"), (NORMAL, None))]

    found = rules.check_alerts(w1_round.allocation, LOGIN_RULE, settings.CR_PROBES / "w1" / "v1", cases,
                               {SQLMAP: [found_live]})

    assert found == {
        LOGIN: {"survived": True, "alerts": [{"engine": "ids", "rule": "1002", "signature": "SQL login bypass"}]},
        SEARCH: {"survived": False, "alerts": [waf_alert]}, SQLMAP: {"survived": True, "alerts": [waf_alert]},
        NORMAL: {"survived": False, "alerts": []}}


def test_each_normal_request_is_replayed_from_the_address_of_a_customer_who_is_no_crawler(started, cyber_range):
    people = [*BR_CUSTOMERS, US_CUSTOMERS[0]]
    started.traffic = {"crawler_addresses": [US_CUSTOMERS[1]]}
    started.save(update_fields=["traffic"])
    cyber_range.gateway.edited(HTTP, "deny 203.0.113.9;\n", reloaded=True)

    rules.record_terminal_reload(started)

    assert cyber_range.gateway.asked_from == {
        f"probe-{name}": people[at % len(people)] for at, name in enumerate(examples.benign_names("w1"))}


def test_a_normal_request_is_replayed_from_the_browser_the_live_pass_sends_it_from_unless_it_names_its_own(
        started, cyber_range, settings):
    named, agents = "board-normal-search", content.customer_traffic()["agents"]
    recorded = settings.CR_PROBES / "w1" / "v1" / f"{named}.request.json"
    recorded.write_text(json.dumps({"method": "GET", "path": "/", "headers": {"user-agent": "Reader/1", "Accept": "text/html"}}))
    cyber_range.gateway.edited(HTTP, "deny 203.0.113.9;\n", reloaded=True)

    rules.record_terminal_reload(started)

    sent = {probe["marker"]: probe["headers"] for probe in cyber_range.gateway.probes}
    assert sent.pop(f"probe-{named}") == {"user-agent": "Reader/1", "Accept": "text/html"}
    assert sent == {f"probe-{name}": {"User-Agent": agents[at % len(agents)]}
                    for at, name in enumerate(examples.benign_names("w1")) if name != named}


def test_a_terminal_version_is_replayed_on_a_scratch_with_the_normal_requests_as_recorded_and_no_player_is_told(
        started, cyber_range, settings):
    gateway, unrecorded = cyber_range.gateway, "board-normal-login-jiwoo"
    (settings.CR_PROBES / "w1" / "v1" / f"{unrecorded}.request.json").unlink()
    gateway.edited(HTTP, "deny 203.0.113.9;\n", reloaded=True)
    before = len(gateway.sent)

    rules.record_terminal_reload(started)

    version = rules.versions(started, "waf")[-1]
    replayed = {probe["marker"]: probe for probe in gateway.probes}
    normal = {f"probe-{name}" for name in examples.benign_names("w1")}
    assert version.tested.files == version.files == gateway.files and version.tested.result["failed_benign"] == []
    assert set(replayed) == normal - {f"probe-{unrecorded}"}, "no attack request is sent, since nobody reads its answer"
    signed_in = replayed["probe-board-normal-login-minseo"]
    assert (signed_in["method"], signed_in["path"], signed_in["body"], signed_in["response"]) == (
        "POST", "/accounts/login/", "username=minseo", {"status": 200, "body": "ok"})
    assert not [one for one in gateway.sent[before:] if "nginx -s reload" in one.text]
    assert RuleTest.objects.filter(round=started).count() == 1
    assert not Event.objects.filter(round_id=started.pk, kind="rule.tested").exists()
