import pytest

from domain.bots import Card, draw_card, play_from


class Cycling:
    def __init__(self):
        self.offered = []
        self.turn = 0

    def choice(self, seq):
        self.offered.append(list(seq))
        picked = seq[self.turn % len(seq)]
        self.turn += 1
        return picked


def test_draw_card_takes_each_allowed_card_with_equal_chance():
    rng = Cycling()

    drawn = [draw_card(["A3", "A1", "A2", "A1"], rng) for _ in range(6)]

    assert rng.offered == [["A1", "A2", "A3"]] * 6
    assert sorted(drawn) == ["A1", "A1", "A2", "A2", "A3", "A3"]


def defence_play(**extra):
    return {"model": "claude-haiku-5-5", "budget_usd": 2, "max_turns": 200,
            "pace": {"per_window": 4, "window_s": 300, "min_gap_s": 45},
            "allowance": {"operations": ["defence_state"]}, **extra}


def test_a_play_carries_its_watch_interval_when_the_step_names_one_and_refuses_one_under_a_second():
    assert play_from(defence_play(watch_s=75)).shown()["watch_s"] == 75
    assert play_from(defence_play()).watch_s is None
    with pytest.raises(ValueError):
        play_from(defence_play(watch_s=0))


def test_the_card_tells_the_attack_bot_to_open_with_its_technique_and_say_why_it_moves_off_it():
    card = Card(id="A6", technique="T1110", name="Brute Force", quote="Adversaries may use brute force.",
                url="https://attack.mitre.org/versions/v20/techniques/T1110/", object_version="2.8",
                wargames=("board",), release="v20.1")

    stance = card.stance()

    assert "T1110 Brute Force" in stance
    assert "Open the attack with this technique" in stance
    assert "say why" in stance
    assert "for the defender's debrief" not in stance


def test_the_card_gives_the_attack_bot_the_korean_technique_name_the_debrief_shows_and_tells_it_to_use_it():
    card = Card(id="A6", technique="T1110", name="Brute Force", quote="Adversaries may use brute force.",
                url="https://attack.mitre.org/versions/v20/techniques/T1110/", object_version="2.8",
                wargames=("board",), release="v20.1", korean_name="무차별 대입")

    stance = card.stance()

    assert "무차별 대입" in stance, "review r29 C2: the intent lines said 무작위 대입 beside the card's 무차별 대입"
    assert "name this technique in Korean only as" in stance
