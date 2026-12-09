from dataclasses import dataclass

import pytest

from cr.config import Config, RangeConfig
from sandbox import fabric, openstack, substrate
from sandbox.runner import Node, Segment, Shape

built: list[int] = []


class Counted:
    def __init__(self, slot: int = 0):
        self.slot = slot

    def in_slot(self, number: int, wargame: str = "") -> "Counted":
        built.append(number)
        return Counted(number)


def connect(config, declared) -> Counted:
    return Counted()


@dataclass
class Held:
    pk: int
    slot: int


CONFIG = Config(range=RangeConfig(substrate=f"{__name__}.connect"))


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    built.clear()
    monkeypatch.setattr(substrate.declaration, "read", lambda path, source: None)
    substrate.forget()
    yield
    substrate.forget()


def test_an_open_allocation_reaches_its_range_through_one_object():
    first = substrate.allocation_range(Held(pk=7, slot=2), CONFIG)
    again = substrate.allocation_range(Held(pk=7, slot=2), CONFIG)

    assert first is again and first.slot == 2
    assert built == [2]


def test_another_allocation_on_the_same_slot_gets_a_range_of_its_own():
    first = substrate.allocation_range(Held(pk=7, slot=2), CONFIG)
    later = substrate.allocation_range(Held(pk=8, slot=2), CONFIG)

    assert first is not later
    assert built == [2, 2]


def test_a_kept_range_is_read_again_after_its_life(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(substrate, "clock", lambda: now[0])
    first = substrate.allocation_range(Held(pk=7, slot=2), CONFIG)
    now[0] += substrate.KEPT_FOR - 1
    assert substrate.allocation_range(Held(pk=7, slot=2), CONFIG) is first
    now[0] += 2

    assert substrate.allocation_range(Held(pk=7, slot=2), CONFIG) is not first
    assert built == [2, 2]


def test_an_allocation_with_no_slot_is_not_kept():
    substrate.allocation_range(Held(pk=7, slot=0), CONFIG)
    substrate.allocation_range(Held(pk=7, slot=0), CONFIG)

    assert substrate.kept == {}


def test_a_kept_shape_without_the_host_is_read_again(monkeypatch):
    def shaped(*nodes):
        return Shape(segments=(Segment(id=fabric.MANAGEMENT, name="m", origin="", subnet="", network="", gateway="",
                                       nodes=tuple(nodes)),), sensors=())

    reads = [shaped(Node(name="cr-kali", address="10.31.0.5"))]
    monkeypatch.setattr(openstack.OpenStack, "_read", lambda self: reads.pop(0))
    monkeypatch.setattr(openstack.OpenStack, "_key", property(lambda self: ("p", self.slot)))
    reached = openstack.OpenStack(declared=None, cloud=None, get=None, slot=3)
    reached._shape = shaped()

    assert reached._address("cr-kali") == "10.31.0.5"
    assert reads == []
