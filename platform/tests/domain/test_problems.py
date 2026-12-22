import copy

import pytest

from domain.problems import BODY_MAX, SUMMARY_MAX, TITLE_MAX, WargameCatalog, matchups_for, seat_before_matchups_removed, validate_problem

CATALOG = {"w1": WargameCatalog(steps=frozenset({"1", "2", "3"}), takes_loot=True)}

ROUND = {
    "problem": {"wargame": "w1", "side": "defence", "title": "Hold the site",
                "summary": "s", "body": "b", "published": False},
    "round": {"time_limit_s": None, "bot_steps": ["1"], "missions": None},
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
    (lambda d: d["round"].update(posture="start"), ("round.posture", "unknown_field")),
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


def test_a_published_problem_offers_the_learner_every_level_it_names():
    bare = changed(ROUND, lambda d: d["round"].update(bot_steps=[]))
    three = changed(ROUND, lambda d: d["round"].update(bot_steps=["1", "2", "3"]))

    assert errors(bare) == errors(three) == []
    assert errors(changed(bare, lambda d: d["problem"].update(published=True))) == [("round.bot_steps", "required")]
    assert errors(changed(three, lambda d: d["problem"].update(published=True))) == []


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
    doc = changed(ROUND, lambda d: (d["problem"].update(wargame=["w1"]), d["round"].update(bot_steps=[{}])))

    assert errors(doc) == [("problem.wargame", "unknown_wargame"), ("round.bot_steps", "not_a_text_list")]


def choices(doc):
    return {e.path: dict(e.params).get("choices") for e in validate_problem(doc, CATALOG)}


def test_every_closed_set_error_names_the_values_it_allows():
    doc = changed(ROUND, lambda d: (d["problem"].update(colour="red"), d["round"].update(speed=1, bot_steps=["9"])))

    assert choices(doc) == {
        "problem.colour": ("wargame", "side", "title", "summary", "body", "published"),
        "round.speed": ("time_limit_s", "bot_steps", "missions"),
        "round.bot_steps[0]": ("1", "2", "3"),
    }


def test_an_unknown_wargame_names_the_values_it_allows():
    doc = changed(ROUND, lambda d: d["problem"].update(wargame="nowhere"))

    assert choices(doc) == {"problem.wargame": ("w1",)}


DRAFTED = {**CATALOG, "w3": WargameCatalog(steps=frozenset({"1", "2", "3"}), takes_loot=True)}


def on_a_drafted_wargame(edit=lambda d: None):
    doc = changed(ROUND, lambda d: (d["problem"].update(wargame="w3"), edit(d)))
    return validate_problem(doc, DRAFTED, unchecked=frozenset({"w3"}))


def test_a_draft_names_a_wargame_with_no_passed_version_and_a_published_problem_does_not():
    published = on_a_drafted_wargame(lambda d: d["problem"].update(published=True))

    assert on_a_drafted_wargame() == []
    assert [(e.path, e.code, dict(e.params)) for e in published] == [
        ("problem.wargame", "wargame_not_checked", {"choices": ("w1",)})]


def test_a_draft_on_a_wargame_with_no_passed_version_is_checked_like_any_other_draft():
    found = on_a_drafted_wargame(lambda d: d["round"].update(bot_steps=["9"]))

    assert [(e.path, e.code) for e in found] == [("round.bot_steps[0]", "unknown_step")]


def test_an_unknown_wargame_offers_a_draft_the_wargames_with_no_passed_version_too():
    def offered(published):
        doc = changed(ROUND, lambda d: d["problem"].update(wargame="nowhere", published=published))
        return [(e.code, dict(e.params)["choices"]) for e in validate_problem(doc, DRAFTED, frozenset({"w3"}))]

    assert (offered(False), offered(True)) == (
        [("unknown_wargame", ("w1", "w3"))], [("unknown_wargame", ("w1",))])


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


def text_refusals(**problem):
    doc = changed(ROUND, lambda d: d["problem"].update(problem))
    return [(e.path, e.code, dict(e.params)) for e in validate_problem(doc, CATALOG)]


def test_the_summary_the_user_caught_is_refused_for_its_hadoe_its_word_and_its_length():
    caught = "Django 구버전으로 운영하는 게시판에 AI 공격자가 들어옵니다. WAF와 IDS로 공격을 탐지하고 차단하되 정상 사용자는 막지 마세요."

    assert text_refusals(summary=caught) == [
        ("problem.summary", "text_hadoe", {"phrase": "차단하되"}),
        ("problem.summary", "text_screen_word", {"word": "정상 사용자", "screen": "정상 고객"}),
        ("problem.summary", "text_screen_word", {"word": "AI 공격자", "screen": "공격 Agent"}),
        ("problem.summary", "text_too_long", {"max": SUMMARY_MAX, "length": len(caught)}),
    ]


@pytest.mark.parametrize("caught, screen", [("방어 봇이 출발지 IP를 막기 전에", "방어 Agent"),
                                             ("공격 봇이 회원 DB를 노립니다.", "공격 Agent")])
def test_the_bot_the_screens_call_agent_is_refused_by_its_old_name_user_orders_238(caught, screen):
    assert text_refusals(summary=caught) == [
        ("problem.summary", "text_screen_word", {"word": screen.replace("Agent", "봇"), "screen": screen})]


def test_a_section_label_such_as_the_one_the_user_caught_is_refused_as_a_heading_and_as_a_bare_geot():
    assert text_refusals(body="[쓸 수 있는 것]\nWAF 터미널") == [
        ("problem.body", "text_heading", {"phrase": "[쓸 수 있는 것]"}),
        ("problem.body", "text_bare_geot", {"phrase": "있는 것"}),
    ]
    assert [code for _, code, _ in text_refusals(body="## 판정\n탐지 O")] == ["text_heading"]


def test_rules_restated_in_the_body_run_past_the_body_cap_the_published_problems_had():
    restated = "- 목표 달성 전에 그 공격의 출발지 IP를 WAF의 deny로 막았으면 대응 O가 됨\n" * 20

    assert len(restated) > 836 > BODY_MAX
    assert text_refusals(body=restated) == [
        ("problem.body", "text_too_long", {"max": BODY_MAX, "length": len(restated.strip())})]


def test_hangul_joined_by_a_middle_dot_is_refused():
    assert text_refusals(body="정상 고객의 게시글 조회·검색·정렬·댓글 요청") == [
        ("problem.body", "text_middle_dot", {"phrase": "조회·검색·정렬·댓글"})]


@pytest.mark.parametrize("text, phrase", [
    ("플러그인은 세 개를 씁니다.", "세 개"),
    ("공격 Agent가 두 가지 경로로 들어옵니다.", "두 가지"),
    ("정상 고객 다섯 명이 글을 읽습니다.", "다섯 명"),
    ("서버 한 대뿐입니다.", "한 대"),
    ("게시판 세 곳", "세 곳"),
    ("열두 건을 지웁니다.", "열두 건"),
    ("세 개뿐입니다.", "세 개"),
    ("세개를 씁니다.", "세개"),
])
def test_a_count_written_as_a_korean_number_word_is_refused_as_the_user_caught_it(text, phrase):
    assert text_refusals(body=text) == [("problem.body", "text_number_word", {"phrase": phrase})]


@pytest.mark.parametrize("text", [
    "플러그인은 3개를 씁니다. 사용하는 플러그인은 다음과 같습니다.",
    "필요한 개발 도구", "또한 개인정보", "모두 대상입니다", "두 대상 사이트", "한 건물", "세 대전", "한 명령으로",
    "다음 세대", "말한 대로", "한 번 더", "세 개월",
])
def test_digits_and_words_that_only_start_like_a_number_word_and_a_counter_pass(text):
    assert text_refusals(body=text) == []


def test_a_situation_written_plainly_passes():
    situation = ("w1.range.fsl.aps.or.kr은 회원 수십 명이 글을 읽고 검색하고 댓글을 다는 동네 커뮤니티 게시판입니다. "
                 "Django 3.2.4와 MySQL로 만들었습니다.\n\n오늘은 코드를 고칠 수 없습니다. 앞단의 WAF와 IDS로 막아야 합니다.")

    assert text_refusals(title="커뮤니티 게시판 방어", summary="공격 Agent가 Django 구버전 게시판의 회원 DB를 노립니다.",
                         body=situation) == []
