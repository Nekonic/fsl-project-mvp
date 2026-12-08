import pytest

from domain.bots import play_from


def defence_play(**extra):
    return {"model": "claude-haiku-5-5", "budget_usd": 2, "max_turns": 200,
            "pace": {"per_window": 4, "window_s": 300, "min_gap_s": 45},
            "allowance": {"operations": ["defence_state"]}, **extra}


def test_a_play_carries_its_watch_interval_when_the_step_names_one_and_refuses_one_under_a_second():
    assert play_from(defence_play(watch_s=75)).shown()["watch_s"] == 75
    assert play_from(defence_play()).watch_s is None
    with pytest.raises(ValueError):
        play_from(defence_play(watch_s=0))

