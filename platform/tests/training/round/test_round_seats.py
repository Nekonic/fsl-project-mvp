import pytest

from cr import errors
from tests.shape import refused
from tests.training.round.conftest import pvp, url
from training.models import Player, Round
from training.round import allocation as allocations
from training.round import lifecycle as service
from users import vpn
from users.models import VpnProfile


def learner_bot_round(problem_id, learner):
    return {"problem": problem_id, "matchup": "def_vs_bot",
            "players": {"attack": {"bot": {"step": "1"}}, "defence": {"username": learner.username}}}


@pytest.fixture
def draft(bot_problem):
    bot_problem.published = False
    bot_problem.save(update_fields=["published"])
    return bot_problem


def test_a_learner_cannot_open_a_round_on_a_draft_and_hears_the_same_answer_as_for_no_problem(
        as_learner, allocation, draft, learner):
    rounds = f"/api/allocations/{allocation.pk}/rounds/"
    on_draft = as_learner.post(rounds, learner_bot_round(draft.pk, learner), format="json")
    on_nothing = as_learner.post(rounds, learner_bot_round(draft.pk + 999, learner), format="json")

    refused(on_draft, 404, "unknown_problem")
    refused(on_nothing, 404, "unknown_problem")
    assert on_draft.json() == on_nothing.json()
    assert not Round.objects.filter(allocation=allocation).exists()

    draft.published = True
    draft.save(update_fields=["published"])
    opened = as_learner.post(rounds, learner_bot_round(draft.pk, learner), format="json")
    assert opened.status_code == 201, opened.content


def test_staff_still_open_a_test_round_on_a_draft(as_staff, allocation, draft, learner):
    opened = as_staff.post(f"/api/allocations/{allocation.pk}/rounds/", learner_bot_round(draft.pk, learner),
                           format="json")

    assert opened.status_code == 201, opened.content


def test_a_learner_cannot_join_a_staff_test_round_on_a_draft(browser, allocation, problem, other):
    found = service.create_round(allocation, problem.pk, "def_vs_bot",
                                 {"attack": {"bot": {"name": "driven"}}, "defence": {"open": True}}).round
    browser.force_authenticate(other)

    refused(browser.post(url(found, "players/defence/join/")), 404, "unknown_round")
    refused(browser.post("/api/rounds/999999/players/defence/join/"), 404, "unknown_round")
    assert Player.objects.get(round=found, side="defence").user is None

    problem.published = True
    problem.save()
    assert browser.post(url(found, "players/defence/join/")).status_code == 200


def test_staff_join_a_test_round_on_a_draft(browser, allocation, problem, staff):
    found = service.create_round(allocation, problem.pk, "def_vs_bot",
                                 {"attack": {"bot": {"name": "driven"}}, "defence": {"open": True}}).round
    browser.force_authenticate(staff)

    assert browser.post(url(found, "players/defence/join/")).status_code == 200


@pytest.fixture
def elsewhere(cloud, make_user):
    return allocations.open_allocation(make_user("third"), "w2")


def test_a_round_cannot_seat_an_account_still_playing_in_another_round(browser, allocation, elsewhere, learner,
                                                                     other):
    first = service.start_round(pvp(allocation, other, learner))
    browser.force_authenticate(elsewhere.opened_by)
    asked = {"matchup": "pvp", "players": {"attack": {"username": other.username}, "defence": {"open": True}}}

    named = refused(browser.post(f"/api/allocations/{elsewhere.pk}/rounds/", asked, format="json"),
                    409, "playing_elsewhere", path="players.attack.username")
    assert named["params"] == {"username": other.username}
    assert not Round.objects.filter(allocation=elsewhere).exists()

    service.end_round(first, "ended_by_operator")
    assert browser.post(f"/api/allocations/{elsewhere.pk}/rounds/", asked, format="json").status_code == 201


def test_a_round_that_never_starts_does_not_hold_its_accounts(browser, allocation, elsewhere, learner, other):
    pvp(allocation, other, learner)

    service.discard_round(pvp(elsewhere, other, elsewhere.opened_by))
    found = service.create_round(elsewhere, None, "pvp", {"attack": {"open": True},
                                                           "defence": {"username": learner.username}}).round
    browser.force_authenticate(other)
    assert browser.post(url(found, "players/attack/join/")).status_code == 200


def test_a_round_does_not_start_while_a_seated_account_plays_in_another_running_round(
        cloud, allocation, elsewhere, learner, other, monkeypatch, tmp_path):
    monkeypatch.setenv("CR_VPN_DIR", str(tmp_path / "vpn"))
    profile = vpn.issue(other, "192.0.2.10").profile
    first = pvp(allocation, other, learner)
    second = pvp(elsewhere, other, elsewhere.opened_by)
    service.start_round(first)
    elsewhere_box = cloud.in_slot(elsewhere.slot).box

    with pytest.raises(errors.Conflict) as raised:
        service.start_round(service.round_of(second.pk))

    assert raised.value.code == "playing_elsewhere"
    assert raised.value.errors[0].path == "players.attack.username"
    assert raised.value.params == {"username": other.username}
    assert Round.objects.get(pk=second.pk).phase == "created"
    kept = VpnProfile.objects.get(pk=profile.pk)
    assert (kept.attached_round, kept.attached_slot) == (first.pk, allocation.slot)
    assert elsewhere_box.matching("set-peer") == []

    service.end_round(service.round_of(first.pk), "ended_by_operator")
    assert service.start_round(service.round_of(second.pk)).phase == "running"
    moved = VpnProfile.objects.get(pk=profile.pk)
    assert (moved.attached_round, moved.attached_slot) == (second.pk, elsewhere.slot)


def test_staff_test_accounts_may_play_in_several_rounds_at_once(allocation, elsewhere, learner, staff):
    pvp(allocation, staff, learner)

    assert pvp(elsewhere, staff, elsewhere.opened_by).pk


def test_an_account_still_playing_in_another_round_cannot_join_an_open_seat(browser, allocation, elsewhere, learner,
                                                                          other):
    first = service.start_round(pvp(allocation, other, learner))
    found = service.create_round(elsewhere, None, "pvp", {"attack": {"open": True},
                                                           "defence": {"username": elsewhere.opened_by.username}}).round
    browser.force_authenticate(other)

    refused(browser.post(url(found, "players/attack/join/")), 409, "playing_elsewhere")
    assert Player.objects.get(round=found, side="attack").user is None

    service.end_round(first, "ended_by_operator")
    assert browser.post(url(found, "players/attack/join/")).status_code == 200


def test_the_tunnel_is_not_moved_off_a_round_still_running(cloud, allocation, elsewhere, learner, other, make_user,
                                                          monkeypatch, tmp_path):
    monkeypatch.setenv("CR_VPN_DIR", str(tmp_path / "vpn"))
    profile = vpn.issue(other, "192.0.2.10").profile
    first = service.start_round(pvp(allocation, other, learner))
    second = pvp(elsewhere, make_user("fourth"), elsewhere.opened_by)
    elsewhere_box = cloud.in_slot(elsewhere.slot).box

    with pytest.raises(errors.Conflict) as raised:
        vpn.attach(other, second.pk, elsewhere, service.round_not_ended)

    assert raised.value.code == "playing_elsewhere"
    kept = VpnProfile.objects.get(pk=profile.pk)
    assert (kept.attached_round, kept.attached_slot) == (first.pk, allocation.slot)
    assert elsewhere_box.matching("set-peer") == []

    Round.objects.filter(pk=first.pk).update(phase="ended")
    assert vpn.attach(other, second.pk, elsewhere, service.round_not_ended) is True
    moved = VpnProfile.objects.get(pk=profile.pk)
    assert (moved.attached_round, moved.attached_slot) == (second.pk, elsewhere.slot)


def test_the_map_follows_the_seat_and_the_operator_default_only_applies_with_no_seat():
    attack, defence = Player(side="attack"), Player(side="defence")

    assert service.shown_side([attack], operator=True) == "attack"
    assert service.shown_side([defence], operator=False) == "defence"
    assert service.shown_side([attack, defence], operator=False) == "defence"
    assert service.shown_side([], operator=True) == "defence"
    assert service.shown_side([], operator=False) == "attack"


def test_an_opener_in_the_attack_seat_reads_the_attack_map(as_learner, allocation, other, monkeypatch):
    from sandbox import topology

    drawn = {"zones": [], "nodes": [{"id": "ids", "kind": "sensor"}, {"id": "web", "kind": "server"},
                                    {"id": "switch:dmz", "kind": "switch"}],
             "edges": [{"id": "e", "source": "web", "target": "ids"},
                       {"id": "f", "source": "web", "target": "switch:dmz"}]}
    monkeypatch.setattr(topology, "graph", lambda learner, wiring, attacker=None: drawn)
    made = as_learner.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "matchup": "pvp", "players": {"attack": {"open": True}, "defence": {"username": other.username}}}, format="json")
    found = Round.objects.get(pk=made.json()["round"])

    shown = as_learner.get(url(found, "topology/")).json()

    assert ([node["id"] for node in shown["nodes"]], [edge["id"] for edge in shown["edges"]]) == (
        ["web", "switch:dmz"], ["f"])


def test_a_player_whose_round_ended_no_longer_keeps_the_allocation_alive(browser, allocation, learner, other):
    found = pvp(allocation, other, learner)
    browser.force_authenticate(other)
    assert browser.post(f"/api/allocations/{allocation.pk}/heartbeat/").status_code == 200

    service.end_round(found, "ended_by_operator")

    refused(browser.post(f"/api/allocations/{allocation.pk}/heartbeat/"), 403, "not_a_player")
