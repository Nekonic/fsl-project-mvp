from sandbox import crs, suricata
from telemetry.models import Event
from tests import rounds
from tests.training.defence.conftest import SEARCH_RULE
from training.defence import rules as service
from training.models import Mistake, Round, RuleTest

SETUP, EXCLUSIONS, AFTER, HTTP, BOARD, CORP = crs.WafConfig().files
CUSTOMER = "73.0.0.11"
ON = "SecRuleEngine On\n"


def asked(cyber_range, **files) -> str:
    gateway = cyber_range.gateway
    for path, text in files.items():
        gateway.files[path] = text
    gateway.asked = crs.loaded_sha(gateway.files)
    return gateway.asked


def answer(cyber_range) -> list[str]:
    sha, *lines = (cyber_range.gateway.reload_answer or "").splitlines()
    return lines


def test_a_blocking_reload_the_benign_requests_pass_is_permitted_and_its_version_carries_the_test(board_round,
                                                                                                  defender,
                                                                                                  cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    sha = asked(cyber_range, **{SETUP: ON})

    service.record_terminal_reload(board_round)

    assert answer(cyber_range) == ["pass"]
    assert sha not in cyber_range.gateway.passed and cyber_range.gateway.asked is None, (
        "a passed check lists nothing on the WAF, so the next reload of the same files is checked again")
    made = RuleTest.objects.get(round=board_round)
    assert made.result["passed"] is True and made.result["mistake"] is None
    cyber_range.gateway.edited(SETUP, ON, reloaded=True)
    service.record_terminal_reload(board_round)
    head = service.versions(board_round, "waf")[-1]
    assert (head.source, head.tested_id, head.same_as_tested) == ("terminal", made.pk, True), (
        "response O reads the version's rule test, so a terminal reload in blocking mode still proves a response")
    assert not Mistake.objects.filter(round=board_round).exists()


def test_a_blocking_reload_that_refuses_a_normal_request_is_refused_shows_it_and_counts_a_mistake(board_round,
                                                                                                  defender,
                                                                                                  cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {"probe-board-normal-search": "Inbound Anomaly Score Exceeded"}
    sha = asked(cyber_range, **{SETUP: ON})

    service.record_terminal_reload(board_round)

    assert answer(cyber_range) == ["fail", "request GET board.com /search/?q=hello", "mistakes 1 3"]
    assert sha not in cyber_range.gateway.passed
    [made] = Mistake.objects.filter(round=board_round)
    assert (made.kind, made.engine, made.sha) == ("benign_refused", "waf", RuleTest.objects.get().sha)


def test_a_reload_that_denies_a_normal_customer_s_address_is_refused_and_counts_a_mistake(board_round, defender,
                                                                                          cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    asked(cyber_range, **{HTTP: f"deny {CUSTOMER};\n"})

    service.record_terminal_reload(board_round)

    assert answer(cyber_range) == ["fail", f"denied {CUSTOMER}", "mistakes 1 3"]
    assert Mistake.objects.get(round=board_round).kind == "customer_denied"


def test_an_ai_defender_s_refused_reload_is_refused_the_same_and_counts_nothing(board_round, cyber_range):
    rounds.playing(board_round, "defence", bot_name="defender")
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {"probe-board-normal-search": "Inbound Anomaly Score Exceeded"}
    asked(cyber_range, **{SETUP: ON})

    service.record_terminal_reload(board_round)

    assert answer(cyber_range) == ["fail", "request GET board.com /search/?q=hello"]
    assert not Mistake.objects.filter(round=board_round).exists()


def test_a_limit_req_below_the_wargame_s_floor_is_refused_naming_the_floor_and_counts_nothing(board_round, defender,
                                                                                              cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    asked(cyber_range, **{HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=60r/m;\n",
                          BOARD: "limit_req zone=perip burst=10;\n"})

    service.record_terminal_reload(board_round)

    assert answer(cyber_range) == ["floor", "least 90 4", "limit perip 60 10"], (
        "user 2026-12-06: limit_req 제한을 미리 정해놔. 이거 이상으로 쓰지 말라고.")
    assert not RuleTest.objects.filter(round=board_round).exists()
    assert not Mistake.objects.filter(round=board_round).exists()


def test_a_limit_req_at_the_floor_goes_on_to_the_rule_test(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    asked(cyber_range, **{HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=90r/m;\n",
                          BOARD: "limit_req zone=perip burst=4 nodelay;\n"})

    service.record_terminal_reload(board_round)

    assert answer(cyber_range) == ["pass"]


def test_a_reload_the_terminal_gave_up_on_before_the_answer_counts_no_mistake(board_round, defender, cyber_range,
                                                                              monkeypatch):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {"probe-board-normal-search": "Inbound Anomaly Score Exceeded"}
    asked(cyber_range, **{SETUP: ON})
    tested = service.tested

    def timed_out(*given, **named):
        made = tested(*given, **named)
        cyber_range.gateway.asked = None
        return made

    monkeypatch.setattr(service, "tested", timed_out)

    service.record_terminal_reload(board_round)

    assert cyber_range.gateway.reload_answer is None
    assert not Mistake.objects.filter(round=board_round).exists(), (
        "a refusal for no answer is not counted, so a late verdict must not count either")


def test_no_reload_asked_runs_no_test(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)

    service.record_terminal_reload(board_round)

    assert not RuleTest.objects.filter(round=board_round).exists()
    assert cyber_range.gateway.reload_answer is None


def test_an_ids_reload_is_recorded_with_no_test_and_its_alerts_on_normal_requests_come_back_as_a_warning(
        board_round, defender, cyber_range):
    service.record_live_ids(board_round, service.SETUP)
    cyber_range.runner("sensor").edited(SEARCH_RULE, reloaded=True)
    node = cyber_range.node_runner("sensor")
    node.asked = suricata.loaded_sha(SEARCH_RULE)

    assert service.record_terminal_reload(board_round) is True

    head = service.versions(board_round, "ids")[-1]
    assert (head.source, head.files["local.rules"]) == ("terminal", SEARCH_RULE)
    assert node.answered.splitlines()[1:] == ["checked", "alerted GET board.com /search/?q=it's"], (
        "the terminal shows the path decoded, as the debrief does")
    assert node.asked is None
    assert not Mistake.objects.filter(round=board_round).exists(), (
        "user 2026-12-06: an IDS change counts no mistake")
    assert set(RuleTest.objects.get(round=board_round).result["failed_benign"]) == {
        "board-normal-search-with-apostrophe"}


def test_a_round_that_ended_answers_the_reload_but_counts_no_mistake(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {"probe-board-normal-search": "Inbound Anomaly Score Exceeded"}
    asked(cyber_range, **{SETUP: ON})
    Round.objects.filter(pk=board_round.pk).update(phase="ended")

    service.record_terminal_reload(board_round)

    assert answer(cyber_range) == ["fail", "request GET board.com /search/?q=hello"]
    assert not Mistake.objects.filter(round=board_round).exists()
    assert not Event.objects.filter(round_id=board_round.pk, kind="defence.mistake").exists()


def test_a_reload_of_files_that_passed_before_is_checked_again_and_its_version_carries_the_newer_check(
        board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    sha = asked(cyber_range, **{SETUP: ON})
    service.record_terminal_reload(board_round)
    first = RuleTest.objects.get(round=board_round)

    assert asked(cyber_range, **{SETUP: ON}) == sha
    service.record_terminal_reload(board_round)

    assert answer(cyber_range) == ["pass"]
    newer = RuleTest.objects.filter(round=board_round).exclude(pk=first.pk).get()
    cyber_range.gateway.edited(SETUP, ON, reloaded=True)
    service.record_terminal_reload(board_round)
    head = service.versions(board_round, "waf")[-1]
    assert head.tested_id == newer.pk, (
        "the newer check replayed the attacks sent since the first one, which response O reads")


def test_a_refused_normal_request_is_shown_with_its_path_decoded(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {"probe-board-normal-search-with-apostrophe": "Inbound Anomaly Score Exceeded"}
    asked(cyber_range, **{SETUP: ON})

    service.record_terminal_reload(board_round)

    assert answer(cyber_range)[:2] == ["fail", "request GET board.com /search/?q=it's"]
