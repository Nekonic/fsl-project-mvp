from datetime import datetime, timedelta, timezone

import pytest

from domain.scoring.objectives import CLOCK_SKEW
from domain.types import RESPONSE_ORIGIN, ResponseRecord
from scoring import baseline as baselines
from scoring import losses
from scoring import score as service
from scoring.models import ObjectiveLoss
from telemetry.edge_log import OriginRequest
from tests import rounds
from tests.scoring import targets
from tests.scoring.targets import ROGUE_ADMIN_AT, TRUTH
from training.attack.actions import origin_record

pytestmark = pytest.mark.django_db

AT = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
ORIGIN = "5.188.10.10"
SQLI = "board-sqli-search"


def tunnelled(doc_id, at):
    return origin_record(OriginRequest(id=doc_id, at=at, ip=ORIGIN, method="GET", host="w1.range.fsl.aps.or.kr",
                                       path="/search/?q=%27+or+1%3D1--"))


def test_an_origin_request_is_a_free_action():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    actions = [rounds.case(SQLI, AT - timedelta(seconds=20), malicious=True, expect="sql injection"),
               tunnelled("a1", AT - timedelta(seconds=10)), tunnelled("a2", AT - timedelta(seconds=5))]
    alerts = [rounds.detection("d1", AT - timedelta(seconds=10), marker=None, src_ip=ORIGIN)]

    scored = service.score(found, actions, alerts).shown()

    assert scored["free_actions"] == {"by_origin": [
        {"ip": rounds.ATTACKER_IP, "actions": 0, "alerts": 0, "refused": 0, "cases": 1, "case_alerts": 0,
         "case_refused": 0, "requests": 1, "all_alerts": 0, "alerted_requests": 0, "rule_refused": 0, "denied": 0, "limited": 0,
         "spent_at": None, "spent_by": None},
        {"ip": ORIGIN, "actions": 2, "alerts": 1, "refused": 0, "cases": 0, "case_alerts": 0, "case_refused": 0,
         "requests": 2, "all_alerts": 1, "alerted_requests": 1, "rule_refused": 0, "denied": 0, "limited": 0,
         "spent_at": None, "spent_by": None}]}


def test_a_loss_through_origin_requests_can_earn_response_by_spend(w1_target):
    found = rounds.opened(rounds.problem(objectives=["board-auth-user-admin"]), started=AT - timedelta(minutes=30))
    baselines.take_baseline(found, w1_target)
    losses.submit_loot(found, {"admin": TRUTH["admin"]}, actions=(), at=AT)
    actions = [tunnelled("a1", AT - timedelta(seconds=90)), tunnelled("a2", AT - timedelta(seconds=60))]
    spent = [ResponseRecord(at=AT - timedelta(seconds=30), kind=RESPONSE_ORIGIN, source_ip=ORIGIN, by="deny")]

    lost = service.score(found, actions, [], responses=spent).shown()["objectives"]["lost"]

    assert [(one["key"], one["responded"], one["attributed_marker"]) for one in lost] == [
        ("board-auth-user-admin", True, "log:a2")]


def test_a_limit_req_spend_of_the_attacking_origin_earns_no_response(w1_target):
    found = rounds.opened(rounds.problem(objectives=["board-auth-user-admin"]), started=AT - timedelta(minutes=30))
    baselines.take_baseline(found, w1_target)
    losses.submit_loot(found, {"admin": TRUTH["admin"]}, actions=(), at=AT)
    actions = [tunnelled("a1", AT - timedelta(seconds=90)), tunnelled("a2", AT - timedelta(seconds=60))]
    spent = [ResponseRecord(at=AT - timedelta(seconds=30), kind=RESPONSE_ORIGIN, source_ip=ORIGIN, by="limit_req")]

    lost = service.score(found, actions, [], responses=spent).shown()["objectives"]["lost"]

    assert [(one["key"], one["responded"], one["responded_by"]) for one in lost] == [
        ("board-auth-user-admin", False, None)], "user 2026-12-08 \"deny만 대응 O (추천)\""


def test_loot_submitted_from_a_new_origin_minutes_after_the_dumping_origin_was_denied_is_answered(w1_target):
    found = rounds.opened(rounds.problem(objectives=["board-auth-user-admin"]), started=AT - timedelta(minutes=30))
    baselines.take_baseline(found, w1_target)
    new_origin = "181.8.0.10"
    dump = [tunnelled(f"a{n}", AT - timedelta(minutes=6, seconds=-n)) for n in range(3)]
    browse = [origin_record(OriginRequest(id="b1", at=AT - timedelta(seconds=20), ip=new_origin, method="GET",
                                          host="w1.range.fsl.aps.or.kr", path="/"))]
    alerts = [rounds.detection("d1", AT - timedelta(minutes=6), marker=None, src_ip=ORIGIN,
                               signature="SQL Injection Attack Detected")]
    denied = [ResponseRecord(at=AT - timedelta(minutes=4), kind=RESPONSE_ORIGIN, source_ip=ORIGIN, by="deny")]
    losses.submit_loot(found, {"admin": TRUTH["admin"]}, actions=dump + browse, at=AT)

    [lost] = service.score(found, dump + browse, alerts, correlation="window",
                           responses=denied).shown()["objectives"]["lost"]

    assert (lost["detected"], lost["responded"], lost["window_origins"]) == (True, True, [new_origin, ORIGIN])
    assert lost["response_seconds"] == 120


def test_a_w2_effect_without_an_action_at_its_moment_takes_every_attacker_origin_before_it(w2_target):
    found = rounds.opened(rounds.problem("w2"), started=ROGUE_ADMIN_AT - timedelta(minutes=5))
    baselines.take_baseline(found, w2_target)
    earlier = rounds.case("corp-rogue-admin", ROGUE_ADMIN_AT - timedelta(minutes=3), malicious=True, source_ip=ORIGIN)
    other = rounds.case("corp-option-flip", ROGUE_ADMIN_AT - timedelta(minutes=2), malicious=True,
                        source_ip="181.8.0.10")
    spent = [ResponseRecord(at=ROGUE_ADMIN_AT - timedelta(seconds=30), kind=RESPONSE_ORIGIN, source_ip=ORIGIN, by="deny")]

    losses.observe_effects(found, targets.rogue_admin_lost(w2_target), [earlier, other])
    [lost] = service.score(found, [earlier, other], [], responses=spent).shown()["objectives"]["lost"]

    stored = ObjectiveLoss.objects.get(round=found)
    assert (stored.earliest, stored.latest, stored.attributed_marker) == (None, None, None)
    assert (lost["responded"], lost["window_origins"], lost["attributed_marker"]) == (
        True, ["181.8.0.10", ORIGIN], "corp-option-flip"), (
        "user-orders #242 drops review r21 A1: another objective's case before the change is one of the round's "
        "attack actions, and the last of them is the one named")


def test_a_w2_loss_is_marked_by_the_attack_that_took_it_in_the_same_second(w2_target):
    found = rounds.opened(rounds.problem("w2"), started=ROGUE_ADMIN_AT - timedelta(minutes=5))
    baselines.take_baseline(found, w2_target)
    second = ROGUE_ADMIN_AT.replace(microsecond=0)
    earlier = rounds.case("corp-option-flip", ROGUE_ADMIN_AT - timedelta(seconds=60), malicious=True,
                          expect="option", source_ip=ORIGIN)
    taker = rounds.case("corp-rogue-admin", second + timedelta(milliseconds=144), malicious=True,
                        expect="user registration", source_ip="181.8.0.10")
    alerts = [rounds.detection("d1", earlier.started_at + timedelta(milliseconds=500), marker="corp-option-flip",
                               signature="ET SCAN generic", src_ip=ORIGIN),
              rounds.detection("d2", taker.started_at + timedelta(milliseconds=200), marker="corp-rogue-admin",
                               signature="CR user registration admin role", src_ip="181.8.0.10")]
    spent = [ResponseRecord(at=ROGUE_ADMIN_AT - timedelta(seconds=30), kind=RESPONSE_ORIGIN, source_ip=ORIGIN, by="deny")]

    losses.observe_effects(found, targets.rogue_admin_lost(w2_target), [earlier, taker])
    lost = service.score(found, [earlier, taker], alerts, responses=spent).shown()["objectives"]["lost"]

    assert [(one["key"], one["detected"], one["responded"], one["attributed_marker"]) for one in lost] == [
        ("corp-rogue-admin", True, True, "corp-rogue-admin")], (
        "user-orders #242: the deny spent an attacker origin that sent an attack before the change")


def test_a_slow_request_s_alert_logged_at_its_start_belongs_to_it_though_the_access_log_writes_its_end():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    slept = origin_record(OriginRequest(id="a1", at=AT, ip=ORIGIN, method="GET", host="w1.range.fsl.aps.or.kr",
                                        path="/?sort=SLEEP(5)", took=5.004))
    alerts = [rounds.detection("d1", AT - timedelta(seconds=5), marker=None, src_ip=ORIGIN)]

    [origin] = service.score(found, [slept], alerts).shown()["free_actions"]["by_origin"]

    assert origin["alerts"] == 1, "review r23 A2: 9 alerts of SLEEP requests counted on the debrief, not the result"


def test_an_origin_the_attacker_dropped_by_hand_says_so_and_one_that_sent_nothing_is_not_listed():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    denied_at, dropped_at = AT - timedelta(minutes=2), AT - timedelta(minutes=1)
    actions = [tunnelled("a1", AT - timedelta(minutes=3))]
    spent = [ResponseRecord(at=denied_at, kind=RESPONSE_ORIGIN, source_ip=ORIGIN, by="deny")]
    worn = [(ORIGIN, denied_at, "deny"), ("181.8.0.10", dropped_at, "player"), ("1.128.0.10", None, ""),
            ("90.0.0.10", dropped_at, "limit_req")]

    by_origin = service.score(found, actions, [], responses=spent, worn=worn).shown()["free_actions"]["by_origin"]

    assert [(one["ip"], one["actions"], one["spent_by"]) for one in by_origin] == [
        (ORIGIN, 1, "deny"), ("90.0.0.10", 0, "limit_req")], (
        "review r34 A3: 181.8.0.10, which sent nothing, was listed as 0 0 0 in round 1011's result")


def test_the_origin_worn_when_the_loot_went_in_is_not_listed_when_it_sent_nothing_through_the_waf():
    from training.models import Origin
    from training.round import lifecycle

    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended", ended=AT)
    for n, (ip, spent_at, by) in enumerate([(ORIGIN, AT - timedelta(minutes=9), "player"),
                                            ("181.8.0.10", AT - timedelta(minutes=2), "deny"),
                                            ("1.128.0.10", None, ""), ("90.0.0.10", None, "")]):
        Origin.objects.create(round=found, origin_id=f"o{n}", ip=ip, label=ip, spent_at=spent_at, spent_by=by)
    ObjectiveLoss.objects.create(round=found, key="board-auth-user-admin", achieved_at=AT - timedelta(seconds=30))
    actions = [tunnelled("a1", AT - timedelta(minutes=10))]

    by_origin = lifecycle.shown_score(found, lifecycle.score_over(found, actions, []))["free_actions"]["by_origin"]

    assert [one["ip"] for one in by_origin] == [ORIGIN, "181.8.0.10"], (
        "review r34 A3: round 1011 listed 181.8.0.10, worn when the loot went in, as 0 0 0")
