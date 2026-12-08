import pytest

from cr import errors
from telemetry import events as log
from telemetry.events import Viewer
from testing.fakerange import BR, RU, US
from testing.fakes import FakeElastic
from tests import rounds
from tests.training.attack.conftest import (
    after_start,
    codes,
    denied_line,
    error_document,
    spent_from_log,
    url,
)
from training.attack import actions as service
from training.attack import origins
from training.models import Round, ToolRun

pytestmark = pytest.mark.django_db

ATTACK_VIEW = Viewer(sides=frozenset({"attack"}))


@pytest.fixture
def frail(attack_round, learner, browser):
    rounds.playing(attack_round, "attack", learner)
    browser.force_authenticate(learner)
    return attack_round


def denied(found, *ips):
    es = FakeElastic()
    for n, ip in enumerate(ips or (RU,)):
        es.add(f"e{n}", error_document(after_start(found, n + 1), denied_line(ip)))
    return spent_from_log(es, found)


def kinds(found):
    return [(event["kind"], {key: value for key, value in event["body"].items() if key != "spent_at"})
            for event in log.after(found.pk, 0, ATTACK_VIEW).events if event["kind"].startswith("origin")]


def test_the_pool_holds_every_attack_origin_and_the_box_wears_the_default_first(attack_round, cloud):
    [filled] = cloud.edge.matching("nft -f -")

    assert filled.stdin.splitlines() == ["flush set ip edge pool", "flush set ip edge spent",
                                         f"add element ip edge pool {{ {RU}, {US}, {BR} }}"]
    assert cloud.worn() == [RU]


def test_a_refused_origin_stays_worn_with_no_edge_drop_and_its_runs_keep_running(frail, browser, cloud):
    running = browser.post(url(frail, "tools/"), {"tool": "nmap", "args": ["-p", "80", "w1.range.fsl.aps.or.kr"]},
                           format="json").json()

    assert denied(frail) == 1

    answer = browser.get(url(frail, "state/"))
    assert not cloud.edge.matching("edge spent")
    assert not cloud.edge.matching("conntrack -D")
    assert not cloud.box.matching("kill -TERM")
    assert ToolRun.objects.get(pk=running["run"]).stopped_by is None
    assert cloud.worn() == [RU]
    block = answer.json()["remaining"]
    assert (block["origin"]["ip"], block["left"], block["total"], block["spent"], block["origin_spent"]) == (
        RU, 2, 3, [RU], True)
    assert (answer["X-Origin"], answer["X-Origins-Left"]) == (RU, "2")
    assert kinds(frail)[-1] == ("origin.spent", {"ip": RU, "by": "deny"})
    assert "origin.switched" not in [kind for kind, _ in kinds(frail)]


def test_the_defence_is_told_which_origin_its_deny_refused_and_the_attacker_is_not(frail):
    denied(frail)

    told = [(event["kind"], event["body"]) for event in log.after(frail.pk, 0, Viewer(sides=frozenset({"defence"}))).events
            if event["kind"].startswith("origin")]
    assert told == [("origin.refused", {"ip": RU, "by": "deny"})]
    assert "origin.refused" not in [kind for kind, _ in kinds(frail)]


def test_an_origin_left_by_hand_says_the_attacker_switched_it_and_spends_nothing(frail, browser):
    browser.post(url(frail, "origins/next/"))

    assert kinds(frail) == [("origin.switched", {"ip": BR, "by": "player"})]


def test_an_origin_given_up_is_not_told_to_the_defence(frail, browser):
    browser.post(url(frail, "origins/next/"))

    assert [event["kind"] for event in log.after(frail.pk, 0, Viewer(sides=frozenset({"defence"}))).events
            if event["kind"].startswith("origin")] == []


def test_moving_on_from_a_refused_origin_drops_it_at_the_edge_stops_its_runs_and_keeps_the_deny(frail, browser,
                                                                                                  cloud):
    running = browser.post(url(frail, "tools/"), {"tool": "nmap", "args": ["-p", "80", "w1.range.fsl.aps.or.kr"]},
                           format="json").json()
    denied(frail)
    refused_at = origins.Origin.objects.get(round=frail, ip=RU).spent_at

    answer = browser.post(url(frail, "origins/next/"), format="json")

    assert answer.status_code == 200
    assert (answer.json()["remaining"]["origin"]["ip"], answer.json()["remaining"]["origin_spent"]) == (BR, False)
    assert cloud.edge.matching(f"nft add element ip edge spent {{ {RU} }}")
    assert cloud.edge.matching(f"conntrack -D -s {RU}")
    assert ToolRun.objects.get(pk=running["run"]).stopped_by == "origin_left"
    assert cloud.worn() == [RU, BR]
    left = origins.Origin.objects.get(round=frail, ip=RU)
    assert (left.spent_by, left.spent_at) == ("deny", refused_at) and left.left_at is not None
    assert kinds(frail)[-2:] == [("origin.spent", {"ip": RU, "by": "deny"}), ("origin.switched", {"ip": BR, "by": "player"})]


def test_an_edge_that_refuses_the_drop_still_leaves_the_box_on_the_next_origin(frail, browser, cloud):
    denied(frail)
    cloud.edge.answer("edge spent", "nft: no such table", exit_code=1)

    with pytest.raises(errors.Unavailable):
        service.next_origin(frail, frail.players.first())

    assert origins.remaining(frail).origin.ip == BR
    assert cloud.worn() == [RU, BR]


def test_requests_keep_leaving_from_the_refused_origin_until_the_player_moves_on(frail, browser, cloud):
    from training.models import Action

    denied(frail)
    before = browser.post(url(frail, "requests/"), {"method": "GET", "path": "/"}, format="json")
    browser.post(url(frail, "origins/next/"), format="json")
    after = browser.post(url(frail, "requests/"), {"method": "GET", "path": "/"}, format="json")

    assert [Action.objects.get(pk=one.json()["action"]).source_ip for one in (before, after)] == [RU, BR]


def test_a_later_round_on_the_same_allocation_starts_with_no_origin_spent_at_the_edge(as_attacker, attacker, cloud):
    as_attacker.post(url(attacker.round, "origins/next/"), format="json")
    first = attacker.round
    first.phase, first.ended = "ended", first.started
    first.save(update_fields=["phase", "ended"])
    later = Round.objects.create(allocation=first.allocation, problem=first.problem, matchup=first.matchup,
                                 phase="running", snapshot=first.snapshot, started=first.started)

    origins.fill_pool(later)

    started = cloud.edge.matching("nft -f -")[-1].stdin.splitlines()
    assert started[:2] == ["flush set ip edge pool", "flush set ip edge spent"], (
        "the slot is rebuilt only when the allocation is released, so an allocation's next round must not inherit "
        "the last round's spent origins")
    assert not any(line.startswith("add element ip edge spent") for line in started)
    assert all(address in "\n".join(started) for address in (RU, US, BR))


def test_leaving_an_unblocked_origin_keeps_it_choosable_and_off_the_edge(as_attacker, attacker, cloud):
    answer = as_attacker.post(url(attacker.round, "origins/next/"), format="json")

    assert answer.status_code == 200
    assert answer.json()["origin"]["ip"] == BR
    assert (answer.json()["remaining"]["spent"], answer.json()["remaining"]["left"]) == ([], 3)
    assert not cloud.edge.matching("edge spent {")
    assert origins.Origin.objects.get(round=attacker.round, ip=RU).left_at is None

    back = as_attacker.post(url(attacker.round, "origins/choose/"), {"ip": RU}, format="json")

    assert (back.status_code, back.json()["origin"]["ip"]) == (200, RU)
    assert cloud.worn() == [RU, BR, RU]
    assert [body["ip"] for kind, body in kinds(attacker.round) if kind == "origin.switched"] == [BR, RU]


def test_choosing_an_origin_wears_it_stops_runs_and_lists_it_as_current(frail, browser, cloud):
    running = browser.post(url(frail, "tools/"), {"tool": "nmap", "args": ["-p", "80", "w1.range.fsl.aps.or.kr"]},
                           format="json").json()

    answer = browser.post(url(frail, "origins/choose/"), {"ip": US}, format="json")

    assert (answer.status_code, answer.json()["remaining"]["origin"]["ip"]) == (200, US)
    assert cloud.worn() == [RU, US]
    assert ToolRun.objects.get(pk=running["run"]).stopped_by == "origin_left"
    assert kinds(frail) == [("origin.switched", {"ip": US, "by": "player"})]


def test_choosing_the_worn_origin_changes_nothing(frail, browser, cloud):
    answer = browser.post(url(frail, "origins/choose/"), {"ip": RU}, format="json")

    assert (answer.status_code, answer.json()["remaining"]["origin"]["ip"]) == (200, RU)
    assert cloud.worn() == [RU] and kinds(frail) == []


def test_an_unknown_origin_is_refused(frail, browser):
    answer = browser.post(url(frail, "origins/choose/"), {"ip": "10.9.9.9"}, format="json")

    assert (answer.status_code, codes(answer)) == (404, ["unknown_origin"])


def test_an_origin_blocked_and_left_is_cut_at_the_edge_and_cannot_be_chosen_again(frail, browser, cloud):
    denied(frail)
    browser.post(url(frail, "origins/choose/"), {"ip": US}, format="json")

    answer = browser.post(url(frail, "origins/choose/"), {"ip": RU}, format="json")

    assert (answer.status_code, codes(answer)) == (409, ["origin_blocked"])
    assert cloud.edge.matching(f"nft add element ip edge spent {{ {RU} }}")
    assert cloud.worn() == [RU, US]


def test_an_origin_blocked_after_the_attacker_left_it_cannot_be_chosen_and_is_cut_at_the_next_move(
        frail, browser, cloud):
    browser.post(url(frail, "origins/choose/"), {"ip": US}, format="json")
    denied(frail, RU)

    refused = browser.post(url(frail, "origins/choose/"), {"ip": RU}, format="json")
    browser.post(url(frail, "origins/choose/"), {"ip": BR}, format="json")

    assert (refused.status_code, codes(refused)) == (409, ["origin_blocked"])
    assert cloud.edge.matching(f"nft add element ip edge spent {{ {RU} }}")
    assert origins.remaining(frail).left == 2


def test_an_origin_blocked_between_the_check_and_the_move_is_refused_not_ignored(frail, browser, cloud, monkeypatch):
    checked = origins.choosable
    monkeypatch.setattr(origins, "choosable", lambda found, ip: (checked(found, ip), denied(found, US))[0])

    answer = browser.post(url(frail, "origins/choose/"), {"ip": US}, format="json")

    assert (answer.status_code, codes(answer)) == (409, ["origin_blocked"])
    assert cloud.worn() == [RU]


def test_once_every_origin_is_spent_every_write_refuses_origins_spent_and_reads_still_answer(frail, browser):
    assert denied(frail, RU, BR, US) == 3

    writes = [
        browser.post(url(frail, "requests/"), {"method": "GET", "path": "/"}, format="json"),
        browser.post(url(frail, "cases/"), {"case": "board-sqli-search"}, format="json"),
        browser.post(url(frail, "tools/"), {"tool": "nmap", "args": []}, format="json"),
        browser.post(url(frail, "loot/"), {"value": []}, format="json"),
        browser.post(url(frail, "origins/next/"), format="json"),
        browser.post(url(frail, "origins/choose/"), {"ip": US}, format="json"),
    ]
    read = browser.get(url(frail, "state/"))

    assert [(answer.status_code, codes(answer)) for answer in writes] == [(409, ["origins_spent"])] * 6
    assert all(answer["X-Origins-Left"] == "0" and "remaining" not in answer.json() for answer in writes)
    assert read.status_code == 200
    assert (read.json()["remaining"]["origin"]["ip"], read.json()["remaining"]["origin_spent"]) == (RU, True)
    assert kinds(frail)[-1] == ("origins.spent", {})
    assert sorted(read.json()["remaining"]["spent"]) == sorted([RU, US, BR])


def test_the_round_s_end_empties_the_edge_so_the_box_reaches_nothing_between_rounds(as_attacker, attacker, cloud):
    from training.round import lifecycle as match

    match.end_round(attacker.round, "ended_by_operator")

    emptied = cloud.edge.matching("nft -f -")[-1].stdin.splitlines()
    assert emptied == ["flush set ip edge pool", "flush set ip edge spent"], (
        "edge.nft drops every address outside pool, so an empty pool stops a process the learner left on kali "
        "from reaching the target once the round no longer reads the WAF's error log")


def test_the_box_wears_the_next_origin_before_the_edge_drops_the_left_one(frail, browser, monkeypatch):
    done = []
    wear, spend = origins.box.wear_origin, origins.edge.spend
    monkeypatch.setattr(origins.box, "wear_origin", lambda chosen, runner: (done.append("wear"), wear(chosen, runner)))
    monkeypatch.setattr(origins.edge, "spend", lambda router, ip, settings: (done.append("drop"), spend(router, ip, settings)))

    denied(frail)
    assert done == []
    browser.post(url(frail, "origins/next/"), format="json")

    assert done == ["wear", "drop"], (
        "review r43 R13: round 1040's curl sent between the edge drop and the switch kept the spent source in "
        "kali's conntrack and stalled 2 min 16 s")


def test_a_case_sent_after_its_origin_was_refused_but_before_the_box_moved_names_the_origin_it_left_from(
        frail, browser, cloud):
    origins.marked_spent(frail, RU, after_start(frail, 1), "deny")

    browser.post(url(frail, "cases/"), {"case": "board-sqli-search"}, format="json")
    origins.switch(frail, origins.range_of(frail), origins.wearing(frail), BR)
    browser.post(url(frail, "cases/"), {"case": "board-sqli-search"}, format="json")

    assert [action.source_ip for action in frail.actions.order_by("id")] == [RU, BR], (
        "review r53 N4: round 1067's action 5511 left from 5.188.10.10 before the box moved, was named 181.8.0.10 "
        "and lost its own GET / 403 to a separate row")
    assert cloud.worn() == [RU, BR]


def test_the_edge_spent_set_holds_the_origins_the_box_left_not_every_spent_one(frail, browser, cloud):
    denied(frail)
    origins.load_edge(frail, origins.range_of(frail))
    assert cloud.edge.matching("nft -f -")[-1].stdin.splitlines()[2:] == [f"add element ip edge pool {{ {RU}, {US}, {BR} }}"]

    browser.post(url(frail, "origins/next/"), format="json")
    denied(frail, BR)
    origins.load_edge(frail, origins.range_of(frail))

    assert cloud.edge.matching("nft -f -")[-1].stdin.splitlines()[2:] == [
        f"add element ip edge pool {{ {RU}, {US}, {BR} }}", f"add element ip edge spent {{ {RU} }}"]

def test_a_second_move_on_from_the_same_origin_leaves_the_origin_the_first_one_moved_to(frail, browser, cloud):
    stale = origins.wearing(frail)
    browser.post(url(frail, "origins/next/"), format="json")

    moved, refused = origins.switch(frail, origins.range_of(frail), stale, US)

    assert (moved, refused) == (False, [])
    assert origins.wearing(frail).ip == BR
    assert cloud.worn() == [RU, BR]
    assert not cloud.edge.matching("edge spent {"), (
        "review: two overlapping attack_next_origin calls moved RU to BR and then BR to US")


def test_once_every_origin_is_blocked_by_the_defence_the_round_ends_even_after_moves(frail, browser):
    browser.post(url(frail, "origins/choose/"), {"ip": US}, format="json")
    browser.post(url(frail, "origins/choose/"), {"ip": BR}, format="json")

    assert denied(frail, RU, US, BR) == 3
    assert origins.remaining(frail).left == 0
    assert kinds(frail)[-1] == ("origins.spent", {})
