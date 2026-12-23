import copy
import io
from datetime import datetime, timezone

import pytest
from django.core.management import CommandError, call_command

from scoring.models import ObjectiveLoss
from telemetry.models import Detection, Event
from tests import examples, rounds
from training.models import Action, Allocation, Player, Problem, Round, RoundRecord, Wargame, WargameVersion

AT = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
OF_A_ROUND = (Player, Action, Event, Detection, ObjectiveLoss)


@pytest.fixture
def scratch(as_staff, settings, tmp_path) -> str:
    settings.CR_PROBES = tmp_path / "probes"
    answer = as_staff.post("/api/staff/wargames/", {"wargame": {"name": "Scratch shop", "lead": "", "about": ""},
                                                    "document": copy.deepcopy(examples.exported("w2")["document"])},
                           format="json")
    made = answer.json()["id"]
    WargameVersion.objects.filter(wargame_id=made).update(check_state="passed")
    for wargame in ("w1", made):
        (settings.CR_PROBES / wargame / "v1").mkdir(parents=True)
    return made


def played(wargame: str, attack=None, defence=None) -> Round:
    problem = rounds.problem(wargame)
    found = rounds.opened(problem, opened_by=attack, phase="ended", started=AT, ended=AT)
    for side, user in (("attack", attack), ("defence", defence)):
        Player.objects.create(round=found, side=side, client="human" if user else "bot", user=user,
                              username=user.username if user else "")
    Action.objects.create(round=found, player=found.players.get(side="attack"), kind="request", marker=f"m{found.pk}",
                          correlation="marker", started=AT, ended=AT)
    Event.objects.create(round_id=found.pk, kind="round.started", body={})
    Detection.objects.create(round=found, detection_id=f"d{found.pk}", engine="ids", timestamp=AT)
    ObjectiveLoss.objects.create(round=found, key="club-board-admin", name="rogue admin", achieved_at=AT)
    Allocation.objects.filter(pk=found.allocation_id).update(closed=AT)
    RoundRecord.objects.create(round_number=found.pk, wargame_id=wargame, problem=problem, matchup=found.matchup,
                               attack_user=attack, defence_user=defence, started=AT, ended=AT,
                               attack_username=attack.username if attack else "",
                               defence_username=defence.username if defence else "")
    return found


def removed(wargame: str) -> str:
    said = io.StringIO()
    call_command("remove_scratch_wargame", wargame, stdout=said)
    return said.getvalue()


def test_a_wargame_only_staff_and_bots_played_is_removed_whole_and_gives_its_number_back(
        as_staff, staff, make_user, settings, scratch):
    kept = played("w1", attack=make_user("a-learner"))
    Allocation.objects.filter(pk=kept.allocation_id).update(closed=None)
    played(scratch, attack=staff, defence=make_user("second-operator", staff=True))
    played(scratch)
    left_open = played(scratch, attack=staff)
    left_open.players.filter(side="defence").update(client="human")
    Allocation.objects.create(wargame_id=scratch, purpose="check", slot=2, expires_at=AT, closed=AT, checked_version=1)
    Wargame.objects.filter(pk=scratch).update(deleted=AT)

    said = removed(scratch)

    assert said.startswith(f"removed {scratch} (versions 1, problems 3, allocations 4, rounds 3, round records 3, events 3)")
    assert list(Wargame.objects.values_list("pk", flat=True)) == ["w1", "w2"]
    assert list(Round.objects.all()) == [kept] and list(Allocation.objects.all()) == [kept.allocation]
    assert set(Problem.objects.values_list("wargame", flat=True)) == {"w1"}
    assert list(RoundRecord.objects.values_list("round_number", flat=True)) == [kept.pk]
    assert {model: set(model.objects.values_list("round_id", flat=True)) for model in OF_A_ROUND} == {
        model: {kept.pk} for model in OF_A_ROUND}
    assert [folder.name for folder in settings.CR_PROBES.iterdir()] == ["w1"]
    assert as_staff.post("/api/staff/wargames/", examples.exported("w2"), format="json").json()["id"] == scratch


@pytest.mark.parametrize("gone", [
    lambda number: RoundRecord.objects.filter(round_number=number), lambda number: Round.objects.filter(pk=number)],
    ids=["its seat left", "its record left"])
def test_a_wargame_a_learner_played_is_kept_and_the_round_is_named_once_the_account_is_deleted(
        staff, learner, scratch, gone):
    by_staff, by_learner = played(scratch, attack=staff), played(scratch, attack=learner, defence=staff)
    numbers = by_staff.pk, by_learner.pk
    gone(by_learner.pk).delete()
    learner.delete()

    with pytest.raises(CommandError) as refused:
        removed(scratch)

    assert f"round {numbers[1]}: attack learner (account deleted)" in str(refused.value)
    assert f"round {numbers[0]}" not in str(refused.value)
    assert Wargame.objects.filter(pk=scratch).exists() and Round.objects.filter(pk=numbers[0]).exists()
    assert RoundRecord.objects.filter(round_number=numbers[0]).exists()


def test_a_wargame_with_an_open_range_is_kept_and_an_unknown_one_is_named(scratch):
    held = Allocation.objects.create(wargame_id=scratch, purpose="try", slot=3, expires_at=AT, checked_version=1)

    with pytest.raises(CommandError, match=f"allocation {held.pk} "):
        removed(scratch)
    with pytest.raises(CommandError, match="no wargame w9"):
        removed("w9")

    assert Wargame.objects.filter(pk=scratch).exists()


def test_a_wargame_whose_check_runs_is_kept(scratch):
    WargameVersion.objects.filter(wargame_id=scratch).update(check_result={"state": "running", "allocation": None})

    with pytest.raises(CommandError, match="the check of version 1 is running"):
        removed(scratch)

    assert Wargame.objects.filter(pk=scratch).exists()
