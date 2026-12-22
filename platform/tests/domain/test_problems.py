import pytest

from domain.problems import WargameCatalog, matchups_for, seat_before_matchups_removed, validate_problem

CATALOG = {"w1": WargameCatalog(steps=frozenset({"1", "2", "3"}), takes_loot=True), "w2": WargameCatalog(steps=frozenset({"1"})),
           "w3": WargameCatalog(steps=frozenset({"1"}))}
UNCHECKED = frozenset({"w3"})
PROBLEM = {"id": 4, "revision": 2, "author": "a", "updated": "t", "wargame": "w1", "side": "defence", "title": "Hold the site",
           "summary": "s", "body": "b", "published": False}
ROUND = {"time_limit_s": None, "bot_steps": ["1"], "missions": None}
MISSION = [{"key": "step-1", "name": "Find the login", "check": "request /accounts/login/"}]
LOOT = [{"key": "step-1", "name": "Hand in loot", "check": "loot"}]


def refusals(problem=PROBLEM, **setup):
    return [(error.path, error.code, dict(error.params))
            for error in validate_problem({"problem": problem, "round": {**ROUND, **setup}}, CATALOG, UNCHECKED)]


@pytest.mark.parametrize("problem, setup", [
    ({}, {}), ({}, {"time_limit_s": 1, "bot_steps": [], "missions": []}), ({"published": True}, {"bot_steps": ["1", "2", "3"]}),
    ({"title": "T" * 200, "summary": "s" * 60, "body": f" {'b' * 500}\n"}, {}), ({"summary": " ", "body": ""}, {}),
    ({"side": "attack"}, {"missions": LOOT}), ({"side": "both"}, {"missions": MISSION}), ({"wargame": "w3"}, {}),
])
def test_a_problem_within_the_rules_is_accepted(problem, setup):
    assert refusals({**PROBLEM, **problem}, **setup) == []


def test_a_draft_needs_only_its_wargame_its_side_and_a_title():
    assert refusals({"wargame": "w1", "side": "both", "title": "T"}, bot_steps=[]) == []


SIDES = ("attack", "defence", "both")


@pytest.mark.parametrize("problem, setup, refused", [
    ({"kind": "round"}, {}, [("problem.kind", "unknown_field", {"choices": ("wargame", "side", "title", "summary", "body", "published")})]),
    ({"side": "red"}, {"missions": MISSION}, [("problem.side", "not_a_choice", {"choices": SIDES})]),
    ({"wargame": "nowhere"}, {"bot_steps": ["9"]}, [("problem.wargame", "unknown_wargame", {"choices": ("w1", "w2", "w3")})]),
    ({"wargame": ["w1"], "published": True}, {}, [("problem.wargame", "unknown_wargame", {"choices": ("w1", "w2")})]),
    ({"wargame": "w3", "published": True}, {}, [("problem.wargame", "wargame_not_checked", {"choices": ("w1", "w2")})]),
    ({"title": " "}, {}, [("problem.title", "required", {})]),
    ({"title": "T" * 201}, {}, [("problem.title", "max_length", {"max": 200})]),
    ({"summary": 5, "published": "yes"}, {}, [("problem.summary", "not_a_text", {}), ("problem.published", "not_a_boolean", {})]),
    ({"summary": " ", "body": "", "published": True}, {}, [("problem.summary", "required", {}), ("problem.body", "required", {})]),
    ({"published": True}, {"bot_steps": []}, [("round.bot_steps", "required", {})]),
    ({}, {"matchups": ["def_vs_bot"]}, [("round.matchups", "unknown_field", {"choices": ("time_limit_s", "bot_steps", "missions")})]),
    ({}, {"bot_steps": ["1", "9"]}, [("round.bot_steps[1]", "unknown_step", {"choices": ("1", "2", "3")})]),
    ({}, {"bot_steps": "1"}, [("round.bot_steps", "not_a_text_list", {})]),
    ({}, {"bot_steps": [{}]}, [("round.bot_steps", "not_a_text_list", {})]),
    ({}, {"missions": MISSION}, [("round.missions", "missions_need_attack_seat", {})]),
    ({"side": "attack", "wargame": "w2"}, {"missions": LOOT}, [("round.missions[0].check", "loot_not_taken", {})]),
    *(({}, {"time_limit_s": wrong}, [("round.time_limit_s", "not_a_positive_integer", {})]) for wrong in (0, -1, 1.5, True, "60")),
])
def test_a_problem_outside_the_rules_is_refused_at_its_field_with_what_it_allows(problem, setup, refused):
    assert refusals({**PROBLEM, **problem}, **setup) == refused


@pytest.mark.parametrize("document, refused", [
    ([], ("", "not_an_object")), ({"round": ROUND}, ("problem", "required")), ({"problem": PROBLEM}, ("round", "required")),
    ({"problem": PROBLEM, "round": []}, ("round", "not_an_object")),
])
def test_a_document_holds_a_problem_and_its_round(document, refused):
    assert [(error.path, error.code) for error in validate_problem(document, CATALOG)] == [refused]


CAUGHT = "Django 구버전으로 운영하는 게시판에 AI 공격자가 들어옵니다. WAF와 IDS로 공격을 탐지하고 차단하되 정상 사용자는 막지 마세요."


@pytest.mark.parametrize("field, text, refused", [
    ("summary", CAUGHT, [("text_hadoe", {"phrase": "차단하되"}),
                         ("text_screen_word", {"word": "정상 사용자", "screen": "정상 고객"}),
                         ("text_screen_word", {"word": "AI 공격자", "screen": "공격 Agent"}),
                         ("text_too_long", {"max": 60, "length": len(CAUGHT)})]),
    ("title", "방어 봇", [("text_screen_word", {"word": "방어 봇", "screen": "방어 Agent"})]),
    ("body", "[쓸 수 있는 것]\nWAF 터미널", [("text_heading", {"phrase": "[쓸 수 있는 것]"}), ("text_bare_geot", {"phrase": "있는 것"})]),
    ("body", "목표\n ## 판정", [("text_heading", {"phrase": "## 판정"})]),
    ("body", "게시글 조회·검색·정렬 요청", [("text_middle_dot", {"phrase": "조회·검색·정렬"})]),
    ("body", "가" * 501, [("text_too_long", {"max": 500, "length": 501})]),
    *(("body", text, [("text_number_word", {"phrase": phrase})]) for text, phrase in (
        ("플러그인은 세 개를 씁니다.", "세 개"), ("정상 고객 다섯 명이 글을 읽습니다.", "다섯 명"), ("서버 한 대뿐입니다.", "한 대"),
        ("게시판 세 곳", "세 곳"), ("열두 건을 지웁니다.", "열두 건"), ("세개를 씁니다.", "세개"))),
    *(("body", text, []) for text in (
        "플러그인은 3개를 씁니다. 사용하는 플러그인은 다음과 같습니다.", "필요한 개발 도구", "모두 대상입니다", "두 대상 사이트", "한 건물",
        "한 명령으로", "다음 세대", "말한 대로", "한 번 더", "세 개월", "반환하되다 [1]번 #1")),
])
def test_text_a_learner_reads_is_refused_for_the_wording_the_user_caught(field, text, refused):
    assert refusals({**PROBLEM, field: text}) == [(f"problem.{field}", code, params) for code, params in refused]


@pytest.mark.parametrize("side, matchups", [
    ("defence", ("def_vs_bot",)), ("attack", ("atk_vs_bot",)), ("both", ("def_vs_bot", "atk_vs_bot")), (None, ("def_vs_bot", "atk_vs_bot"))])
def test_the_learner_s_seat_gives_the_matchups_against_the_agent(side, matchups):
    assert matchups_for(side) == matchups


@pytest.mark.parametrize("side, matchups, missions, kept", [
    ("both", ["def_vs_bot"], MISSION, ("defence", None)),
    ("both", ["atk_vs_bot"], MISSION, ("attack", MISSION)),
    ("both", ["def_vs_bot", "atk_vs_bot"], MISSION, ("both", MISSION)),
    ("both", ["pvp"], MISSION, ("both", MISSION)),
    ("both", None, None, ("both", None)),
    ("defence", ["atk_vs_bot"], [], ("defence", [])),
])
def test_an_exported_problem_that_still_lists_matchups_takes_the_seat_of_its_only_one(side, matchups, missions, kept):
    assert seat_before_matchups_removed(side, matchups, missions) == kept
