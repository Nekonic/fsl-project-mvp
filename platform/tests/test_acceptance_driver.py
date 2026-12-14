import importlib.util
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from domain.scoring.objectives import CLOCK_SKEW

ROOT = Path(__file__).resolve().parents[2]
TEST = ROOT / "test"
PLAYS = TEST / "plays.py"
CONFTEST = TEST / "conftest.py"
SHARED_ROUNDS = TEST / "shared_rounds.py"
CRITERIA = TEST / "test_acceptance.py"
RULE_CHANGES = TEST / "test_rule_changes.py"
RULE_TEST_ISOLATION = TEST / "test_rule_test_isolation.py"
ORIGIN_SPEND = TEST / "test_origin_spend.py"
ORIGIN_PLACEMENT = TEST / "test_origin_placement.py"
README = TEST / "README.md"
NAMED_IN_PLAYS = re.compile(r"\bplays\.(?!py\b)([A-Za-z_]\w*)")


def executed(spec, monkeypatch):
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def driver(monkeypatch):
    before = set(sys.modules)
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.syspath_prepend(str(TEST))
    plays = executed(importlib.util.spec_from_file_location("plays", PLAYS), monkeypatch)
    executed(importlib.util.spec_from_file_location("conftest", CONFTEST), monkeypatch)
    shared_rounds = executed(importlib.util.spec_from_file_location("shared_rounds", SHARED_ROUNDS), monkeypatch)
    criteria = executed(importlib.util.spec_from_file_location("test_acceptance", CRITERIA), monkeypatch)
    rule_changes = executed(importlib.util.spec_from_file_location("test_rule_changes", RULE_CHANGES), monkeypatch)
    yield SimpleNamespace(plays=plays, shared_rounds=shared_rounds, criteria=criteria, rule_changes=rule_changes)
    for name in set(sys.modules) - before:
        if str(getattr(sys.modules[name], "__file__", "") or "").startswith(str(TEST)):
            sys.modules.pop(name, None)


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class ScoreDesk:
    def __init__(self, plays, judged_at_read=None):
        self.answer, self.judged_at_read, self.reads, self.asked = plays.Answer, judged_at_read, 0, []

    def ask(self, operation, client, body=None, **named):
        self.asked.append(operation)
        if operation == "defence_alerts":
            return self.answer(200, {"alerts": [], "next": named.get("after", 0)})
        assert operation == "round_score", operation
        self.reads += 1
        pending = self.judged_at_read is None or self.reads < self.judged_at_read
        return self.answer(200, {"pending": pending, "reads": self.reads,
                                 "objectives": {"lost": [], "kept": []}, "free_actions": {"by_origin": []}})


def at_the_desk(monkeypatch, plays, desk):
    clock = Clock()
    monkeypatch.setattr(plays, "ask", desk.ask)
    monkeypatch.setattr(plays, "operator", lambda: "operator")
    monkeypatch.setattr(plays, "time", clock)
    return clock, plays.Played(allocation=1, round=7, wargame="w1", attack=None)


def test_an_ended_round_whose_score_stays_pending_fails_naming_the_round_instead_of_passing_the_pending_score_on(
        monkeypatch, driver):
    plays = driver.plays
    desk = ScoreDesk(plays)
    clock, played = at_the_desk(monkeypatch, plays, desk)

    with pytest.raises(AssertionError, match=r"round 7\b.*pending"):
        plays.score(played)

    assert desk.reads > 1 and clock.now > 0, (desk.reads, clock.now)


def test_an_ended_round_s_score_is_read_again_until_the_judge_has_run(monkeypatch, driver):
    plays = driver.plays
    desk = ScoreDesk(plays, judged_at_read=4)
    _, played = at_the_desk(monkeypatch, plays, desk)

    scored = plays.score(played)

    assert scored.ok and scored.body["pending"] is False and desk.reads == 4, scored.body


def test_a_running_round_s_score_is_read_once_without_waiting_for_a_judge_that_runs_only_after_the_end(
        monkeypatch, driver):
    plays = driver.plays
    desk = ScoreDesk(plays)
    clock, played = at_the_desk(monkeypatch, plays, desk)

    answer = plays.live_score(played)

    assert answer.ok and answer.body["pending"] is True, answer.body
    assert (desk.reads, clock.now) == (1, 0.0), (
        f"a running round's score is pending until the judge, so waiting on it only spends time: "
        f"{desk.reads} reads over {clock.now}s")


def test_score_when_ready_returns_at_the_first_read_whose_score_meets_its_condition(monkeypatch, driver):
    plays = driver.plays
    desk = ScoreDesk(plays)
    _, played = at_the_desk(monkeypatch, plays, desk)

    scored = plays.score_when_ready(played, until=lambda body: body["reads"] >= 3)

    assert (scored["reads"], desk.reads) == (3, 3), (
        f"the condition held at the third read and the helper went on reading a running round's pending score: "
        f"returned read {scored['reads']} after {desk.reads} reads")
    assert desk.asked == ["defence_alerts", "round_score"] * 3, (
        f"a running round's alerts are taken in only by the defence's reads, so each live score read follows one: "
        f"{desk.asked}")


def fired_w1(driver) -> dict:
    markers = {name: f"marker-{name}" for name in driver.shared_rounds.red_team_cases()}
    return {"markers": markers, "declared": driver.plays.declared_cases("w1")}


def alert(marker: str, signature: str, engine: str = "waf") -> dict:
    return {"request_id": marker, "engine": engine, "signature": signature, "src_ip": "198.51.100.7", "rule": "1"}


def naming_every_case(full_run: dict) -> list[dict]:
    expects = {case["name"]: case["expect"] for case in full_run["declared"] if case.get("expect")}
    return [alert(marker, f"{expects[name]} attack detected", engine)
            for name, marker in full_run["markers"].items() for engine in ("ids", "waf")]


def test_criterion_3_fails_naming_each_fired_attack_case_whose_alerts_do_not_name_its_mechanism(driver):
    full_run = fired_w1(driver)
    control = driver.shared_rounds.CONTROL
    full_run["alerts"] = [alert(full_run["markers"][control], "SQL Injection Attack Detected via libinjection")]
    silent = sorted(set(full_run["markers"]) - {control})

    with pytest.raises(AssertionError) as refused:
        driver.criteria.test_criterion_3_attack_cases_draw_alerts_that_name_their_mechanism(full_run)

    assert all(name in str(refused.value) for name in silent), str(refused.value)


def test_criterion_3_holds_when_every_fired_attack_case_draws_an_alert_naming_its_mechanism(driver):
    full_run = fired_w1(driver)
    full_run["alerts"] = naming_every_case(full_run)

    driver.criteria.test_criterion_3_attack_cases_draw_alerts_that_name_their_mechanism(full_run)


def test_full_run_waits_until_every_fired_attack_case_names_its_mechanism_and_sqlmap_drew_more_than_one(driver):
    full_run = fired_w1(driver)
    ready = driver.shared_rounds.full_run_ready
    every = naming_every_case(full_run)
    traversal = full_run["markers"][driver.shared_rounds.LAST_ATTACK]
    sqlmap = full_run["markers"][driver.shared_rounds.SQLMAP]
    without_traversal_naming = [one if one["request_id"] != traversal else {**one, "signature": "Restricted File Access"}
                                for one in every]
    one_sqlmap_alert = [one for one in every if one["request_id"] != sqlmap] + [alert(sqlmap, "SQL Injection")]

    assert not ready(without_traversal_naming, full_run["markers"])
    assert not ready(one_sqlmap_alert, full_run["markers"])
    assert ready(every, full_run["markers"])


def noisy_round(driver, signature: str) -> dict:
    rules = driver.shared_rounds.NOISY_RULE
    return {"noisy_rules": (rules, rules), "noisy_reload": {"ok": True, "stdout": "", "stderr": ""},
            "noisy_markers": {driver.shared_rounds.CONTROL: "marker-1", driver.shared_rounds.UNION: "marker-2"},
            "noisy_alerts": [{"request_id": "benign-7", "signature": signature, "src_ip": "10.0.0.5"}]}


def test_criterion_4_fails_when_the_benign_search_drew_an_alert_but_not_from_the_noisy_rule(driver):
    seen = noisy_round(driver, driver.shared_rounds.PORTED_MESSAGE)

    with pytest.raises(AssertionError):
        driver.rule_changes.test_criterion_4_a_rule_that_alerts_on_a_benign_case_shows_in_the_alerts_not_at_reload(
            seen)


def test_criterion_4_holds_when_the_noisy_rule_alerted_on_the_benign_search(driver):
    seen = noisy_round(driver, driver.shared_rounds.NOISY_MESSAGE)

    driver.rule_changes.test_criterion_4_a_rule_that_alerts_on_a_benign_case_shows_in_the_alerts_not_at_reload(seen)


class CloseDesk:
    def __init__(self, plays, refused=None):
        self.answer, self.refused = plays.Answer, dict(refused or {})

    def ask(self, operation, client, body=None, **named):
        if operation == "allocation_close" and named["allocation_id"] in self.refused:
            status, code = self.refused[named["allocation_id"]]
            return self.answer(status, {"errors": [{"code": code}]})
        return self.answer(200, {})


def held(monkeypatch, plays, refused=None, allocations=(9,)):
    monkeypatch.setattr(plays, "ask", CloseDesk(plays, refused).ask)
    monkeypatch.setattr(plays, "operator", lambda: "operator")
    return [plays.Played(allocation=allocation, round=3, wargame="w1", attack=None) for allocation in allocations]


def round_holding(plays, played):
    holding = plays.Round("w1")
    holding.played = played
    return holding


def test_a_close_the_platform_refused_still_stops_the_heartbeat_and_leaves_the_allocation_marked_open(
        monkeypatch, driver):
    plays = driver.plays
    [played] = held(monkeypatch, plays, {9: (500, "server_error")})

    closed = plays.close(played)

    assert closed.status == 500 and not played.closed, closed
    assert played.stopped.is_set(), "the heartbeat went on keeping alive an allocation the driver had given up on"


def test_a_round_whose_allocation_would_not_close_fails_naming_the_allocation_and_the_answer(monkeypatch, driver):
    plays = driver.plays
    [played] = held(monkeypatch, plays, {9: (500, "server_error")})

    with pytest.raises(AssertionError, match=r"allocation 9\b.*500.*server_error"):
        round_holding(plays, played).__exit__(None, None, None)


def test_a_round_already_failing_keeps_its_own_error_when_its_allocation_would_not_close(monkeypatch, driver):
    plays = driver.plays
    [played] = held(monkeypatch, plays, {9: (500, "server_error")})

    assert not round_holding(plays, played).__exit__(RuntimeError, RuntimeError("the round failed"), None)
    assert played.stopped.is_set()


def test_a_round_whose_allocation_was_already_closed_by_the_platform_closes_quietly(monkeypatch, driver):
    plays = driver.plays
    [played] = held(monkeypatch, plays, {9: (409, "allocation_closed")})

    round_holding(plays, played).__exit__(None, None, None)

    assert played.closed and played.stopped.is_set()


def test_the_run_s_last_close_names_every_allocation_that_would_not_close(monkeypatch, driver):
    plays = driver.plays
    opened = held(monkeypatch, plays, {5: (500, "server_error"), 6: (409, "allocation_closed")}, allocations=(4, 5, 6))

    left = plays.unclosed(opened)

    assert list(left) == [5] and "server_error" in left[5], left
    assert [played.closed for played in opened] == [True, False, True]


def loaded(monkeypatch, path: Path):
    return executed(importlib.util.spec_from_file_location(path.stem, path), monkeypatch)


def isolation_round(*new_alerts) -> dict:
    live = {"id": 1, "request_id": "0f3c9a", "src_ip": "10.20.0.7", "signature": "SQL Injection"}
    return {"before_alerts": [], "after_alerts": [live, *new_alerts], "live": "0f3c9a"}


@pytest.mark.parametrize("request_id", ["replay-41-0123456789abcdef", "check-0123456789ab"])
def test_rule_test_isolation_fails_when_a_reload_check_s_replayed_request_reaches_the_round_s_alerts(
        monkeypatch, driver, request_id):
    isolation = loaded(monkeypatch, RULE_TEST_ISOLATION)
    leaked = {"id": 2, "request_id": request_id, "src_ip": "10.20.0.3", "signature": "SQL Injection"}

    with pytest.raises(AssertionError, match="reached the round's alerts"):
        isolation.test_a_rule_test_adds_no_detection_to_the_round(isolation_round(leaked))


def test_rule_test_isolation_holds_when_only_the_live_case_alerted(monkeypatch, driver):
    isolation = loaded(monkeypatch, RULE_TEST_ISOLATION)

    isolation.test_a_rule_test_adds_no_detection_to_the_round(isolation_round())


def test_origin_spend_denies_the_first_origin_in_the_waf_files_through_the_defence_terminal(monkeypatch, driver):
    plays = driver.plays
    spend = loaded(monkeypatch, ORIGIN_SPEND)
    ip, tuned, ran = "203.0.113.9", [], []
    monkeypatch.setattr(plays, "attack_seen", lambda played: {"remaining": {"origin": {"ip": ip}}})
    monkeypatch.setattr(plays, "waf_files", lambda played: {plays.SITE_CONF: "set $site 1;\n", plays.HTTP_CONF: ""})
    monkeypatch.setattr(plays, "tune_waf", lambda played, files: tuned.append(files) or plays.Reloaded(
        {"ok": True}, {"version": 2}))
    monkeypatch.setattr(plays, "send", lambda played, method, path: plays.Answer(
        200, {"status": 403, "remaining": {"spent": [ip]}}))
    monkeypatch.setattr(spend, "run", lambda *given, **named: ran.append(given) or SimpleNamespace(ok=True, stderr=""))

    first, _ = spend.spend_the_first_origin(plays.Played(allocation=1, round=7, wargame="w1", attack=None))

    assert first["ip"] == ip
    assert ran == [], f"the deny was written and nginx reloaded as root, outside the defence terminal: {ran}"
    assert tuned == [{plays.SITE_CONF: f"set $site 1;\ndeny {ip};\n"}], tuned


def test_origin_placement_fails_naming_the_pipeline_kibana_reads_when_an_origin_lands_in_another_country(
        monkeypatch, driver):
    placement = loaded(monkeypatch, ORIGIN_PLACEMENT)
    origins = placement.declared_origins()
    placed = [{"doc": {"_source": {"src_geo": {"country_iso_code": "ZZ" if origin is origins[0] else origin["country"],
                                                "location": {"lat": 1.0, "lon": 2.0}}}}}
              for origin in origins for _ in range(2)]
    monkeypatch.setattr(placement.requests, "post",
                        lambda *given, **named: SimpleNamespace(json=lambda: {"docs": placed}))

    with pytest.raises(AssertionError, match=f"GeoIP pipeline Kibana reads.*'{origins[0]['id']}'") as failed:
        placement.test_every_origin_is_placed_in_its_country_by_the_geoip_pipeline_kibana_reads(None)
    assert "score" not in str(failed.value), failed.value


class Held:
    def __init__(self, played):
        self.played = played

    def __enter__(self):
        return self.played

    def __exit__(self, kind, value, trace):
        return False


def test_the_board_round_fires_the_refused_case_later_than_the_platform_s_clock_allowance_after_the_answered_request(
        monkeypatch, driver):
    plays, shared = driver.plays, driver.shared_rounds
    clock, sent = Clock(), []
    played = plays.Played(allocation=1, round=7, wargame="w1", attack="attack")

    def fired(round_played, case, wait=plays.TOOL_WAIT):
        sent.append(("case", case, clock.now))
        return {"marker": f"case-{len(sent)}", "status": 403}

    def send(round_played, method, path, **given):
        sent.append(("request", path, clock.now))
        return plays.Answer(200, {"marker": "answered", "status": 200})

    monkeypatch.setattr(shared, "time", clock)
    monkeypatch.setattr(plays, "time", clock)
    for name, fake in {"Round": lambda *given, **named: Held(played), "fired": fired, "send": send,
                       "attack_seen": lambda *given, **named: {"objectives": []},
                       "live_score": lambda *given, **named: plays.Answer(200, {}),
                       "alerts_until": lambda *given, **named: [], "marked": lambda listed, marker: [],
                       "appended": lambda *given, **named: {}, "tune_waf": lambda *given, **named: None,
                       "loot": lambda *given, **named: plays.Answer(200, {}),
                       "end": lambda *given, **named: plays.Answer(200, {}),
                       "score": lambda *given, **named: plays.Answer(200, {}),
                       "score_when_ready": lambda *given, **named: {}}.items():
        monkeypatch.setattr(plays, name, fake)
    monkeypatch.setattr(shared, "auth_users_of", lambda allocation: {"admin": "pbkdf2_sha256$1$salt$digest"})

    shared.board_round.__wrapped__(None)

    answered = next(index for index, one in enumerate(sent) if one[0] == "request")
    refused = next(one for one in sent[answered + 1:] if one[0] == "case")
    assert refused[1] == shared.CONTROL, sent
    assert refused[2] - sent[answered][2] > CLOCK_SKEW.total_seconds(), (
        f"the refused case went out {refused[2] - sent[answered][2]:.3f}s after the answered request; the platform "
        f"counts an action started within {CLOCK_SKEW.total_seconds():.1f}s after a loss as before it, so the refused "
        f"case would be the breach's attributed action whenever the two land that close: {sent}")


def test_every_plays_name_the_test_readme_gives_exists_in_plays(driver):
    named = set(NAMED_IN_PLAYS.findall(README.read_text(encoding="utf-8")))

    assert named and sorted(name for name in named if not hasattr(driver.plays, name)) == []
