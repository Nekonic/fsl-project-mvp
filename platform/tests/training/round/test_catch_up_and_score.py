import json
from datetime import timedelta

import pytest
from django.utils import timezone

from sandbox import service as sandbox
from telemetry.models import Event
from testing.fakes import JUDGE_RESET
from tests.shape import refused
from tests.training.round.conftest import pvp, url
from training.attack import actions as attack
from training.attack import origins
from training.models import Action, CustomerRequest, Origin, Round, RuleSet, RuleTest
from training.round import lifecycle as service
from training.traffic import customers


def read_due(found):
    Round.objects.filter(pk=found.pk).update(read_at=timezone.now() - timedelta(days=1))


@pytest.fixture
def running(allocation, learner, other):
    found = service.start_round(pvp(allocation, other, learner))
    found.snapshot["round"].update(time_limit_s=900)
    found.ends_at = found.started + timedelta(seconds=900)
    found.save(update_fields=["snapshot", "ends_at"])
    read_due(found)
    return found


def kept_alerts(found):
    from scoring import score as referee
    from telemetry import alerts as alert_feed

    return referee.up_to_the_end(found, [], alert_feed.detections(found))[1]


def test_a_silent_attacker_still_ends_with_the_benign_schedule_fired_and_nothing_lost(as_operator, running):
    as_operator.get(url(running, "events/"))
    service.end_round(running, "ended_by_operator")

    score = as_operator.get(url(running, "score/")).json()

    assert len(customers.benign_cases(running)) > 0
    assert score["objectives"]["lost"] == []


def test_every_benign_case_goes_out_once_from_the_infra_box_on_a_customer_address_never_an_attack_origin(cloud,
                                                                                                         running):
    service.catch_up(running)

    sent = CustomerRequest.objects.filter(round=running).exclude(benign_case=None)
    attack_ips = {origin.ip for origin in running.origins.all()}
    slot = cloud.in_slot(1)

    assert sorted(sent.values_list("benign_case", flat=True)) == sorted(customers.benign_cases(running))
    assert sent.count() and not set(sent.values_list("source_ip", flat=True)) & attack_ips
    for one in sent:
        assert len([sent for sent in slot.customers.matching(f"X-Request-ID: {one.marker}")
                    if "/dev/null" in sent.argv]) == 1
        assert f"--interface {one.source_ip}" in slot.customers.matching(one.marker)[0].text
        assert not slot.box.matching(one.marker)
    assert customers.passes(running) == 1


def test_the_benign_pass_waits_its_interval(running):
    service.catch_up(running)
    service.catch_up(running)
    later = timezone.now() + timedelta(seconds=customers.BENIGN_EVERY_S + 1)
    customers.catch_up(running, later)

    assert customers.passes(running) == 2


def spend_every_origin(found):
    found.origins.update(spent_at=timezone.now(), spent_by="deny")


def test_spent_origins_end_the_round_only_after_one_full_benign_pass(running):
    spend_every_origin(running)
    state = service.state_of(running, timezone.now())

    assert state.benign_passes == 0
    assert service.catch_up(running) == "origins_spent"
    running.refresh_from_db()
    assert running.phase == "ended" and customers.passes(running) == 1


def test_a_read_spends_every_origin_the_waf_error_log_denies_and_the_round_ends(monkeypatch, running):
    from testing.fakes import FakeElastic

    es = FakeElastic()
    for n, origin in enumerate(running.origins.all()):
        stamp = (running.started + timedelta(seconds=n + 1)).isoformat().replace("+00:00", "Z")
        es.add(f"e{n}", {"@timestamp": stamp, "event": {"module": "nginx_error"}, "error": {
            "message": f"2026/11/21 10:00:00 [error] 9#9: *1 access forbidden by rule, client: {origin.ip}, "
                       'server: w1.range.fsl.aps.or.kr, request: "GET / HTTP/1.1", host: "w1.range.fsl.aps.or.kr"'}})
    monkeypatch.setattr("telemetry.elastic.requests.post", es.post)

    assert service.catch_up(running) == "origins_spent"
    assert not running.origins.filter(spent_at=None).exists()


def test_spending_apart_reads_the_error_log_only_while_the_round_runs_and_skips_while_another_spend_holds_it(
        monkeypatch, running):
    spent = []
    monkeypatch.setattr(attack, "spend_from_log", lambda found: spent.append(found.pk))

    service.spend_now(running)
    held = service.spend_locks[running.pk]
    held.acquire()
    service.spend_now(running)
    held.release()
    Round.objects.filter(pk=running.pk).update(phase="ended")
    running.refresh_from_db()
    service.spend_now(running)

    assert spent == [running.pk]


def test_an_alerts_request_while_elasticsearch_is_down_answers_elastic_unavailable_and_the_other_reads_run(
        monkeypatch, as_operator, running):
    from cr import errors
    from telemetry import alerts as defence

    def down(found):
        raise errors.Unavailable(code="elastic_unavailable")

    monkeypatch.setattr(defence, "ingest_alerts", down)

    refused(as_operator.get(url(running, "defence/alerts/")), 503, "elastic_unavailable")
    assert as_operator.get(url(running, "defence/state/")).status_code == 200
    assert Round.objects.get(pk=running.pk).phase == "running"
    assert customers.passes(running) == 1


def test_another_read_failing_leaves_the_alerts_answer_alone(monkeypatch, as_operator, running):
    from cr import errors

    def down(found):
        raise errors.Unavailable(code="attacker_unavailable")

    monkeypatch.setattr(attack, "read_commands", down)

    assert as_operator.get(url(running, "defence/alerts/")).status_code == 200


def test_the_score_is_the_objectives_and_the_free_actions(as_operator, running, learner):
    attack.send(running, running.players.get(side="attack"), "GET", "/?q=free")
    service.end_round(running, "ended_by_operator")

    score = as_operator.get(url(running, "score/")).json()

    assert set(score) == {"pending", "objectives", "free_actions", "mistakes", "mistakes_allowed"}
    assert [one["actions"] for one in score["free_actions"]["by_origin"]] == [1]
    assert score["objectives"]["lost"] == [] and score["objectives"]["kept"]


@pytest.mark.parametrize("side", ["attack", "defence"])
def test_a_player_reads_the_score_only_after_the_end_and_never_picks_the_correlation(browser, allocation,
                                                                                   other, make_user, staff, side):
    defender = make_user("defender")
    found = service.start_round(pvp(allocation, other, defender))
    player = {"attack": other, "defence": defender}[side]
    browser.force_authenticate(player)
    refused(browser.get(url(found, "score/")), 409, "round_running")
    browser.force_authenticate(allocation.opened_by)
    mid_round = browser.get(url(found, "score/"))
    assert mid_round.status_code == 200 and "lost" in mid_round.json()["objectives"]
    service.end_round(found, "ended_by_operator")

    browser.force_authenticate(player)
    assert browser.get(url(found, "score/")).status_code == 200
    refused(browser.get(url(found, "score/?correlation=window")), 403, "not_staff", path="correlation")
    browser.force_authenticate(staff)
    assert browser.get(url(found, "score/?correlation=window")).status_code == 200


def test_a_player_who_reads_the_score_while_the_round_is_ending_gets_it_pending_not_refused(browser, allocation,
                                                                                            other, make_user):
    defender = make_user("defender")
    found = service.start_round(pvp(allocation, other, defender))
    service.mark_ending(found)
    browser.force_authenticate(defender)

    answer = browser.get(url(found, "score/"))

    assert answer.status_code == 200 and answer.json()["pending"] is True, (
        "review r35 A6: round 1015's console read the score at its end and got 409")


def test_an_operator_who_plays_in_the_round_reads_its_score_only_after_the_end(browser, allocation, other):
    found = service.start_round(pvp(allocation, allocation.opened_by, other))
    browser.force_authenticate(allocation.opened_by)

    refused(browser.get(url(found, "score/")), 409, "round_running")


def test_the_customers_program_starts_with_the_round_and_its_records_land_as_customer_requests(cloud, running):
    customers_box = cloud.in_slot(1).customers
    customers_box.answer("cr.records=", 'cr.records=\n{"marker": "m1", "action": "home", "method": "GET", "path": "/", '
                              '"status": 200, "sent_at": "2026-11-20T00:00:00+00:00"}\n\n=cr.records\n')

    assert running.traffic["running"] is True and customers_box.matching("systemctl start cr-customers.service")
    assert not cloud.in_slot(1).box.matching("cr-customers")
    customers.pull(running)

    assert CustomerRequest.objects.filter(round=running, marker="m1", benign_case=None).exists()


def test_a_board_round_runs_its_reset_with_no_input_and_sets_no_password_itself(cloud, running):
    slot = cloud.in_slot(1)
    [reset] = slot.target.matching(JUDGE_RESET)

    assert reset.stdin is None and not slot.target.matching("set_passwords")


def test_a_board_round_judged_by_its_own_files_signs_its_customers_in_with_the_passwords_traffic_declares(
        cloud, running):
    [started] = cloud.in_slot(1).customers.matching("systemctl start cr-customers.service")
    plan = json.loads(started.stdin)
    signed = {user["account"]["username"]: user["account"]["password"] for user in plan["users"] if user["account"]}
    logins = [step for flow in plan["flows"] for step in flow["steps"] if step["step"] == "login"]

    assert signed and signed.items() <= {"jiwoo": "jiwoo1234", "minseo": "minseo1234"}.items()
    assert logins and {step["form"]["username"] for step in logins} <= set(signed)
    assert customers.fresh_passwords(running) == {"jiwoo": "jiwoo1234", "minseo": "minseo1234"}


def test_an_old_path_round_sets_fresh_board_passwords_and_its_customers_sign_in_with_them(
        old_path_source, cloud, running):
    slot = cloud.in_slot(1)
    [rotated] = slot.target.matching("set_passwords")
    given = json.loads(rotated.stdin)
    [started] = slot.customers.matching("systemctl start cr-customers.service")
    signed = {user["account"]["username"]: user["account"]["password"]
              for user in json.loads(started.stdin)["users"] if user["account"]}

    assert set(given) == {"jiwoo", "minseo"} and signed and signed.items() <= given.items()
    assert given["jiwoo"] != "jiwoo1234" and given["minseo"] != "minseo1234"
    [read] = slot.target.matching("/internal/auth-users")
    assert slot.target.sent.index(rotated) < slot.target.sent.index(read)
    assert customers.fresh_passwords(running) != customers.fresh_passwords(running)


def alerts_read(monkeypatch):
    from telemetry import alerts as alert_feed

    read = []
    monkeypatch.setattr(alert_feed, "ingest_alerts", lambda found: read.append(found.pk))
    return read


def test_a_second_request_inside_the_read_interval_reads_nothing_and_one_after_it_reads_again(monkeypatch, running):
    read = alerts_read(monkeypatch)

    service.catch_up(running)
    service.catch_up(running)
    read_due(running)
    service.catch_up(running)

    assert read == [running.pk, running.pk]


def test_a_request_skips_the_reads_while_another_request_holds_them(monkeypatch, running):
    read = alerts_read(monkeypatch)
    Round.objects.filter(pk=running.pk).update(reading_since=timezone.now())

    service.catch_up(running)
    Round.objects.filter(pk=running.pk).update(reading_since=timezone.now() - timedelta(hours=1))
    service.catch_up(running)

    assert read == [running.pk]
    assert Round.objects.get(pk=running.pk).reading_since is None


def test_an_unexpected_failure_in_one_read_does_not_stop_the_others(monkeypatch, running):
    from telemetry import alerts as alert_feed

    def broken(found):
        raise RuntimeError("a bug in one step")

    monkeypatch.setattr(alert_feed, "ingest_alerts", broken)

    assert service.catch_up(running, running.started + timedelta(seconds=901)) == "time_limit"
    assert customers.passes(running) == 1


def test_the_next_request_past_the_time_limit_ends_the_round_at_its_end_time(as_operator, running):
    late = running.ends_at - running.started + timedelta(minutes=5)
    Round.objects.filter(pk=running.pk).update(started=running.started - late, ends_at=running.ends_at - late)
    ends_at = Round.objects.get(pk=running.pk).ends_at

    shown = as_operator.get(url(running)).json()

    ended = Round.objects.get(pk=running.pk)
    assert ended.phase == "ended" and ended.end_reason == "time_limit" and ended.ended == ends_at
    assert shown["phase"] == "ended"
    assert ("round.ended", {"reason": "time_limit"}) in kinds_for(running, "attack")


def test_the_score_counts_only_what_happened_up_to_the_round_s_end(as_operator, running):
    attack.send(running, running.players.get(side="attack"), "GET", "/?q=early")
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    later = running.ended + timedelta(seconds=1)
    Action.objects.create(round=running, player=running.players.get(side="attack"), kind="request",
                          marker="late", correlation="marker", source_ip="10.0.0.1", started=later,
                          ended=later, meta={})

    score = as_operator.get(url(running, "score/")).json()

    assert [one["actions"] for one in score["free_actions"]["by_origin"]] == [1]


def test_the_rebuild_job_runs_a_fixed_number_of_rounds_without_sleeping_past_the_last(monkeypatch, cloud, db):
    advanced, paused = [], []
    monkeypatch.setattr(sandbox, "advance_refills", lambda: advanced.append(1) or [])

    assert sandbox.keep_refilling(2.0, rounds=2, pause=paused.append) == 2
    assert len(advanced) == 2 and len(paused) == 1


def test_a_failed_rebuild_step_does_not_stop_the_rebuild_job(monkeypatch, cloud, db):
    monkeypatch.setattr(sandbox, "advance_refills", lambda: (_ for _ in ()).throw(RuntimeError("refill bug")))

    assert sandbox.keep_refilling(0.0, rounds=2, pause=lambda seconds: None) == 2


def kinds_for(found, side):
    from telemetry import events as log

    return [(event["kind"], event["body"]) for event in log.after(found.pk, 0, log.Viewer(sides=frozenset({side}))).events]


def test_the_read_after_the_alert_delay_says_the_round_was_judged(as_operator, running, settings):
    service.catch_up(running)
    service.end_round(running, "ended_by_operator")
    settings.JUDGE_AFTER_SECONDS = 0

    scored = as_operator.get(url(running, "score/")).json()
    shown = [kind for kind, _ in kinds_for(running, "defence")]

    assert scored["pending"] is False and "round.judged" in shown
    assert "outcomes" not in scored


def test_a_round_ended_between_reads_reads_the_logs_once_more_before_it_ends(monkeypatch, running):
    read = alerts_read(monkeypatch)
    service.catch_up(running)

    service.end_round(running, "ended_by_operator")

    assert read == [running.pk, running.pk]
    assert Round.objects.get(pk=running.pk).reading_since is None


def test_a_round_ended_while_another_request_holds_the_read_waits_for_it_and_reads_once_more(monkeypatch, running):
    read = alerts_read(monkeypatch)
    Round.objects.filter(pk=running.pk).update(reading_since=timezone.now())
    waited = []

    def holder_finishes():
        waited.append(Round.objects.get(pk=running.pk).phase)
        Round.objects.filter(pk=running.pk).update(reading_since=None)

    monkeypatch.setattr(service, "wait_for_reader", holder_finishes)

    service.end_round(running, "ended_by_operator")

    assert (waited, read) == (["ended"], [running.pk])
    assert Round.objects.get(pk=running.pk).phase == "ended"


def test_a_forfeit_answers_ended_before_the_end_reads_and_the_judge_waits_for_them(browser, monkeypatch, running,
                                                                                  other, settings):
    read = alerts_read(monkeypatch)
    stopped = []
    monkeypatch.setattr(customers, "stop", lambda found: stopped.append(Round.objects.get(pk=found.pk).phase))
    cut, revoked = [], []
    monkeypatch.setattr(origins, "close_edge", lambda found: cut.append(Round.objects.get(pk=found.pk).phase))
    monkeypatch.setattr(attack, "revoke_terminal", lambda found: revoked.append(Round.objects.get(pk=found.pk).phase))
    settings.JUDGE_AFTER_SECONDS = 0
    service.catch_up(running)
    read.clear()
    browser.force_authenticate(other)

    answer = browser.post(url(running, "attack/forfeit/"))
    ended = Round.objects.get(pk=running.pk)

    assert answer.status_code == 200 and ended.phase == "ended" and (read, stopped, revoked) == ([], [], [])
    assert cut == ["running"]
    assert service.judge_late(ended) is False and ended.judged_at is None

    service.catch_up(ended)
    ended.refresh_from_db()

    assert (read, stopped, revoked) == ([running.pk, running.pk], ["ended"], ["ended"])
    assert ended.ending_since is None and ended.judged_at is not None


class HeldThread:
    started: list = []

    def __init__(self, target, args, daemon):
        self.target, self.args = target, args

    def start(self):
        HeldThread.started.append(self)


class KeptConnection:
    @staticmethod
    def close():
        return None


def test_a_forfeit_answers_before_the_attacker_is_cut_off_and_the_cut_and_the_end_follow_apart(
        browser, monkeypatch, running, other, settings):
    settings.READ_IN_BACKGROUND = True
    HeldThread.started = []
    monkeypatch.setattr(service.threading, "Thread", HeldThread)
    monkeypatch.setattr(service, "connection", KeptConnection)
    cut = []
    monkeypatch.setattr(origins, "close_edge", lambda found: cut.append(Round.objects.get(pk=found.pk).phase))
    browser.force_authenticate(other)

    answer = browser.post(url(running, "attack/forfeit/"))
    again = browser.post(url(running, "attack/forfeit/"))
    held = Round.objects.get(pk=running.pk)

    assert answer.status_code == 200 and answer.json() == {"ended": None, "reason": "forfeit_attack"}
    assert held.phase == "running" and service.is_ending(held) and cut == []
    refused(again, 409, "round_closed")
    closing = [one for one in HeldThread.started if one.target is service.close_behind]
    assert len(closing) == 1

    closing[0].target(*closing[0].args)
    ended = Round.objects.get(pk=running.pk)

    assert cut == ["running"] and ended.phase == "ended" and ended.end_reason == "forfeit_attack"
    assert ended.ended >= held.ending_since


def test_the_end_reason_is_told_to_both_sides_before_the_attacker_is_cut_off(monkeypatch, running):
    told = []
    monkeypatch.setattr(origins, "close_edge", lambda found: told.extend(
        Event.objects.filter(round_id=found.pk, kind__startswith="round.end").values_list("kind", "body")))

    service.close_round(running, "forfeit_attack")

    assert told == [("round.ending", {"reason": "forfeit_attack"})], "review r51 U7: the defender saw 공격 기권 8.7 s late"


def test_an_ended_round_s_score_is_worked_out_once_until_a_read_or_the_judge_changes_it(monkeypatch, running):
    service.end_round(running, "ended_by_operator")
    ended = Round.objects.get(pk=running.pk)
    worked = []
    real = service.score_over
    monkeypatch.setattr(service, "score_over", lambda *given, **named: worked.append(1) or real(*given, **named))

    first, second = service.score(ended), service.score(Round.objects.get(pk=running.pk))
    Round.objects.filter(pk=running.pk).update(read_at=timezone.now())
    service.score(Round.objects.get(pk=running.pk))

    assert first is second and len(worked) == 2


def test_the_background_read_works_the_pending_score_and_debrief_out_before_the_result_page_asks(monkeypatch,
                                                                                                running):
    from training.round import debrief, records

    service.end_round(running, "ended_by_operator")
    ended = Round.objects.get(pk=running.pk)
    records.work_out_ahead(ended)
    worked = []
    monkeypatch.setattr(service, "score_over", lambda *given, **named: worked.append(1))

    service.score(Round.objects.get(pk=running.pk))
    debrief.compose(Round.objects.get(pk=running.pk))

    assert ended.judged_at is None and worked == []


def test_a_score_asked_while_the_judge_reads_is_worked_out_once(monkeypatch, running):
    service.end_round(running, "ended_by_operator")
    worked = []
    real = service.score_over
    monkeypatch.setattr(service, "score_over", lambda *given, **named: worked.append(1) or real(*given, **named))
    Round.objects.filter(pk=running.pk).update(reading_since=timezone.now())

    service.score(Round.objects.get(pk=running.pk))
    service.score(Round.objects.get(pk=running.pk))

    assert len(worked) == 1, "review r20: every poll during the judge's read worked the score out again"


def test_the_background_read_works_the_judged_score_out_before_the_result_page_asks(monkeypatch, running):
    from training.round import debrief, records

    service.end_round(running, "ended_by_operator")
    Round.objects.filter(pk=running.pk).update(judged_at=timezone.now())
    records.work_out_ahead(Round.objects.get(pk=running.pk))
    worked = []
    monkeypatch.setattr(service, "score_over", lambda *given, **named: worked.append(1))

    service.score(Round.objects.get(pk=running.pk))
    debrief.compose(Round.objects.get(pk=running.pk))

    assert worked == [], "review r20: the first result open after the judge took 9.9 s"


def test_the_score_and_the_debrief_read_the_alerts_once(monkeypatch, running):
    from telemetry import alerts as alert_feed
    from training.round import debrief

    service.end_round(running, "ended_by_operator")
    read = []
    real = alert_feed.detections
    monkeypatch.setattr(alert_feed, "detections", lambda found: read.append(1) or real(found))

    service.score(Round.objects.get(pk=running.pk))
    debrief.compose(Round.objects.get(pk=running.pk))

    assert len(read) == 1


def test_a_read_that_outlived_its_claim_leaves_the_next_reader_s_claim_alone(monkeypatch, running):
    from telemetry import alerts as alert_feed

    taken_over = timezone.now() + timedelta(minutes=6)
    monkeypatch.setattr(alert_feed, "ingest_alerts",
                        lambda found: Round.objects.filter(pk=found.pk).update(reading_since=taken_over))

    service.catch_up(running)

    assert Round.objects.get(pk=running.pk).reading_since == taken_over


def test_a_read_still_running_when_the_round_ends_stops_and_leaves_the_customers_stopped(monkeypatch, running):
    from telemetry import alerts as alert_feed

    stale = Round.objects.get(pk=running.pk)
    customers.kept(stale, running=True)
    stale.refresh_from_db()

    def ended_meanwhile(found):
        Round.objects.filter(pk=found.pk).update(phase="ended", ended=timezone.now())
        customers.kept(Round.objects.get(pk=found.pk), running=False)

    monkeypatch.setattr(alert_feed, "ingest_alerts", ended_meanwhile)
    fired = []
    monkeypatch.setattr(customers, "fire_pass", lambda found: fired.append(found.pk))

    service.read_logs(stale)

    assert fired == []
    assert Round.objects.get(pk=running.pk).traffic["running"] is False


def test_a_round_past_its_time_on_an_idle_allocation_ends_on_its_time_limit(as_operator, running):
    from training.models import Allocation

    late = running.ends_at - running.started + timedelta(minutes=5)
    Round.objects.filter(pk=running.pk).update(started=running.started - late, ends_at=running.ends_at - late)
    Allocation.objects.filter(pk=running.allocation_id).update(expires_at=timezone.now() - timedelta(seconds=1))

    as_operator.get(url(running))

    ended = Round.objects.get(pk=running.pk)
    assert ended.end_reason == "time_limit" and Allocation.objects.get(pk=running.allocation_id).closed is not None


def suricata_alert(marker, at):
    stamp = at.isoformat().replace("+00:00", "Z")
    return {"@timestamp": stamp, "timestamp": stamp, "event": {"module": "suricata"}, "event_type": "alert",
            "src_ip": "5.188.10.10", "alert": {"signature_id": 1001, "signature": "SQL injection in search"},
            "http": {"url": "/search/?q=x", "request_headers": [{"name": "X-Request-ID", "value": marker}]}}


def fired_case(browser, found, attacker_user, case):
    browser.force_authenticate(attacker_user)
    answer = browser.post(url(found, "attack/cases/"), {"case": case}, format="json")
    assert answer.status_code == 202, answer.content
    return answer.json()["marker"]


def test_a_fired_case_s_alert_is_kept_against_its_marker_once_the_round_ends(
        monkeypatch, browser, running, other, learner):
    from testing.fakes import FakeElastic

    marker = fired_case(browser, running, other, "board-sqli-search")
    es = FakeElastic().add("s1", suricata_alert(marker, timezone.now()))
    monkeypatch.setattr("telemetry.elastic.requests.post", es.post)
    service.end_round(running, "ended_by_operator")

    browser.force_authenticate(learner)

    assert browser.get(url(running, "score/")).status_code == 200
    assert [one.marker for one in kept_alerts(running)] == [marker]


def test_an_alert_that_reaches_elasticsearch_after_the_end_counts_once_the_alert_delay_passed(
        monkeypatch, browser, running, other, learner, settings):
    from testing.fakes import FakeElastic

    settings.JUDGE_AFTER_SECONDS = 30
    marker = fired_case(browser, running, other, "board-sqli-search")
    alerted_before_the_end = timezone.now()
    es = FakeElastic()
    monkeypatch.setattr("telemetry.elastic.requests.post", es.post)
    service.end_round(running, "ended_by_operator")
    es.add("s1", suricata_alert(marker, alerted_before_the_end))
    browser.force_authenticate(learner)

    early = browser.get(url(running, "score/")).json()
    seen_early = [one.marker for one in kept_alerts(running)]
    settings.JUDGE_AFTER_SECONDS = 0
    late = browser.get(url(running, "score/")).json()

    assert (early["pending"], seen_early) == (True, [])
    assert (late["pending"], [one.marker for one in kept_alerts(running)]) == (False, [marker])
    assert Event.objects.filter(round_id=running.pk, kind="round.judged").count() == 1


def test_the_request_that_ends_a_round_does_not_wait_for_late_alerts(monkeypatch, running, settings):
    slept = []
    monkeypatch.setattr(service.time, "sleep", slept.append)
    settings.JUDGE_AFTER_SECONDS = 30

    ended = service.end_round(running, "ended_by_operator")

    assert slept == [] and ended.phase == "ended" and ended.judged_at is None


def test_the_reads_at_a_round_s_end_fire_no_benign_pass(monkeypatch, running):
    fired = []
    monkeypatch.setattr(customers, "fire_pass", lambda found: fired.append(found.pk))
    monkeypatch.setattr(customers, "due", lambda found, now: True)

    service.end_round(running, "ended_by_operator")

    assert fired == []


def test_an_alert_stamped_after_the_round_ended_is_not_scored(browser, running, other,
                                                                                           learner):
    from telemetry.models import Detection

    marker = fired_case(browser, running, other, "board-sqli-search")
    service.end_round(running, "ended_by_operator")
    running.refresh_from_db()
    Detection.objects.create(round=running, detection_id="late", engine="ids", rule="1001",
                             signature="SQL injection in search", timestamp=running.ended + timedelta(seconds=1),
                             src_ip="5.188.10.10", marker=marker)

    running.refresh_from_db()

    assert [one.detection_id for one in kept_alerts(running)] == []


def blocked_then_left(running):
    origins.marked_spent(running, origins.wearing(running).ip, timezone.now(), "deny")
    attack.next_origin(running, running.players.get(side="attack"))


def edge_loads(cloud):
    return [one.stdin or "" for one in cloud.in_slot(1).edge.matching("nft -f -")]


def test_a_read_after_a_spend_never_flushes_the_edge_so_the_spent_origin_stays_dropped(cloud, as_operator, running):
    loaded = edge_loads(cloud)
    blocked_then_left(running)
    read_due(running)

    as_operator.get(url(running, "events/"))

    assert cloud.in_slot(1).edge.matching("add element ip edge spent")
    assert edge_loads(cloud) == loaded


def test_a_read_puts_the_round_s_addresses_back_into_an_edge_that_rebooted_mid_round(cloud, as_operator, running):
    blocked_then_left(running)
    edge = cloud.in_slot(1).edge
    held = {name: set(addresses) for name, addresses in edge.sets.items()}
    edge.rebooted()
    read_due(running)

    as_operator.get(url(running, "events/"))

    assert held["pool"] and held["spent"]
    assert edge.sets == held


def test_a_read_after_the_round_ended_loads_nothing_into_the_edge(cloud, as_operator, running):
    service.end_round(running, "ended_by_operator")
    emptied = edge_loads(cloud)

    as_operator.get(url(running, "events/"))

    assert edge_loads(cloud) == emptied


def test_a_dump_holding_the_hash_and_an_alert_on_it_lose_nothing_until_the_loot_reaches_the_target_s_truth(
        monkeypatch, cloud, browser, running, other):
    from scoring.models import ObjectiveLoss
    from testing.fakes import BOARD_TRUTH, FakeElastic

    browser.force_authenticate(other)
    fired = browser.post(url(running, "attack/cases/"), {"case": "board-sqli-orderby-sqlmap"}, format="json").json()
    cloud.in_slot(1).box.answer("tail -c +1 ", f"cr.exit=0\ncr.output=\nadmin | {BOARD_TRUTH['admin']}\n")
    dumped = browser.get(url(running, f"attack/tools/{fired['run']}/")).json()
    es = FakeElastic().add("s1", suricata_alert(fired["marker"], running.started + timedelta(seconds=1)))
    monkeypatch.setattr("telemetry.elastic.requests.post", es.post)
    read_due(running)
    browser.get(url(running, "events/"))

    assert dumped["done"] is True and BOARD_TRUTH["admin"] in dumped["output"]
    assert running.detections.filter(marker=fired["marker"]).exists()
    assert not ObjectiveLoss.objects.filter(round=running).exists()

    loot = {"value": [{"username": "admin", "hash": BOARD_TRUTH["admin"]}]}
    looted = browser.post(url(running, "attack/loot/"), loot, format="json")

    assert looted.json()["lost"] is True
    assert ObjectiveLoss.objects.filter(round=running, key="board-auth-user-admin").exists()


def test_a_response_is_an_origin_the_waf_spent_or_a_tested_version_the_defence_applied_never_a_give_up_or_the_setup(
        running):
    denied, given_up = list(running.origins.all())[:2]
    at = timezone.now()
    Origin.objects.filter(pk=denied.pk).update(spent_at=at, spent_by="deny")
    Origin.objects.filter(pk=given_up.pk).update(spent_at=at, spent_by="player")
    head = RuleSet.objects.filter(round=running, engine="waf").order_by("-version").first()
    passed = RuleTest.objects.create(round=running, engine="waf", sha="x", syntax_ok=True,
                                     result={"passed": True, "actions": [{"marker": "m", "refused": True}]})
    RuleSet.objects.create(round=running, engine="waf", version=head.version + 1, files=head.files, sha="x",
                           source="terminal", applied_at=at, reloaded=at.timestamp() - 5, tested=passed,
                           same_as_tested=True)

    shown = service.responses(running)

    assert {(one.kind, one.source_ip) for one in shown} == {("origin", denied.ip), ("version", None)}
    assert [one.at for one in shown if one.kind == "version"] == [at - timedelta(seconds=5)]


def test_a_tested_version_names_the_attacker_origins_its_files_deny(running):
    denied = list(running.origins.all())[0]
    head = RuleSet.objects.filter(round=running, engine="waf").order_by("-version").first()
    passed = RuleTest.objects.create(round=running, engine="waf", sha="x", syntax_ok=True,
                                     result={"passed": True, "actions": []})
    files = {**head.files, "/etc/nginx/defence/http.conf": f"deny {denied.ip};\n"}
    at = timezone.now()
    RuleSet.objects.create(round=running, engine="waf", version=head.version + 1, files=files, sha="x",
                           source="console", applied_at=at, tested=passed, same_as_tested=True)

    [version] = [one for one in service.responses(running) if one.kind == "version"]

    assert version.denies == frozenset({denied.ip}), "round 941: version 2 only added a deny and was listed twice"


def test_reading_the_allocation_ends_its_round_past_the_time_limit_so_the_lobby_offers_a_new_one(as_operator, running):
    late = running.ends_at - running.started + timedelta(minutes=5)
    Round.objects.filter(pk=running.pk).update(started=running.started - late, ends_at=running.ends_at - late)

    shown = as_operator.get(f"/api/allocations/{running.allocation_id}/").json()

    assert [(line["round"], line["phase"]) for line in shown["rounds"]] == [(running.pk, "ended")]
    assert Round.objects.get(pk=running.pk).end_reason == "time_limit"


def test_the_loot_that_takes_the_last_objective_ends_the_round_before_the_next_read(browser, running, other):
    from testing.fakes import BOARD_TRUTH

    Round.objects.filter(pk=running.pk).update(read_at=timezone.now())
    browser.force_authenticate(other)
    loot = {"value": [{"username": name, "hash": value} for name, value in BOARD_TRUTH.items()]}
    looted = browser.post(url(running, "attack/loot/"), loot, format="json")
    running.refresh_from_db()

    assert looted.json()["lost"] is True
    assert (running.phase, running.end_reason) == (service.ENDED, "all_objectives_lost")


def test_a_loot_that_leaves_an_objective_standing_keeps_the_round_running(browser, running, other):
    from testing.fakes import BOARD_TRUTH

    Round.objects.filter(pk=running.pk).update(read_at=timezone.now())
    browser.force_authenticate(other)
    loot = {"value": [{"username": "jiwoo", "hash": BOARD_TRUTH["jiwoo"]}]}
    browser.post(url(running, "attack/loot/"), loot, format="json")
    running.refresh_from_db()

    assert running.phase == service.RUNNING


def test_a_loot_refused_for_a_blank_username_names_every_row_s_verdict(browser, running, other):
    from testing.fakes import BOARD_TRUTH

    browser.force_authenticate(other)
    loot = {"value": [{"username": "admin", "hash": BOARD_TRUTH["admin"]}, {"username": "", "hash": "h2"}]}
    shown = browser.post(url(running, "attack/loot/"), loot, format="json").json()

    assert (shown["lost"], shown["refused"], shown["blank_usernames"]) == (False, "blank_usernames", 1)
    assert shown["rows"] == [{"username": "admin", "verdict": "unchecked"},
                             {"username": "", "verdict": "blank_username"}], (
        "review r37 A2: a row with a blank username read 의 해시가 맞지 않음")


def test_the_judge_logs_how_long_each_of_its_reads_took(monkeypatch, running, settings, caplog):
    alerts_read(monkeypatch)
    settings.JUDGE_AFTER_SECONDS = 0
    running.phase, running.ended = "ended", timezone.now() - timedelta(seconds=5)
    running.read_at = running.ended
    running.save(update_fields=["phase", "ended", "read_at"])

    with caplog.at_level("INFO", logger=service.logger.name):
        assert service.judge_late(running)

    timed = [record.getMessage() for record in caplog.records if " took " in record.getMessage()]
    assert [line.split(": ", 1)[1].split(" took ")[0] for line in timed] == [
        "judging: ingesting alerts", "judging: settling the objectives", "judging: keeping the origins' requests",
        "judging: reading commands"], "review r22 A8: the first result read took 16 s and no log said where"


def test_the_allocation_names_its_wargame_s_objectives_by_key_and_name(as_operator, running):
    from training.content import problems

    shown = as_operator.get(f"/api/allocations/{running.allocation_id}/").json()

    declared = problems.catalog.read(problems.source(), running.allocation.wargame_id).objectives
    assert shown["objectives"] == [{"key": tier.key, "name": tier.name} for tier in declared] != []


def difficulty_shown(score):
    objectives = score["objectives"]
    return set(objectives) != {"lost", "kept"} or any("difficulty" in one for part in ("lost", "kept") for one in objectives[part])


def test_a_player_and_staff_read_the_score_the_debrief_and_the_record_with_no_difficulty_or_sum(
        browser, running, learner, staff):
    from training.round import records

    service.end_round(running, "ended_by_operator")
    browser.force_authenticate(learner)
    live = [browser.get(url(running, "score/")).json(), browser.get(url(running, "debrief/")).json()["score"]]
    kept = records.keep(Round.objects.get(pk=running.pk))
    read = [browser.get(url(running, "score/")).json(), browser.get(url(running, "debrief/")).json()["score"],
            browser.get(f"/api/records/{kept.pk}/").json()["score"]]
    browser.force_authenticate(staff)
    for_staff = [browser.get(url(running, "score/")).json(), browser.get(url(running, "debrief/")).json()["score"],
                 browser.get(f"/api/records/{kept.pk}/").json()["score"]]

    assert all(score["objectives"]["kept"] for score in live + read)
    assert not any(difficulty_shown(score) for score in live + read + for_staff), (
        "user-orders #186: the objectives' difficulty is deleted, for learners and staff alike")
    assert [score["objectives"] for score in for_staff] == [score["objectives"] for score in read]


def test_a_forfeited_round_s_result_reads_the_forfeit_as_its_end_reason(browser, running, learner):
    browser.force_authenticate(learner)

    assert browser.post(url(running, "defence/forfeit/")).status_code == 200
    shown = browser.get(url(running)).json()

    assert (shown["phase"], shown["end_reason"]) == ("ended", "forfeit_defence"), (
        "review r28 A4: the result page reads the round, which must name the forfeit")


def test_a_reload_in_a_defence_terminal_is_recorded_on_the_quick_read_beside_the_spend_not_on_the_whole_read(
        monkeypatch, running):
    from training.defence import rules as defence
    from training.round import reading

    recorded = []
    monkeypatch.setattr(attack, "spend_from_log", lambda found: None)
    monkeypatch.setattr(defence, "record_terminal_reload", lambda found: recorded.append(found.pk))

    reading.spend_apart(running.pk)

    assert recorded == [running.pk], (
        "review r32 A4: the version reloaded in the terminal showed 7.3 s later, after the whole read came round")
