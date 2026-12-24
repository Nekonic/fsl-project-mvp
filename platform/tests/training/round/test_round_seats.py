import pytest

from cr import errors
from cr.config import configured
from sandbox import vpn as tunnel
from testing import factories
from tests import rounds
from tests.shape import refused
from tests.training.round.conftest import pvp, url
from training.content import problems as content
from training.models import Player, Round
from training.round import allocation as allocations
from training.round import lifecycle, player_tokens
from users import vpn
from users.models import VpnProfile

OPEN, NAMED_BOT = {"open": True}, {"bot": {"name": "driven"}}


def steps(step: str) -> dict:
    return {"bot": {"step": step}}


def asked(client, allocation, matchup: str, attack: dict, defence: dict, problem=None):
    return client.post(f"/api/allocations/{allocation.pk}/rounds/", {
        "matchup": matchup, "players": {"attack": attack, "defence": defence},
        **({"problem": problem.pk} if problem else {})}, format="json")


def seats(found) -> dict[str, str | None]:
    return {one.side: one.user.username if one.user else None for one in Player.objects.filter(round=found)}


@pytest.fixture
def either_side(db):
    return content.save_document(factories.round_problem({"side": "both", "published": True}, bot_steps=["1", "2"]))


@pytest.fixture
def elsewhere(cloud, make_user):
    return allocations.open_allocation(make_user("third"), "w2")


ME, OTHER, GONE, NOBODY = ({"username": name} for name in ("learner", "opponent", "left", "nobody"))


@pytest.mark.parametrize("matchup, attack, defence, about, status, code, path", [
    ("atk_vs_bot", OPEN, NAMED_BOT, "defence only", 400, "matchup_not_allowed", "matchup"),
    ("pvp", ME, OTHER, "both sides", 400, "problem_not_allowed", "problem"),
    ("def_vs_bot", steps("1"), OPEN, None, 400, "required", "problem"),
    ("def_vs_bot", steps("1"), OPEN, "another wargame", 400, "invalid_choice", "problem"),
    ("def_vs_bot", OTHER, OPEN, "both sides", 400, "invalid_choice", "players.attack"),
    ("def_vs_bot", steps("3"), OPEN, "both sides", 400, "step_not_allowed", "players.attack.bot.step"),
    ("def_vs_bot", NAMED_BOT, OPEN, "both sides", 403, "not_staff", "players.attack.bot.name"),
    ("def_vs_bot", steps("1"), OTHER, "both sides", 400, "creator_unseated", "players"),
    ("atk_vs_bot", OTHER, steps("1"), "both sides", 400, "creator_unseated", "players"),
    ("pvp", NOBODY, OPEN, None, 400, "unknown_account", "players.attack.username"),
    ("pvp", GONE, OPEN, None, 400, "unknown_account", "players.attack.username"),
    ("pvp", ME, ME, None, 400, "same_account", "players.defence.username"),
    ("pvp", OPEN, OPEN, None, 400, "creator_unseated", "players"),
    ("sandbox", OTHER, OPEN, None, 400, "creator_unseated", "players"),
])
def test_a_round_a_learner_may_not_open_is_refused_by_what_is_wrong_and_made_for_nobody(
        as_learner, allocation, either_side, other, make_user, matchup, attack, defence, about, status, code, path):
    make_user("left", active=False)
    problems = {None: None, "both sides": either_side,
                "defence only": content.save_document(factories.round_problem({"published": True})),
                "another wargame": content.save_document(factories.round_problem({"wargame": "w2", "published": True},
                                                                                 bot_steps=["1"]))}

    refused(asked(as_learner, allocation, matchup, attack, defence, problems[about]), status, code, path=path)

    assert not Round.objects.exists()


@pytest.mark.parametrize("matchup, attack, defence, seated", [
    ("pvp", OPEN, OTHER, {"attack": "learner", "defence": "opponent"}),
    ("pvp", OPEN, ME, {"attack": None, "defence": "learner"}),
    ("def_vs_bot", steps("2"), OPEN, {"attack": None, "defence": "learner"}),
    ("atk_vs_bot", ME, steps("2"), {"attack": "learner", "defence": None}),
    ("sandbox", OPEN, OPEN, {"attack": "learner", "defence": "learner"}),
])
def test_a_learner_who_opens_a_round_takes_the_seat_they_name_or_the_one_left_open_for_a_person(
        as_learner, allocation, either_side, other, matchup, attack, defence, seated):
    answer = asked(as_learner, allocation, matchup, attack, defence, either_side if "bot" in matchup else None)

    assert answer.status_code == 201, answer.content
    assert seats(answer.json()["round"]) == seated
    assert [one.step for one in Player.objects.filter(client="bot")] == (["2"] if "bot" in matchup else [])


def test_staff_seat_other_accounts_and_a_sandbox_round_still_takes_only_one(as_staff, allocation, either_side, learner,
                                                                          other):
    refused(asked(as_staff, allocation, "sandbox", ME, OTHER), 400, "invalid_choice", path="players.defence.username")
    alone = asked(as_staff, allocation, "sandbox", ME, OPEN).json()["round"]
    lifecycle.discard_round(Round.objects.get(pk=alone))
    against_a_bot = asked(as_staff, allocation, "def_vs_bot", steps("1"), OTHER, either_side).json()["round"]

    assert seats(against_a_bot) == {"attack": None, "defence": other.username}


def test_a_bot_staff_name_gets_its_token_in_the_create_answer_and_nowhere_else(as_staff, allocation, either_side,
                                                                              learner):
    made = asked(as_staff, allocation, "def_vs_bot", {"bot": {"name": "claude"}}, ME, either_side).json()
    read = as_staff.get(f"/api/rounds/{made['round']}/")

    seat = Player.objects.get(round_id=made["round"], side="attack")
    token = made["bot_tokens"]["attack"]
    assert seat.client == "bot" and seat.token_hash == player_tokens.hashed(token)
    assert "bot_tokens" not in read.json() and token not in read.content.decode()
    shown = {one["side"]: one for one in read.json()["players"]}
    assert (shown["attack"]["username"], shown["defence"]["username"]) == (None, learner.username)
    assert not any({"user", "user_id"} & set(one) for one in shown.values())


@pytest.mark.parametrize("meanwhile, code", [
    (lambda allocation, staff: lifecycle.create_round(allocation, None, "sandbox", {}, by=staff), "round_open"),
    (lambda allocation, staff: allocations.close_allocation(allocation), "allocation_closed"),
], ids=["another_create", "a_close"])
def test_a_range_takes_one_open_round_even_when_a_create_or_a_close_lands_meanwhile(allocation, staff, monkeypatch,
                                                                                   meanwhile, code):
    refuse_fallen = lifecycle.refuse_fallen

    def landed_meanwhile(held):
        monkeypatch.setattr(lifecycle, "refuse_fallen", refuse_fallen)
        meanwhile(allocation, staff)

    monkeypatch.setattr(lifecycle, "refuse_fallen", landed_meanwhile)
    with pytest.raises(errors.Conflict) as raised:
        lifecycle.create_round(allocation, None, "sandbox", {}, by=staff)

    assert raised.value.code == code
    assert Round.objects.filter(allocation=allocation).exclude(phase="ended").count() == (code == "round_open")


def test_an_open_seat_is_taken_once_by_an_account_with_no_seat_in_that_round(browser, allocation, elsewhere, learner,
                                                                            other, make_user):
    beside = lifecycle.create_round(elsewhere, None, "pvp", {"attack": OPEN, "defence": OTHER}).round
    found = lifecycle.create_round(allocation, None, "pvp", {"attack": OPEN, "defence": ME}).round
    answers = []
    for user in (learner, other, other, make_user("late")):
        browser.force_authenticate(user)
        answers.append(browser.post(url(found, "players/attack/join/")))

    refused(answers[0], 409, "already_playing")
    assert [one.status_code for one in answers[1:3]] == [200, 200]
    refused(answers[3], 409, "player_taken")
    assert seats(found) == {"attack": other.username, "defence": learner.username}
    assert seats(beside) == {"attack": None, "defence": other.username}


def test_a_draft_problem_is_unknown_to_learners_and_plays_for_staff(browser, allocation, either_side, learner, other,
                                                                   staff):
    either_side.published = False
    either_side.save(update_fields=["published"])
    browser.force_authenticate(learner)
    on_draft = asked(browser, allocation, "def_vs_bot", steps("1"), ME, either_side)
    either_side.pk += 999
    on_nothing = asked(browser, allocation, "def_vs_bot", steps("1"), ME, either_side)
    either_side.pk -= 999
    found = lifecycle.create_round(allocation, either_side.pk, "def_vs_bot", {"attack": NAMED_BOT, "defence": OPEN}).round
    join = url(found, "players/defence/join/")

    refused(on_draft, 404, "unknown_problem")
    assert on_draft.json() == on_nothing.json()
    browser.force_authenticate(other)
    refused(browser.post(join), 404, "unknown_round")
    refused(browser.post("/api/rounds/999999/players/defence/join/"), 404, "unknown_round")
    assert seats(found)["defence"] is None
    browser.force_authenticate(staff)
    assert browser.post(join).status_code == 200


def test_an_account_playing_in_a_running_round_takes_no_seat_in_another_until_it_ends(browser, allocation, elsewhere,
                                                                                    learner, other):
    joinable = lifecycle.create_round(elsewhere, None, "pvp", {
        "attack": OPEN, "defence": {"username": elsewhere.opened_by.username}}).round
    first = lifecycle.start_round(pvp(allocation, other, learner))
    browser.force_authenticate(other)
    refused(browser.post(url(joinable, "players/attack/join/")), 409, "playing_elsewhere")
    lifecycle.discard_round(joinable)
    browser.force_authenticate(elsewhere.opened_by)

    named = refused(asked(browser, elsewhere, "pvp", OTHER, OPEN), 409, "playing_elsewhere",
                    path="players.attack.username")
    lifecycle.end_round(first, "ended_by_operator")

    assert named["params"] == {"username": other.username}
    assert asked(browser, elsewhere, "pvp", OTHER, OPEN).status_code == 201


def test_a_tunnel_belongs_to_one_running_round_whose_target_alone_it_lists(cloud, allocation, elsewhere, learner, other,
                                                                         staff, monkeypatch, tmp_path):
    monkeypatch.setenv("CR_VPN_DIR", str(tmp_path / "vpn"))
    defender, attacker = (vpn.issue(user, "192.0.2.10").profile for user in (learner, other))
    first, second = pvp(allocation, other, learner), pvp(elsewhere, other, elsewhere.opened_by)
    here, there = (cloud.in_slot(one.slot).box for one in (allocation, elsewhere))

    def held(profile):
        found = VpnProfile.objects.get(pk=profile.pk)
        return found.attached_round, found.attached_slot

    heard = []
    with monkeypatch.context() as listening:
        listening.setattr(lifecycle.deadlines, "rounds_changed", lambda _: heard.append(held(attacker)[0]))
        lifecycle.start_round(first)
    assert heard == [None, first.pk], "the page reads the tunnel on the word that the round started"
    starting = rounds.opened(rounds.problem(), phase="starting")
    with pytest.raises(errors.Conflict) as raised:
        lifecycle.start_round(lifecycle.round_of(second.pk))

    assert (raised.value.code, raised.value.errors[0].path) == ("playing_elsewhere", "players.attack.username")
    assert [Round.objects.get(pk=one.pk).phase for one in (second, starting)] == ["created", "starting"]
    assert there.matching("set-peer") == []
    assert (held(attacker), held(defender)) == ((first.pk, allocation.slot), (None, None))
    [attached] = here.matching("set-peer")
    assert attached.argv[2:4] == [attacker.public_key, f"{attacker.address}/32"]
    assert vpn.targets(VpnProfile.objects.get(pk=attacker.pk)) == (("w1", "https://w1.range.fsl.aps.or.kr/"),)

    lifecycle.end_round(lifecycle.round_of(first.pk), "ended_by_operator")
    assert held(attacker) == (None, None) and len(here.matching("set-peer")) == 2
    third = lifecycle.start_round(pvp(allocation, learner, staff))
    assert (held(attacker), held(defender)) == ((None, None), (third.pk, allocation.slot))
    vpn.revoke(learner)
    assert here.matching("set-peer")[-1].argv[2:] == [], "a revoked tunnel leaves kali with its profile"
    VpnProfile.objects.filter(pk=attacker.pk).update(attached_round=first.pk)
    assert lifecycle.start_round(lifecycle.round_of(second.pk)).phase == "running"
    assert held(attacker) == (second.pk, elsewhere.slot) and len(there.matching("set-peer")) == 1


def test_a_first_tunnel_issued_while_its_user_attacks_joins_the_round_at_once_and_leaves_with_it(
        cloud, allocation, learner, other, browser, monkeypatch, tmp_path):
    monkeypatch.setenv("CR_VPN_DIR", str(tmp_path / "vpn"))
    waiting = pvp(allocation, other, learner)
    kali = cloud.in_slot(allocation.slot).box

    def issued(user) -> dict:
        browser.force_authenticate(user)
        return browser.post("/api/vpn/profile/").json()

    assert issued(other)["attached_round"] is None
    vpn.revoke(other)
    running = lifecycle.start_round(waiting)
    assert kali.matching("set-peer") == []
    defends, attacks = issued(learner), issued(other)

    held = VpnProfile.objects.get(user=other)
    [attached] = kali.matching("set-peer")
    assert (defends["attached_round"], defends["targets"]) == (None, [])
    assert attacks["attached_round"] == held.attached_round == running.pk and attacks["targets"]
    assert attached.argv[2:4] == [held.public_key, f"{held.address}/32"]
    assert tunnel.read_port_map(configured().vpn) == {held.port: held.attached_address}

    lifecycle.end_round(lifecycle.round_of(running.pk), "ended_by_operator")
    held.refresh_from_db()
    assert held.attached_round is None and tunnel.read_port_map(configured().vpn) == {}
    assert kali.matching("set-peer")[-1].argv[2:] == []


@pytest.mark.parametrize("issued_before", [False, True])
def test_a_tunnel_kali_refused_is_shown_as_not_attached_and_the_next_issue_connects_it(
        cloud, allocation, learner, other, browser, monkeypatch, tmp_path, issued_before):
    monkeypatch.setenv("CR_VPN_DIR", str(tmp_path / "vpn"))
    kali = cloud.in_slot(allocation.slot).box.fail("set-peer", errors.Unavailable(code="attacker_unavailable"))
    browser.force_authenticate(other)
    if issued_before:
        browser.post("/api/vpn/profile/")
    running = lifecycle.start_round(pvp(allocation, other, learner))

    refused(browser.post("/api/vpn/profile/"), 503, "attacker_unavailable")
    read = browser.get("/api/vpn/profile/").json()
    assert (read["attached_round"], read["targets"]) == (None, [])

    kali.faults.clear()
    again = browser.post("/api/vpn/profile/").json()
    held = VpnProfile.objects.get(user=other)
    assert again["attached_round"] == running.pk and again["targets"]
    assert kali.matching("set-peer")[-1].argv[2] == held.public_key
    assert tunnel.read_port_map(configured().vpn) == {held.port: held.attached_address}


def test_a_tunnel_revoked_while_kali_takes_it_leaves_kali_again(cloud, allocation, learner, other, monkeypatch, tmp_path):
    monkeypatch.setenv("CR_VPN_DIR", str(tmp_path / "vpn"))
    vpn.issue(other, "192.0.2.10")
    put_on_kali = vpn.put_on_kali

    def revoked_meanwhile(held, reached=None):
        put_on_kali(held, reached)
        vpn.revoke(other)

    monkeypatch.setattr(vpn, "put_on_kali", revoked_meanwhile)
    assert lifecycle.start_round(pvp(allocation, other, learner)).phase == "running"
    assert cloud.in_slot(allocation.slot).box.matching("set-peer")[-1].argv[2:] == []
    assert tunnel.read_port_map(configured().vpn) == {}


def test_the_round_lists_show_open_seats_to_anyone_and_the_rest_to_who_holds_them(browser, allocation, elsewhere,
                                                                                learner, other, staff, make_user,
                                                                                either_side):
    def listed(user, query: str) -> list[int]:
        browser.force_authenticate(user)
        return [one["round"] for one in browser.get(f"/api/rounds/?{query}").json()]

    over = lifecycle.create_round(allocation, either_side.pk, "def_vs_bot", {"attack": NAMED_BOT, "defence": OPEN}).round
    lifecycle.end_round(over, "ended_by_operator")
    draft = content.save_document(factories.round_problem({"published": True}))
    hidden = lifecycle.create_round(allocation, draft.pk, "def_vs_bot", {"attack": NAMED_BOT, "defence": OPEN}).round
    draft.published = False
    draft.save(update_fields=["published"])
    waiting = lifecycle.create_round(elsewhere, None, "pvp", {"attack": OPEN, "defence": OTHER}).round
    stranger = make_user("stranger")

    assert listed(stranger, "state=joinable") == listed(staff, "state=joinable") == [waiting.pk]
    assert listed(stranger, "state=open") == listed(stranger, "mine=1") == []
    assert listed(other, "state=open") == listed(other, "mine=1") == [waiting.pk]
    assert listed(learner, "mine=1") == [over.pk] and listed(learner, "state=open") == []
    assert listed(staff, "state=open") == [waiting.pk, hidden.pk]


def test_a_round_of_a_draft_is_among_the_rounds_of_the_staff_member_who_plays_it_alone(browser, allocation, learner,
                                                                                    staff, make_user):
    draft = content.save_document(factories.round_problem({"side": "attack"}))
    tried = lifecycle.create_round(allocation, draft.pk, "atk_vs_bot",
                                   {"attack": {"username": staff.username}, "defence": NAMED_BOT}, by=staff).round

    def own(user) -> list[int]:
        browser.force_authenticate(user)
        return [one["round"] for one in browser.get("/api/rounds/?mine=true").json()]

    assert own(staff) == [tried.pk]
    assert own(make_user("other-staff", staff=True)) == own(learner) == []


def test_an_opener_in_the_attack_seat_reads_the_attack_map_and_with_no_seat_the_defence_one(as_learner, allocation,
                                                                                          learner, other, make_user,
                                                                                          monkeypatch):
    drawn = {"zones": [], "nodes": [{"id": "ids", "kind": "sensor"}, {"id": "web", "kind": "server"},
                                    {"id": "switch:dmz", "kind": "switch"}],
             "edges": [{"id": "e", "source": "web", "target": "ids"},
                       {"id": "f", "source": "web", "target": "switch:dmz"}]}
    monkeypatch.setattr("sandbox.topology.graph", lambda learner, wiring, attacker=None: drawn)

    def mapped(attacker, defender) -> list[str]:
        found = pvp(allocation, attacker, defender)
        shown = as_learner.get(url(found, "topology/")).json()
        lifecycle.discard_round(found)
        return [node["id"] for node in shown["nodes"]]

    assert mapped(learner, other) == ["web", "switch:dmz"]
    assert mapped(other, learner) == mapped(other, make_user("fourth")) == ["ids", "web", "switch:dmz"]


def test_a_round_that_never_started_is_discarded_by_who_opened_its_range_or_by_staff(browser, allocation, elsewhere,
                                                                                   learner, other, staff):
    beside = pvp(elsewhere, other, elsewhere.opened_by)
    browser.force_authenticate(learner)
    refused(browser.post(url(beside, "discard/")), 403, "not_operator")
    first = browser.post(url(pvp(allocation, other, learner), "discard/"))
    browser.force_authenticate(staff)
    second = browser.post(url(pvp(allocation, other, learner), "discard/"))
    started = lifecycle.start_round(pvp(allocation, other, learner))

    assert (first.status_code, second.status_code) == (204, 204)
    refused(browser.post(url(started, "discard/")), 409, "round_started")
    assert sorted(Round.objects.values_list("pk", flat=True)) == [beside.pk, started.pk]
