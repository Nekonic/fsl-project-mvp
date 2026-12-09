from datetime import timedelta

import pytest

from scoring import baseline as baselines
from scoring import losses
from scoring.models import ObjectiveLoss
from telemetry import events as log
from telemetry.events import Viewer
from tests import rounds
from tests.scoring.targets import ROGUE_ADMIN_AT, rogue_admin_lost

pytestmark = pytest.mark.django_db


def started(corp_target):
    found = rounds.opened(rounds.problem("w2"), started=ROGUE_ADMIN_AT - timedelta(minutes=5))
    baselines.take_baseline(found, corp_target)
    rogue_admin_lost(corp_target)
    return found


def test_a_rogue_admin_the_target_recorded_during_an_attack_action_loses_the_objective(corp_target):
    found = started(corp_target)
    attack = rounds.action("act-3", ROGUE_ADMIN_AT - timedelta(seconds=2), seconds=4)

    fell = losses.observe_effects(found, corp_target, [attack])

    assert [fallen.key for fallen in fell] == ["corp-rogue-admin"]
    stored = ObjectiveLoss.objects.get(round=found)
    assert stored.attributed_marker == "act-3" and stored.achieved_at == ROGUE_ADMIN_AT
    assert [event["body"]["key"] for event in log.after(found.pk, 0, Viewer(staff=True)).events
            if event["kind"] == "objective.lost"] == ["corp-rogue-admin"]


def test_a_change_inside_two_attack_actions_spans_both_and_names_the_latest(corp_target):
    found = started(corp_target)
    long_run = rounds.action("act-1", ROGUE_ADMIN_AT - timedelta(seconds=30), seconds=40)
    attack = rounds.action("act-3", ROGUE_ADMIN_AT - timedelta(seconds=2), seconds=4)

    losses.observe_effects(found, corp_target, [attack, long_run])

    stored = ObjectiveLoss.objects.get(round=found)
    assert stored.attributed_marker == "act-3"
    assert stored.earliest < long_run.started_at and stored.latest > long_run.ended_at


def test_observing_again_loses_nothing_new(corp_target):
    found = started(corp_target)
    attack = rounds.action("act-3", ROGUE_ADMIN_AT - timedelta(seconds=2), seconds=4)
    losses.observe_effects(found, corp_target, [attack])

    assert losses.observe_effects(found, corp_target, [attack]) == ()
    assert ObjectiveLoss.objects.filter(round=found).count() == 1


def test_a_change_no_attack_action_overlaps_loses_the_objective_unattributed(corp_target):
    found = started(corp_target)
    benign = rounds.case("customer", ROGUE_ADMIN_AT - timedelta(seconds=1), malicious=False, seconds=3)
    earlier = rounds.action("act-1", ROGUE_ADMIN_AT - timedelta(minutes=3))

    fell = losses.observe_effects(found, corp_target, [benign, earlier])

    assert [fallen.key for fallen in fell] == ["corp-rogue-admin"]
    stored = ObjectiveLoss.objects.get(round=found)
    assert stored.attributed_marker is None and stored.achieved_at == ROGUE_ADMIN_AT


def test_a_board_round_has_no_check_to_run(board_target):
    found = rounds.opened(rounds.problem())
    baselines.take_baseline(found, board_target)
    board_target.reached.clear()

    assert losses.observe_effects(found, board_target, []) == ()
    assert board_target.reached == []
