from datetime import timedelta

import pytest
from django.utils import timezone

from sandbox import crs
from scoring.models import ObjectiveLoss
from telemetry.models import Event
from tests import rounds
from testing import factories
from tests.training.defence.conftest import SEARCH_RULE
from training.content import problems as content
from training.defence import rules as service
from training.defence import ruletest
from training.models import Mistake, Origin, Player, Round, RuleSet, RuleTest
from training.round import lifecycle, reloads

SETUP, EXCLUSIONS, AFTER, HTTP, SERVER = crs.WafConfig().files
CUSTOMER, OTHER_CUSTOMER = "73.0.0.11", "73.0.0.12"
ATTACKER = "5.188.10.10"
ON = "SecRuleEngine On\n"
DETECTION_ONLY = "SecRuleEngine DetectionOnly\n"
NORMAL_SEARCH = "probe-board-normal-search"


@pytest.fixture
def no_waf_log(monkeypatch):
    def refused(*given, **named):
        raise AssertionError("user-orders #210: WAF로그를 왜읽어? 읽으면 안돼")

    monkeypatch.setattr("telemetry.elastic.requests.post", refused)


def asked(cyber_range, **files) -> str:
    gateway = cyber_range.gateway
    for path, text in files.items():
        gateway.files[path] = text
    gateway.asked = crs.loaded_sha(gateway.files)
    return gateway.asked


def answer(cyber_range) -> list[str]:
    sha, *lines = (cyber_range.gateway.reload_answer or "").splitlines()
    return lines


def reloaded(found, cyber_range, path=SETUP, text=ON) -> RuleSet:
    cyber_range.gateway.edited(path, text, reloaded=True)
    service.record_terminal_reload(found)
    return service.versions(found, "waf")[-1]


def detection_only(found, cyber_range) -> RuleSet:
    cyber_range.gateway.edited(SETUP, DETECTION_ONLY, reloaded=False)
    service.record_live_waf(found, service.SETUP)
    return service.versions(found, "waf")[-1]


def kinds_of(found) -> list[tuple[str, ...]]:
    Round.objects.filter(pk=found.pk).update(phase="ended", ended=timezone.now())
    return [tuple(one["kinds"]) for one in service.state(Round.objects.get(pk=found.pk))["mistakes"]["made"]]


def rolled_back(found) -> list[dict]:
    return list(Event.objects.filter(round_id=found.pk, kind="rule.rolled_back").order_by("id")
                .values_list("body", flat=True))


def moved_back(found, minutes_by_version: dict[int, int]) -> Round:
    now = timezone.now()
    Round.objects.filter(pk=found.pk).update(started=now - timedelta(minutes=10))
    for version, minutes in minutes_by_version.items():
        RuleSet.objects.filter(round=found, engine="waf", version=version).update(
            applied_at=now - timedelta(minutes=minutes), reloaded=None)
        Mistake.objects.filter(round=found, engine="waf", version=version).update(at=now - timedelta(minutes=minutes))
    return Round.objects.select_related("allocation").get(pk=found.pk)


def test_a_blocking_reload_goes_live_with_nothing_asked_and_nothing_answered(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}

    head = reloaded(board_round, cyber_range)

    assert cyber_range.gateway.reload_answer is None, (
        "user 2026-12-06: 실전에서 뭐뭐때문에 안됐다는건 나중에 전화오고 로그로 그때 아는거지")
    assert head.source == "terminal"
    assert not Event.objects.filter(round_id=board_round.pk, kind="rule.tested").exists()


def test_a_reload_asked_for_with_no_low_limit_is_answered_pass_and_runs_no_test(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    asked(cyber_range, **{HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=90r/m;\n",
                          SERVER: "limit_req zone=perip burst=4 nodelay;\n"})

    service.record_terminal_reload(board_round)

    assert answer(cyber_range) == ["pass"]
    assert not RuleTest.objects.filter(round=board_round).exists()


def test_a_limit_req_below_the_wargame_s_floor_is_refused_naming_the_floor_and_counts_nothing(board_round, defender,
                                                                                              cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    asked(cyber_range, **{HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=60r/m;\n",
                          SERVER: "limit_req zone=perip burst=10;\n"})

    service.record_terminal_reload(board_round)

    assert answer(cyber_range) == ["floor", "least 90 4", "limit perip 60 10"], (
        "user 2026-12-06: limit_req 제한을 미리 정해놔. 이거 이상으로 쓰지 말라고.")
    assert not RuleTest.objects.filter(round=board_round).exists()
    assert not Mistake.objects.filter(round=board_round).exists()


def test_a_reload_asked_for_with_a_defence_file_over_the_cap_is_answered_too_large_naming_the_file(
        board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    asked(cyber_range, **{HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=90r/m;\n" + "#" * 200_000,
                          SERVER: "limit_req zone=perip burst=4 nodelay;\n"})

    service.record_terminal_reload(board_round)

    assert answer(cyber_range) == ["too_large", "most 200000", f"file {HTTP}"]


def test_a_terminal_version_is_replayed_behind_and_carries_its_test_for_the_response_mark(board_round, defender,
                                                                                         cyber_range):
    service.record_live_waf(board_round, service.SETUP)

    head = reloaded(board_round, cyber_range)

    head.refresh_from_db()
    made = RuleTest.objects.get(round=board_round)
    assert (head.tested_id, head.same_as_tested, made.result["passed"]) == (made.pk, True, True)
    [response] = service.applied(board_round)
    assert response.version == head.version, "response O still reads the version's replay test"


def test_a_detection_only_version_whose_deny_covers_a_customer_counts_one_mistake_at_its_took_effect_without_reading_the_waf_log(
        board_round, defender, cyber_range, no_waf_log):
    detection_only(board_round, cyber_range)

    head = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    [made] = Mistake.objects.filter(round=board_round)
    assert (made.kind, made.engine, made.version, made.sha, made.addresses, made.cases) == (
        "customer_denied", "waf", head.version, head.sha, [CUSTOMER], [])
    assert made.at == head.took_effect, "user-orders #210: 바로 차단 아니면 deny IP 기준이지"
    event = Event.objects.get(round_id=board_round.pk, kind="defence.mistake")
    assert (event.body["left"], event.body["version"], event.body["mistake"]) == (2, head.version, "customer_denied")


def test_a_blocking_version_whose_replay_refuses_a_benign_recording_counts_one_mistake(board_round, defender,
                                                                                      cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}

    head = reloaded(board_round, cyber_range)

    head.refresh_from_db()
    assert head.tested.result["failed_benign"] == ["board-normal-search"]
    [made] = Mistake.objects.filter(round=board_round)
    assert (made.kind, made.version, made.addresses, made.at) == ("replay_refused", head.version, [], head.took_effect)
    assert made.cases == [{"case": "board-normal-search", "request": "GET /search/?q=hello"}], (
        "user-orders #210: 바로 차단하는 모드에서는 목업 날린거에서 죽으면 바로 깎이고")
    assert service.applied(board_round) == [], "the version that refused a customer's request earns no response"


def test_a_detection_only_version_whose_replay_refuses_a_benign_recording_counts_nothing(board_round, defender,
                                                                                        cyber_range):
    detection_only(board_round, cyber_range)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}

    head = reloaded(board_round, cyber_range, AFTER, "# tuned\n")

    head.refresh_from_db()
    assert head.tested.result["failed_benign"] == ["board-normal-search"]
    assert not Mistake.objects.filter(round=board_round).exists(), "#143: DetectionOnly refuses nothing"


def test_a_version_found_by_both_checks_counts_one_mistake_holding_both_kinds(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    cyber_range.gateway.edited(HTTP, f"deny {CUSTOMER};\n", reloaded=False)

    head = reloaded(board_round, cyber_range)

    [made] = Mistake.objects.filter(round=board_round)
    assert (made.version, made.addresses, [one["case"] for one in made.cases]) == (
        head.version, [CUSTOMER], ["board-normal-search"])
    assert len(rolled_back(board_round)) == 1, "one mistake puts the previous version back once"
    assert Event.objects.filter(round_id=board_round.pk, kind="defence.mistake").count() == 1
    assert kinds_of(board_round) == [("customer_denied", "replay_refused")]


def test_a_limit_req_429_in_the_replay_counts_nothing(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.limited = (NORMAL_SEARCH,)

    head = reloaded(board_round, cyber_range, SERVER, "limit_req zone=perip burst=4 nodelay;\n")

    head.refresh_from_db()
    assert head.tested.result["failed_benign"] == []
    assert not Mistake.objects.filter(round=board_round).exists(), (
        "a limit_req below the floor never goes live, so a 429 or 503 counts nothing")


def test_the_starting_version_a_put_back_an_unchanged_reload_and_an_ai_defender_count_nothing(board_round, defender,
                                                                                              cyber_range):
    cyber_range.gateway.edited(HTTP, f"deny {CUSTOMER};\n", reloaded=False)
    service.record_live_waf(board_round, service.SETUP)
    service.record_terminal_reload(board_round)

    measured = reloaded(board_round, cyber_range, SERVER, "access_log off;\n")
    assert measured.source == "setup"
    assert Event.objects.filter(round_id=board_round.pk, kind="rule.refused").exists()

    cyber_range.gateway.edited(HTTP, f"deny {CUSTOMER};\n", reloaded=True)
    service.record_terminal_reload(board_round)
    assert [one.source for one in service.versions(board_round, "waf")] == ["setup"]

    Player.objects.filter(round=board_round, side="defence").update(client="bot", user=None, bot_name="defender")
    by_a_bot = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\ndeny {OTHER_CUSTOMER};\n")

    assert by_a_bot.source == "terminal"
    assert not Mistake.objects.filter(round=board_round).exists()
    assert rolled_back(board_round) == []


def test_a_round_whose_snapshot_has_no_benign_requests_counts_no_refused_request_as_a_mistake(board_round, defender,
                                                                                               cyber_range):
    snapshot = board_round.snapshot
    snapshot["round"]["benign_cases"] = []
    Round.objects.filter(pk=board_round.pk).update(snapshot=snapshot)
    found = Round.objects.get(pk=board_round.pk)
    service.record_live_waf(found, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}

    reloaded(found, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    assert not Mistake.objects.filter(round=board_round).exists(), (
        "user-orders #187: a wargame with no benign requests has no customers and so no mistakes")
    assert service.state(Round.objects.get(pk=board_round.pk))["mistakes"]["counted"] is False


def test_a_deny_of_a_crawler_or_of_the_attacker_counts_nothing(board_round, defender, cyber_range):
    Round.objects.filter(pk=board_round.pk).update(traffic={"crawler_addresses": [OTHER_CUSTOMER]})
    found = Round.objects.get(pk=board_round.pk)
    service.record_live_waf(found, service.SETUP)

    reloaded(found, cyber_range, HTTP, f"deny {OTHER_CUSTOMER};\ndeny {ATTACKER};\n")

    assert not Mistake.objects.filter(round=board_round).exists(), "2026-12-06: a crawler is not a customer"


def test_a_customer_denied_on_w2_counts_a_mistake(source, cyber_range, learner):
    problem = content.save_document(factories.round_problem(problem={"wargame": "w2"}))
    corp_round = rounds.opened(problem, opened_by=learner)
    rounds.playing(corp_round, "defence", user=learner)
    service.record_live_waf(corp_round, service.SETUP)

    head = reloaded(corp_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    assert [(made.version, made.addresses) for made in Mistake.objects.filter(round=corp_round)] == [
        (head.version, [CUSTOMER])], "user-orders #189: w2 has its seven benign requests, so customers visit it"
    assert service.state(Round.objects.get(pk=corp_round.pk))["mistakes"]["counted"] is True


def test_a_version_that_goes_back_to_earlier_files_counts_its_own_mistake(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    first = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    middle = reloaded(board_round, cyber_range, HTTP, "allow all;\n")
    back = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    assert (first.version, middle.version, back.version, first.sha) == (2, 3, 4, back.sha)
    assert [made.version for made in Mistake.objects.filter(round=board_round)] == [first.version, back.version], (
        "CLAUDE.md: one per version")


def test_the_third_mistake_ends_the_round_as_defender_failed_and_no_fourth_is_counted(as_defender, board_round,
                                                                                     defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    for n in range(4):
        reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n# {n}\n")
    assert Mistake.objects.filter(round=board_round).count() == 3

    lifecycle.end_if_due(Round.objects.select_related("allocation").get(pk=board_round.pk))

    ended = Round.objects.get(pk=board_round.pk)
    assert (ended.phase, ended.end_reason) == ("ended", "defender_failed")
    [lost] = ObjectiveLoss.objects.filter(round=board_round)
    assert (lost.key, lost.penalty) == ("board-auth-user-admin", True)
    shown = as_defender.get(f"/api/rounds/{board_round.pk}/score/").json()
    assert [(one["kinds"], one["addresses"], one["requests"]) for one in shown["mistakes"]] == [
        (["customer_denied"], [CUSTOMER], [])] * 3


def test_a_replay_finished_after_a_timed_end_still_ends_the_round_as_defender_failed_at_the_judge(
        board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    for n in range(2):
        reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n# {n}\n")
    held = ruletest.scratch_lock(board_round.allocation_id, "waf")
    held.acquire()
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    third = reloaded(board_round, cyber_range, HTTP, f"allow all;\n{'#' * 3}\n")
    held.release()
    assert RuleSet.objects.get(pk=third.pk).tested is None and Mistake.objects.filter(round=board_round).count() == 2
    found = moved_back(board_round, {2: 8, 3: 6, 4: 4})
    found.snapshot["round"]["time_limit_s"] = 9 * 60
    ends_at = found.started + timedelta(minutes=9)
    Round.objects.filter(pk=found.pk).update(snapshot=found.snapshot, ends_at=ends_at, phase="ended", ended=ends_at,
                                             end_reason="time_limit", ending_since=None)
    found = Round.objects.select_related("allocation").get(pk=found.pk)

    assert lifecycle.judge_late(found, ends_at + timedelta(hours=1)) is True

    ended = Round.objects.get(pk=board_round.pk)
    third_at = Mistake.objects.get(round=board_round, version=third.version).at
    assert third_at < ended.ends_at
    assert ended.end_reason == "defender_failed", f"the third mistake at {third_at} came before the limit {ends_at}"
    assert ObjectiveLoss.objects.get(round=board_round).penalty is True


def test_a_replay_meeting_a_busy_scratch_waits_and_still_counts(board_round, defender, cyber_range, monkeypatch):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    held = ruletest.scratch_lock(board_round.allocation_id, "waf")
    held.acquire()
    waited = []

    def the_other_test_finishes(allocation_id, engine):
        waited.append(Mistake.objects.filter(round=board_round).count())
        held.release()

    monkeypatch.setattr(ruletest, "wait_until_free", the_other_test_finishes)
    cyber_range.gateway.edited(SETUP, ON, reloaded=True)

    reloads.waf_reloaded(Round.objects.select_related("allocation").get(pk=board_round.pk))

    assert waited == [0], "Part 1 E3: a replay that drops on a busy scratch loses its mistake"
    assert [made.kind for made in Mistake.objects.filter(round=board_round)] == ["replay_refused"]


def test_a_version_whose_benign_replay_refuses_is_put_back_to_the_previous_version(board_round, defender, cyber_range):
    previous = detection_only(board_round, cyber_range)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}

    failed = reloaded(board_round, cyber_range, SETUP, ON)

    assert cyber_range.gateway.files == previous.files, "owner 2026-12-13: reload를 해서 실패하면 자동으로 이전 꺼로 백업"
    assert rolled_back(board_round) == [{"engine": "waf", "version": failed.version, "back_to": previous.version,
                                         "head": failed.version}]
    cyber_range.gateway.snapshot = dict(cyber_range.gateway.files)
    cyber_range.gateway.snapshot_at += 1
    service.record_terminal_reload(board_round)
    assert [one.version for one in service.versions(board_round, "waf")] == [previous.version, failed.version], (
        "the wrapper's snapshot of the put-back is the platform's write, never a defender version")
    assert Mistake.objects.filter(round=board_round).count() == 1


def test_a_version_whose_deny_covers_a_customer_is_put_back_to_the_previous_version(board_round, defender,
                                                                                   cyber_range):
    previous = detection_only(board_round, cyber_range)

    failed = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    assert cyber_range.gateway.files[HTTP] == previous.files[HTTP] == ""
    assert rolled_back(board_round) == [{"engine": "waf", "version": failed.version, "back_to": previous.version,
                                         "head": failed.version}]
    assert [one.version for one in service.versions(board_round, "waf")] == [previous.version, failed.version]


def test_no_version_is_put_back_when_another_was_reloaded_since(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    held = ruletest.scratch_lock(board_round.allocation_id, "waf")
    held.acquire()
    failed = reloaded(board_round, cyber_range, SETUP, ON)
    later = reloaded(board_round, cyber_range, SETUP, DETECTION_ONLY)
    held.release()

    service.replay_waf_versions(Round.objects.select_related("allocation").get(pk=board_round.pk), waiting=True)

    assert [made.version for made in Mistake.objects.filter(round=board_round)] == [failed.version], (
        "owner 2026-12-13: count the mistake and roll nothing back")
    assert rolled_back(board_round) == []
    assert cyber_range.gateway.files == later.files


def snapshot_of_the_put_back(cyber_range) -> None:
    cyber_range.gateway.snapshot = dict(cyber_range.gateway.files)
    cyber_range.gateway.snapshot_at += 1


def test_a_put_back_never_overwrites_a_newer_reload_whose_notice_is_still_on_its_way(board_round, defender,
                                                                                     cyber_range):
    detection_only(board_round, cyber_range)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    held = ruletest.scratch_lock(board_round.allocation_id, "waf")
    held.acquire()
    failed = reloaded(board_round, cyber_range, SETUP, ON)
    held.release()
    cyber_range.gateway.edited(SETUP, DETECTION_ONLY + "# tuned\n", reloaded=True)
    newer = dict(cyber_range.gateway.files)

    service.replay_waf_versions(Round.objects.select_related("allocation").get(pk=board_round.pk), waiting=True)
    service.record_terminal_reload(board_round)
    snapshot_of_the_put_back(cyber_range)
    service.record_terminal_reload(board_round)

    assert cyber_range.gateway.files == newer, (
        "owner 2026-12-13: if the defender reloaded another version since, roll nothing back")
    assert rolled_back(board_round) == []
    assert [(one.version, one.source) for one in service.versions(board_round, "waf")] == [
        (1, "setup"), (failed.version, "terminal"), (failed.version + 1, "terminal")], (
        "the newer reload is recorded once and nothing the platform wrote becomes a defender version")
    assert [made.version for made in Mistake.objects.filter(round=board_round)] == [failed.version]


def test_reloading_the_failed_files_again_after_the_put_back_is_put_back_again(board_round, defender, cyber_range):
    previous = detection_only(board_round, cyber_range)
    first = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    assert cyber_range.gateway.files[HTTP] == previous.files[HTTP]
    snapshot_of_the_put_back(cyber_range)
    service.record_terminal_reload(board_round)

    again = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    assert again.version == first.version + 1 and again.sha == first.sha, (
        "the reload changed the files the WAF ran after the put-back, so it is a version of its own")
    assert cyber_range.gateway.files[HTTP] == previous.files[HTTP]
    assert [made.version for made in Mistake.objects.filter(round=board_round).order_by("version")] == [
        first.version, again.version]
    assert rolled_back(board_round)[-1] == {"engine": "waf", "version": again.version, "back_to": previous.version,
                                            "head": again.version}


def test_a_version_put_back_before_its_own_replay_failed_does_not_stay_live(board_round, defender, cyber_range):
    first = detection_only(board_round, cyber_range)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    held = ruletest.scratch_lock(board_round.allocation_id, "waf")
    held.acquire()
    blocking = reloaded(board_round, cyber_range, SETUP, ON)
    denying = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    held.release()
    assert cyber_range.gateway.files == blocking.files

    service.replay_waf_versions(Round.objects.select_related("allocation").get(pk=board_round.pk), waiting=True)

    assert sorted(Mistake.objects.filter(round=board_round).values_list("version", flat=True)) == [
        blocking.version, denying.version]
    assert cyber_range.gateway.files == first.files
    assert rolled_back(board_round) == [
        {"engine": "waf", "version": denying.version, "back_to": blocking.version, "head": denying.version},
        {"engine": "waf", "version": blocking.version, "back_to": first.version, "head": denying.version}]


def test_a_reload_the_platform_refuses_after_a_put_back_writes_back_the_files_the_waf_ran(board_round, defender,
                                                                                         cyber_range):
    previous = detection_only(board_round, cyber_range)
    failed = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    snapshot_of_the_put_back(cyber_range)
    service.record_terminal_reload(board_round)

    cyber_range.gateway.edited(SERVER, "#" + "x" * (crs.MOST_BYTES + 1) + "\n", reloaded=True)
    service.record_terminal_reload(board_round)

    assert cyber_range.gateway.files == previous.files, (
        f"the platform wrote version {failed.version}'s files back, which it had put back for a customer deny")
    assert [one.version for one in service.versions(board_round, "waf")] == [previous.version, failed.version]


def test_a_put_back_version_s_spent_origins_stay_spent(board_round, defender, cyber_range, es):
    Origin.objects.create(round=board_round, origin_id="ru", ip=ATTACKER, label="Russia")
    Origin.objects.create(round=board_round, origin_id="br", ip="177.54.144.10", label="Brazil")
    previous = detection_only(board_round, cyber_range)
    cyber_range.gateway.edited(HTTP, f"deny {CUSTOMER};\ndeny {ATTACKER};\n", reloaded=True)

    reloads.waf_reloaded(Round.objects.select_related("allocation").get(pk=board_round.pk))

    failed = service.versions(board_round, "waf")[-1]
    spent = Origin.objects.get(round=board_round, ip=ATTACKER)
    assert cyber_range.gateway.files[HTTP] == previous.files[HTTP]
    assert (spent.spent_at, spent.spent_by) == (failed.took_effect, "deny"), (
        "owner 2026-12-13: Origins it spent at took_effect stay spent")
    assert Origin.objects.get(round=board_round, ip="177.54.144.10").spent_at is None


def test_the_end_reads_count_a_version_the_reload_never_checked_at_its_took_effect(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.edited(HTTP, f"deny {CUSTOMER};\n", reloaded=False)
    missed = service.record_live_waf(board_round, "terminal")
    assert not Mistake.objects.filter(round=board_round).exists()
    Round.objects.filter(pk=board_round.pk).update(phase="ended", ended=timezone.now(), ending_since=timezone.now())

    lifecycle.terminal_reloads(Round.objects.select_related("allocation").get(pk=board_round.pk))

    [made] = Mistake.objects.filter(round=board_round)
    assert (made.version, made.at, made.addresses) == (missed.version, missed.took_effect, [CUSTOMER]), (
        "Part 2 §4: a mistake found late still counts at took_effect")
    assert rolled_back(board_round) == [], "a round that ended has no WAF to put back"


def test_an_ids_reload_is_recorded_with_no_test_and_nothing_answered(board_round, defender, cyber_range):
    service.record_live_ids(board_round, service.SETUP)
    cyber_range.runner("sensor").edited(SEARCH_RULE, reloaded=True)

    assert service.record_terminal_reload(board_round) is True

    head = service.versions(board_round, "ids")[-1]
    assert (head.source, head.files["local.rules"]) == ("terminal", SEARCH_RULE)
    assert not RuleTest.objects.filter(round=board_round, engine="ids").exists(), "user 2026-12-06: 다 뺌"
    assert not Mistake.objects.filter(round=board_round).exists()


def test_no_reload_asked_runs_no_test(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)

    service.record_terminal_reload(board_round)

    assert not RuleTest.objects.filter(round=board_round).exists()
    assert cyber_range.gateway.reload_answer is None


def test_while_the_round_runs_the_defender_reads_only_how_many_chances_are_left(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    shown = service.state(Round.objects.get(pk=board_round.pk))["mistakes"]

    assert (shown["left"], shown["made"]) == (2, []), "user 2026-12-06: 전부 다 안보여주게 하자"


def ended_on_spent_origins(found, *spent_seconds_ago) -> Round:
    from training.models import CustomerRequest
    from training.traffic import customers

    now = timezone.now()
    for n, seconds in enumerate(spent_seconds_ago):
        Origin.objects.create(round=found, origin_id=f"ext-{n}", ip=f"5.188.10.{10 + n}", label=f"ext-{n}",
                              spent_at=now - timedelta(seconds=seconds), spent_by="deny")
    for n, case in enumerate(customers.benign_cases(found)):
        CustomerRequest.objects.create(round=found, marker=f"benign-{n}", action="benign", user="platform",
                                       origin="customers", source_ip=OTHER_CUSTOMER, method="GET", path="/",
                                       status=200, sent_at=found.started + timedelta(minutes=1), benign_case=case)
    lifecycle.end_if_due(Round.objects.select_related("allocation").get(pk=found.pk))
    return Round.objects.get(pk=found.pk)


def a_third_mistake_found_by_the_judge(found, cyber_range, third_minutes_ago, *spent_seconds_ago) -> Round:
    service.record_live_waf(found, service.SETUP)
    for n in range(2):
        reloaded(found, cyber_range, HTTP, f"deny {CUSTOMER};\n# {n}\n")
    held = ruletest.scratch_lock(found.allocation_id, "waf")
    held.acquire()
    try:
        cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
        reloaded(found, cyber_range, HTTP, "allow all;\n")
        ended = ended_on_spent_origins(moved_back(found, {2: 8, 3: 6, 4: third_minutes_ago}), *spent_seconds_ago)
    finally:
        held.release()
    assert (ended.end_reason, Mistake.objects.filter(round=found).count()) == ("origins_spent", 2)
    assert lifecycle.judge_late(Round.objects.select_related("allocation").get(pk=found.pk),
                                timezone.now() + timedelta(hours=1)) is True
    return Round.objects.get(pk=found.pk)


def test_a_third_mistake_before_the_last_origin_was_spent_found_by_the_judge_ends_the_round_as_defender_failed(
        board_round, defender, cyber_range, es):
    from training.round import debrief

    ended = a_third_mistake_found_by_the_judge(board_round, cyber_range, 1, 120, 3)

    [shown_end] = [row for row in debrief.event_rows(ended) if row["kind"] == "round.ended"]
    assert Mistake.objects.filter(round=board_round).count() == 3
    assert (ended.end_reason, shown_end["reason"]) == ("defender_failed", "defender_failed")
    assert ObjectiveLoss.objects.get(round=board_round).penalty is True


def test_a_third_mistake_after_the_last_origin_was_spent_leaves_the_round_ended_as_origins_spent(board_round, defender,
                                                                                               cyber_range, es):
    ended = a_third_mistake_found_by_the_judge(board_round, cyber_range, 0, 12)

    assert Mistake.objects.filter(round=board_round).count() == 3
    assert ended.end_reason == "origins_spent"
    assert not ObjectiveLoss.objects.filter(round=board_round).exists()


def test_the_judge_waits_for_a_busy_scratch_and_replays_every_terminal_version_before_it_judges(
        board_round, defender, cyber_range, monkeypatch):
    service.record_live_waf(board_round, service.SETUP)
    head = reloaded(board_round, cyber_range)
    RuleSet.objects.filter(pk=head.pk).update(tested=None, same_as_tested=False)
    Round.objects.filter(pk=board_round.pk).update(phase="ended", ended=timezone.now() - timedelta(hours=1),
                                                   ending_since=None, end_reason="time_limit")
    found = Round.objects.get(pk=board_round.pk)
    held = ruletest.scratch_lock(found.allocation_id, "waf")
    held.acquire()
    waited = []

    def the_other_replay_finishes(allocation_id, engine):
        waited.append((Round.objects.get(pk=found.pk).judged_at, RuleSet.objects.get(pk=head.pk).tested_id))
        held.release()

    monkeypatch.setattr(ruletest, "wait_until_free", the_other_replay_finishes)

    assert lifecycle.judge_late(found) is True
    assert waited == [(None, None)], "the judge dropped a replay that met a busy scratch"
    assert RuleSet.objects.get(pk=head.pk).tested is not None, "response O reads the replay; the judge waits for it"
