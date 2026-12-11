import copy

import pytest

from domain.problems import TITLE_MAX, WargameCatalog, matchups_for, seat_before_matchups_removed, validate_problem

CATALOG = {"board": WargameCatalog(steps=frozenset({"1", "2"}), takes_loot=True)}

ROUND = {
    "problem": {"wargame": "board", "side": "defence", "title": "Hold the board",
                "summary": "s", "body": "b", "published": False},
    "round": {"posture": None, "time_limit_s": None, "bot_steps": ["1"], "missions": None},
}

MISSION = [{"key": "step-1", "name": "Find the login", "check": "request /accounts/login/"}]


def errors(doc):
    return [(e.path, e.code) for e in validate_problem(doc, CATALOG)]


def changed(doc, edit):
    doc = copy.deepcopy(doc)
    edit(doc)
    return doc


def test_valid_documents_have_no_errors():
    assert errors(ROUND) == []


def test_the_document_must_carry_a_problem():
    assert errors([]) == [("", "not_an_object")]
    assert errors({}) == [("problem", "required")]


@pytest.mark.parametrize("edit, expected", [
    (lambda d: d["problem"].update(wargame="nowhere"), ("problem.wargame", "unknown_wargame")),
    (lambda d: d["problem"].update(kind="round"), ("problem.kind", "unknown_field")),
    (lambda d: d["problem"].update(side="red"), ("problem.side", "not_a_choice")),
    (lambda d: d["problem"].update(title=" "), ("problem.title", "required")),
    (lambda d: d["problem"].update(published="yes"), ("problem.published", "not_a_boolean")),
    (lambda d: d.pop("round"), ("round", "required")),
    (lambda d: d["round"].update(hp={"budget": 100}), ("round.hp", "unknown_field")),
    (lambda d: d["round"].update(matchups=["def_vs_bot"]), ("round.matchups", "unknown_field")),
    (lambda d: d["round"].update(objectives=["db-dump"]), ("round.objectives", "unknown_field")),
    (lambda d: d["round"].update(time_limit_s=-1), ("round.time_limit_s", "not_a_positive_integer")),
    (lambda d: d["round"].update(bot_steps=["9"]), ("round.bot_steps[0]", "unknown_step")),
    (lambda d: d["round"].update(bot_steps="1"), ("round.bot_steps", "not_a_text_list")),
])
def test_round_errors_come_back_by_path(edit, expected):
    assert errors(changed(ROUND, edit)) == [expected]


def test_the_title_fits_what_a_problem_keeps():
    assert errors(changed(ROUND, lambda d: d["problem"].update(title="T" * TITLE_MAX))) == []
    assert [(e.path, e.code, e.params) for e in validate_problem(
        changed(ROUND, lambda d: d["problem"].update(title="T" * (TITLE_MAX + 1))), CATALOG)] == [
        ("problem.title", "max_length", (("max", TITLE_MAX),))]


def test_a_published_problem_names_exactly_one_bot_step():
    bare = changed(ROUND, lambda d: d["round"].update(bot_steps=[]))
    two = changed(ROUND, lambda d: d["round"].update(bot_steps=["1", "2"]))

    assert errors(bare) == errors(two) == []
    assert errors(changed(bare, lambda d: d["problem"].update(published=True))) == [("round.bot_steps", "required")]
    assert errors(changed(two, lambda d: d["problem"].update(published=True))) == [("round.bot_steps", "one_bot_step")]


@pytest.mark.parametrize("side", ["defence", "attack", "both", "anything"])
def test_no_seat_gives_a_problem_a_wargame_matchup(side):
    assert not {"pvp", "sandbox"} & set(matchups_for(side))


def test_the_learner_seat_gives_the_bot_matchups():
    assert matchups_for("defence") == ("def_vs_bot",)
    assert matchups_for("attack") == ("atk_vs_bot",)
    assert matchups_for("both") == ("def_vs_bot", "atk_vs_bot")


@pytest.mark.parametrize(("side", "expected"), [
    ("attack", []), ("both", []), ("defence", [("round.missions", "missions_need_attack_seat")])])
def test_mission_steps_need_a_seat_that_attacks(side, expected):
    doc = changed(ROUND, lambda d: (d["problem"].update(side=side), d["round"].update(missions=MISSION)))

    assert errors(doc) == expected


def test_a_defence_problem_may_name_no_mission_steps():
    for missions in (None, []):
        assert errors(changed(ROUND, lambda d: d["round"].update(missions=missions))) == []


def test_values_of_the_wrong_type_are_errors_not_crashes():
    doc = changed(ROUND, lambda d: (d["problem"].update(wargame=["board"]), d["round"].update(bot_steps=[{}])))

    assert errors(doc) == [("problem.wargame", "unknown_wargame"), ("round.bot_steps", "not_a_text_list")]


def choices(doc):
    return {e.path: dict(e.params).get("choices") for e in validate_problem(doc, CATALOG)}


def test_every_closed_set_error_names_the_values_it_allows():
    doc = changed(ROUND, lambda d: (d["problem"].update(colour="red"), d["round"].update(speed=1, bot_steps=["9"])))

    assert choices(doc) == {
        "problem.colour": ("wargame", "side", "title", "summary", "body", "published"),
        "round.speed": ("posture", "time_limit_s", "bot_steps", "missions"),
        "round.bot_steps[0]": ("1", "2"),
    }


def test_an_unknown_wargame_names_the_values_it_allows():
    doc = changed(ROUND, lambda d: d["problem"].update(wargame="nowhere"))

    assert choices(doc) == {"problem.wargame": ("board",)}


def test_a_stored_wargame_with_no_passed_version_is_named_unchecked_not_unknown():
    doc = changed(ROUND, lambda d: d["problem"].update(wargame="drafted"))

    found = validate_problem(doc, CATALOG, unchecked=frozenset({"drafted"}))

    assert [(e.path, e.code) for e in found] == [("problem.wargame", "wargame_not_checked")]
    assert dict(found[0].params) == {"choices": ("board",)}


def test_a_published_problem_needs_the_summary_and_body_a_learner_reads_but_a_draft_does_not():
    blank = changed(ROUND, lambda d: d["problem"].update(summary=" ", body=""))
    published = changed(blank, lambda d: d["problem"].update(published=True))

    assert errors(blank) == []
    assert errors(published) == [("problem.summary", "required"), ("problem.body", "required")]


@pytest.mark.parametrize("side, matchups, missions, kept", [
    ("both", ["def_vs_bot"], MISSION, ("defence", None)),
    ("both", ["atk_vs_bot"], MISSION, ("attack", MISSION)),
    ("both", ["def_vs_bot", "atk_vs_bot"], MISSION, ("both", MISSION)),
    ("both", [], MISSION, ("both", MISSION)),
    ("both", None, None, ("both", None)),
    ("defence", ["def_vs_bot"], MISSION, ("defence", None)),
    ("defence", ["def_vs_bot"], [], ("defence", [])),
    ("attack", ["atk_vs_bot"], MISSION, ("attack", MISSION)),
])
def test_a_problem_stored_with_matchups_takes_its_one_matchup_s_seat_and_a_defence_seat_drops_its_steps(
        side, matchups, missions, kept):
    assert seat_before_matchups_removed(side, matchups, missions) == kept
