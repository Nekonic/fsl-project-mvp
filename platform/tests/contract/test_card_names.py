from tests.contract.test_error_codes import table
from training.content import bot_catalog


def test_every_card_s_korean_name_is_the_one_the_console_shows_for_its_technique():
    shown = table("console.json")

    assert {card.technique: card.korean_name for card in bot_catalog.cards()} == {
        card.technique: shown[f"attack_technique.{card.technique}"] for card in bot_catalog.cards()}
