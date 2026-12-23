from datetime import timedelta

import pytest

from cr import errors
from cr.config import WafConfig
from telemetry import events as log
from telemetry.events import Viewer
from testing.fakerange import BR, BR_CUSTOMERS, RU, US, US_CUSTOMERS
from tests.shape import refused
from training.attack import actions as service
from training.attack import origins
from training.models import Action, Origin, Round, ToolRun

pytestmark = pytest.mark.django_db

HTTP = WafConfig().files[3]
NMAP = {"tool": "nmap", "args": ["-p", "80", "w1.range.fsl.aps.or.kr"]}
SEARCH = {"case": "board-sqli-search"}


@pytest.fixture
def found(attacker):
    return attacker.round


def denied(found, *ips, seconds: float = 1.0) -> int:
    return service.spend_by_deny(found, {HTTP: "".join(f"deny {ip};\n" for ip in ips)},
                                 found.started + timedelta(seconds=seconds))


def told(found, side: str) -> list[tuple[str, str]]:
    return [(event["kind"], event["body"].get("ip")) for event in
            log.after(found.pk, 0, Viewer(sides=frozenset({side}))).events if event["kind"].startswith("origin")]


def spent(found) -> dict[str, tuple]:
    return {row.ip: (row.spent_at, row.spent_by) for row in Origin.objects.filter(round=found).exclude(spent_at=None)}


def test_a_deny_spends_the_origin_at_the_version_s_time_and_leaves_the_box_and_its_runs_as_they_are(press, found,
                                                                                                    cloud):
    run = press("tools/", NMAP).json()["run"]

    assert denied(found, RU, seconds=30) == 1
    assert denied(found, RU, seconds=50) == 0

    assert spent(found) == {RU: (found.started + timedelta(seconds=30), "deny")}
    assert Origin.objects.exclude(spent_at=None).count() == 1
    assert cloud.edge.sets == {"pool": {RU, US, BR}, "spent": set()} and cloud.worn() == [RU]
    assert ToolRun.objects.get(pk=run).ended is None
    block = press("state/", method="get").json()["remaining"]
    assert (block["origin"]["ip"], block["left"], block["total"], block["spent"], block["origin_spent"]) == (
        RU, 2, 3, [RU], True)
    assert (told(found, "attack"), told(found, "defence")) == ([("origin.spent", RU)], [("origin.refused", RU)])


def test_a_customer_s_deny_and_a_deny_outside_the_round_s_time_spend_nothing(found):
    found.ends_at = found.started + timedelta(seconds=900)
    found.save(update_fields=["ends_at"])

    assert [denied(found, US_CUSTOMERS[0]), denied(found, RU, seconds=-1), denied(found, RU, seconds=901)] == [0, 0, 0]
    found.phase = "ended"
    found.save(update_fields=["phase"])
    assert denied(found, RU) == 0
    assert spent(found) == {}


def test_moving_on_from_a_refused_origin_wears_the_next_before_the_edge_cuts_the_one_left(press, found, cloud,
                                                                                          monkeypatch):
    done = []
    wear, spend = origins.box.wear_origin, origins.edge.spend
    monkeypatch.setattr(origins.box, "wear_origin", lambda *given: (done.append("worn"), wear(*given)))
    monkeypatch.setattr(origins.edge, "spend", lambda *given: (done.append("cut"), spend(*given)))
    run = press("tools/", NMAP).json()["run"]
    denied(found, RU)
    press("cases/", SEARCH)
    press("requests/", {"method": "GET", "path": "/"})

    moved = press("origins/next/")

    press("cases/", SEARCH)
    press("requests/", {"method": "GET", "path": "/"})
    assert (moved.status_code, moved.json()["remaining"]["origin"]["ip"], moved.json()["remaining"]["origin_spent"]) \
        == (200, BR, False)
    assert done == ["worn", "cut"], "round 1040's curl left on the cut address and stalled for 2 min 16 s"
    assert cloud.edge.sets["spent"] == {RU} and [RU in one.argv for one in cloud.edge.matching("conntrack")] == [True]
    assert ToolRun.objects.get(pk=run).stopped_by == "origin_left"
    assert list(Action.objects.filter(round=found, kind__in=("case", "request")).values_list("source_ip", flat=True)) \
        == [RU, RU, BR, BR]
    refused(press("origins/choose/", {"ip": RU}), 409, "origin_blocked")
    assert cloud.worn() == [RU, BR]


def test_an_origin_chosen_by_hand_is_worn_and_the_one_left_stays_choosable(press, found, cloud):
    run = press("tools/", NMAP).json()["run"]

    chosen = press("origins/choose/", {"ip": US})

    assert (chosen.status_code, chosen.json()["origin"]["ip"], chosen.json()["remaining"]["left"]) == (200, US, 3)
    assert ToolRun.objects.get(pk=run).stopped_by == "origin_left"
    assert press("origins/choose/", {"ip": US}).status_code == press("origins/choose/", {"ip": RU}).status_code == 200
    refused(press("origins/choose/", {"ip": "10.9.9.9"}), 404, "unknown_origin")
    assert cloud.worn() == [RU, US, RU] and cloud.edge.sets["spent"] == set()
    assert (told(found, "attack"), told(found, "defence")) == ([("origin.switched", US), ("origin.switched", RU)], [])


def test_an_origin_denied_after_the_attacker_left_it_is_cut_at_the_next_move_and_stays_cut_when_the_edge_reboots(
        press, found, cloud):
    press("origins/choose/", {"ip": US})
    denied(found, RU)

    refused(press("origins/choose/", {"ip": RU}), 409, "origin_blocked")
    press("origins/choose/", {"ip": BR})
    denied(found, BR)

    assert cloud.worn() == [RU, US, BR] and cloud.edge.sets["spent"] == {RU}
    cloud.edge.rebooted()
    origins.keep_edge(found)
    assert cloud.edge.sets == {"pool": {RU, US, BR}, "spent": {RU}}


def test_an_origin_denied_between_the_check_and_the_move_is_refused(press, found, cloud, monkeypatch):
    checked = origins.choosable
    monkeypatch.setattr(origins, "choosable", lambda found, ip: (checked(found, ip), denied(found, US))[0])

    refused(press("origins/choose/", {"ip": US}), 409, "origin_blocked")

    assert cloud.worn() == [RU]


def test_of_two_moves_from_the_same_origin_only_the_first_happens(press, found, cloud):
    leaving = origins.wearing(found)
    press("origins/next/")

    assert origins.switch(found, cloud, leaving, US) == (False, [])
    assert origins.wearing(found).ip == BR and cloud.worn() == [RU, BR]


def test_once_every_origin_is_spent_every_write_is_refused_and_the_state_still_answers(press, found):
    press("origins/choose/", {"ip": US})

    assert denied(found, "all") == 3

    for rest, body in (("requests/", {"method": "GET", "path": "/"}), ("cases/", SEARCH), ("tools/", NMAP),
                       ("loot/", {"value": []}), ("origins/next/", None), ("origins/choose/", {"ip": RU})):
        refused(press(rest, body), 409, "origins_spent")
    state = press("state/", method="get").json()["remaining"]
    assert (state["origin"]["ip"], state["left"], sorted(state["spent"])) == (US, 0, sorted([RU, US, BR]))
    assert told(found, "attack")[-1] == ("origins.spent", None)


def test_the_next_round_of_an_allocation_starts_with_every_origin_open_at_the_edge(press, found, cloud):
    denied(found, RU)
    press("origins/next/")
    Round.objects.filter(pk=found.pk).update(phase="ended", ended=found.started)
    later = Round.objects.create(allocation=found.allocation, problem=found.problem, matchup=found.matchup,
                                 phase="running", snapshot=found.snapshot, started=found.started)

    filled = origins.fill_pool(later)

    assert cloud.edge.sets == {"pool": {RU, US, BR}, "spent": set()}
    assert (filled.origin.ip, filled.left, cloud.worn()[-1]) == (RU, 3, RU)


@pytest.mark.parametrize("rest, body, status", [
    ("requests/", {"method": "GET", "path": "/"}, 200),
    ("cases/", {"case": "no-such-case"}, 404),
    ("loot/", {"value": "nothing here"}, 409),
])
def test_every_answer_tells_the_attacker_the_origin_worn_and_the_origins_left(press, rest, body, status):
    answer = press(rest, body)

    assert (answer.status_code, answer["X-Origin"], answer["X-Origins-Left"]) == (status, RU, "3")
    if status == 200:
        assert answer.json()["remaining"] == {"origin": {"id": "ru", "label": "Russia", "ip": RU}, "left": 3,
                                              "total": 3, "spent": [], "origin_spent": False}


def test_a_customer_keeps_sending_from_its_own_address_once_every_origin_is_spent(found, cloud):
    denied(found, "all")

    fired = service.fire_benign(found, "board-normal-search-with-apostrophe", BR_CUSTOMERS[0], "Mozilla/5.0")
    sent = service.send_as_customer(found, US_CUSTOMERS[0], "GET", "/")

    assert (fired.status, sent.status) == (200, 200)
    left = cloud.customers.sent[-2:]
    assert [f"--interface {ip}" in one.text and f"X-Request-ID: {marker}" in one.text for one, ip, marker in
            zip(left, (BR_CUSTOMERS[0], US_CUSTOMERS[0]), (fired.marker, sent.marker))] == [True, True]
    assert not cloud.box.matching(fired.marker) and not cloud.box.matching(sent.marker)
    for send in (lambda: service.fire_benign(found, "board-normal-search-with-apostrophe", US, "Mozilla/5.0"),
                 lambda: service.send_as_customer(found, RU, "GET", "/")):
        with pytest.raises(errors.Invalid):
            send()


def test_customers_are_offered_no_address_of_an_attack_origin(found):
    assert set(origins.customer_addresses(found)) == {*US_CUSTOMERS, *BR_CUSTOMERS}
