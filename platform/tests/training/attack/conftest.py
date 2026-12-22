from dataclasses import replace

import pytest
from django.utils import timezone

from cr import config
from testing.fakerange import BR, RU, US, AttackRange
from tests import rounds
from training.attack import actions as service
from training.attack import origins
from training.models import Origin, Round


@pytest.fixture
def cloud(monkeypatch, tmp_path):
    reached = AttackRange()
    built = config.build()
    chosen = replace(built, box=replace(built.box, default_origin="ru"),
                     jump=replace(built.jump, directory=str(tmp_path / "jump"), host="jump.range.test", port=2222))
    for module in (service, origins):
        monkeypatch.setattr(module, "configured", lambda: chosen)
        monkeypatch.setattr(module, "range_of", lambda found: reached)
    return reached


def another_round():
    found = rounds.opened(rounds.problem())
    for place, ip in (("ru", RU), ("br", BR), ("us", US)):
        Origin.objects.create(round=found, origin_id=place, label=place, ip=ip,
                              worn_at=timezone.now() if ip == RU else None)
    return found


@pytest.fixture
def attack_round(db, cloud):
    another_round()
    found = rounds.opened(rounds.problem())
    another_round()
    origins.fill_pool(found)
    return found


@pytest.fixture
def attacker(attack_round, learner):
    return rounds.playing(attack_round, "attack", learner)


@pytest.fixture
def other(attacker, make_user):
    return rounds.playing(Round.objects.first(), "attack", make_user("other"))


@pytest.fixture
def as_attacker(browser, attacker):
    browser.force_authenticate(attacker.user)
    return browser


def url(found, rest: str) -> str:
    return f"/api/rounds/{found.pk}/attack/{rest}"


@pytest.fixture
def press(as_attacker, attacker):
    def pressed(rest: str, body: dict | None = None, method: str = "post"):
        return getattr(as_attacker, method)(url(attacker.round, rest), body, format="json")

    return pressed
