from types import SimpleNamespace

import pytest

from cr.config import Config, RangeConfig
from sandbox import substrate


class Counted:
    built = []

    def in_slot(self, number, wargame=""):
        self.built.append(number)
        return SimpleNamespace(slot=number)


def connect(config, declared):
    return Counted()


@pytest.fixture
def reached(monkeypatch):
    monkeypatch.setattr(Counted, "built", [])
    monkeypatch.setattr(substrate.declaration, "read", lambda path, source: None)
    substrate.forget()
    config = Config(range=RangeConfig(substrate=f"{__name__}.connect"))
    yield lambda pk, slot: substrate.allocation_range(SimpleNamespace(pk=pk, slot=slot), config)
    substrate.forget()


def test_an_allocation_keeps_one_range_object_for_its_life_and_shares_it_with_no_other_allocation(reached, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(substrate, "clock", lambda: now[0])

    first, beside, after = reached(7, 2), reached(9, 3), reached(8, 2)
    now[0] += substrate.KEPT_FOR - 1
    assert (reached(7, 2), reached(9, 3), reached(8, 2)) == (first, beside, after)
    assert first is not after and Counted.built == [2, 3, 2], "a slot handed on is not reached at the addresses it had"

    now[0] += 2
    assert reached(7, 2) is not first and Counted.built == [2, 3, 2, 2]
