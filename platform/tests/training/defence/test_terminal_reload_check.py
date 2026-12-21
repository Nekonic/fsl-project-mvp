from dataclasses import replace
from datetime import timedelta

import pytest
from django.utils import timezone

from cr import errors
from domain.types import DetectionRecord, SentRequest
from sandbox import crs
from scoring.models import ObjectiveLoss
from telemetry.models import Event
from tests import rounds
from testing import factories
from tests.training.defence.conftest import SEARCH_RULE
from training.content import problems as content
from training.defence import rules as service
from training.defence import ruletest
from training.models import Allocation, Mistake, Origin, Player, Round, RuleSet, RuleTest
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


def test_a_blocking_reload_goes_live_with_nothing_asked_and_nothing_answered(w1_round, defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}

    head = reloaded(w1_round, cyber_range)

    assert cyber_range.gateway.reload_answer is None, (
        "user 2026-12-06: 실전에서 뭐뭐때문에 안됐다는건 나중에 전화오고 로그로 그때 아는거지")
    assert head.source == "terminal"
    assert not Event.objects.filter(round_id=w1_round.pk, kind="rule.tested").exists()


def test_a_reload_asked_for_with_no_low_limit_is_answered_pass_and_runs_no_test(w1_round, defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    asked(cyber_range, **{HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=90r/m;\n",
                          SERVER: "limit_req zone=perip burst=4 nodelay;\n"})

    service.record_terminal_reload(w1_round)

    assert answer(cyber_range) == ["pass"]
    assert not RuleTest.objects.filter(round=w1_round).exists()


def test_a_limit_req_below_the_wargame_s_floor_is_refused_naming_the_floor_and_counts_nothing(w1_round, defender,
                                                                                              cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    asked(cyber_range, **{HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=60r/m;\n",
                          SERVER: "limit_req zone=perip burst=10;\n"})

    service.record_terminal_reload(w1_round)

    assert answer(cyber_range) == ["floor", "least 90 4", "limit perip 60 10"], (
        "user 2026-12-06: limit_req 제한을 미리 정해놔. 이거 이상으로 쓰지 말라고.")
    assert not RuleTest.objects.filter(round=w1_round).exists()
    assert not Mistake.objects.filter(round=w1_round).exists()


def test_a_reload_asked_for_with_a_defence_file_over_the_cap_is_answered_too_large_naming_the_file(
        w1_round, defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    asked(cyber_range, **{HTTP: "limit_req_zone $binary_remote_addr zone=perip:10m rate=90r/m;\n" + "#" * 200_000,
                          SERVER: "limit_req zone=perip burst=4 nodelay;\n"})

    service.record_terminal_reload(w1_round)

    assert answer(cyber_range) == ["too_large", "most 200000", f"file {HTTP}"]


def test_a_terminal_version_is_replayed_behind_and_carries_its_test(w1_round, defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)

    head = reloaded(w1_round, cyber_range)

    head.refresh_from_db()
    made = RuleTest.objects.get(round=w1_round)
    assert (head.tested_id, head.same_as_tested, made.result["passed"]) == (made.pk, True, True)
    assert [one.version for one in service.deny_versions(w1_round)] == [head.version]


def test_a_detection_only_version_whose_deny_covers_a_customer_counts_one_mistake_at_its_took_effect_without_reading_the_waf_log(
        w1_round, defender, cyber_range, no_waf_log):
    detection_only(w1_round, cyber_range)

    head = reloaded(w1_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    [made] = Mistake.objects.filter(round=w1_round)
    assert (made.kind, made.engine, made.version, made.sha, made.addresses, made.cases) == (
        "customer_denied", "waf", head.version, head.sha, [CUSTOMER], [])
    assert made.at == head.took_effect, "user-orders #210: 바로 차단 아니면 deny IP 기준이지"
    event = Event.objects.get(round_id=w1_round.pk, kind="defence.mistake")
    assert (event.body["left"], event.body["version"], event.body["mistake"]) == (2, head.version, "customer_denied")


def test_a_blocking_version_whose_replay_refuses_a_benign_recording_counts_one_mistake(w1_round, defender,
                                                                                      cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}

    head = reloaded(w1_round, cyber_range)

    head.refresh_from_db()
    assert head.tested.result["failed_benign"] == ["board-normal-search"]
    [made] = Mistake.objects.filter(round=w1_round)
    assert (made.kind, made.version, made.addresses, made.at) == ("replay_refused", head.version, [], head.took_effect)
    assert made.cases == [{"case": "board-normal-search", "request": "GET /search/?q=hello"}], (
        "user-orders #210: 바로 차단하는 모드에서는 목업 날린거에서 죽으면 바로 깎이고")


def test_a_version_that_counted_a_mistake_still_earns_a_response_when_the_waf_refused_an_attack_live(
        w1_round, defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    head = reloaded(w1_round, cyber_range)
    assert Mistake.objects.filter(round=w1_round, version=head.version).exists()
    sent = head.took_effect + timedelta(seconds=2)
    answered = sent + timedelta(milliseconds=20)
    attack = replace(rounds.case("board-sqli-search", sent, malicious=True, source_ip=ATTACKER), sent=(
        SentRequest(key="edge-1", ip=ATTACKER, started=sent, ended=answered, marker="board-sqli-search", status=403,
                    waf_refusal=True),))
    refused = DetectionRecord("r1", answered, ATTACKER, "board-sqli-search", "waf", "949110",
                              "Inbound Anomaly Score Exceeded", blocked=True)
    ObjectiveLoss.objects.create(round=w1_round, key="board-auth-user-admin", achieved_at=sent + timedelta(seconds=30))

    [lost] = lifecycle.score_over(w1_round, [attack], [refused]).lost

    assert (lost.key, lost.responded, lost.responded_by["kind"], lost.response_seconds) == (
        "board-auth-user-admin", True, "waf_refused", 1), (
        "user-orders #242: 대응 is whether the WAF refused the attack before the data left; the mistake the version "
        "counted stays apart and does not take the response away")


def test_a_detection_only_version_whose_replay_refuses_a_benign_recording_counts_nothing(w1_round, defender,
                                                                                        cyber_range):
    detection_only(w1_round, cyber_range)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}

    head = reloaded(w1_round, cyber_range, AFTER, "# tuned\n")

    head.refresh_from_db()
    assert head.tested.result["failed_benign"] == ["board-normal-search"]
    assert not Mistake.objects.filter(round=w1_round).exists(), "#143: DetectionOnly refuses nothing"


def test_a_version_found_by_both_checks_counts_one_mistake_holding_both_kinds(w1_round, defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    cyber_range.gateway.edited(HTTP, f"deny {CUSTOMER};\n", reloaded=False)

    head = reloaded(w1_round, cyber_range)

    [made] = Mistake.objects.filter(round=w1_round)
    assert (made.version, made.addresses, [one["case"] for one in made.cases]) == (
        head.version, [CUSTOMER], ["board-normal-search"])
    assert len(rolled_back(w1_round)) == 1, "one mistake puts the previous version back once"
    assert Event.objects.filter(round_id=w1_round.pk, kind="defence.mistake").count() == 1
    assert kinds_of(w1_round) == [("customer_denied", "replay_refused")]


def test_a_limit_req_429_in_the_replay_counts_nothing(w1_round, defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    cyber_range.gateway.limited = (NORMAL_SEARCH,)

    head = reloaded(w1_round, cyber_range, SERVER, "limit_req zone=perip burst=4 nodelay;\n")

    head.refresh_from_db()
    assert head.tested.result["failed_benign"] == []
    assert not Mistake.objects.filter(round=w1_round).exists(), (
        "a limit_req below the floor never goes live, so a 429 or 503 counts nothing")


def test_the_starting_version_a_put_back_an_unchanged_reload_and_an_ai_defender_count_nothing(w1_round, defender,
                                                                                              cyber_range):
    cyber_range.gateway.edited(HTTP, f"deny {CUSTOMER};\n", reloaded=False)
    service.record_live_waf(w1_round, service.SETUP)
    service.record_terminal_reload(w1_round)

    measured = reloaded(w1_round, cyber_range, SERVER, "access_log off;\n")
    assert measured.source == "setup"
    assert Event.objects.filter(round_id=w1_round.pk, kind="rule.refused").exists()

    cyber_range.gateway.edited(HTTP, f"deny {CUSTOMER};\n", reloaded=True)
    service.record_terminal_reload(w1_round)
    assert [one.source for one in service.versions(w1_round, "waf")] == ["setup"]

    Player.objects.filter(round=w1_round, side="defence").update(client="bot", user=None, bot_name="defender")
    by_a_bot = reloaded(w1_round, cyber_range, HTTP, f"deny {CUSTOMER};\ndeny {OTHER_CUSTOMER};\n")

    assert by_a_bot.source == "terminal"
    assert not Mistake.objects.filter(round=w1_round).exists()
    assert rolled_back(w1_round) == []


def test_a_round_whose_snapshot_has_no_benign_requests_counts_no_refused_request_as_a_mistake(w1_round, defender,
                                                                                               cyber_range):
    snapshot = w1_round.snapshot
    snapshot["round"]["benign_cases"] = []
    Round.objects.filter(pk=w1_round.pk).update(snapshot=snapshot)
    found = Round.objects.get(pk=w1_round.pk)
    service.record_live_waf(found, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}

    reloaded(found, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    assert not Mistake.objects.filter(round=w1_round).exists(), (
        "user-orders #187: a wargame with no benign requests has no customers and so no mistakes")
    assert service.state(Round.objects.get(pk=w1_round.pk))["mistakes"]["counted"] is False


def test_a_deny_of_a_crawler_or_of_the_attacker_counts_nothing(w1_round, defender, cyber_range):
    Round.objects.filter(pk=w1_round.pk).update(traffic={"crawler_addresses": [OTHER_CUSTOMER]})
    found = Round.objects.get(pk=w1_round.pk)
    service.record_live_waf(found, service.SETUP)

    reloaded(found, cyber_range, HTTP, f"deny {OTHER_CUSTOMER};\ndeny {ATTACKER};\n")

    assert not Mistake.objects.filter(round=w1_round).exists(), "2026-12-06: a crawler is not a customer"


def test_a_customer_denied_on_w2_counts_a_mistake(source, cyber_range, learner):
    problem = content.save_document(factories.round_problem(problem={"wargame": "w2"}))
    w2_round = rounds.opened(problem, opened_by=learner)
    rounds.playing(w2_round, "defence", user=learner)
    service.record_live_waf(w2_round, service.SETUP)

    head = reloaded(w2_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    assert [(made.version, made.addresses) for made in Mistake.objects.filter(round=w2_round)] == [
        (head.version, [CUSTOMER])], "user-orders #189: w2 has its seven benign requests, so customers visit it"
    assert service.state(Round.objects.get(pk=w2_round.pk))["mistakes"]["counted"] is True


def test_a_version_that_goes_back_to_earlier_files_counts_its_own_mistake(w1_round, defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    first = reloaded(w1_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    middle = reloaded(w1_round, cyber_range, HTTP, "allow all;\n")
    back = reloaded(w1_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    assert (first.version, middle.version, back.version, first.sha) == (2, 3, 4, back.sha)
    assert [made.version for made in Mistake.objects.filter(round=w1_round)] == [first.version, back.version], (
        "DECISIONS Defence: a version counts one mistake at most")


def test_the_third_mistake_ends_the_round_as_defender_failed_and_no_fourth_is_counted(as_defender, w1_round,
                                                                                     defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    for n in range(4):
        reloaded(w1_round, cyber_range, HTTP, f"deny {CUSTOMER};\n# {n}\n")
    assert Mistake.objects.filter(round=w1_round).count() == 3

    lifecycle.end_if_due(Round.objects.select_related("allocation").get(pk=w1_round.pk))

    ended = Round.objects.get(pk=w1_round.pk)
    assert (ended.phase, ended.end_reason) == ("ended", "defender_failed")
    [lost] = ObjectiveLoss.objects.filter(round=w1_round)
    assert (lost.key, lost.penalty) == ("board-auth-user-admin", True)
    shown = as_defender.get(f"/api/rounds/{w1_round.pk}/score/").json()
    assert [(one["kinds"], one["addresses"], one["requests"]) for one in shown["mistakes"]] == [
        (["customer_denied"], [CUSTOMER], [])] * 3


def test_a_replay_finished_after_a_timed_end_still_ends_the_round_as_defender_failed_at_the_judge(
        w1_round, defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    for n in range(2):
        reloaded(w1_round, cyber_range, HTTP, f"deny {CUSTOMER};\n# {n}\n")
    held = ruletest.scratch_lock(w1_round.allocation_id, "waf")
    held.acquire()
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    third = reloaded(w1_round, cyber_range, HTTP, f"allow all;\n{'#' * 3}\n")
    held.release()
    assert RuleSet.objects.get(pk=third.pk).tested is None and Mistake.objects.filter(round=w1_round).count() == 2
    found = moved_back(w1_round, {2: 8, 3: 6, 4: 4})
    found.snapshot["round"]["time_limit_s"] = 9 * 60
    ends_at = found.started + timedelta(minutes=9)
    Round.objects.filter(pk=found.pk).update(snapshot=found.snapshot, ends_at=ends_at, phase="ended", ended=ends_at,
                                             end_reason="time_limit", ending_since=None)
    found = Round.objects.select_related("allocation").get(pk=found.pk)

    assert lifecycle.judge_late(found, ends_at + timedelta(hours=1)) is True

    ended = Round.objects.get(pk=w1_round.pk)
    third_at = Mistake.objects.get(round=w1_round, version=third.version).at
    assert third_at < ended.ends_at
    assert ended.end_reason == "defender_failed", f"the third mistake at {third_at} came before the limit {ends_at}"
    assert ObjectiveLoss.objects.get(round=w1_round).penalty is True


def test_a_replay_meeting_a_busy_scratch_waits_and_still_counts(w1_round, defender, cyber_range, monkeypatch):
    service.record_live_waf(w1_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    held = ruletest.scratch_lock(w1_round.allocation_id, "waf")
    held.acquire()
    waited = []

    def the_other_test_finishes(allocation_id, engine):
        waited.append(Mistake.objects.filter(round=w1_round).count())
        held.release()

    monkeypatch.setattr(ruletest, "wait_until_free", the_other_test_finishes)
    cyber_range.gateway.edited(SETUP, ON, reloaded=True)

    reloads.waf_reloaded(Round.objects.select_related("allocation").get(pk=w1_round.pk))

    assert waited == [0], "Part 1 E3: a replay that drops on a busy scratch loses its mistake"
    assert [made.kind for made in Mistake.objects.filter(round=w1_round)] == ["replay_refused"]


def test_a_version_whose_benign_replay_refuses_is_put_back_to_the_previous_version(w1_round, defender, cyber_range):
    previous = detection_only(w1_round, cyber_range)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}

    failed = reloaded(w1_round, cyber_range, SETUP, ON)

    assert cyber_range.gateway.files == previous.files, "owner 2026-12-13: reload를 해서 실패하면 자동으로 이전 꺼로 백업"
    assert rolled_back(w1_round) == [{"engine": "waf", "version": failed.version, "back_to": previous.version,
                                         "head": failed.version}]
    cyber_range.gateway.snapshot = dict(cyber_range.gateway.files)
    cyber_range.gateway.snapshot_at += 1
    service.record_terminal_reload(w1_round)
    assert [one.version for one in service.versions(w1_round, "waf")] == [previous.version, failed.version], (
        "the wrapper's snapshot of the put-back is the platform's write, never a defender version")
    assert Mistake.objects.filter(round=w1_round).count() == 1


def test_a_version_whose_deny_covers_a_customer_is_put_back_to_the_previous_version(w1_round, defender,
                                                                                   cyber_range):
    previous = detection_only(w1_round, cyber_range)

    failed = reloaded(w1_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    assert cyber_range.gateway.files[HTTP] == previous.files[HTTP] == ""
    assert rolled_back(w1_round) == [{"engine": "waf", "version": failed.version, "back_to": previous.version,
                                         "head": failed.version}]
    assert [one.version for one in service.versions(w1_round, "waf")] == [previous.version, failed.version]


def test_no_version_is_put_back_when_another_was_reloaded_since(w1_round, defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    held = ruletest.scratch_lock(w1_round.allocation_id, "waf")
    held.acquire()
    failed = reloaded(w1_round, cyber_range, SETUP, ON)
    later = reloaded(w1_round, cyber_range, SETUP, DETECTION_ONLY)
    held.release()

    service.replay_waf_versions(Round.objects.select_related("allocation").get(pk=w1_round.pk), waiting=True)

    assert [made.version for made in Mistake.objects.filter(round=w1_round)] == [failed.version], (
        "owner 2026-12-13: count the mistake and roll nothing back")
    assert rolled_back(w1_round) == []
    assert cyber_range.gateway.files == later.files


def snapshot_of_the_put_back(cyber_range) -> None:
    cyber_range.gateway.snapshot = dict(cyber_range.gateway.files)
    cyber_range.gateway.snapshot_at += 1


def test_a_put_back_never_overwrites_a_newer_reload_whose_notice_is_still_on_its_way(w1_round, defender,
                                                                                     cyber_range):
    detection_only(w1_round, cyber_range)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    held = ruletest.scratch_lock(w1_round.allocation_id, "waf")
    held.acquire()
    failed = reloaded(w1_round, cyber_range, SETUP, ON)
    held.release()
    cyber_range.gateway.edited(SETUP, DETECTION_ONLY + "# tuned\n", reloaded=True)
    newer = dict(cyber_range.gateway.files)

    service.replay_waf_versions(Round.objects.select_related("allocation").get(pk=w1_round.pk), waiting=True)
    service.record_terminal_reload(w1_round)
    snapshot_of_the_put_back(cyber_range)
    service.record_terminal_reload(w1_round)

    assert cyber_range.gateway.files == newer, (
        "owner 2026-12-13: if the defender reloaded another version since, roll nothing back")
    assert rolled_back(w1_round) == []
    assert [(one.version, one.source) for one in service.versions(w1_round, "waf")] == [
        (1, "setup"), (failed.version, "terminal"), (failed.version + 1, "terminal")], (
        "the newer reload is recorded once and nothing the platform wrote becomes a defender version")
    assert [made.version for made in Mistake.objects.filter(round=w1_round)] == [failed.version]


def test_reloading_the_failed_files_again_after_the_put_back_is_put_back_again(w1_round, defender, cyber_range):
    previous = detection_only(w1_round, cyber_range)
    first = reloaded(w1_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    assert cyber_range.gateway.files[HTTP] == previous.files[HTTP]
    snapshot_of_the_put_back(cyber_range)
    service.record_terminal_reload(w1_round)

    again = reloaded(w1_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    assert again.version == first.version + 1 and again.sha == first.sha, (
        "the reload changed the files the WAF ran after the put-back, so it is a version of its own")
    assert cyber_range.gateway.files[HTTP] == previous.files[HTTP]
    assert [made.version for made in Mistake.objects.filter(round=w1_round).order_by("version")] == [
        first.version, again.version]
    assert rolled_back(w1_round)[-1] == {"engine": "waf", "version": again.version, "back_to": previous.version,
                                            "head": again.version}


def test_a_version_put_back_before_its_own_replay_failed_does_not_stay_live(w1_round, defender, cyber_range):
    first = detection_only(w1_round, cyber_range)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    held = ruletest.scratch_lock(w1_round.allocation_id, "waf")
    held.acquire()
    blocking = reloaded(w1_round, cyber_range, SETUP, ON)
    denying = reloaded(w1_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    held.release()
    assert cyber_range.gateway.files == blocking.files

    service.replay_waf_versions(Round.objects.select_related("allocation").get(pk=w1_round.pk), waiting=True)

    assert sorted(Mistake.objects.filter(round=w1_round).values_list("version", flat=True)) == [
        blocking.version, denying.version]
    assert cyber_range.gateway.files == first.files
    assert rolled_back(w1_round) == [
        {"engine": "waf", "version": denying.version, "back_to": blocking.version, "head": denying.version},
        {"engine": "waf", "version": blocking.version, "back_to": first.version, "head": denying.version}]


def test_a_reload_the_platform_refuses_after_a_put_back_writes_back_the_files_the_waf_ran(w1_round, defender,
                                                                                         cyber_range):
    previous = detection_only(w1_round, cyber_range)
    failed = reloaded(w1_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    snapshot_of_the_put_back(cyber_range)
    service.record_terminal_reload(w1_round)

    cyber_range.gateway.edited(SERVER, "#" + "x" * (crs.MOST_BYTES + 1) + "\n", reloaded=True)
    service.record_terminal_reload(w1_round)

    assert cyber_range.gateway.files == previous.files, (
        f"the platform wrote version {failed.version}'s files back, which it had put back for a customer deny")
    assert [one.version for one in service.versions(w1_round, "waf")] == [previous.version, failed.version]


def test_a_put_back_version_s_spent_origins_stay_spent(w1_round, defender, cyber_range, es):
    Origin.objects.create(round=w1_round, origin_id="ru", ip=ATTACKER, label="Russia")
    Origin.objects.create(round=w1_round, origin_id="br", ip="177.54.144.10", label="Brazil")
    previous = detection_only(w1_round, cyber_range)
    cyber_range.gateway.edited(HTTP, f"deny {CUSTOMER};\ndeny {ATTACKER};\n", reloaded=True)

    reloads.waf_reloaded(Round.objects.select_related("allocation").get(pk=w1_round.pk))

    failed = service.versions(w1_round, "waf")[-1]
    spent = Origin.objects.get(round=w1_round, ip=ATTACKER)
    assert cyber_range.gateway.files[HTTP] == previous.files[HTTP]
    assert (spent.spent_at, spent.spent_by) == (failed.took_effect, "deny"), (
        "owner 2026-12-13: Origins it spent at took_effect stay spent")
    assert Origin.objects.get(round=w1_round, ip="177.54.144.10").spent_at is None


def test_the_end_reads_count_a_version_the_reload_never_checked_at_its_took_effect(w1_round, defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    cyber_range.gateway.edited(HTTP, f"deny {CUSTOMER};\n", reloaded=False)
    missed = service.record_live_waf(w1_round, "terminal")
    assert not Mistake.objects.filter(round=w1_round).exists()
    Round.objects.filter(pk=w1_round.pk).update(phase="ended", ended=timezone.now(), ending_since=timezone.now())

    lifecycle.terminal_reloads(Round.objects.select_related("allocation").get(pk=w1_round.pk))

    [made] = Mistake.objects.filter(round=w1_round)
    assert (made.version, made.at, made.addresses) == (missed.version, missed.took_effect, [CUSTOMER]), (
        "Part 2 §4: a mistake found late still counts at took_effect")
    assert rolled_back(w1_round) == [], "a round that ended has no WAF to put back"


def test_an_ids_reload_is_recorded_with_no_test_and_nothing_answered(w1_round, defender, cyber_range):
    service.record_live_ids(w1_round, service.SETUP)
    cyber_range.runner("sensor").edited(SEARCH_RULE, reloaded=True)

    assert service.record_terminal_reload(w1_round) is True

    head = service.versions(w1_round, "ids")[-1]
    assert (head.source, head.files["local.rules"]) == ("terminal", SEARCH_RULE)
    assert not RuleTest.objects.filter(round=w1_round, engine="ids").exists(), "user 2026-12-06: 다 뺌"
    assert not Mistake.objects.filter(round=w1_round).exists()


def test_no_reload_asked_runs_no_test(w1_round, defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)

    service.record_terminal_reload(w1_round)

    assert not RuleTest.objects.filter(round=w1_round).exists()
    assert cyber_range.gateway.reload_answer is None


def test_while_the_round_runs_the_defender_reads_only_how_many_chances_are_left(w1_round, defender, cyber_range):
    service.record_live_waf(w1_round, service.SETUP)
    reloaded(w1_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")

    shown = service.state(Round.objects.get(pk=w1_round.pk))["mistakes"]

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
        w1_round, defender, cyber_range, es):
    ended = a_third_mistake_found_by_the_judge(w1_round, cyber_range, 1, 120, 3)

    assert Mistake.objects.filter(round=w1_round).count() == 3
    assert ended.end_reason == "defender_failed"
    assert ObjectiveLoss.objects.get(round=w1_round).penalty is True


def test_a_third_mistake_after_the_last_origin_was_spent_leaves_the_round_ended_as_origins_spent(w1_round, defender,
                                                                                               cyber_range, es):
    ended = a_third_mistake_found_by_the_judge(w1_round, cyber_range, 0, 12)

    assert Mistake.objects.filter(round=w1_round).count() == 3
    assert ended.end_reason == "origins_spent"
    assert not ObjectiveLoss.objects.filter(round=w1_round).exists()


def test_the_judge_waits_for_a_busy_scratch_and_replays_every_terminal_version_before_it_judges(
        w1_round, defender, cyber_range, monkeypatch):
    service.record_live_waf(w1_round, service.SETUP)
    head = reloaded(w1_round, cyber_range)
    RuleSet.objects.filter(pk=head.pk).update(tested=None, same_as_tested=False)
    Round.objects.filter(pk=w1_round.pk).update(phase="ended", ended=timezone.now() - timedelta(hours=1),
                                                   ending_since=None, end_reason="time_limit")
    found = Round.objects.get(pk=w1_round.pk)
    held = ruletest.scratch_lock(found.allocation_id, "waf")
    held.acquire()
    waited = []

    def the_other_replay_finishes(allocation_id, engine):
        waited.append((Round.objects.get(pk=found.pk).judged_at, RuleSet.objects.get(pk=head.pk).tested_id))
        held.release()

    monkeypatch.setattr(ruletest, "wait_until_free", the_other_replay_finishes)

    assert lifecycle.judge_late(found) is True
    assert waited == [(None, None)], "the judge dropped a replay that met a busy scratch"
    assert RuleSet.objects.get(pk=head.pk).tested is not None, "the mistakes read the replay; the judge waits for it"


class ThenOnRelease:
    def __init__(self, lock, then):
        self.lock, self.then = lock, then

    def acquire(self, blocking=True):
        return self.lock.acquire(blocking)

    def release(self):
        self.lock.release()
        then, self.then = self.then, None
        if then is not None:
            then()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *raised):
        self.release()


def test_a_version_another_replay_tested_is_not_tested_again_by_a_replay_that_wakes_as_the_scratch_is_let_go(
        w1_round, defender, cyber_range, monkeypatch):
    service.record_live_waf(w1_round, service.SETUP)
    held = ruletest.scratch_lock(w1_round.allocation_id, "waf")
    held.acquire()
    first = reloaded(w1_round, cyber_range, SETUP, DETECTION_ONLY + "# one\n")
    second = reloaded(w1_round, cyber_range, SETUP, DETECTION_ONLY + "# two\n")
    held.release()
    found = Round.objects.select_related("allocation").get(pk=w1_round.pk)
    real_outcome, replayed = ruletest.outcome, []

    def counted(files, *given):
        replayed.append(files[SETUP])
        return real_outcome(files, *given)

    def the_waiting_replay_wakes():
        service.replay_waf_versions(found, waiting=True)

    hooked = ThenOnRelease(held, the_waiting_replay_wakes)
    monkeypatch.setattr(ruletest, "outcome", counted)
    monkeypatch.setattr(ruletest, "scratch_lock", lambda allocation_id, engine: hooked)

    assert service.replay_waf_versions(found, waiting=True) is True
    assert replayed == [first.files[SETUP], second.files[SETUP]], (
        "review of wave 4: a replay waiting for the scratch woke as it was let go, before the replay that held it "
        "wrote tested, and tested version 1 again")


def test_the_judge_does_not_judge_on_a_replay_that_failed_until_the_logs_wait_is_over_and_then_says_so(
        w1_round, defender, cyber_range, monkeypatch, settings):
    settings.LOGS_WAIT_SECONDS = 300
    service.record_live_waf(w1_round, service.SETUP)
    head = reloaded(w1_round, cyber_range)
    RuleSet.objects.filter(pk=head.pk).update(tested=None, same_as_tested=False)
    ended = timezone.now() - lifecycle.judge_after() - timedelta(seconds=1)
    Round.objects.filter(pk=w1_round.pk).update(phase="ended", ended=ended, ending_since=None,
                                                   end_reason="time_limit")

    def scratch_gone(*given):
        raise crs.WafUnreadable("the scratch instance did not answer")

    monkeypatch.setattr(service, "tested", scratch_gone)
    found = Round.objects.select_related("allocation").get(pk=w1_round.pk)

    assert lifecycle.judge_late(found, timezone.now()) is False, (
        "user-orders #242 6e: versions_replayed answered True when the replay raised and the round was judged without it")
    assert Round.objects.get(pk=found.pk).judged_at is None
    late = ended + lifecycle.judge_after() + lifecycle.logs_waited()
    assert lifecycle.judge_late(found, late) is True
    assert Event.objects.get(round_id=found.pk, kind="round.judged").body == {
        "logs_caught_up": True, "versions_replayed": False}


def test_the_judge_replays_nothing_on_a_closed_range_s_slot_and_judges_at_once_saying_so(w1_round, defender,
                                                                                         cyber_range, settings):
    settings.LOGS_WAIT_SECONDS = 300
    service.record_live_waf(w1_round, service.SETUP)
    cyber_range.gateway.blocks = {NORMAL_SEARCH: "Inbound Anomaly Score Exceeded"}
    held = ruletest.scratch_lock(w1_round.allocation_id, "waf")
    held.acquire()
    head = reloaded(w1_round, cyber_range, SETUP, ON)
    held.release()
    ended = timezone.now() - lifecycle.judge_after() - timedelta(seconds=1)
    Round.objects.filter(pk=w1_round.pk).update(phase="ended", ended=ended, ending_since=None,
                                                   end_reason="time_limit")
    Allocation.objects.filter(pk=w1_round.allocation_id).update(closed=timezone.now(),
                                                                closed_reason="ended_by_operator")
    found = Round.objects.select_related("allocation").get(pk=w1_round.pk)
    tests_before = RuleTest.objects.filter(round=w1_round).count()

    assert lifecycle.judge_late(found, timezone.now()) is True
    assert (RuleTest.objects.filter(round=w1_round).count(), RuleSet.objects.get(pk=head.pk).tested,
            Mistake.objects.filter(round=w1_round).count()) == (tests_before, None, 0), (
        "review of wave 4: once the range is closed its slot may hold the next learner's range, so the judge "
        "replayed the old round's version on that cr-waf and counted its mistake")
    assert Event.objects.get(round_id=found.pk, kind="round.judged").body == {
        "logs_caught_up": True, "versions_replayed": False}



def test_a_replay_that_waited_for_the_scratch_while_the_range_closed_tests_nothing_on_the_returned_slot(
        w1_round, defender, cyber_range, monkeypatch):
    service.record_live_waf(w1_round, service.SETUP)
    held = ruletest.scratch_lock(w1_round.allocation_id, "waf")
    held.acquire()
    head = reloaded(w1_round, cyber_range, SETUP, ON)
    found = Round.objects.select_related("allocation").get(pk=w1_round.pk)
    tests_before = RuleTest.objects.filter(round=w1_round).count()

    def the_other_replay_finishes_as_the_range_closes(allocation_id, engine):
        Allocation.objects.filter(pk=allocation_id).update(closed=timezone.now(), closed_reason="ended_by_operator")
        held.release()

    monkeypatch.setattr(ruletest, "wait_until_free", the_other_replay_finishes_as_the_range_closes)

    assert service.versions_replayed(found) is False
    assert (RuleTest.objects.filter(round=w1_round).count(), RuleSet.objects.get(pk=head.pk).tested) == (
        tests_before, None), (
        "review of wave 4 fixes: the judge saw the range held, waited for the scratch while the close let it go and "
        "returned the slot, then replayed on the next range in that slot")
