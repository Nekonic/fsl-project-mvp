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


def benign_names(wargame: str) -> tuple[str, ...]:
    return named_benign(document(wargame))


def aims_kept(document: dict) -> dict:
    keys = {objective.get("key") for objective in document.get("objectives") or ()}
    return {**document, "attack_requests": [
        {**entry, "objectives": [key for key in entry.get("objectives") or () if key in keys]}
        for entry in document.get("attack_requests") or ()]}


def stored_as(wargame: str, **changes):
    from training.content import wargames
    from training.models import Wargame

    found = Wargame.objects.get(pk=wargame)
    made = wargames.versioned(found, aims_kept({**wargames.latest(found).document, **changes}), None, wargames.PASSED)
    wargames.forget()
    return made


def judged_by_changes_alone(wargame: str = "w2") -> list[str]:
    changes = [one for one in document(wargame)["objectives"] if one["judge"] == "check"]
    stored_as(wargame, judge_files=["check"], objectives=changes)
    return [one["key"] for one in changes]


def with_target(wargame: str, target: dict) -> None:
    from sandbox import targets

    before = targets.provided[0]
    targets.provide(lambda: {**before(), wargame: target})
