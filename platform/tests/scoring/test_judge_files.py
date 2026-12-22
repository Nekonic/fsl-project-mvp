import json
from datetime import datetime, timedelta, timezone

import pytest

from cr import errors
from sandbox.runner import Drifted, RangeUnavailable
from scoring import baseline as baselines
from scoring import losses
from scoring.models import ObjectiveLoss
from scoring.score import objective_records
from testing.fakes import JUDGE_CHECK, JUDGE_RESET, FakeRunner, FakeTarget
from tests import examples, rounds
from training.models import Round
from training.round import lifecycle

pytestmark = pytest.mark.django_db

AT = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)
VALUES = {"admin": "pbkdf2$admin", "jiwoo": "pbkdf2$jiwoo", "minsu": "pbkdf2$minsu"}
OBJECTIVES = [
    {"key": "some", "name": "Some accounts", "judge": "values_any"},
    {"key": "admin", "name": "The admin account", "judge": "values_account", "account": "admin"},
    {"key": "all", "name": "Every account", "judge": "values_all"},
    {"key": "rogue", "name": "A rogue admin", "judge": "check", "check": "rogue-admin"},
    {"key": "flip", "name": "Open registration", "judge": "check", "check": "option-flip"},
]


def after(seconds):
    return AT + timedelta(seconds=seconds)


def change(at=AT, check="rogue-admin", evidence="user 7 became administrator"):
    return {"objective": check, "at": at.isoformat(), "evidence": evidence}


def site(*changes, reset=None, owner="root 700"):
    runner = FakeRunner().answer("stat -c %U %a /opt/range/", owner)
    return runner.answer(JUDGE_RESET, reset or json.dumps({"values": VALUES})).answer(JUDGE_CHECK, json.dumps({"lost": changes}))


def judged(judge_files=("reset", "check"), objectives=tuple(OBJECTIVES), started=AT - timedelta(minutes=30)):
    examples.stored_as("w2", judge_files=list(judge_files), objectives=list(objectives), missions=[])
    return rounds.opened(rounds.problem("w2"), started=started)


def running(runner, **given):
    found = judged(**given)
    baselines.take_baseline(found, FakeTarget({"site": runner}))
    found.refresh_from_db()
    return found


def observed(found, runner, actions=()):
    return [one.key for one in losses.observe_effects(found, FakeTarget({"site": runner}), actions)]


def test_the_start_of_a_round_keeps_the_values_reset_printed_and_what_check_already_finds_lost():
    runner = site(change())

    found = running(runner)

    assert found.baseline == {"values": VALUES, "fallen": ["rogue-admin"]}
    [reset] = runner.matching(JUDGE_RESET)
    assert reset.stdin is None and reset.timeout > 120
    assert observed(found, site(change(after(5)), change(after(6), "option-flip"))) == ["flip"]


def test_a_wargame_judged_by_check_alone_runs_no_reset_and_one_judged_by_reset_alone_no_check():
    by_check, by_reset = site(), site()

    running(by_check, judge_files=["check"], objectives=OBJECTIVES[3:])
    found = running(by_reset, judge_files=["reset"], objectives=OBJECTIVES[:3])

    assert observed(found, by_reset) == []
    assert (by_check.matching(JUDGE_RESET), by_reset.matching(JUDGE_CHECK)) == ([], [])


@pytest.mark.parametrize("changes, actions, stored", [
    pytest.param([change()], [rounds.action("a", after(-2), seconds=4), rounds.action("early", after(-90))],
                 (AT, "a", after(-2.1), after(2.1)), id="during an attack"),
    pytest.param([change()], [rounds.action("a", after(-2), seconds=4), rounds.action("long", after(-30), seconds=40)],
                 (AT, "a", after(-30.1), after(10.1)), id="during two, the later one is named"),
    pytest.param([change()], [rounds.action("a", after(0.1)), rounds.action("b", after(-1.1))],
                 (AT, "a", after(-1.2), after(1.2)), id="as far as 100 ms outside one"),
    pytest.param([change()], [rounds.case("customer", after(-1), malicious=False, seconds=3), rounds.action("a", after(-60))],
                 (AT, None, None, None), id="during a customer's request only"),
    pytest.param([change(after(9), evidence="later"), change(), change(after(5), evidence="later")], [], (AT, None, None, None),
                 id="printed more than once: the first time"),
])
def test_a_change_check_prints_loses_its_objective_once_with_the_attacks_around_it(changes, actions, stored):
    found, other = running(site()), running(site())

    assert observed(found, site(*changes), actions) == ["rogue"]
    assert observed(found, site(*changes), actions) == []

    [lost] = ObjectiveLoss.objects.all()
    assert (lost.round, lost.key, lost.name, lost.evidence) == (found, "rogue", "A rogue admin", "user 7 became administrator")
    assert (lost.achieved_at, lost.attributed_marker, lost.earliest, lost.latest) == stored
    assert observed(other, site(*changes)) == ["rogue"]


@pytest.mark.parametrize("changed, limit, ended, fell", [
    pytest.param(-3600, None, None, -1800, id="before the start: at the start"),
    pytest.param(5, None, 0, 0, id="while the attacker was being cut off: at the end"),
    pytest.param(5, 600, 0, 0, id="the same in a round with a limit"),
    pytest.param(0.1, 0, 0, 0, id="past the limit within the clocks' 100 ms: at the limit"),
    pytest.param(0.101, 0, 0, None, id="past the limit"),
])
def test_a_change_dated_outside_the_round_falls_at_its_edge_or_not_at_all(changed, limit, ended, fell):
    found = running(site())
    Round.objects.filter(pk=found.pk).update(ends_at=None if limit is None else after(limit), ended=None if ended is None else after(ended))
    found.refresh_from_db()

    observed(found, site(change(after(changed))))

    assert [lost.achieved_at for lost in ObjectiveLoss.objects.all()] == ([] if fell is None else [after(fell)])
    assert {one.key for one in objective_records(found) if one.lost} == ({"rogue"} if fell is not None else set())


def test_a_change_dated_ahead_of_the_clock_falls_now():
    found = running(site(), started=datetime.now(timezone.utc) - timedelta(minutes=5))

    observed(found, site(change(datetime.now(timezone.utc) + timedelta(hours=1))))

    assert ObjectiveLoss.objects.get().achieved_at <= datetime.now(timezone.utc)


def test_a_read_begun_before_the_end_was_pressed_stores_a_change_made_during_the_cut_at_the_end(monkeypatch):
    now = datetime.now(timezone.utc)
    found = running(site(), started=now - timedelta(minutes=5))
    Round.objects.filter(pk=found.pk).update(ending_since=now - timedelta(seconds=2))
    monkeypatch.setattr(lifecycle, "reach", lambda one: FakeTarget({"site": site(change(now - timedelta(seconds=1)))}))

    lifecycle.observe(found)
    ended = lifecycle.finish(Round.objects.get(pk=found.pk), "ended_by_operator", ending=True)

    assert [one.key for one in objective_records(ended) if one.achieved_at == ended.ended] == ["rogue"]


def test_loot_loses_each_objective_whose_own_judge_the_matched_values_satisfy():
    found, before = running(site()), running(site(reset=json.dumps({"values": {**VALUES, "jiwoo": "pbkdf2$old"}})))
    for objective in found.snapshot["objectives"]:
        objective["rule"].setdefault("min_matched", 1)
    submit = [losses.submit_loot(found, {name: VALUES[name] for name in names}, at=AT) for names in (["jiwoo"], ["admin"], VALUES)]

    assert [[one.key for one in verdict.fell] for verdict in submit] == [["some"], ["admin"], ["all"]]
    assert losses.loot_keys(found) == {"some", "admin", "all"}
    assert losses.submit_loot(before, {"jiwoo": VALUES["jiwoo"]}, at=AT).refused == "no_match"


def printed(lost):
    return json.dumps({"lost": lost})


UNREADABLE = "ground_truth_unavailable"


@pytest.mark.parametrize("judge, output, exit_code, said", [
    (JUDGE_RESET, "Traceback: no database", 0, "printed no JSON"),
    (JUDGE_RESET, json.dumps({"values": VALUES}), 1, "exited 1"),
    (JUDGE_RESET, "still waiting", 124, "did not finish within 120 s"),
    (JUDGE_RESET, json.dumps([VALUES]), 0, "printed no"),
    (JUDGE_RESET, json.dumps({"passwords": VALUES}), 0, "printed no"),
    (JUDGE_RESET, json.dumps({"values": {**VALUES, "jiwoo": ""}}), 0, "non-empty"),
    (JUDGE_RESET, json.dumps({"values": {**VALUES, "jiwoo": 7}}), 0, "non-empty"),
    (JUDGE_RESET, json.dumps({"values": {"jiwoo": "x"}}), 0, "no value for admin"),
    (JUDGE_CHECK, "<html>", 0, "printed no JSON"),
    (JUDGE_CHECK, printed([]), 2, "exited 2"),
    (JUDGE_CHECK, printed({"rogue-admin": True}), 0, "printed no"),
    (JUDGE_CHECK, printed(["rogue-admin"]), 0, "is no"),
    (JUDGE_CHECK, printed([{"objective": "rogue-admin", "at": AT.isoformat()}]), 0, "is no"),
    (JUDGE_CHECK, printed([change(check="guessed")]), 0, "no objective names"),
    (JUDGE_CHECK, printed([change(AT.replace(tzinfo=None))]), 0, "with its zone"),
    (JUDGE_CHECK, printed([{**change(), "at": "yesterday"}]), 0, "with its zone"),
    ("stat -c", "app 700", 0, "owned by app"),
    ("stat -c", "root 720", 0, "mode 720"),
    ("stat -c", "root 702", 0, "mode 702"),
    ("stat -c", "", 1, "could not look at"),
])
def test_a_judge_file_that_breaks_its_contract_is_said_to_be_unreadable_and_never_a_loss(judge, output, exit_code, said):
    broken = site().answer(judge, output, exit_code)
    if judge != JUDGE_CHECK:
        with pytest.raises(errors.Unavailable, match=said) as at_the_start:
            running(broken)
        assert at_the_start.value.code == UNREADABLE and Round.objects.get().baseline is None
    if judge != JUDGE_RESET:
        with pytest.raises(errors.Unavailable, match=said) as in_the_round:
            observed(running(site()), broken, [rounds.action("a", AT)])
        assert in_the_round.value.code == UNREADABLE and not ObjectiveLoss.objects.exists()
    if judge == "stat -c":
        assert not broken.matching("timeout 120")


@pytest.mark.parametrize("raised, code", [
    (RangeUnavailable("cr-target did not finish"), "range_unavailable"), (Drifted("the stack changed"), "range_drifted"),
    (OSError("No route to host"), "range_unavailable")])
@pytest.mark.parametrize("step", ["stat -c", "timeout 120"])
def test_a_fault_on_the_way_to_the_target_is_the_range_s_and_not_the_judge_file_s(step, raised, code):
    with pytest.raises(errors.Unavailable) as refused:
        running(site().fail(step, raised))
    assert refused.value.code == code

    with pytest.raises(errors.Unavailable) as refused:
        observed(running(site()), site().fail(step, raised))
    assert refused.value.code == code and not ObjectiveLoss.objects.exists()


@pytest.mark.parametrize("judge_files, objectives, takes", [(["reset", "check"], OBJECTIVES, True), (["check"], OBJECTIVES[3:], False)])
def test_a_range_that_lost_an_objective_starts_another_round_only_when_a_reset_changes_its_secret(judge_files, objectives, takes):
    found = judged(judge_files=judge_files, objectives=objectives)
    lifecycle.refuse_fallen(found.allocation)
    ObjectiveLoss.objects.create(round=found, key="rogue", name="A rogue admin", achieved_at=AT)

    if takes:
        lifecycle.refuse_fallen(found.allocation)
    else:
        with pytest.raises(errors.Conflict) as refused:
            lifecycle.refuse_fallen(found.allocation)
        assert refused.value.code == "objective_fallen"
