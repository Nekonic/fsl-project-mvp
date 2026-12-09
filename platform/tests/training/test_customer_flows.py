import importlib.util
import random
from pathlib import Path

import yaml

from training.traffic import customers

TRAFFIC = Path(__file__).resolve().parents[3] / "wargames" / "w1" / "traffic.yaml"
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


TARGET = "http://w1.range.fsl.aps.or.kr"
ORIGINS = [{"id": "us", "addresses": ["73.0.0.11", "73.0.0.12", "73.0.0.13", "73.0.0.14", "73.0.0.15"]},
           {"id": "kr", "addresses": ["175.192.0.11", "175.192.0.12"]},
           {"id": "jp", "addresses": ["106.128.0.11", "106.128.0.12"]},
           {"id": "google", "addresses": ["66.249.64.10", "66.249.64.11"],
            "operator": "Google"},
           {"id": "bing", "addresses": ["157.55.39.10", "157.55.39.11"],
            "operator": "Microsoft"},
           {"id": "naver", "addresses": ["110.93.150.74", "110.93.150.75"],
            "operator": "Naver"},
           {"id": "kakao", "addresses": ["211.249.246.98", "211.249.246.99"],
            "operator": "Kakao"},
           {"id": "censys", "addresses": ["162.142.125.10"],
            "operator": "Censys"},
           {"id": "uptimerobot", "addresses": ["3.12.251.153"],
            "operator": "UptimeRobot"}]


def board_traffic() -> dict:
    return customers.checked(yaml.safe_load(TRAFFIC.read_text(encoding="utf-8")))


def test_each_bot_reads_from_an_address_no_person_of_the_round_uses():
    declared = board_traffic()

    bots, crawler_addresses = customers.bots_placed(declared, ORIGINS, TARGET)
    people = customers.personas(declared, ORIGINS, TARGET, random.Random(1), crawler_addresses)

    assert {bot["id"]: bot["bind"] for bot in bots} == {
        "googlebot": "66.249.64.11", "uptimerobot": "3.12.251.153", "bingbot": "157.55.39.11",
        "yeti": "110.93.150.75", "daum": "211.249.246.99", "censys": "162.142.125.10"}
    assert crawler_addresses == {"66.249.64.11", "3.12.251.153", "157.55.39.11", "110.93.150.75", "211.249.246.99",
                                 "162.142.125.10"}
    assert not {person["bind"] for person in people} & crawler_addresses
    assert all(bot["language"] == "" and bot["account"] is None and bot["kind"] != customers.PERSON for bot in bots)


def test_daum_s_crawler_sends_the_user_agent_kakao_documents_from_an_address_kakao_publishes():
    import ipaddress

    from sandbox import declaration

    daum = next(bot for bot in board_traffic()["bots"] if bot["id"] == "daum")
    kakao = next(origin for origin in declaration.read().origins if origin.id == daum["origin"])
    published = [ipaddress.ip_network(prefix) for prefix in ("211.249.246.98/31", "211.249.246.100/31")]

    assert "compatible; Daum/4.1;" in daum["agent"] and daum["robots"] is True
    assert kakao.operator == "Kakao" and ipaddress.ip_network(kakao.subnet) in published


def test_a_bot_with_no_spare_address_in_its_origin_is_left_out():
    declared = {**board_traffic(), "bots": [{"id": "yeti", "kind": "crawler", "origin": "jp", "agent": "Yeti",
                                             "share": 1, "actions": {"crawl": 1}}]}

    lone = [{"id": "jp", "addresses": ["106.128.0.11"]}]

    assert customers.bots_placed(declared, lone, TARGET) == ([], set())


def test_bots_take_their_share_of_the_flows_and_only_their_own_actions():
    declared = customers.signing_in(board_traffic(), {"jiwoo": "pass-1", "minseo": "pass-2"})
    bots, kept = customers.bots_placed(declared, ORIGINS, TARGET)
    users = customers.personas(declared, ORIGINS, TARGET, random.Random(1), kept) + bots

    rendered = customers.flows(declared, "community", users, random.Random(3), count=20000)
    by_bot = {bot["id"]: [flow for flow in rendered if users[flow["user"]]["id"] == bot["id"]] for bot in bots}

    assert 0.008 < len(by_bot["googlebot"]) / len(rendered) < 0.012
    assert 0.003 < len(by_bot["uptimerobot"]) / len(rendered) < 0.004
    assert 0.002 < len(by_bot["bingbot"]) / len(rendered) < 0.006
    assert 0.004 < len(by_bot["yeti"]) / len(rendered) < 0.008
    assert 0.0015 < len(by_bot["daum"]) / len(rendered) < 0.0045
    assert len(by_bot["censys"]) == 1
    for crawler in ("googlebot", "bingbot", "yeti", "daum"):
        assert [flow["action"] for flow in by_bot[crawler]][:2] == ["robots", "crawl"]
        assert [flow["action"] for flow in by_bot[crawler]].count("robots") == 1
    assert {(step["method"], step["path"]) for flow in by_bot["censys"] for step in flow["steps"]} == {("GET", "/")}
    assert {step["path"] for flow in by_bot["uptimerobot"] for step in flow["steps"]} == {"/"}
    assert {flow["steps"][0]["path"] for flow in by_bot["googlebot"] if flow["action"] == "robots"} == {"/robots.txt"}
    assert all(step["method"] == ("HEAD" if bot == "uptimerobot" else "GET")
               for bot, flows in by_bot.items() for flow in flows for step in flow["steps"])


def test_the_banner_grab_comes_exactly_once_a_round_at_a_random_moment_within_its_time_limit():
    declared = customers.signing_in(board_traffic(), {"jiwoo": "pass-1", "minseo": "pass-2"})
    bots, kept = customers.bots_placed(declared, ORIGINS, TARGET)
    users = customers.personas(declared, ORIGINS, TARGET, random.Random(1), kept) + bots
    scanner = next(index for index, user in enumerate(users) if user["id"] == "censys")
    limit, rate = 900, customers.rate_of(declared)

    positions = []
    for seed in range(200):
        plan = customers.plan(declared, "community", users, "w1.range.fsl.aps.or.kr", str(seed), rate=rate, seconds=limit)
        placed = [at for at, flow in enumerate(plan["flows"]) if flow["user"] == scanner]
        assert len(placed) == 1 and placed[0] < limit * rate, (seed, placed)
        positions.append(placed[0])

    assert len(set(positions)) > 150, "the moment is drawn anew each round"
    assert min(positions) < limit * rate / 4 and max(positions) > limit * rate * 3 / 4
    unlimited = customers.plan(declared, "community", users, "w1.range.fsl.aps.or.kr", "7", rate=rate)
    assert [flow["user"] for flow in unlimited["flows"]].count(scanner) == 1


def test_the_monitor_comes_on_its_fixed_interval_from_a_random_first_moment():
    declared = customers.signing_in(board_traffic(), {"jiwoo": "pass-1", "minseo": "pass-2"})
    bots, kept = customers.bots_placed(declared, ORIGINS, TARGET)
    users = customers.personas(declared, ORIGINS, TARGET, random.Random(1), kept) + bots
    monitor = next(index for index, user in enumerate(users) if user["id"] == "uptimerobot")
    rate = customers.rate_of(declared)

    firsts = set()
    for seed in range(20):
        flows = customers.plan(declared, "community", users, "w1.range.fsl.aps.or.kr", str(seed), rate=rate)["flows"]
        placed = [at for at, flow in enumerate(flows) if flow["user"] == monitor]
        assert {later - earlier for earlier, later in zip(placed, placed[1:])} == {round(300 * rate)}
        assert placed[0] < 300 * rate
        firsts.add(placed[0])
    assert len(firsts) > 10


def test_a_bot_comes_either_by_share_or_per_round():
    one = {"id": "x", "kind": "scanner", "origin": "us", "agent": "A", "actions": {"banner": 1}}
    for wrong in ({}, {"share": 1, "per_round": 1}, {"per_round": 0}, {"per_round": 1.5}, {"share": 0},
                  {"every_s": 0}, {"every_s": 300, "share": 1}):
        try:
            customers.checked({**board_traffic(), "bots": [{**one, **wrong}]})
        except customers.TrafficRefused:
            continue
        raise AssertionError(f"{wrong} was taken")
    assert customers.checked({**board_traffic(), "bots": [{**one, "per_round": 2}]})


def test_the_customers_program_sends_a_bot_no_cookie_referer_or_language():
    program = importlib.util.spec_from_file_location("customers_program", ROLES / "infra" / "customers.py")
    loaded = importlib.util.module_from_spec(program)
    program.loader.exec_module(loaded)
    box = loaded.Customers.__new__(loaded.Customers)
    box.jars = {0: {"sessionid": "a"}, 1: {"sessionid": "b"}}
    box.pages = {0: "http://w1.range.fsl.aps.or.kr/", 1: "http://w1.range.fsl.aps.or.kr/"}
    plan = {"host": "w1.range.fsl.aps.or.kr", "users": [{"agent": "Chrome", "language": "ko-KR", "kind": "person"},
                                           {"agent": "Googlebot", "language": "", "kind": "crawler"}]}

    person = box.headers(plan, {"user": 0}, "m1", None)
    bot = box.headers(plan, {"user": 1}, "m2", None)

    assert {"Cookie", "Referer", "Accept-Language"} <= set(person)
    assert not {"Cookie", "Referer", "Accept-Language"} & set(bot) and bot["User-Agent"] == "Googlebot"
    assert person["Accept-Encoding"] == "gzip, deflate"


def test_the_scanner_grabs_the_banner_by_address_with_its_own_headers():
    bots, _ = customers.bots_placed(board_traffic(), ORIGINS, TARGET)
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
    plan = {"host": "w1.range.fsl.aps.or.kr", "users": [{"agent": "Chrome", "kind": "person"},
                                           {"agent": "CensysInspect", "kind": "scanner", "host": "121.134.88.42",
                                            "accept": "*/*", "encoding": "gzip"}]}

    person = box.headers(plan, {"user": 0}, "m1", None)
    scanner = box.headers(plan, {"user": 1}, "m2", None)

    assert person["Host"] == "w1.range.fsl.aps.or.kr" and person["Accept"] == loaded.ACCEPT
    assert scanner["Host"] == "121.134.88.42" and scanner["Accept"] == "*/*" and scanner["Accept-Encoding"] == "gzip"


def test_traffic_names_the_password_the_site_keeps_for_every_account_its_customers_sign_in_with():
    for wrong in (["jiwoo", "minseo"], {"jiwoo": ""}, {"jiwoo": None}):
        try:
            customers.checked({**board_traffic(), "accounts": wrong})
        except customers.TrafficRefused:
            continue
        raise AssertionError(f"{wrong} was taken")
    assert customers.checked(board_traffic())["accounts"] == {"jiwoo": "jiwoo1234", "minseo": "minseo1234"}
