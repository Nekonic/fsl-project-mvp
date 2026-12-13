from datetime import timedelta

from django.utils import timezone

from domain import round_rules
from sandbox import crs
from scoring.models import ObjectiveLoss
from telemetry.models import Event
from tests import rounds
from testing import factories
from tests.training.defence.conftest import SEARCH_RULE
from training.content import problems as content
from training.defence import rules as service
from training.defence import ruletest
from training.models import Allocation, Mistake, Round, RuleSet, RuleTest
from training.round import lifecycle

SETUP, EXCLUSIONS, AFTER, HTTP, SERVER = crs.WafConfig().files
CUSTOMER, OTHER_CUSTOMER = "73.0.0.11", "73.0.0.12"
ATTACKER = "5.188.10.10"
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


def reloaded(found, cyber_range, path=SETUP, text=ON) -> RuleSet:
    cyber_range.gateway.edited(path, text, reloaded=True)
    service.record_terminal_reload(found)
    return service.versions(found, "waf")[-1]


def read_then_end_if_due(found):
    lifecycle.read_logs(found)
    found = Round.objects.select_related("allocation").get(pk=found.pk)
    reason = round_rules.ended(lifecycle.state_of(found, timezone.now()))
    lifecycle.end_if_due(found)
    return reason


def back_in_time(found, *versions):
    now = timezone.now()
    Round.objects.filter(pk=found.pk).update(started=now - timedelta(minutes=10))
    for minutes, version in zip((8, 6, 4), versions):
        RuleSet.objects.filter(pk=version.pk).update(applied_at=now - timedelta(minutes=minutes), reloaded=None)
    return Round.objects.get(pk=found.pk)


def logged(es, doc_id, ip, minutes_ago, status=403, refused=True, upstream="", marker=None):
    at = (timezone.now() - timedelta(minutes=minutes_ago)).isoformat()
    es.add(doc_id, {"@timestamp": at, "time": at, "event": {"module": "nginx_access"}, "client_ip": ip,
                    "status": status, "refused": refused, "vhost": "w1.range.fsl.aps.or.kr", "request": "GET / HTTP/1.1",
                    "upstream_time": upstream, **({"request_id": marker} if marker else {})})


def test_a_blocking_reload_goes_live_with_nothing_asked_and_nothing_answered(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {"probe-board-normal-search": "Inbound Anomaly Score Exceeded"}

    head = reloaded(board_round, cyber_range)

    assert cyber_range.gateway.reload_answer is None, (
        "user 2026-12-06: 실전에서 뭐뭐때문에 안됐다는건 나중에 전화오고 로그로 그때 아는거지")
    assert head.source == "terminal"
    assert not Mistake.objects.filter(round=board_round).exists()
    assert not Event.objects.filter(round_id=board_round.pk, kind="rule.tested").exists()


def test_a_reload_asked_for_with_no_low_limit_is_answered_pass_and_runs_no_test(board_round, defender, cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {"probe-board-normal-search": "Inbound Anomaly Score Exceeded"}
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


def test_a_version_whose_replay_refuses_a_normal_request_goes_live_but_earns_no_response(board_round, defender,
                                                                                        cyber_range):
    service.record_live_waf(board_round, service.SETUP)
    cyber_range.gateway.blocks = {"probe-board-normal-search": "Inbound Anomaly Score Exceeded"}

    head = reloaded(board_round, cyber_range)

    head.refresh_from_db()
    assert head.tested.result["failed_benign"] == ["board-normal-search"]
    assert service.applied(board_round) == []
    assert not Mistake.objects.filter(round=board_round).exists(), "a replay counts no mistake; a real customer does"


def test_a_real_customer_refused_under_a_version_counts_one_mistake_once(board_round, defender, cyber_range, es):
    service.record_live_waf(board_round, service.SETUP)
    head = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    found = back_in_time(board_round, service.versions(board_round, "waf")[0], head)
    logged(es, "c1", CUSTOMER, 5)
    logged(es, "c2", OTHER_CUSTOMER, 5, status=503, refused=False)
    logged(es, "c3", CUSTOMER, 4.5)

    shown = service.count_mistakes(found)
    again = service.count_mistakes(found)

    assert shown == [{"version": head.version, "addresses": [CUSTOMER, OTHER_CUSTOMER], "left": 2}]
    assert again == []
    [made] = Mistake.objects.filter(round=board_round)
    assert (made.kind, made.engine, made.sha) == ("customer_refused", "waf", head.sha)
    event = Event.objects.get(round_id=board_round.pk, kind="defence.mistake")
    assert (event.body["left"], event.body["version"]) == (2, head.version), "the header's 남은 기회 follows it"


def test_a_version_that_goes_back_to_earlier_files_counts_its_own_customer_refusal(board_round, defender,
                                                                                   cyber_range, es):
    service.record_live_waf(board_round, service.SETUP)
    first = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    middle = reloaded(board_round, cyber_range, HTTP, "allow all;\n")
    back = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    assert (first.version, middle.version, back.version, first.sha) == (2, 3, 4, back.sha)
    now = timezone.now()
    Round.objects.filter(pk=board_round.pk).update(started=now - timedelta(minutes=10))
    for minutes, version in zip((9, 8, 6, 4), service.versions(board_round, "waf")):
        RuleSet.objects.filter(pk=version.pk).update(applied_at=now - timedelta(minutes=minutes), reloaded=None)
    found = Round.objects.get(pk=board_round.pk)
    logged(es, "c1", CUSTOMER, 7)
    logged(es, "c2", CUSTOMER, 3)

    shown = service.count_mistakes(found)

    assert [one["version"] for one in shown] == [first.version, back.version], "CLAUDE.md: one per version"
    assert [made.version for made in Mistake.objects.filter(round=board_round)] == [first.version, back.version]


def test_a_customer_refused_under_the_round_s_starting_version_or_by_the_site_counts_nothing(board_round, defender,
                                                                                            cyber_range, es):
    service.record_live_waf(board_round, service.SETUP)
    head = reloaded(board_round, cyber_range, HTTP, "allow 203.0.113.9;\n")
    found = back_in_time(board_round, service.versions(board_round, "waf")[0], head)
    logged(es, "c1", CUSTOMER, 7)
    logged(es, "c2", CUSTOMER, 5, refused=False)
    logged(es, "c3", CUSTOMER, 5, status=503, refused=False, upstream="0.004")

    assert service.count_mistakes(found) == []
    assert not Mistake.objects.filter(round=board_round).exists()


def test_an_attacker_s_refused_request_counts_nothing(board_round, defender, cyber_range, es):
    service.record_live_waf(board_round, service.SETUP)
    head = reloaded(board_round, cyber_range, HTTP, f"deny {ATTACKER};\n")
    found = back_in_time(board_round, service.versions(board_round, "waf")[0], head)
    logged(es, "a1", ATTACKER, 5)

    assert service.count_mistakes(found) == []
    assert not Mistake.objects.filter(round=board_round).exists()


def test_a_customer_refused_on_w2_counts_a_mistake(source, cyber_range, learner, es):
    problem = content.save_document(factories.round_problem(problem={"wargame": "w2"}))
    corp_round = rounds.opened(problem, opened_by=learner)
    rounds.playing(corp_round, "defence", user=learner)
    service.record_live_waf(corp_round, service.SETUP)
    head = reloaded(corp_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    found = back_in_time(corp_round, service.versions(corp_round, "waf")[0], head)
    logged(es, "c1", CUSTOMER, 5)

    assert service.count_mistakes(found) == [{"version": head.version, "addresses": [CUSTOMER], "left": 2}], (
        "user-orders #189: w2 has its seven benign requests, so customers visit it and a refused one is a mistake")
    assert service.state(Round.objects.get(pk=corp_round.pk))["mistakes"]["counted"] is True


def test_a_round_whose_snapshot_has_no_benign_requests_counts_no_refused_request_as_a_mistake(board_round, defender,
                                                                                               cyber_range, es):
    snapshot = board_round.snapshot
    snapshot["round"]["benign_cases"] = []
    Round.objects.filter(pk=board_round.pk).update(snapshot=snapshot)
    service.record_live_waf(board_round, service.SETUP)
    head = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    found = back_in_time(board_round, service.versions(board_round, "waf")[0], head)
    logged(es, "c1", CUSTOMER, 5)

    assert service.count_mistakes(found) == []
    assert not Mistake.objects.filter(round=board_round).exists(), (
        "user-orders #187: a wargame with no benign requests has no customers and so no mistakes")
    assert service.state(Round.objects.get(pk=board_round.pk))["mistakes"]["counted"] is False


def test_the_defender_s_own_site_pane_request_refused_counts_nothing(board_round, defender, cyber_range, es):
    Allocation.objects.filter(pk=board_round.allocation_id).update(browse_marker="0f1e2d3c4b5a69788796a5b4c3d2e1f0")
    service.record_live_waf(board_round, service.SETUP)
    head = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    found = back_in_time(board_round, service.versions(board_round, "waf")[0], head)
    logged(es, "s1", CUSTOMER, 5, marker=found.allocation.browse_marker)

    assert service.count_mistakes(found) == []
    assert not Mistake.objects.filter(round=board_round).exists(), "the site pane is the defender, not a customer"


def test_a_customer_refused_while_the_site_pane_has_its_marker_still_counts(board_round, defender, cyber_range, es):
    assert board_round.allocation.browse_marker, "allocation.py opens every allocation with a site-pane marker"
    service.record_live_waf(board_round, service.SETUP)
    head = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    found = back_in_time(board_round, service.versions(board_round, "waf")[0], head)
    logged(es, "s1", CUSTOMER, 5, marker=found.allocation.browse_marker)
    logged(es, "c1", OTHER_CUSTOMER, 5, marker="a" * 32)
    logged(es, "c2", CUSTOMER, 4.5)

    assert service.count_mistakes(found) == [{"version": head.version, "addresses": [CUSTOMER, OTHER_CUSTOMER],
                                              "left": 2}]


def test_a_crawler_s_refused_request_counts_nothing(board_round, defender, cyber_range, es):
    Round.objects.filter(pk=board_round.pk).update(traffic={"crawler_addresses": [OTHER_CUSTOMER]})
    service.record_live_waf(board_round, service.SETUP)
    head = reloaded(board_round, cyber_range, HTTP, f"deny {OTHER_CUSTOMER};\n")
    found = back_in_time(board_round, service.versions(board_round, "waf")[0], head)
    logged(es, "b1", OTHER_CUSTOMER, 5)

    assert service.count_mistakes(found) == []
    assert not Mistake.objects.filter(round=board_round).exists(), "2026-12-06: a crawler's refused request counts nothing"


def test_an_ai_defender_is_never_counted(board_round, cyber_range, es):
    rounds.playing(board_round, "defence", bot_name="defender")
    service.record_live_waf(board_round, service.SETUP)
    head = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    found = back_in_time(board_round, service.versions(board_round, "waf")[0], head)
    logged(es, "c1", CUSTOMER, 5)

    assert service.count_mistakes(found) == []
    assert not Mistake.objects.filter(round=board_round).exists()


def test_the_third_customer_mistake_ends_the_round_as_defender_failed(as_defender, board_round, defender,
                                                                     cyber_range, es):
    service.record_live_waf(board_round, service.SETUP)
    versions = [reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n# {n}\n") for n in range(3)]
    found = back_in_time(board_round, *versions)
    for n, minutes in enumerate((7, 5, 3)):
        logged(es, f"c{n}", CUSTOMER, minutes)

    read_then_end_if_due(found)

    ended = Round.objects.get(pk=board_round.pk)
    assert Mistake.objects.filter(round=board_round).count() == 3
    assert (ended.phase, ended.end_reason) == ("ended", "defender_failed")
    [lost] = ObjectiveLoss.objects.filter(round=board_round)
    assert (lost.key, lost.penalty) == ("board-auth-user-admin", True)
    shown = as_defender.get(f"/api/rounds/{board_round.pk}/score/").json()
    assert [(one["kinds"], one["addresses"]) for one in shown["mistakes"]] == [(["customer_refused"], [CUSTOMER])] * 3


def test_a_third_mistake_made_before_the_time_limit_but_read_after_it_ends_the_round_as_defender_failed(
        board_round, defender, cyber_range, es):
    service.record_live_waf(board_round, service.SETUP)
    versions = [reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n# {n}\n") for n in range(3)]
    found = back_in_time(board_round, *versions)
    found.snapshot["round"]["time_limit_s"] = 9 * 60
    Round.objects.filter(pk=found.pk).update(snapshot=found.snapshot, ends_at=found.started + timedelta(minutes=9))
    for n, minutes in enumerate((7, 5, 3)):
        logged(es, f"c{n}", CUSTOMER, minutes)

    read_then_end_if_due(Round.objects.get(pk=found.pk))

    ended = Round.objects.get(pk=board_round.pk)
    third = Mistake.objects.filter(round=board_round).order_by("at")[2].at
    assert third < ended.ends_at
    assert (ended.end_reason, ended.ended) == ("defender_failed", ended.ends_at), (
        f"end_reason={ended.end_reason}; third mistake at {third}, time limit at {ended.ends_at}")
    assert ObjectiveLoss.objects.get(round=board_round).penalty is True


def test_a_third_mistake_before_the_time_limit_counted_only_by_the_final_reads_ends_the_round_as_defender_failed(
        board_round, defender, cyber_range, es, monkeypatch):
    from telemetry import waf_log
    from training.round import debrief

    service.record_live_waf(board_round, service.SETUP)
    versions = [reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n# {n}\n") for n in range(3)]
    found = back_in_time(board_round, *versions)
    found.snapshot["round"]["time_limit_s"] = 10 * 60 - 5
    Round.objects.filter(pk=found.pk).update(snapshot=found.snapshot,
                                             ends_at=found.started + timedelta(seconds=10 * 60 - 5))
    for n, minutes in enumerate((7, 5, 8 / 60)):
        logged(es, f"c{n}", CUSTOMER, minutes)
    cut_off, later = lifecycle.cut_attacker, timezone.now() + timedelta(seconds=20)

    def final_reads_past_the_settle_window(one):
        monkeypatch.setattr(waf_log, "read_now", lambda: later)
        cut_off(one)

    monkeypatch.setattr(lifecycle, "cut_attacker", final_reads_past_the_settle_window)
    read_then_end_if_due(Round.objects.get(pk=found.pk))

    ended = Round.objects.get(pk=board_round.pk)
    third = Mistake.objects.filter(round=board_round).order_by("at")[2].at
    [shown_end] = [row for row in debrief.event_rows(ended) if row["kind"] == "round.ended"]
    assert third < ended.ends_at
    assert (ended.end_reason, ended.ended, shown_end["reason"]) == ("defender_failed", ended.ends_at, "defender_failed"), (
        f"end_reason={ended.end_reason}, timeline={shown_end['reason']}; third mistake at {third}, "
        f"time limit at {ended.ends_at}")
    assert ObjectiveLoss.objects.get(round=board_round).penalty is True


def ended_on_spent_origins_with_a_third_mistake_8_s_ago(found, es, monkeypatch, *spent_seconds_ago) -> Round:
    from telemetry import waf_log
    from training.models import CustomerRequest, Origin
    from training.traffic import customers

    now = timezone.now()
    for n, seconds in enumerate(spent_seconds_ago):
        Origin.objects.create(round=found, origin_id=f"ext-{n}", ip=f"5.188.10.{10 + n}", label=f"ext-{n}",
                              spent_at=now - timedelta(seconds=seconds), spent_by="deny")
    for n, case in enumerate(customers.benign_cases(found)):
        CustomerRequest.objects.create(round=found, marker=f"benign-{n}", action="benign", user="platform",
                                       origin="customers", source_ip=OTHER_CUSTOMER, method="GET", path="/",
                                       status=200, sent_at=found.started + timedelta(minutes=1), benign_case=case)
    for n, minutes in enumerate((7, 5, 8 / 60)):
        logged(es, f"c{n}", CUSTOMER, minutes)
    cut_off, later = lifecycle.cut_attacker, now + timedelta(seconds=20)

    def final_reads_past_the_settle_window(one):
        monkeypatch.setattr(waf_log, "read_now", lambda: later)
        cut_off(one)

    monkeypatch.setattr(lifecycle, "cut_attacker", final_reads_past_the_settle_window)
    assert read_then_end_if_due(Round.objects.get(pk=found.pk)) == "origins_spent"
    return Round.objects.get(pk=found.pk)


def test_a_third_mistake_before_the_last_origin_was_spent_counted_only_by_the_final_reads_ends_the_round_as_defender_failed(
        board_round, defender, cyber_range, es, monkeypatch):
    from training.round import debrief

    service.record_live_waf(board_round, service.SETUP)
    versions = [reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n# {n}\n") for n in range(3)]
    found = back_in_time(board_round, *versions)

    ended = ended_on_spent_origins_with_a_third_mistake_8_s_ago(found, es, monkeypatch, 120, 3)

    third = Mistake.objects.filter(round=board_round).order_by("at")[2].at
    last_spent = max(ended.origins.values_list("spent_at", flat=True))
    [shown_end] = [row for row in debrief.event_rows(ended) if row["kind"] == "round.ended"]
    assert third < last_spent
    assert (ended.end_reason, shown_end["reason"]) == ("defender_failed", "defender_failed"), (
        f"end_reason={ended.end_reason}, timeline={shown_end['reason']}; third mistake at {third}, "
        f"last origin spent at {last_spent}")
    assert ObjectiveLoss.objects.get(round=board_round).penalty is True


def test_a_third_mistake_after_the_last_origin_was_spent_leaves_the_round_ended_as_origins_spent(
        board_round, defender, cyber_range, es, monkeypatch):
    service.record_live_waf(board_round, service.SETUP)
    versions = [reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n# {n}\n") for n in range(3)]
    found = back_in_time(board_round, *versions)

    ended = ended_on_spent_origins_with_a_third_mistake_8_s_ago(found, es, monkeypatch, 12)

    assert Mistake.objects.filter(round=board_round).count() == 3
    assert ended.end_reason == "origins_spent"
    assert not ObjectiveLoss.objects.filter(round=board_round).exists()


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


def test_while_the_round_runs_the_defender_reads_only_how_many_chances_are_left(board_round, defender, cyber_range,
                                                                                es):
    service.record_live_waf(board_round, service.SETUP)
    head = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    found = back_in_time(board_round, service.versions(board_round, "waf")[0], head)
    logged(es, "c1", CUSTOMER, 5)
    service.count_mistakes(found)

    shown = service.state(Round.objects.get(pk=board_round.pk))["mistakes"]

    assert (shown["left"], shown["made"]) == (2, []), "user 2026-12-06: 전부 다 안보여주게 하자"


def test_a_refusal_is_placed_under_a_version_by_its_logged_millisecond(board_round, defender, cyber_range, es):
    service.record_live_waf(board_round, service.SETUP)
    head = reloaded(board_round, cyber_range, HTTP, f"deny {CUSTOMER};\n")
    found = back_in_time(board_round, service.versions(board_round, "waf")[0], head)
    live_from = RuleSet.objects.get(pk=head.pk).took_effect
    second = live_from.replace(microsecond=0).isoformat()
    es.add("c1", {"@timestamp": second, "time": second, "msec": f"{(live_from + timedelta(milliseconds=300)).timestamp():.3f}",
                  "event": {"module": "nginx_access"}, "client_ip": CUSTOMER, "status": 403, "refused": True,
                  "vhost": "w1.range.fsl.aps.or.kr", "request": "GET / HTTP/1.1", "upstream_time": ""})

    assert [one["version"] for one in service.count_mistakes(found)] == [head.version]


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
