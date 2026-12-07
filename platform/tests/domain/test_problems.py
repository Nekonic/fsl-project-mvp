import copy

import pytest

from domain.problems import CatalogCase, WargameCatalog, validate_problem

CATALOG = {
    "board": WargameCatalog(
        cases={
            "board-sqli": CatalogCase(malicious=True, recorded=True),
            "board-xss": CatalogCase(malicious=True, recorded=False),
            "board-browse": CatalogCase(malicious=False, recorded=True),
        },
        objectives=frozenset({"db-dump"}),
        steps=frozenset({"1"}),
        cards=frozenset({"A1"}),
    )
}

ROUND = {
    "problem": {"wargame": "board", "side": "defence", "title": "Hold the board",
                "summary": "s", "body": "b", "published": False},
    "round": {"matchups": ["def_vs_bot"], "probe_cases": ["board-sqli"], "objectives": ["db-dump"],
              "benign_every_s": 30, "time_limit_s": None, "bot_steps": ["1"], "cards": ["A1"]},
}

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
    (lambda d: d["round"].update(matchups=[]), ("round.matchups", "required")),
    (lambda d: d["round"].update(matchups=["def_vs_bot", "atk_vs_bot"]), ("round.matchups[1]", "matchup_not_allowed")),
    (lambda d: d["round"].update(matchups=["solo"]), ("round.matchups[0]", "not_a_choice")),
    (lambda d: d["round"].update(probe_cases=["board-nope"]), ("round.probe_cases[0]", "unknown_case")),
    (lambda d: d["round"].update(probe_cases=["board-browse"]), ("round.probe_cases[0]", "not_malicious")),
    (lambda d: d["round"].update(probe_cases=["board-xss"]), ("round.probe_cases[0]", "not_recorded")),
    (lambda d: d["round"].update(objectives=["root"]), ("round.objectives[0]", "unknown_objective")),
    (lambda d: d["round"].update(hp={"budget": 100}), ("round.hp", "unknown_field")),
    (lambda d: d["round"].update(time_limit_s=-1), ("round.time_limit_s", "not_a_positive_integer")),
    (lambda d: d["round"].update(benign_every_s=0), ("round.benign_every_s", "not_a_positive_integer")),
])
def test_round_errors_come_back_by_path(edit, expected):
    assert errors(changed(ROUND, edit)) == [expected]


def test_a_published_bot_matchup_needs_a_bot_step_and_an_attack_bot_needs_a_card():
    bare = changed(ROUND, lambda d: d["round"].update(bot_steps=[], cards=[]))
    published = changed(bare, lambda d: d["problem"].update(published=True))
    attacker_side = changed(published, lambda d: (d["problem"].update(side="attack"),
                                                  d["round"].update(matchups=["atk_vs_bot"])))

    assert errors(bare) == []
    assert errors(published) == [("round.bot_steps", "required"), ("round.cards", "cards_missing")]
    assert errors(attacker_side) == [("round.bot_steps", "required")]


def test_every_side_allows_only_its_own_bot_matchup():
    attack = changed(ROUND, lambda d: d["problem"].update(side="attack"))
    attack["round"]["matchups"] = ["atk_vs_bot", "def_vs_bot"]
    both = changed(ROUND, lambda d: d["problem"].update(side="both"))
    both["round"]["matchups"] = ["atk_vs_bot", "def_vs_bot"]

    assert errors(attack) == [("round.matchups[1]", "matchup_not_allowed")]
    assert errors(both) == []


@pytest.mark.parametrize("matchup", ["pvp", "sandbox"])
def test_no_side_takes_a_wargame_matchup_for_a_problem(matchup):
    for side in ("attack", "defence", "both"):
        doc = changed(ROUND, lambda d: (d["problem"].update(side=side), d["round"].update(matchups=[matchup])))

        assert errors(doc) == [("round.matchups[0]", "matchup_not_allowed")]


def test_an_unknown_wargame_does_not_also_report_every_case():
    doc = changed(ROUND, lambda d: (d["problem"].update(wargame="nowhere"),
                                    d["round"].update(probe_cases=["board-nope"])))

    assert errors(doc) == [("problem.wargame", "unknown_wargame")]


def test_values_of_the_wrong_type_are_errors_not_crashes():
    doc = changed(ROUND, lambda d: (d["problem"].update(wargame=["board"]), d["round"].update(matchups={},
                                                                                             objectives=[{}])))

    assert errors(doc) == [("problem.wargame", "unknown_wargame"), ("round.matchups", "required"),
                           ("round.objectives", "not_a_text_list")]


def choices(doc):
    return {e.path: dict(e.params).get("choices") for e in validate_problem(doc, CATALOG)}


def test_every_closed_set_error_names_the_values_it_allows():
    doc = changed(ROUND, lambda d: (d["problem"].update(colour="red"), d["round"].update(
        speed=1, probe_cases=["board-nope", "board-browse"], objectives=["nope"], bot_steps=["9"], cards=["Z9"])))
    doc["round"]["matchups"] = ["atk_vs_bot"]

    assert choices(doc) == {
        "problem.colour": ("wargame", "side", "title", "summary", "body", "published"),
        "round.speed": ("matchups", "posture", "probe_cases", "objectives", "traffic", "benign_every_s",
                        "time_limit_s", "bot_steps", "cards", "missions"),
        "round.matchups[0]": ("def_vs_bot",),
        "round.probe_cases[0]": ("board-sqli",),
        "round.probe_cases[1]": ("board-sqli",),
        "round.objectives[0]": ("db-dump",),
        "round.bot_steps[0]": ("1",),
        "round.cards[0]": ("A1",),
    }


def test_an_unknown_wargame_and_missing_matchups_name_the_values_they_allow():
    doc = changed(ROUND, lambda d: (d["problem"].update(wargame="nowhere"), d["round"].update(matchups=[])))

    assert choices(doc) == {"problem.wargame": ("board",), "round.matchups": ("def_vs_bot",)}


def test_a_published_problem_needs_the_summary_and_body_a_learner_reads_but_a_draft_does_not():
    blank = changed(ROUND, lambda d: d["problem"].update(summary=" ", body=""))
    published = changed(blank, lambda d: d["problem"].update(published=True))

    assert errors(blank) == []
    assert errors(published) == [("problem.summary", "required"), ("problem.body", "required")]
