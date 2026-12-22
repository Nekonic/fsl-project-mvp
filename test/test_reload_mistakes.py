import json
import shlex
import time
import uuid

import pytest

import plays
from range import ATTACKER, run

SETUP = plays.Setup(wargame="w1", title="Acceptance reload mistakes w1")
SITE = plays.site_name("w1")
EVERY_S = 2
GRACE_S = 10.0
EVENT_WAIT = 60.0
CUSTOMER_WAIT = 180.0
COUNTED_WITHIN_S = 5.0
HELD_CONNECTION = f"""
import http.client, json, ssl, sys, time
connection = http.client.HTTPSConnection("{SITE}", 443, timeout=5, context=ssl.create_default_context())
said = None
while said != "cut":
    try:
        connection.request("GET", "/", headers={{"Connection": "keep-alive"}})
        answered = connection.getresponse()
        answered.read()
        said = answered.status
    except (OSError, http.client.HTTPException):
        said = "cut"
    with open(sys.argv[1], "a") as log:
        log.write(json.dumps([time.time(), said]) + "\\n")
    time.sleep({EVERY_S})
"""


def held_connection(played: plays.Played) -> str:
    log = f"/tmp/cr-held-{uuid.uuid4().hex[:8]}.log"
    begun = run(ATTACKER, ["sh", "-c", f"nohup timeout 300 python3 -c {shlex.quote(HELD_CONNECTION)} {log} "
                                       ">/dev/null 2>&1 &"], allocation=played.allocation)
    assert begun.ok, begun.output
    time.sleep(3 * EVERY_S)
    return log


def told(played: plays.Played, kind: str, version: int | None = None) -> dict:
    def heard() -> dict | None:
        return next((event for event in plays.events(played, kind)
                     if version is None or event["body"]["version"] == version), None)

    event = plays.eventually(heard, bool, plays.ALERT_WAIT)
    assert event, f"round {played.round} never told {kind} of version {version}"
    return event


def customers_since(played: plays.Played, attack_ips: set[str], since: float) -> list[str]:
    def served() -> list[str]:
        shown = plays.done("defence_traffic", played.defence, round_id=played.round)["by_origin"]
        return [line["ip"] for line in shown
                if line["ip"] not in attack_ips and line["last_at"] and plays.at(line["last_at"]) > since]

    return plays.eventually(served, lambda ips: len(ips) > 1, CUSTOMER_WAIT)


@pytest.fixture(scope="module")
def defended():
    with plays.Round("w1", SETUP) as played:
        origins = plays.attack_seen(played)["origins"]
        attack_ips = {origin["ip"] for origin in origins}
        first = plays.attack_seen(played)["remaining"]["origin"]["ip"]
        base = plays.waf_files(played)
        log = held_connection(played)

        denied = plays.tune_waf(played, base, {plays.SITE_CONF: f"deny {first};\n"})
        spent = told(played, "origin.spent")
        time.sleep(GRACE_S)
        seen = {"first": first, "denied": denied, "spent": spent, "worn": plays.attack_seen(played)["remaining"],
                "refused": plays.sent(played, "/")}
        chosen = [origin["ip"] for origin in origins if origin["ip"] != first][-1]
        plays.done("attack_choose_origin", played.attack, {"ip": chosen}, round_id=played.round)
        seen |= {"chosen": chosen, "left_at": plays.at(told(played, "origin.switched")["at"])}
        time.sleep(GRACE_S + 2 * EVERY_S)
        seen |= {"moved": plays.attack_seen(played)["remaining"], "answered": plays.sent(played, "/"),
                 "held": [json.loads(line) for line in run(ATTACKER, ["cat", log],
                                                           allocation=played.allocation).stdout.splitlines()]}
        customers = customers_since(played, attack_ips, seen["left_at"])
        assert len(customers) > 1, f"fewer than two customers reached the site after the spend: {customers}"

        def customer_denied(ip: str) -> plays.Reloaded:
            return plays.tune_waf(played, base, {plays.SITE_CONF: f"deny {first};\ndeny {ip};\n"})

        seen["customer denied"] = customer_denied(customers[0])
        seen["put_back"] = told(played, "rule.rolled_back", seen["customer denied"].version["version"])
        seen["live"] = plays.in_shell(played, "defence", f"cat {plays.SITE_CONF}")["stdout"]
        seen["page refused"] = plays.tune_waf(played, base, {plays.CRS_SETUP: plays.RULE_ENGINE_ON,
                                                             plays.CRS_EXCLUSIONS: plays.SEARCH_PAGE_REFUSED})
        told(played, "rule.rolled_back", seen["page refused"].version["version"])
        seen["another customer denied"] = customer_denied(customers[1])
        seen["ended"] = plays.eventually(lambda: plays.round_shown(played), lambda shown: shown["phase"] == "ended",
                                         EVENT_WAIT)
        seen["score"] = plays.score(played)
        seen |= {"customers": customers, "mistakes": plays.events(played, "defence.mistake"),
                 "applied": plays.events(played, "rule.applied")}
        yield seen


def test_only_the_versions_that_refuse_a_customer_count_a_mistake_each(defended):
    counted = [(event["body"]["version"], event["body"]["mistake"]) for event in defended["mistakes"]]

    assert defended["denied"].ok, defended["denied"].text
    assert counted == [(defended["customer denied"].version["version"], "customer_denied"),
                       (defended["page refused"].version["version"], "replay_refused"),
                       (defended["another customer denied"].version["version"], "customer_denied")]


def test_a_version_that_denies_a_customer_counts_as_it_goes_live_and_the_one_before_it_is_put_back(defended):
    version = defended["customer denied"].version["version"]
    live_at = next(plays.at(event["body"]["live_at"]) for event in defended["applied"]
                   if (event["body"]["engine"], event["body"]["version"]) == ("waf", version))

    assert plays.at(defended["mistakes"][0]["at"]) - live_at <= COUNTED_WITHIN_S
    assert defended["put_back"]["body"]["back_to"] == defended["denied"].version["version"]
    assert f"deny {defended['first']};" in defended["live"]
    assert f"deny {defended['customers'][0]};" not in defended["live"]


def test_the_third_mistake_ends_the_round_and_takes_every_objective_as_the_platform_s_penalty(defended):
    lost = defended["score"]["objectives"]["lost"]

    assert (defended["ended"]["phase"], defended["ended"]["end_reason"]) == ("ended", "defender_failed")
    assert {line["key"]: line["penalty"] for line in lost} == {
        objective["key"]: True for objective in plays.example("w1")["objectives"]}


def test_a_denied_origin_is_spent_and_answered_403_until_the_player_wears_another(defended):
    body, worn = defended["spent"]["body"], defended["worn"]

    assert (body["ip"], body["by"]) == (defended["first"], "deny")
    assert (worn["origin"]["ip"], worn["origin_spent"], defended["refused"]["status"]) == (defended["first"], True, 403)
    assert (defended["moved"]["origin"]["ip"], defended["answered"]["status"]) == (defended["chosen"], 200)


def test_a_connection_held_open_from_the_origin_the_player_left_is_cut(defended):
    before = [said for when, said in defended["held"] if when < defended["left_at"]]
    after = [said for when, said in defended["held"] if when > defended["left_at"] + GRACE_S]

    assert before[0] == 200 and before[-1] == 403, defended["held"]
    assert defended["held"][-1][1] == "cut" and not {200, 403} & set(after), defended["held"]
