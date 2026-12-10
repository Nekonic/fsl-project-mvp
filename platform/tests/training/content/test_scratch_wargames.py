import copy
import io
from datetime import datetime, timezone

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone as django_time

from scoring.models import ObjectiveLoss
from telemetry.models import Detection, Event
from tests import rounds
from tests.training.content.conftest import example
from training.models import (Action, Allocation, Player, Posture, Problem, Round, RoundRecord, RoundSetup, Wargame,
                             WargameVersion)

SCRATCH = {"name": "Scratch shop", "lead": "nginx", "about": "A shop made to try the screen."}
AT = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)


def made_scratch(as_staff) -> str:
    answer = as_staff.post("/api/staff/wargames/", {"wargame": dict(SCRATCH),
                                                    "document": copy.deepcopy(example("w2")["document"])},
                           format="json")
    assert answer.status_code == 201, answer.content
    made = answer.json()["id"]
    WargameVersion.objects.filter(wargame_id=made).update(check_state="passed")
    return made


def played(wargame: str, attack=None, defence=None, *, keep_record: bool = True) -> Round:
    problem = rounds.problem(wargame)
    found = rounds.opened(problem, opened_by=attack, phase="ended", started=AT, ended=AT)
    for side, user in (("attack", attack), ("defence", defence)):
        if user is None:
            rounds.playing(found, side, bot_name="claude-haiku-5-5")
        else:
            Player.objects.create(round=found, side=side, client="human", user=user, username=user.username)
    attacker = Player.objects.get(round=found, side="attack")
    Action.objects.create(round=found, player=attacker, kind="request", marker=f"m{found.pk}", correlation="marker",
                          started=AT, ended=AT)
    Event.objects.create(round_id=found.pk, kind="round.started", body={})
    Detection.objects.create(round=found, detection_id=f"d{found.pk}", engine="ids", timestamp=AT)
    ObjectiveLoss.objects.create(round=found, key="corp-rogue-admin", name="rogue admin", achieved_at=AT)
    Allocation.objects.filter(pk=found.allocation_id).update(closed=django_time.now())
    if keep_record:
        RoundRecord.objects.create(
            round_number=found.pk, wargame_id=wargame, problem=problem, matchup=found.matchup,
            attack_user=attack, defence_user=defence, attack_username=getattr(attack, "username", ""),
            defence_username=getattr(defence, "username", ""), started=AT, ended=AT)
    return found


def removed(wargame: str) -> str:
    said = io.StringIO()
    call_command("remove_scratch_wargame", wargame, stdout=said)
    return said.getvalue()


def refused(wargame: str) -> str:
    with pytest.raises(CommandError) as raised:
        removed(wargame)
    return str(raised.value)


def nothing_names(wargame: str, round_ids: list[int]) -> None:
    assert not Wargame.objects.filter(pk=wargame).exists()
    assert not WargameVersion.objects.filter(wargame_id=wargame).exists()
    assert not Problem.objects.filter(wargame_id=wargame).exists()
    assert not RoundSetup.objects.filter(problem__wargame_id=wargame).exists()
    assert not Posture.objects.filter(wargame_id=wargame).exists()
    assert not Allocation.objects.filter(wargame_id=wargame).exists()
    assert not RoundRecord.objects.filter(wargame_id=wargame).exists()
    assert not RoundRecord.objects.filter(round_number__in=round_ids).exists()
    assert not Round.objects.filter(pk__in=round_ids).exists()
    assert not Player.objects.filter(round_id__in=round_ids).exists()
    assert not Event.objects.filter(round_id__in=round_ids).exists()
    assert not Detection.objects.filter(round_id__in=round_ids).exists()
    assert not ObjectiveLoss.objects.filter(round_id__in=round_ids).exists()


def test_a_wargame_only_staff_and_bots_played_is_removed_whole_and_its_number_comes_back(
        source, as_staff, staff, make_user, settings, tmp_path):
    settings.CR_PROBES = tmp_path / "probes"
    scratch = made_scratch(as_staff)
    (settings.CR_PROBES / scratch / "v1").mkdir(parents=True)
    other_staff = make_user("second-operator", staff=True)
    by_staff = played(scratch, attack=staff)
    staff_pair = played(scratch, attack=staff, defence=other_staff)
    bots_only = played(scratch, keep_record=False)
    kept_w1 = played("w1", attack=staff)
    Allocation.objects.create(wargame_id=scratch, purpose="check", slot=2, expires_at=django_time.now(),
                              closed=django_time.now(), checked_version=1)

    said = removed(scratch)

    nothing_names(scratch, [by_staff.pk, staff_pair.pk, bots_only.pk])
    assert not (settings.CR_PROBES / scratch).exists()
    assert f"removed {scratch} (" in said and "rounds 3," in said and "round records 2," in said
    assert Round.objects.filter(pk=kept_w1.pk).exists() and RoundRecord.objects.filter(round_number=kept_w1.pk).exists()
    assert Problem.objects.filter(wargame_id="w1").exists()
    assert made_scratch(as_staff) == scratch


def test_a_wargame_a_learner_played_is_kept_and_its_rounds_are_named(source, as_staff, staff, learner):
    scratch = made_scratch(as_staff)
    by_staff = played(scratch, attack=staff)
    by_learner = played(scratch, attack=staff, defence=learner)

    said = refused(scratch)

    assert f"round {by_learner.pk}" in said and "defence learner" in said
    assert f"round {by_staff.pk}" not in said
    assert Wargame.objects.filter(pk=scratch).exists()
    assert Round.objects.filter(pk=by_staff.pk).exists() and RoundRecord.objects.filter(round_number=by_learner.pk).exists()


def test_a_round_kept_only_as_its_record_still_counts_a_learner(source, as_staff, learner):
    scratch = made_scratch(as_staff)
    gone = played(scratch, attack=learner)
    Round.objects.filter(pk=gone.pk).delete()

    said = refused(scratch)

    assert f"round {gone.pk}" in said and "attack learner" in said
    assert RoundRecord.objects.filter(round_number=gone.pk).exists()


def test_a_seat_whose_account_was_deleted_is_not_taken_for_staff(source, as_staff, make_user):
    scratch = made_scratch(as_staff)
    leaving = make_user("left-the-club")
    gone = played(scratch, attack=leaving)
    leaving.delete()

    said = refused(scratch)

    assert f"round {gone.pk}" in said and "left-the-club" in said
    assert Wargame.objects.filter(pk=scratch).exists()


def test_a_seat_nobody_took_is_an_empty_seat_not_a_deleted_learner(source, as_staff, staff):
    scratch = made_scratch(as_staff)
    left_open = played(scratch, attack=staff)
    Player.objects.filter(round=left_open, side="defence").delete()
    Player.objects.create(round=left_open, side="defence", client="human")

    said = removed(scratch)

    assert f"removed {scratch} (" in said
    nothing_names(scratch, [left_open.pk])


def test_a_wargame_with_an_open_range_is_kept_until_the_range_is_returned(source, as_staff, staff):
    scratch = made_scratch(as_staff)
    held = Allocation.objects.create(wargame_id=scratch, purpose="try", slot=3, expires_at=django_time.now(),
                                     checked_version=1)

    said = refused(scratch)

    assert f"allocation {held.pk}" in said
    assert Wargame.objects.filter(pk=scratch).exists()


def test_a_wargame_deleted_on_the_screen_after_a_staff_round_can_still_be_removed_whole(source, as_staff, staff):
    scratch = made_scratch(as_staff)
    by_staff = played(scratch, attack=staff)
    Wargame.objects.filter(pk=scratch).update(deleted=django_time.now())

    removed(scratch)

    nothing_names(scratch, [by_staff.pk])
    assert made_scratch(as_staff) == scratch


def test_an_unknown_wargame_is_named_as_unknown(db):
    assert "w9" in refused("w9")
