import importlib.util
import random
from pathlib import Path

import yaml

from training.traffic import customers

TRAFFIC = Path(__file__).resolve().parents[3] / "wargames" / "board" / "traffic.yaml"
ROLES = Path(__file__).resolve().parents[3] / "deploy" / "roles"


def test_a_comment_goes_only_to_a_post_it_fits():
    declared = customers.checked(yaml.safe_load(TRAFFIC.read_text(encoding="utf-8")))
    persona = {"origin": "kr", "account": None}
    rng = random.Random(7)

    fits = {entry["text"]: {f"/posts/{post}/comments/" for post in entry["posts"]}
            for entries in declared["comments"].values() for entry in entries}

    for action in ("comment", "comment-code"):
        for _ in range(100):
            comment = customers.steps(declared, action, persona, rng)[1]
            assert comment["path"] in fits[comment["form"]["body"]], comment
    assert {customers.steps(declared, "comment-code", persona, rng)[1]["path"] for _ in range(20)} == {
        "/posts/16/comments/"}


ORIGINS = [{"id": "us", "target_url": "http://121.134.88.42",
            "addresses": ["73.0.0.11", "73.0.0.12", "73.0.0.13", "73.0.0.14", "73.0.0.15"]},
           {"id": "kr", "target_url": "http://121.134.88.42", "addresses": ["175.192.0.11", "175.192.0.12"]},
           {"id": "jp", "target_url": "http://board.com", "addresses": ["106.128.0.11", "106.128.0.12"]}]


def board_traffic() -> dict:
    return customers.checked(yaml.safe_load(TRAFFIC.read_text(encoding="utf-8")))


def test_each_bot_reads_from_an_address_no_person_of_the_round_uses():
    declared = board_traffic()

    bots, crawler_addresses = customers.bots_placed(declared, ORIGINS)
    people = customers.personas(declared, ORIGINS, random.Random(1), crawler_addresses)

    assert {bot["id"]: bot["bind"] for bot in bots} == {
        "googlebot": "73.0.0.15", "uptimerobot": "73.0.0.14", "bingbot": "73.0.0.13", "yeti": "175.192.0.12",
        "censys": "73.0.0.12"}
    assert crawler_addresses == {"73.0.0.15", "73.0.0.14", "73.0.0.13", "175.192.0.12", "73.0.0.12"}
    assert not {person["bind"] for person in people} & crawler_addresses
    assert all(bot["language"] == "" and bot["account"] is None and bot["kind"] != customers.PERSON for bot in bots)


def test_a_bot_with_no_spare_address_in_its_origin_is_left_out():
    declared = {**board_traffic(), "bots": [{"id": "yeti", "kind": "crawler", "origin": "jp", "agent": "Yeti",
                                             "share": 1, "actions": {"crawl": 1}}]}

    lone = [{"id": "jp", "target_url": "http://121.134.88.42", "addresses": ["106.128.0.11"]}]

    assert customers.bots_placed(declared, lone) == ([], set())


def test_bots_take_their_share_of_the_flows_and_only_their_own_actions():
    declared = customers.signing_in(board_traffic(), {"jiwoo": "pass-1", "minseo": "pass-2"})
    bots, kept = customers.bots_placed(declared, ORIGINS)
    users = customers.personas(declared, ORIGINS, random.Random(1), kept) + bots

    rendered = customers.flows(declared, "community", users, random.Random(3), count=20000)
    by_bot = {bot["id"]: [flow for flow in rendered if users[flow["user"]]["id"] == bot["id"]] for bot in bots}

    assert 0.008 < len(by_bot["googlebot"]) / len(rendered) < 0.012
    assert 0.002 < len(by_bot["uptimerobot"]) / len(rendered) < 0.005
    assert 0.002 < len(by_bot["bingbot"]) / len(rendered) < 0.006
    assert 0.004 < len(by_bot["yeti"]) / len(rendered) < 0.008
    assert 0 < len(by_bot["censys"]) / len(rendered) < 0.002
    for crawler in ("googlebot", "bingbot", "yeti"):
        assert [flow["action"] for flow in by_bot[crawler]][:2] == ["robots", "crawl"]
        assert [flow["action"] for flow in by_bot[crawler]].count("robots") == 1
    assert {(step["method"], step["path"]) for flow in by_bot["censys"] for step in flow["steps"]} == {("GET", "/")}
    assert {step["path"] for flow in by_bot["uptimerobot"] for step in flow["steps"]} == {"/"}
    assert {flow["steps"][0]["path"] for flow in by_bot["googlebot"] if flow["action"] == "robots"} == {"/robots.txt"}
    assert all(step["method"] == "GET" for flows in by_bot.values() for flow in flows for step in flow["steps"])


def test_the_customers_program_sends_a_bot_no_cookie_referer_or_language():
    program = importlib.util.spec_from_file_location("customers_program", ROLES / "infra" / "customers.py")
    loaded = importlib.util.module_from_spec(program)
    program.loader.exec_module(loaded)
    box = loaded.Customers.__new__(loaded.Customers)
    box.jars = {0: {"sessionid": "a"}, 1: {"sessionid": "b"}}
    box.pages = {0: "http://board.com/", 1: "http://board.com/"}
    plan = {"host": "board.com", "users": [{"agent": "Chrome", "language": "ko-KR", "kind": "person"},
                                           {"agent": "Googlebot", "language": "", "kind": "crawler"}]}

    person = box.headers(plan, {"user": 0}, "m1", None)
    bot = box.headers(plan, {"user": 1}, "m2", None)

    assert {"Cookie", "Referer", "Accept-Language"} <= set(person)
    assert not {"Cookie", "Referer", "Accept-Language"} & set(bot) and bot["User-Agent"] == "Googlebot"
    assert person["Accept-Encoding"] == "gzip, deflate"


def test_the_scanner_grabs_the_banner_by_address_with_its_own_headers():
    bots, _ = customers.bots_placed(board_traffic(), ORIGINS)
    scanner = next(bot for bot in bots if bot["id"] == "censys")

    assert scanner["kind"] == "scanner" and scanner["host"] == "121.134.88.42"
    assert scanner["agent"] == "Mozilla/5.0 (compatible; CensysInspect/1.1; +https://about.censys.io/)"
    assert scanner["accept"] == "*/*" and scanner["encoding"] == "gzip"
    assert all(bot["host"] == "" for bot in bots if bot is not scanner)


def test_the_customers_program_sends_a_bot_its_own_host_and_accept():
    program = importlib.util.spec_from_file_location("customers_program", ROLES / "infra" / "customers.py")
    loaded = importlib.util.module_from_spec(program)
    program.loader.exec_module(loaded)
    box = loaded.Customers.__new__(loaded.Customers)
    box.jars, box.pages = {}, {}
    plan = {"host": "board.com", "users": [{"agent": "Chrome", "kind": "person"},
                                           {"agent": "CensysInspect", "kind": "scanner", "host": "121.134.88.42",
                                            "accept": "*/*", "encoding": "gzip"}]}

    person = box.headers(plan, {"user": 0}, "m1", None)
    scanner = box.headers(plan, {"user": 1}, "m2", None)

    assert person["Host"] == "board.com" and person["Accept"] == loaded.ACCEPT
    assert scanner["Host"] == "121.134.88.42" and scanner["Accept"] == "*/*" and scanner["Accept-Encoding"] == "gzip"
