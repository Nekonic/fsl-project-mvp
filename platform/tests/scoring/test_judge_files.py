import json
from datetime import datetime, timedelta, timezone

import pytest

from cr import errors
from scoring import baseline as baselines
from scoring import losses
from scoring.models import ObjectiveLoss
from telemetry import events as log
from telemetry.events import Viewer
from sandbox.runner import Drifted, RangeUnavailable
from testing.fakes import FakeRunner, FakeTarget
from tests import examples, rounds
from tests.training.content.conftest import copied_source
from training.content import catalog
from training.content import wargames as stored
from training.round import lifecycle

pytestmark = pytest.mark.django_db

AT = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)
RUN_RESET = "timeout 120 /opt/range/reset"
RUN_CHECK = "timeout 120 /opt/range/check"
VALUES = {"admin": "pbkdf2$admin", "jiwoo": "pbkdf2$jiwoo", "minsu": "pbkdf2$minsu"}
OBJECTIVES = [
    {"key": "some", "name": "some accounts", "judge": "values_any"},
    {"key": "admin", "name": "the admin account", "judge": "values_account", "account": "admin"},
    {"key": "all", "name": "every account", "judge": "values_all"},
    {"key": "rogue", "name": "a rogue admin", "judge": "check", "check": "rogue-admin"},
]


def judged_wargame(source, judge_files=("reset", "check"), tiers=OBJECTIVES):
    examples.stored_as("w2", judge_files=list(judge_files), objectives=list(tiers), missions=[])


@pytest.fixture
def source(tmp_path, settings):
    made = copied_source(tmp_path / "source")
    settings.CR_SOURCE = made
    return made


@pytest.fixture
def judged(source):
    judged_wargame(source)
    return source


def site(reset=None, check=None, owner="root 700", reset_exit=0, check_exit=0) -> FakeRunner:
    runner = FakeRunner()
    runner.answer(RUN_RESET, json.dumps({"values": VALUES}) if reset is None else reset, reset_exit)
    runner.answer(RUN_CHECK, json.dumps({"lost": []}) if check is None else check, check_exit)
    return runner.answer("stat -c", owner)


def lost_now(*entries) -> str:
    return json.dumps({"lost": [{"objective": name, "at": at.isoformat(), "evidence": evidence}
                                for name, at, evidence in entries]})


def opened(target, started=AT - timedelta(minutes=30), ends_at=None):
    found = rounds.opened(rounds.problem("w2"), started=started)
    if ends_at is not None:
        found.ends_at = ends_at
        found.save(update_fields=["ends_at"])
    baselines.take_baseline(found, target)
    return found


def test_reset_runs_as_root_on_the_site_with_no_input_inside_120_seconds_and_its_values_are_the_baseline(judged):
    runner = site()
    target = FakeTarget({"site": runner})

    found = opened(target)

    found.refresh_from_db()
    assert found.baseline == {"values": VALUES, "fallen": []}
    assert set(target.reached) == {"site"}
    ran = runner.matching("timeout 120 /opt/range/reset")
    assert len(ran) == 1 and ran[0].stdin is None and ran[0].timeout >= 120
    assert runner.matching("stat -c %U %a /opt/range/reset")
    assert found.snapshot["wargame"]["judge_files"] == ["reset", "check"]


def test_taken_loot_is_matched_against_the_reset_values_by_each_values_judge(judged):
    found = opened(FakeTarget({"site": site()}))

    some = losses.submit_loot(found, {"jiwoo": VALUES["jiwoo"]}, at=AT)
    admin = losses.submit_loot(found, {"admin": VALUES["admin"]}, at=AT + timedelta(seconds=1))
    every = losses.submit_loot(found, dict(VALUES), at=AT + timedelta(seconds=2))

    assert [one.key for one in some.fell] == ["some"]
    assert [one.key for one in admin.fell] == ["admin"]
    assert [one.key for one in every.fell] == ["all"]
    assert losses.loot_keys(found) == {"some", "admin", "all"}


def test_loot_falls_only_by_the_judge_each_objective_names_whatever_else_its_rule_carries(judged):
    found = opened(FakeTarget({"site": site()}))
    for objective in found.snapshot["objectives"]:
        if objective["key"] in ("rogue", "admin"):
            objective["rule"]["min_matched"] = 1
        if objective["key"] == "rogue":
            objective["rule"]["account"] = "jiwoo"
    found.save(update_fields=["snapshot"])

    taken = losses.submit_loot(found, {"jiwoo": VALUES["jiwoo"]}, at=AT)

    assert [one.key for one in taken.fell] == ["some"]
    assert losses.loot_keys(found) == {"some", "admin", "all"}


def test_a_wrong_value_loses_nothing(judged):
    found = opened(FakeTarget({"site": site()}))

    verdict = losses.submit_loot(found, {"admin": "guessed"}, at=AT)

    assert verdict.refused == "no_match" and not ObjectiveLoss.objects.filter(round=found).exists()


@pytest.mark.parametrize("reset, exit_code, said", [
    ("Traceback: no database", 0, "printed no JSON"),
    (json.dumps({"values": VALUES}), 1, "exited 1"),
    (json.dumps({"passwords": VALUES}), 0, "printed no"),
    (json.dumps({"values": {"admin": ""}}), 0, "non-empty"),
    (json.dumps({"values": {"admin": 7}}), 0, "non-empty"),
    ("still waiting", 124, "did not finish within 120 s"),
])
def test_a_reset_that_prints_no_values_leaves_the_ground_truth_unavailable_with_its_output(judged, reset, exit_code,
                                                                                           said):
    found = rounds.opened(rounds.problem("w2"))

    with pytest.raises(errors.Unavailable) as refused:
        baselines.take_baseline(found, FakeTarget({"site": site(reset=reset, reset_exit=exit_code)}))

    found.refresh_from_db()
    assert refused.value.code == "ground_truth_unavailable" and said in str(refused.value)
    assert reset[-20:] in str(refused.value)
    assert found.baseline is None


@pytest.mark.parametrize("owner", ["www-data 700", "root 722", "root 757"])
def test_a_judge_file_someone_besides_root_may_change_is_not_run(judged, owner):
    runner = site(owner=owner)

    with pytest.raises(errors.Unavailable) as refused:
        baselines.take_baseline(rounds.opened(rounds.problem("w2")), FakeTarget({"site": runner}))

    assert refused.value.code == "ground_truth_unavailable"
    assert not runner.matching("timeout 120")


def test_a_reset_without_the_named_account_leaves_the_ground_truth_unavailable(judged):
    reset = json.dumps({"values": {"jiwoo": VALUES["jiwoo"]}})

    with pytest.raises(errors.Unavailable) as refused:
        baselines.take_baseline(rounds.opened(rounds.problem("w2")), FakeTarget({"site": site(reset=reset)}))

    assert "no value for admin" in str(refused.value)


def test_a_loss_check_prints_during_an_attack_is_lost_with_its_window_and_evidence(judged):
    runner = site()
    target = FakeTarget({"site": runner})
    found = opened(target)
    attack = rounds.action("act-3", AT - timedelta(seconds=2), seconds=4)
    runner.answer(RUN_CHECK, lost_now(("rogue-admin", AT, "user 7 became administrator")))

    fell = losses.observe_effects(found, target, [attack])

    assert [one.key for one in fell] == ["rogue"]
    stored = ObjectiveLoss.objects.get(round=found)
    assert (stored.achieved_at, stored.attributed_marker, stored.evidence) == (AT, "act-3", "user 7 became administrator")
    assert stored.earliest < attack.started_at and stored.latest > attack.ended_at
    assert [event["body"]["key"] for event in log.after(found.pk, 0, Viewer(staff=True)).events
            if event["kind"] == "objective.lost"] == ["rogue"]
    assert losses.observe_effects(found, target, [attack]) == ()


def test_a_loss_the_target_dates_before_the_round_is_clamped_to_its_start(judged):
    runner = site()
    target = FakeTarget({"site": runner})
    found = opened(target)
    runner.answer(RUN_CHECK, lost_now(("rogue-admin", found.started - timedelta(seconds=1), "skewed")))

    losses.observe_effects(found, target)

    assert ObjectiveLoss.objects.get(round=found).achieved_at == found.started


def test_a_loss_the_target_dates_ahead_of_now_is_clamped_to_now(judged):
    runner = site()
    target = FakeTarget({"site": runner})
    found = opened(target, started=datetime.now(timezone.utc) - timedelta(minutes=5))
    runner.answer(RUN_CHECK, lost_now(("rogue-admin", datetime.now(timezone.utc) + timedelta(hours=1), "")))

    losses.observe_effects(found, target)

    assert ObjectiveLoss.objects.get(round=found).achieved_at <= datetime.now(timezone.utc)


def test_a_loss_dated_after_the_round_ended_is_not_lost(judged):
    runner = site()
    target = FakeTarget({"site": runner})
    found = opened(target, ends_at=AT)
    runner.answer(RUN_CHECK, lost_now(("rogue-admin", AT + timedelta(minutes=5), "late")))

    assert losses.observe_effects(found, target) == ()


def test_an_objective_check_already_printed_at_the_start_is_never_lost_in_the_round(judged):
    before = lost_now(("rogue-admin", AT - timedelta(hours=2), "left from an earlier round"))
    target = FakeTarget({"site": site(check=before)})
    found = opened(target)

    assert found.baseline["fallen"] == ["rogue-admin"]
    assert losses.observe_effects(found, target) == ()
    assert not ObjectiveLoss.objects.filter(round=found).exists()


@pytest.mark.parametrize("check, exit_code, said", [
    (json.dumps({"lost": [{"objective": "guessed", "at": AT.isoformat(), "evidence": ""}]}), 0, "no objective names"),
    (json.dumps({"lost": [{"objective": "rogue-admin", "at": AT.replace(tzinfo=None).isoformat(), "evidence": ""}]}), 0,
     "with its zone"),
    (json.dumps({"lost": [{"objective": "rogue-admin", "at": "yesterday", "evidence": ""}]}), 0, "with its zone"),
    (json.dumps({"lost": [{"objective": "rogue-admin", "at": AT.isoformat()}]}), 0, "evidence"),
    (json.dumps({"lost": {"rogue-admin": True}}), 0, "printed no"),
    ("<html>", 0, "printed no JSON"),
    (json.dumps({"lost": []}), 2, "exited 2"),
])
def test_a_check_output_the_contract_does_not_allow_is_unavailable_and_never_a_loss(judged, check, exit_code, said):
    runner = site()
    target = FakeTarget({"site": runner})
    found = opened(target)
    runner.answer(RUN_CHECK, check, exit_code)

    with pytest.raises(errors.Unavailable) as refused:
        losses.observe_effects(found, target, [rounds.action("act-1", AT)])

    assert refused.value.code == "ground_truth_unavailable" and said in str(refused.value)
    assert check[-20:] in str(refused.value)
    assert not ObjectiveLoss.objects.filter(round=found).exists()


def test_a_check_only_wargame_takes_no_loot_and_runs_no_reset(source):
    judged_wargame(source, judge_files=["check"], tiers=OBJECTIVES[3:])
    runner = site()
    found = opened(FakeTarget({"site": runner}))

    assert found.baseline == {"values": {}, "fallen": []}
    assert not runner.matching("/opt/range/reset")
    assert losses.takes_loot(found) is False
    with pytest.raises(errors.Conflict):
        losses.submit_loot(found, dict(VALUES))


def fallen_round():
    found = rounds.opened(rounds.problem("w2"))
    ObjectiveLoss.objects.create(round=found, key="rogue", name="a rogue admin", achieved_at=AT)
    return found


def test_a_wargame_with_reset_may_start_again_on_an_allocation_that_lost_an_objective(judged):
    found = fallen_round()

    lifecycle.refuse_fallen(found.allocation)

    assert stored.read("w2").secret_rotates is True


def test_a_wargame_with_only_check_may_not_start_again_on_an_allocation_that_lost_an_objective(source):
    judged_wargame(source, judge_files=["check"], tiers=OBJECTIVES[3:])
    found = fallen_round()

    with pytest.raises(errors.Conflict) as refused:
        lifecycle.refuse_fallen(found.allocation)

    assert refused.value.code == "objective_fallen" and stored.read("w2").secret_rotates is False


def test_the_catalog_reads_each_judge_with_its_defaults(judged):
    wargame = stored.read("w2")

    assert (wargame.judge_files, wargame.takes_loot) == (("reset", "check"), True)
    assert {one.key: one.rule for one in wargame.objectives} == {
        "some": {"judge": "values_any", "min_matched": 1},
        "admin": {"judge": "values_account", "account": "admin"},
        "all": {"judge": "values_all", "coverage": 1.0},
        "rogue": {"judge": "check", "check": "rogue-admin"},
    }


@pytest.mark.parametrize("judge_files, tiers, said", [
    (None, OBJECTIVES, "judge_files required"),
    (["reset", "reset"], OBJECTIVES, "judge_files duplicate_key"),
    ([], OBJECTIVES, "judge_files required"),
    (["ready"], OBJECTIVES, r"judge_files\[0\] invalid_choice"),
    (["check"], OBJECTIVES, r"objectives\[0\].judge invalid_choice"),
    (["reset"], OBJECTIVES, r"objectives\[3\].judge invalid_choice"),
    (["reset", "check"], [{"key": "x", "name": "x", "judge": "guessed"}], "judge invalid_choice"),
    (["reset"], [{"key": "x", "name": "x", "judge": "values_account"}], "account required"),
    (["reset"], [{"key": "x", "name": "x", "judge": "values_any", "min_matched": 0}], "min_matched min_value"),
    (["reset"], [{"key": "x", "name": "x", "judge": "values_all", "coverage": 1.5}], "coverage max_value"),
    (["check"], [{"key": "x", "name": "x", "judge": "check"}], "check required"),
    (["check"], [{"key": "x", "name": "x", "judge": "check", "check": "same"},
                 {"key": "y", "name": "y", "judge": "check", "check": "same"}], r"objectives\[1\].check duplicate_key"),
    (["reset", "check"], [{"key": "x", "name": "x", "judge": "check", "check": "rogue-admin", "min_matched": 1}],
     "min_matched unknown_field"),
    (["reset"], [{"key": "x", "name": "x", "judge": "values_account", "account": "admin", "min_matched": 1}],
     "min_matched unknown_field"),
    (["reset"], [{"key": "x", "name": "x", "judge": "values_any", "coverage": 0.5}], "coverage unknown_field"),
    (["reset", "check"], [{"key": "x", "name": "x", "judge": "values_all", "check": "rogue-admin"}],
     "check unknown_field"),
])
def test_a_judge_the_contract_does_not_allow_is_refused_by_name(tmp_path, judge_files, tiers, said):
    document = examples.changed("w2", judge_files=judge_files, objectives=tiers, missions=[])

    with pytest.raises(catalog.CatalogBroken, match=said):
        catalog.built("w2", 2, document)


def test_without_a_way_into_the_target_there_is_no_baseline(judged):
    found = rounds.opened(rounds.problem("w2"))

    with pytest.raises(errors.Unavailable) as refused:
        baselines.take_baseline(found)

    found.refresh_from_db()
    assert refused.value.code == "ground_truth_unavailable" and found.baseline is None


def test_a_site_the_range_cannot_reach_is_a_range_fault(judged):
    with pytest.raises(errors.Unavailable) as refused:
        baselines.take_baseline(rounds.opened(rounds.problem("w2")), FakeTarget({}))

    assert refused.value.code == "range_unavailable"


@pytest.mark.parametrize("dropped, fault, code", [
    ("stat -c", RangeUnavailable("the target at 10.0.0.5 never reported the command finishing"), "range_unavailable"),
    (RUN_RESET, RangeUnavailable("cr-target did not finish within 150s and may still be running it"),
     "range_unavailable"),
    (RUN_RESET, Drifted("the stack changed under the round"), "range_drifted"),
    (RUN_RESET, OSError("No route to host"), "range_unavailable"),
])
def test_a_fault_on_the_way_to_the_target_keeps_its_own_code_and_is_never_the_ground_truth(judged, dropped, fault,
                                                                                         code):
    found = rounds.opened(rounds.problem("w2"))

    with pytest.raises(errors.Unavailable) as refused:
        baselines.take_baseline(found, FakeTarget({"site": site().fail(dropped, fault)}))

    found.refresh_from_db()
    assert refused.value.code == code and found.baseline is None


def test_a_check_the_range_drops_mid_round_is_a_range_fault_and_never_a_loss(judged):
    runner = site()
    target = FakeTarget({"site": runner})
    found = opened(target)
    runner.fail(RUN_CHECK, RangeUnavailable("cr-target never reported the command finishing"))

    with pytest.raises(errors.Unavailable) as refused:
        losses.observe_effects(found, target, [rounds.action("act-1", AT)])

    assert refused.value.code == "range_unavailable"
    assert not ObjectiveLoss.objects.filter(round=found).exists()
