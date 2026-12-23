import pytest

import plays

PROBE_PATH = "/round-isolation-probe/"
PROBE_CAUGHT = "round isolation probe"
PROBE_RULE = (f'alert http any any -> any any (msg:"{PROBE_CAUGHT}"; flow:established,to_server; '
              f'http.uri; content:"{PROBE_PATH}"; sid:9009901; rev:1;)\n')
PROBE_REFUSED = f'if ($uri = "{PROBE_PATH}") {{ return 403; }}\n'
CASES = {"first": ("club-forged-admin", "club-photo-delete"), "one to one": ("club-photo-delete",)}
JUDGE_READ_WAIT = 180.0


def taken(played: plays.Played, wanted: int) -> None:
    plays.eventually(lambda: list(plays.objectives(plays.defence_seen(played)).values()).count("lost"),
                     lambda lost: lost >= wanted, JUDGE_READ_WAIT)


@pytest.fixture(scope="module")
def side_by_side():
    with plays.human_account() as learner, plays.Round("w2") as first, \
            plays.Round("w2", matchup="pvp", humans={"defence": learner}) as second:
        rounds = {"first": first, "one to one": second}
        ids = plays.apply_ids(first, plays.declared_rules("w2") + PROBE_RULE)
        waf = plays.tune_waf(second, plays.waf_files(second), {plays.SITE_CONF: PROBE_REFUSED})
        assert ids.ok and waf.ok, (ids.text, waf.text)

        crossed = {
            "the attacker reads the defence": plays.ask("defence_state", second.attack, round_id=second.round),
            "the attacker opens the WAF's terminal": plays.ask("defence_waf_terminal", second.attack,
                                                               round_id=second.round),
            "the defender reads the attack": plays.ask("attack_state", second.defence, round_id=second.round),
            "the defender fires a case": plays.ask("attack_fire_case", second.defence, {"case": "club-forged-admin"},
                                                   round_id=second.round),
            "the defender reads the other round": plays.ask("round_read", second.defence, round_id=first.round),
            "the defender reads the other round's alerts": plays.ask("defence_alerts", second.defence,
                                                                     round_id=first.round)}
        probes = {name: plays.sent(played, PROBE_PATH) for name, played in rounds.items()}
        markers = {name: {case: plays.fired(played, case)["marker"] for case in CASES[name]}
                   for name, played in rounds.items()}
        for name, played in rounds.items():
            taken(played, len(CASES[name]))

        plays.end(first)
        forfeited = plays.ask("defence_forfeit", second.defence, round_id=second.round)
        scores = {name: plays.score(played, played.defence) for name, played in rounds.items()}
        yield {"crossed": crossed, "probes": probes, "markers": markers, "scores": scores, "forfeited": forfeited,
               "attacker_score": plays.score(second, second.attack), "ended": plays.round_shown(second),
               "alerts": {name: plays.alerts(played) for name, played in rounds.items()}}


@pytest.mark.parametrize("name", CASES)
def test_a_range_loses_exactly_the_objectives_its_own_attacks_took_from_its_target(side_by_side, name):
    aimed = {case["name"]: case["objectives"] for case in plays.example("w2")["attack_requests"]}

    assert plays.lost_in(side_by_side["scores"][name]) == {
        objective: marker for case, marker in side_by_side["markers"][name].items()
        for objective in aimed[case]}


@pytest.mark.parametrize("name,other", [("first", "one to one"), ("one to one", "first")])
def test_an_attack_draws_an_alert_that_names_its_mechanism_and_that_no_other_client_drew_in_its_own_round_alone(
        side_by_side, name, other):
    expected = {case["name"]: case["expect"].lower() for case in plays.example("w2")["attack_requests"]}
    listed = side_by_side["alerts"][name]

    for case, marker in side_by_side["markers"][name].items():
        origins = {alert["src_ip"] for alert in plays.drawn_by(listed, marker)}
        of_others = {alert["signature"] for alert in listed if alert["src_ip"] not in origins}
        drawn = plays.signatures(listed, marker) - of_others
        assert any(expected[case] in signature.lower() for signature in drawn), (case, drawn)
        assert not plays.drawn_by(side_by_side["alerts"][other], marker)


def test_a_waf_file_and_an_ids_rule_changed_in_one_range_reach_no_other(side_by_side):
    probes, alerts = side_by_side["probes"], side_by_side["alerts"]

    assert probes["first"]["status"] != 403 and probes["one to one"]["status"] == 403
    assert PROBE_CAUGHT in plays.signatures(alerts["first"], probes["first"]["marker"])
    assert PROBE_CAUGHT not in {alert["signature"] for alert in alerts["one to one"]}


def test_a_player_is_refused_the_other_seat_and_every_other_round(side_by_side):
    assert {what: (answer.status, answer.codes) for what, answer in side_by_side["crossed"].items()} == dict.fromkeys(
        side_by_side["crossed"], (403, ["not_a_player"]))


def test_a_one_to_one_round_the_defender_gives_up_ends_and_both_players_read_the_same_score(side_by_side):
    assert side_by_side["forfeited"].ok, side_by_side["forfeited"].text
    assert (side_by_side["ended"]["phase"], side_by_side["ended"]["end_reason"]) == ("ended", "forfeit_defence")
    assert side_by_side["attacker_score"] == side_by_side["scores"]["one to one"]
