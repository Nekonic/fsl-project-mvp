import time
from datetime import datetime

import pytest

import plays

SETUP = plays.Setup(wargame="w1", title="Acceptance reload mistakes board")
CUSTOMER_WAIT = 2 * plays.BENIGN_EVERY_S + 60.0
FEWEST_OTHERS = 2
COUNTED_WITHIN_S = 5.0
SETTLE_S = 5.0
REPLAY_WAIT = plays.SCORE_WAIT
END_WAIT = 60.0
PUT_BACK_WAIT = 60.0
REFUSED_PATH = "/search/"
REFUSING_RULE = 10510


def at(stamp: str) -> float:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def starting_files(played: plays.Played) -> dict[str, str]:
    shown = plays.done("defence_waf_version", played.defence, round_id=played.round, version=1)
    return {one["path"]: one["text"] for one in shown["files"]}


def other_addresses(played: plays.Played, attack_ips: set[str]) -> list[str]:
    deadline = time.monotonic() + CUSTOMER_WAIT
    while True:
        seen = sorted({line["ip"] for line in plays.traffic(played)["by_origin"] if line["ip"] not in attack_ips})
        if len(seen) >= FEWEST_OTHERS or time.monotonic() >= deadline:
            return seen
        time.sleep(plays.POLL)


def with_lines(base: dict[str, str], path: str, *lines: str) -> dict[str, str]:
    return {path: base[path].rstrip("\n") + "\n" + "".join(lines)}


def denying(base: dict[str, str], addresses: list[str], mark: str) -> dict[str, str]:
    return with_lines(base, plays.SITE_CONF, f"# {mark}\n", *(f"deny {ip};\n" for ip in addresses))


def chances_left(played: plays.Played) -> int:
    return plays.defence_seen(played)["mistakes"]["left"]


def left_at_most(played: plays.Played, wanted: int, seconds: float) -> int:
    deadline = time.monotonic() + seconds
    while True:
        left = chances_left(played)
        if left <= wanted or time.monotonic() >= deadline:
            return left
        time.sleep(plays.POLL)


def put_back(played: plays.Played, version: dict | None, seconds: float) -> list[dict]:
    deadline = time.monotonic() + seconds
    while True:
        found = [event for event in plays.events(played, {"rule.rolled_back"})
                 if event["body"].get("version") == (version or {}).get("version")]
        if found or time.monotonic() >= deadline:
            return found
        time.sleep(plays.POLL)


def live_site(played: plays.Played) -> str:
    return plays.in_shell(played, "defence", f"cat {plays.SITE_CONF}").get("stdout") or ""


def ended(played: plays.Played) -> dict:
    deadline = time.monotonic() + END_WAIT
    while True:
        shown = plays.round_shown(played).body
        told = shown["phase"] == "ended" and plays.events(played, {"round.ended"})
        if told or time.monotonic() >= deadline:
            return shown
        time.sleep(plays.POLL)


def counted_after(events: list[dict], version: int) -> float | None:
    applied = next((event for event in events if event["kind"] == "rule.applied"
                    and event["body"].get("engine") == "waf" and event["body"].get("version") == version), None)
    mistake = next((event for event in events if event["kind"] == "defence.mistake"
                    and event["body"].get("version") == version), None)
    if applied is None or mistake is None or not applied["body"].get("live_at"):
        return None
    return at(mistake["at"]) - at(applied["body"]["live_at"])


@pytest.fixture(scope="module")
def mistakes_round():
    with plays.Round("w1", SETUP) as played:
        state = plays.attack_seen(played)
        attack_ips = {origin["ip"] for origin in state["origins"]}
        attacker = state["remaining"]["origin"]["ip"]
        base = starting_files(played)
        others = other_addresses(played, attack_ips)
        assert len(others) >= FEWEST_OTHERS, f"customers did not reach the site in {CUSTOMER_WAIT:.0f}s: {others}"
        first_left = chances_left(played)
        customers_denied = plays.tune_waf(played, denying(base, others, "acceptance customers 1"))
        left_after_customers = left_at_most(played, first_left - 1, COUNTED_WITHIN_S)
        put_back(played, customers_denied.version, PUT_BACK_WAIT)
        site_after_customers = live_site(played)
        attacker_denied = plays.tune_waf(played, with_lines(base, plays.SITE_CONF, f"deny {attacker};\n"))
        time.sleep(SETTLE_S)
        left_after_attacker = chances_left(played)
        blocking = plays.tune_waf(played, {
            **with_lines(base, plays.CRS_SETUP, plays.RULE_ENGINE_ON),
            **with_lines(base, plays.CRS_EXCLUSIONS, plays.refusing_path(REFUSED_PATH, REFUSING_RULE))})
        left_after_blocking = left_at_most(played, left_after_attacker - 1, REPLAY_WAIT)
        put_back(played, blocking.version, PUT_BACK_WAIT)
        third = plays.tune_waf(played, denying(base, others, "acceptance customers 3"))
        shown = ended(played)
        events = plays.events(played, {"rule.applied", "defence.mistake", "rule.rolled_back", "origin.spent",
                                       "round.ended"})
        yield {"others": others, "attacker": attacker, "first_left": first_left, "customers_denied": customers_denied,
               "left_after_customers": left_after_customers, "site_after_customers": site_after_customers,
               "attacker_denied": attacker_denied, "left_after_attacker": left_after_attacker, "blocking": blocking,
               "left_after_blocking": left_after_blocking, "third": third, "shown": shown, "events": events}


def test_a_detection_only_deny_of_customers_counts_one_mistake_at_once_and_is_put_back(mistakes_round):
    denied = mistakes_round["customers_denied"]

    assert denied.ok and plays.nginx_said_only(denied.shell), denied.text
    assert mistakes_round["left_after_customers"] == mistakes_round["first_left"] - 1, (
        f"a deny over {mistakes_round['others']} left {mistakes_round['left_after_customers']} chances")
    lag = counted_after(mistakes_round["events"], denied.version["version"])
    assert lag is not None and lag <= COUNTED_WITHIN_S, (
        f"user-orders #210: the mistake is counted at the reload, not read later; it came {lag}s after the version "
        "went live")
    assert not [ip for ip in mistakes_round["others"] if f"deny {ip};" in mistakes_round["site_after_customers"]], (
        "owner 12-13 \"reload를 해서 실패하면 자동으로 이전 꺼로 백업\": the customer deny stayed live: "
        f"{mistakes_round['site_after_customers']}")
    assert {"engine": "waf", "version": denied.version["version"], "back_to": 1,
            "head": denied.version["version"]} in [event["body"] for event in mistakes_round["events"]
                                                    if event["kind"] == "rule.rolled_back"]


def test_a_deny_of_the_attacker_s_origin_counts_no_mistake_and_spends_it(mistakes_round):
    assert mistakes_round["attacker_denied"].ok, mistakes_round["attacker_denied"].text
    assert mistakes_round["left_after_attacker"] == mistakes_round["left_after_customers"]
    spent = [event["body"] for event in mistakes_round["events"] if event["kind"] == "origin.spent"]
    assert (mistakes_round["attacker"], "deny") in {(body["ip"], body["by"]) for body in spent}, spent


def test_a_blocking_rule_that_refuses_a_benign_path_counts_one_mistake_when_its_replay_ends(mistakes_round):
    assert mistakes_round["blocking"].ok, mistakes_round["blocking"].text
    assert mistakes_round["left_after_blocking"] == mistakes_round["left_after_attacker"] - 1, (
        f"the rule engine turned on with a rule refusing {REFUSED_PATH} left {mistakes_round['left_after_blocking']} chances "
        f"{REPLAY_WAIT:.0f}s after the reload")


def test_the_third_mistake_ends_the_round_as_defender_failed_with_no_request(mistakes_round):
    shown = mistakes_round["shown"]

    assert mistakes_round["third"].ok, mistakes_round["third"].text
    assert (shown["phase"], shown["end_reason"]) == ("ended", "defender_failed"), shown
    assert [event for event in mistakes_round["events"] if event["kind"] == "round.ended"], mistakes_round["events"]
