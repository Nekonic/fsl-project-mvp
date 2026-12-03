from datetime import datetime, timedelta, timezone

import pytest

from domain.scoring.objectives import CLOCK_SKEW
from domain.types import RESPONSE_ORIGIN, ResponseRecord
from scoring import baseline as baselines
from scoring import losses
from scoring import score as service
from scoring.models import ObjectiveLoss
from telemetry.waf_log import OriginRequest
from tests import rounds
from tests.scoring.targets import ROGUE_ADMIN_AT, TRUTH
from training.attack.actions import origin_record

pytestmark = pytest.mark.django_db

AT = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
ORIGIN = "5.188.10.10"
SQLI = "board-sqli-search"


def tunnelled(doc_id, at):
    return origin_record(OriginRequest(id=doc_id, at=at, ip=ORIGIN, method="GET", host="board.com",
                                       path="/search/?q=%27+or+1%3D1--"))


def test_an_origin_request_is_a_free_action():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    actions = [rounds.case(SQLI, AT - timedelta(seconds=20), malicious=True, expect="sql injection"),
               tunnelled("a1", AT - timedelta(seconds=10)), tunnelled("a2", AT - timedelta(seconds=5))]
    alerts = [rounds.detection("d1", AT - timedelta(seconds=10), marker=None, src_ip=ORIGIN)]

    scored = service.score(found, actions, alerts).shown()

    assert scored["free_actions"] == {"by_origin": [
        {"ip": rounds.ATTACKER_IP, "actions": 0, "alerts": 0, "refused": 0, "cases": 1, "case_alerts": 0,
         "case_refused": 0, "spent_at": None, "spent_by": None},
        {"ip": ORIGIN, "actions": 2, "alerts": 1, "refused": 0, "cases": 0, "case_alerts": 0, "case_refused": 0,
         "spent_at": None, "spent_by": None}]}


def test_a_loss_through_origin_requests_can_earn_response_by_spend(board_target):
    found = rounds.opened(rounds.problem(objectives=["board-auth-user-admin"]), started=AT - timedelta(minutes=30))
    baselines.take_baseline(found, board_target)
    losses.submit_loot(found, {"admin": TRUTH["admin"]}, actions=(), at=AT)
    actions = [tunnelled("a1", AT - timedelta(seconds=90)), tunnelled("a2", AT - timedelta(seconds=60))]
    spent = [ResponseRecord(at=AT - timedelta(seconds=30), kind=RESPONSE_ORIGIN, source_ip=ORIGIN)]

    lost = service.score(found, actions, [], responses=spent).shown()["objectives"]["lost"]

    assert [(one["key"], one["responded"], one["attributed_marker"]) for one in lost] == [
        ("board-auth-user-admin", True, "log:a2")]


def test_loot_submitted_from_a_new_origin_minutes_after_the_dumping_origin_was_denied_is_answered(board_target):
    found = rounds.opened(rounds.problem(objectives=["board-auth-user-admin"]), started=AT - timedelta(minutes=30))
    baselines.take_baseline(found, board_target)
    new_origin = "181.8.0.10"
    dump = [tunnelled(f"a{n}", AT - timedelta(minutes=6, seconds=-n)) for n in range(3)]
    browse = [origin_record(OriginRequest(id="b1", at=AT - timedelta(seconds=20), ip=new_origin, method="GET",
                                          host="board.com", path="/"))]
    alerts = [rounds.detection("d1", AT - timedelta(minutes=6), marker=None, src_ip=ORIGIN,
                               signature="SQL Injection Attack Detected")]
    denied = [ResponseRecord(at=AT - timedelta(minutes=4), kind=RESPONSE_ORIGIN, source_ip=ORIGIN)]
    losses.submit_loot(found, {"admin": TRUTH["admin"]}, actions=dump + browse, at=AT)

    [lost] = service.score(found, dump + browse, alerts, correlation="window",
                           responses=denied).shown()["objectives"]["lost"]

    assert (lost["detected"], lost["responded"], lost["window_origins"], lost["missed"]) == (
        True, True, [ORIGIN], [])
    assert lost["response_seconds"] == 120.0


def test_a_corp_effect_without_an_action_at_its_moment_takes_the_attacking_origins(corp_target):
    found = rounds.opened(rounds.problem("corp"), started=ROGUE_ADMIN_AT - timedelta(minutes=5))
    baselines.take_baseline(found, corp_target)
    earlier = rounds.case("corp-rogue-admin", ROGUE_ADMIN_AT - timedelta(minutes=3), malicious=True, source_ip=ORIGIN)
    other = rounds.case("corp-option-flip", ROGUE_ADMIN_AT - timedelta(minutes=2), malicious=True,
                        source_ip="181.8.0.10")
    spent = [ResponseRecord(at=ROGUE_ADMIN_AT - timedelta(seconds=30), kind=RESPONSE_ORIGIN, source_ip=ORIGIN)]

    losses.observe_effects(found, corp_target, [earlier, other])
    [lost] = service.score(found, [earlier, other], [], responses=spent).shown()["objectives"]["lost"]

    stored = ObjectiveLoss.objects.get(round=found)
    assert (stored.earliest, stored.latest, stored.attributed_marker) == (None, None, None)
    assert (lost["responded"], lost["window_origins"], lost["attributed_marker"]) == (
        True, [ORIGIN], "corp-rogue-admin"), "another objective's case is not this objective's attack"


def test_a_corp_loss_is_marked_by_the_attack_that_took_it_in_the_same_second(corp_target):
    found = rounds.opened(rounds.problem("corp"), started=ROGUE_ADMIN_AT - timedelta(minutes=5))
    baselines.take_baseline(found, corp_target)
    second = ROGUE_ADMIN_AT.replace(microsecond=0)
    earlier = rounds.case("corp-option-flip", ROGUE_ADMIN_AT - timedelta(seconds=60), malicious=True,
                          expect="option", source_ip=ORIGIN)
    taker = rounds.case("corp-rogue-admin", second + timedelta(milliseconds=144), malicious=True,
                        expect="user registration", source_ip="181.8.0.10")
    alerts = [rounds.detection("d1", earlier.started_at + timedelta(milliseconds=500), marker="corp-option-flip",
                               signature="ET SCAN generic", src_ip=ORIGIN),
              rounds.detection("d2", taker.started_at + timedelta(milliseconds=200), marker="corp-rogue-admin",
                               signature="CR corp user registration admin role", src_ip="181.8.0.10")]
    spent = [ResponseRecord(at=ROGUE_ADMIN_AT - timedelta(seconds=30), kind=RESPONSE_ORIGIN, source_ip=ORIGIN)]

    losses.observe_effects(found, corp_target, [earlier, taker])
    lost = service.score(found, [earlier, taker], alerts, responses=spent).shown()["objectives"]["lost"]

    assert [(one["key"], one["detected"], one["responded"], one["attributed_marker"]) for one in lost] == [
        ("corp-rogue-admin", True, False, "corp-rogue-admin")]


def test_a_slow_request_s_alert_logged_at_its_start_belongs_to_it_though_the_access_log_writes_its_end():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    slept = origin_record(OriginRequest(id="a1", at=AT, ip=ORIGIN, method="GET", host="board.com",
                                        path="/?sort=SLEEP(5)", took=5.004))
    alerts = [rounds.detection("d1", AT - timedelta(seconds=5), marker=None, src_ip=ORIGIN)]

    [origin] = service.score(found, [slept], alerts).shown()["free_actions"]["by_origin"]

    assert origin["alerts"] == 1, "review r23 A2: 9 alerts of SLEEP requests counted on the debrief, not the result"


def test_every_origin_worn_is_listed_and_one_the_attacker_dropped_by_hand_says_so():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    denied_at, dropped_at = AT - timedelta(minutes=2), AT - timedelta(minutes=1)
    actions = [tunnelled("a1", AT - timedelta(minutes=3))]
    spent = [ResponseRecord(at=denied_at, kind=RESPONSE_ORIGIN, source_ip=ORIGIN, by="deny")]
    worn = [(ORIGIN, denied_at, "deny"), ("181.8.0.10", dropped_at, "player"), ("1.128.0.10", None, "")]

    by_origin = service.score(found, actions, [], responses=spent, worn=worn).shown()["free_actions"]["by_origin"]

    assert [(one["ip"], one["actions"], one["spent_by"]) for one in by_origin] == [
        ("181.8.0.10", 0, "player"), (ORIGIN, 1, "deny")], (
        "review r23 A6: 181.8.0.10, dropped by hand with no request, was missing from the result")
