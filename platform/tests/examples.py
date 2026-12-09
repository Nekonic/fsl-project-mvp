import json
from pathlib import Path

from domain.wargames import benign_names as named_benign
from domain.wargames import round_cases

REPO = Path(__file__).resolve().parents[2]
EXAMPLES = ("w1", "w2")


def exported(wargame: str) -> dict:
    return json.loads((REPO / "wargames" / wargame / "wargame.json").read_text(encoding="utf-8"))


def document(wargame: str) -> dict:
    return exported(wargame)["document"]


def cases(wargame: str = "w1") -> list[dict]:
    return round_cases(document(wargame))


def every_case() -> list[dict]:
    return [case for wargame in EXAMPLES for case in cases(wargame)]


def benign_names(wargame: str) -> tuple[str, ...]:
    return named_benign(document(wargame))


def aims_kept(document: dict) -> dict:
    keys = {objective.get("key") for objective in document.get("objectives") or ()}
    return {**document, "attack_requests": [
        {**entry, "objectives": [key for key in entry.get("objectives") or () if key in keys]}
        for entry in document.get("attack_requests") or ()]}


def changed(wargame: str, **changes) -> dict:
    return aims_kept({key: value for key, value in {**document(wargame), **changes}.items() if value is not None})


def stored_as(wargame: str, **changes):
    from training.content import wargames
    from training.models import Wargame

    found = Wargame.objects.get(pk=wargame)
    made = wargames.versioned(found, aims_kept({**wargames.latest(found).document, **changes}), None, wargames.PASSED)
    wargames.forget()
    return made


def with_target(wargame: str, target: dict) -> None:
    from sandbox import targets

    before = targets.provided[0]
    targets.provide(lambda: {**before(), wargame: target})
