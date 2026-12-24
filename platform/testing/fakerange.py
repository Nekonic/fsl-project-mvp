from __future__ import annotations

from dataclasses import dataclass, field

from sandbox.fabric import Plan as FabricPlan
from sandbox.pool import COMPLETE, DELETING, READY, Plan
from sandbox.runner import Drifted, Node, Segment, Shape
from sandbox.wiring import Wiring
from testing.fakes import W1_TRUTH, FakeEdge, FakeRunner, Gateway, Sensor, SensorNode, w1_runner

KALI = "cr-kali"
CUSTOMERS = "cr-customers"
KALI_MANAGEMENT = "172.29.0.20"
WAF_MANAGEMENT = "172.29.0.30"
SENSOR_MANAGEMENT = "172.29.0.40"
RU, US, BR = "5.188.10.10", "73.0.0.10", "177.54.144.10"
US_CUSTOMERS = ("73.0.0.11", "73.0.0.12")
BR_CUSTOMERS = ("177.54.144.11",)
OK_PAGE = "HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nServer: nginx\r\n\r\n<p>hello</p>\ncr.status=200\n"
ASSIGNED = {1: "w1", 2: "w2", 3: "w1"}
RECORDS = "cr.records=\n\n=cr.records\n"
POST_PAGE = ("HTTP/1.1 200 OK\r\nSet-Cookie: csrftoken=abc123\r\n\r\n"
             '<input name="csrfmiddlewaretoken" value="tok456">\nhttp_code=200\n')
SENSOR_BASELINE = 'alert http any any -> any any (msg:"baseline"; sid:9000001; rev:1;)\n'


def segment(segment_id: str, label: str, attack: str, customers: tuple[str, ...]) -> Segment:
    nodes = tuple(Node(CUSTOMERS, address) for address in customers) + (Node(KALI, attack),)
    return Segment(id=segment_id, name=label, origin=label, subnet=f"{attack}/24", network=f"net-{segment_id}",
                   gateway=attack.rsplit(".", 1)[0] + ".1", nodes=nodes + (Node("cr-edge", attack[:-2] + "1"),))


@dataclass
class DefenceRange:
    sensors: dict[str, Sensor] = field(default_factory=dict)
    nodes: dict[str, SensorNode] = field(default_factory=dict)
    gateway: Gateway = field(default_factory=Gateway)
    slots: list[int] = field(default_factory=list)

    def baseline_rules(self, role: str) -> str:
        return SENSOR_BASELINE

    def runner(self, role: str, segment_id: str = ""):
        if role == "waf":
            return self.gateway
        return self.sensors.setdefault(role, Sensor())

    def node_runner(self, role: str):
        return self.nodes.setdefault(role, SensorNode(sensor=self.sensors.setdefault(role, Sensor())))

    def describe(self) -> Shape:
        return Shape(segments=(segment("ru", "Russia", RU, ()), segment("us", "United States", US, US_CUSTOMERS),
                               segment("br", "Brazil", BR, BR_CUSTOMERS)), sensors=())

    def address(self, role: str) -> str:
        return {"waf": WAF_MANAGEMENT, "sensor": SENSOR_MANAGEMENT}.get(role, "")

    def host_key_alias(self, address: str) -> str:
        return ""

    def in_slot(self, number: int, wargame: str = "") -> "DefenceRange":
        self.slots.append(number)
        return self


@dataclass
class AttackRange:
    box: FakeRunner = field(default_factory=FakeRunner)
    edge: FakeRunner = field(default_factory=FakeEdge)
    customers: FakeRunner = field(default_factory=FakeRunner)
    launched: list[str] = field(default_factory=list)
    segments_given: tuple[Segment, ...] = field(default_factory=lambda: (
        segment("ru", "Russia", RU, ()),
        segment("us", "United States", US, US_CUSTOMERS),
        segment("br", "Brazil", BR, BR_CUSTOMERS),
    ))

    def __post_init__(self):
        for runner in (self.box, self.customers):
            runner.answer("cr.status=", OK_PAGE)
            runner.answer("http_code=", "http_code=200\n")

    def describe(self) -> Shape:
        return Shape(segments=self.segments_given, sensors=())

    def runner(self, role: str, segment_id: str = "") -> FakeRunner:
        if role == "customers":
            return self.customers
        return self.edge if role == "edge" else self.box

    def node_runner(self, role: str) -> FakeRunner:
        return self.runner(role)

    def launcher(self, segment_id: str):
        self.launched.append(segment_id)

        def launch(image: str, argv: list[str], timeout: float = 600.0):
            return self.box(argv, timeout=timeout)

        return launch

    def address(self, role: str) -> str:
        return KALI_MANAGEMENT

    def connect_ahead(self) -> list[str]:
        return []

    def host_key_alias(self, address: str) -> str:
        return ""

    def worn(self) -> list[str]:
        return [one.argv[-1] for one in self.box.matching("set-origin")]


@dataclass
class FakeSlot(AttackRange):
    slot: int = 1
    defence: DefenceRange = field(default_factory=DefenceRange)
    target: FakeRunner = field(default_factory=lambda: w1_runner(W1_TRUTH))
    resets: int = 0
    ensured: list[str] = field(default_factory=list)
    configured: int = 0
    stood: str | None = None
    stack_state: str = READY
    deletes_at_once: bool = True
    fails_to_build: str = ""
    setup: dict[str, str] = field(default_factory=dict)
    nova: str = "ACTIVE"
    created: str = ""
    stale: bool = False
    waited: list[float] = field(default_factory=list)

    def __post_init__(self):
        super().__post_init__()
        self.customers.answer("cr.records=", RECORDS)
        for runner in (self.box, self.customers):
            for post in (1, 7, 16):
                runner.answer(f"w1.range.fsl.aps.or.kr/posts/{post}/", POST_PAGE)
            runner.answer("w1.range.fsl.aps.or.kr/accounts/login/", POST_PAGE)
        self.defence.runner("sensor").rules = SENSOR_BASELINE

    @property
    def wargame(self) -> str:
        return self.stood or ASSIGNED.get(self.slot, "")

    def runner(self, role: str, segment_id: str = ""):
        if role == "edge":
            return self.edge
        if role == "customers":
            return self.customers
        if role in ("attacker", "proxy"):
            return self.box
        if role == "site":
            return self.target
        return self.defence.runner(role)

    def node_runner(self, role: str):
        return self.defence.node_runner(role)

    def baseline_rules(self, role: str) -> str:
        return self.defence.baseline_rules(role)

    def address(self, role: str) -> str:
        return self.defence.address(role) or super().address(role)

    def reset_slot(self):
        self.resets += 1
        self.teardown_slot()
        return [(f"cr-slot-{self.slot}", f"stack-{self.slot}-{self.resets}")]

    def ensure_slot(self, renew: bool = True, wargame: str = ""):
        self.ensured.append(wargame)
        if self.fails_to_build:
            raise Drifted(self.fails_to_build)
        self.stood, self.stack_state = wargame or self.stood or ASSIGNED.get(self.slot, ""), READY
        standing = ((f"cr-slot-{self.slot}-kali", "server", "ACTIVE"),) + tuple(
            (f"cr-slot-{self.slot}-{role}", f"server-{role}", status) for role, status in self.setup.items())
        return Plan(standing=standing, stack_id=f"fresh-{self.slot}", stack=COMPLETE)

    def configure_slot(self):
        self.configured += 1
        return []

    def settled(self, plan: Plan, seconds: float) -> Plan:
        self.waited.append(seconds)
        return plan

    def teardown_slot(self):
        if self.stood is None:
            return []
        if self.deletes_at_once:
            self.stood = None
        else:
            self.stack_state = DELETING
        return [("stack", f"stack-{self.slot}")]

    def has_stack(self) -> bool:
        return self.stood is not None

    def wiring(self):
        return Wiring()


@dataclass
class FakeCloud:
    slots: int = 2
    held: dict[int, FakeSlot] = field(default_factory=dict)
    size: tuple[int, int] = (4, 8192)
    room: bool = True
    standing_from_the_start: bool = True
    fabric: FabricPlan = field(default_factory=lambda: FabricPlan(present=("cr-attack", "cr-dmz")))
    leftovers: list[tuple[str, str]] = field(default_factory=list)
    fabric_removed: bool = False
    missing: set[int] = field(default_factory=set)
    planned: list[tuple[int, ...]] = field(default_factory=list)
    bakes: list[tuple[str, str]] = field(default_factory=list)
    bake_refused: Exception | None = None
    site_images: dict[str, str] = field(default_factory=dict)

    def bake(self, name: str, user_data: str) -> str:
        self.bakes.append((name, user_data))
        if self.bake_refused is not None:
            raise self.bake_refused
        self.site_images[f"img-{len(self.bakes)}"] = name
        return f"img-{len(self.bakes)}"

    def drop_images(self, named, kept) -> list[str]:
        dropped = [ident for ident, name in self.site_images.items() if named.fullmatch(name) and ident not in kept]
        for ident in dropped:
            del self.site_images[ident]
        return dropped

    def in_slot(self, number: int, wargame: str = "") -> FakeSlot:
        if number not in self.held:
            standing = self.standing_from_the_start and number not in self.missing
            self.held[number] = FakeSlot(slot=number, stood=ASSIGNED.get(number) if standing else None)
        return self.held[number]

    def standing_stacks(self) -> dict[int, tuple[str, str]]:
        return {number: (slot.stood, slot.stack_state) for number in sorted(set(range(1, self.slots + 1)) | set(self.held))
                if (slot := self.in_slot(number)).stood is not None and number not in self.missing}

    def has_room(self) -> bool:
        return self.room

    def range_size(self) -> tuple[int, int]:
        return self.size

    def plan_fabric(self) -> FabricPlan:
        return self.fabric

    def ensure_fabric(self) -> FabricPlan:
        return self.fabric

    def teardown_fabric(self):
        self.fabric_removed = True
        return [("network", "cr-attack"), ("network", "cr-dmz")]

    def clean_leftovers(self):
        return list(self.leftovers)

    def plan_slots(self, numbers=None) -> list[Plan]:
        wanted = list(range(1, self.slots + 1)) if numbers is None else list(numbers)
        self.planned.append(tuple(wanted))
        return [Plan(slot=number, boot=("kali",)) if self.in_slot(number).stood is None or number in self.missing
                else Plan(slot=number, wargame=self.in_slot(number).stood, standing=(
                    (f"cr-slot-{number}-kali", f"server-{number}", self.in_slot(number).nova),),
                    stale=("stale",) if self.in_slot(number).stale else (), created=self.in_slot(number).created,
                    stack_id=f"stack-{number}") for number in wanted]


HELD: dict[str, object] = {}


def connect(options, declared):
    return HELD["range"]
