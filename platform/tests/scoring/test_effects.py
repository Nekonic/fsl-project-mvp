import json
from datetime import datetime, timedelta, timezone

import pytest

from scoring import baseline as baselines
from scoring import effect, losses
from scoring.models import ObjectiveLoss
from telemetry import events as log
from telemetry.events import Viewer
from testing.fakes import FakeRunner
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


def check_printing(*lost):
    return FakeRunner().answer("stat -c", "root 700").answer("timeout 120 /opt/range/check",
                                                              json.dumps({"lost": list(lost)}))


def test_an_objective_the_check_prints_more_than_once_falls_at_the_earliest_time_it_printed():
    printed = [{"objective": "rogue_admin", "at": f"2026-10-04T09:{minute}:00+00:00", "evidence": f"seen at {minute}"}
               for minute in ("45", "42", "47")]

    [one] = effect.lost(check_printing(*printed), {"rogue_admin"})

    assert (one.at, one.evidence) == (datetime(2026, 10, 4, 9, 42, tzinfo=timezone.utc), "seen at 42")


def test_a_check_that_prints_a_loss_that_is_no_object_leaves_the_target_s_state_unavailable():
    with pytest.raises(effect.StateUnavailable):
        effect.lost(check_printing("rogue_admin"), {"rogue_admin"})
