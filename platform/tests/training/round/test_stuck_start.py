from datetime import timedelta

import pytest
from django.utils import timezone

from telemetry.models import Event
from tests.training.round.conftest import pvp
from training.models import Allocation, Round
from training.round import deadlines
from training.round import due
from training.round import lifecycle as service

STARTING_TOO_LONG = timedelta(minutes=15)


def cut_while_starting(allocation, attacker, defender, monkeypatch):
    found = pvp(allocation, attacker, defender)

    def process_died(one):
        raise SystemExit("platform container recreated")

    with monkeypatch.context() as cut:
        cut.setattr(service.defence, "apply_posture", process_died)
        with pytest.raises(SystemExit):
            service.start_round(found)
    assert Round.objects.get(pk=found.pk).phase == "starting"
    return found


def passed(monkeypatch, allocation, by: timedelta):
    later = timezone.now() + by
    Allocation.objects.filter(pk=allocation.pk).update(expires_at=later + timedelta(minutes=30))
    monkeypatch.setattr(timezone, "now", lambda: later)


def test_a_start_cut_by_a_process_death_goes_back_to_created_and_starts_again(allocation, learner, other,
                                                                              monkeypatch):
    found = cut_while_starting(allocation, other, learner, monkeypatch)
    assert deadlines.timers.armed_at(deadlines.start_abandoned(found.pk)) is not None
    passed(monkeypatch, allocation, STARTING_TOO_LONG + timedelta(seconds=1))

    due.arm_from_store()

    back = Round.objects.get(pk=found.pk)
    assert (back.phase, back.started, back.ends_at) == ("created", None, None)
    assert Event.objects.filter(round_id=back.pk).order_by("pk").last().kind == "round.start_refused"
    assert service.start_round(back).phase == "running"


def test_a_start_inside_its_fifteen_minutes_is_left_starting(allocation, learner, other, monkeypatch):
    found = cut_while_starting(allocation, other, learner, monkeypatch)
    passed(monkeypatch, allocation, STARTING_TOO_LONG - timedelta(seconds=1))

    due.arm_from_store()

    assert Round.objects.get(pk=found.pk).phase == "starting"
