import importlib.util
import random
from pathlib import Path

import pytest

from domain.traffic import TrafficRefused, checked
from training.attack.cases import load_cases
from training.content import catalog
from training.traffic import customers

REPO = Path(__file__).resolve().parents[3]
ROLES = REPO / "deploy" / "roles"
HOST = "w1.range.fsl.aps.or.kr"
TARGET = f"http://{HOST}"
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


def common() -> dict:
    return catalog.customer_traffic()


def benign_visits(case_file: str, host: str = HOST) -> list[dict]:
    declared = {case["name"]: case for case in load_cases(REPO / "cases" / case_file)}
    wargame = "w1" if case_file == "board.yaml" else "w2"
    return [customers.visit(declared[name], host) for name in catalog.read(REPO, wargame).benign_cases]


def program():
    spec = importlib.util.spec_from_file_location("customers_program", ROLES / "infra" / "customers.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def users_of(declared: dict) -> list[dict]:
    bots, kept = customers.bots_placed(declared, ORIGINS, TARGET)
    return customers.personas(declared, ORIGINS, TARGET, random.Random(1), kept) + bots


def test_people_replay_only_the_wargame_s_benign_requests():
    visits = benign_visits("corp.yaml", "w2.range.fsl.aps.or.kr")
    declared = common()
    users = users_of(declared)

    rendered = customers.flows(declared, visits, users, random.Random(3), count=4000)
    people = [flow for flow in rendered if users[flow["user"]]["kind"] == customers.PERSON]

    assert {flow["action"] for flow in people} == set(catalog.read(REPO, "w2").benign_cases) | {customers.READ}
    by_case = {visit["case"]: visit["steps"] for visit in visits}
    assert all(flow["steps"] == by_case[flow["action"]] for flow in people if flow["action"] != customers.READ)


def writes_of(visits: list[dict]) -> set[str]:
    return {visit["case"] for visit in visits if any(step["method"] != "GET" for step in visit["steps"])}


@pytest.mark.parametrize("case_file", ["board.yaml", "corp.yaml"])
def test_a_benign_request_that_writes_is_sent_once_a_plan_within_the_round_and_people_read_otherwise(case_file):
    visits = benign_visits(case_file)
    declared = common()
    users = users_of(declared)
    writes = writes_of(visits)

    rendered = customers.flows(declared, visits, users, random.Random(3), count=4000, window=600)
    people = [(position, flow) for position, flow in enumerate(rendered)
              if users[flow["user"]]["kind"] == customers.PERSON]
    written = [(position, flow["action"]) for position, flow in people if flow["action"] in writes]

    assert writes and sorted(action for _, action in written) == sorted(writes)
    assert all(position < 600 for position, _ in written)
    assert all(step["method"] == "GET" for _, flow in people if flow["action"] not in writes
               for step in flow["steps"])


def test_people_and_crawlers_read_the_pages_the_benign_requests_fetch_first():
    visits = benign_visits("board.yaml")
    declared = common()
    users = users_of(declared)

    rendered = customers.flows(declared, visits, users, random.Random(3), count=20000)
    read = {flow["steps"][0]["path"] for flow in rendered
            if flow["action"] == customers.READ and users[flow["user"]]["kind"] == customers.PERSON}
    crawled = {step["path"] for flow in rendered if flow["action"] == "crawl" for step in flow["steps"]}

    assert read == {"/posts/7/", "/posts/16/", "/accounts/login/"}
    assert {"/posts/7/", "/posts/16/", "/accounts/login/", "/posts/3/"} <= crawled


def test_w1_s_people_read_posts_beyond_the_ones_they_comment_on():
    visits = benign_visits("board.yaml")
    declared = common()
    users = users_of(declared)

    rendered = customers.flows(declared, visits, users, random.Random(3), count=4000)
    read = {step["path"] for flow in rendered if users[flow["user"]]["kind"] == customers.PERSON
            and all(step["method"] == "GET" for step in flow["steps"]) for step in flow["steps"]}

    assert {"/posts/3/", "/posts/7/", "/posts/16/"} <= read


def reset_customers() -> dict:
    import ast

    source = (REPO / "wargames" / "w1" / "image" / "range" / "reset").read_text()
    [assigned] = [node for node in ast.parse(source).body if isinstance(node, ast.Assign)
                  and any(getattr(target, "id", "") == "CUSTOMERS" for target in node.targets)]
    return ast.literal_eval(assigned.value)


def test_w1_s_people_sign_in_as_each_account_the_reset_keeps_with_the_password_it_sets():
    visits = {visit["case"]: visit for visit in benign_visits("board.yaml")}
    accounts = reset_customers()

    signed = {}
    for name, visit in visits.items():
        posted = [step for step in visit["steps"] if step["method"] == "POST" and step["path"] == "/accounts/login/"]
        for step in posted:
            signed[step["form"]["username"]] = step["form"]["password"]
            assert step["form"]["csrfmiddlewaretoken"] == "{token}" and step["headers"]["Cookie"] == "csrftoken={cookie}"
            assert visit["steps"][0] == {"step": "prefetch", "method": "GET", "path": "/accounts/login/",
                                         "pattern": load_pattern("board.yaml", name)}

    assert signed == accounts == {"jiwoo": "jiwoo1234", "minseo": "minseo1234"}


def test_the_customers_program_signs_in_and_follows_the_redirect_with_the_session_it_was_given():
    [visit] = [visit for visit in benign_visits("board.yaml") if visit["case"] == "board-normal-login-jiwoo"]
    page = b'<form><input type="hidden" name="csrfmiddlewaretoken" value="Tok3n"></form>'

    sent = performed({"action": visit["case"], "steps": visit["steps"]},
                     [(200, "Set-Cookie: csrftoken=C00kie; Path=/\r\n", page),
                      (302, "Location: /\r\nSet-Cookie: csrftoken=R0tated; Path=/\r\n"
                            "Set-Cookie: sessionid=Se55ion; HttpOnly; Path=/\r\n", b""),
                      (200, "", b"")])

    assert [(one["method"], one["path"]) for one in sent.sent] == [
        ("GET", "/accounts/login/"), ("POST", "/accounts/login/"), ("GET", "/")]
    posted = sent.sent[1]
    assert posted["headers"]["Cookie"] == "csrftoken=C00kie"
    assert posted["body"] == b"csrfmiddlewaretoken=Tok3n&username=jiwoo&password=jiwoo1234"
    assert posted["headers"]["Content-Type"] == "application/x-www-form-urlencoded"
    assert sent.sent[2]["headers"]["Cookie"] == "csrftoken=R0tated; sessionid=Se55ion"


def test_a_benign_request_with_a_prefetch_fetches_its_page_first_and_fills_the_request_from_it():
    visits = {visit["case"]: visit for visit in benign_visits("board.yaml")}

    prefetch, sent = visits["board-normal-comment"]["steps"]

    assert prefetch == {"step": "prefetch", "method": "GET", "path": "/posts/7/",
                        "pattern": load_pattern("board.yaml", "board-normal-comment")}
    assert (sent["step"], sent["method"], sent["path"]) == ("request", "POST", "/posts/7/comments/")
    assert sent["form"]["csrfmiddlewaretoken"] == "{token}" and sent["headers"]["Cookie"] == "csrftoken={cookie}"
    assert sent["headers"]["Origin"] == f"http://{HOST}" and "Host" not in sent["headers"]


def test_a_benign_request_keeps_its_query_parameters_and_its_own_timeout():
    visits = {visit["case"]: visit for visit in benign_visits("corp.yaml", "w2.range.fsl.aps.or.kr")}

    [search] = visits["corp-normal-search"]["steps"]
    registration = visits["corp-normal-registration"]["steps"][1]

    assert (search["method"], search["path"], search["params"]) == ("GET", "/", {"s": "quarterly report"})
    assert registration["timeout"] == 30 and registration["form"]["_wpnonce"] == "{nonce}"


def load_pattern(case_file: str, name: str) -> str:
    return next(case for case in load_cases(REPO / "cases" / case_file)
                if case["name"] == name)["request"]["prefetch"]["pattern"]


def test_crawlers_read_the_home_page_and_the_pages_the_benign_requests_get():
    visits = benign_visits("board.yaml")
    declared = common()
    users = users_of(declared)

    rendered = customers.flows(declared, visits, users, random.Random(3), count=20000)
    crawled = {(step["path"], tuple(sorted((step.get("params") or {}).items())))
               for flow in rendered if flow["action"] == "crawl" for step in flow["steps"]}

    assert ("/", ()) in crawled
    assert crawled <= {("/", ())} | {(step["path"], tuple(sorted((step.get("params") or {}).items())))
                                     for visit in visits for step in visit["steps"] if step["method"] == "GET"}
    assert all("headers" not in step for flow in rendered if flow["action"] == "crawl" for step in flow["steps"])


def test_each_bot_reads_from_an_address_no_person_of_the_round_uses():
    declared = common()

    bots, crawler_addresses = customers.bots_placed(declared, ORIGINS, TARGET)
    people = customers.personas(declared, ORIGINS, TARGET, random.Random(1), crawler_addresses)

    assert {bot["id"]: bot["bind"] for bot in bots} == {
        "googlebot": "66.249.64.11", "uptimerobot": "3.12.251.153", "bingbot": "157.55.39.11",
        "yeti": "110.93.150.75", "daum": "211.249.246.99", "censys": "162.142.125.10"}
    assert crawler_addresses == {"66.249.64.11", "3.12.251.153", "157.55.39.11", "110.93.150.75", "211.249.246.99",
                                 "162.142.125.10"}
    assert not {person["bind"] for person in people} & crawler_addresses
    assert all(bot["language"] == "" and bot["kind"] != customers.PERSON for bot in bots)
    assert all("account" not in user for user in people + bots)


def test_daum_s_crawler_sends_the_user_agent_kakao_documents_from_an_address_kakao_publishes():
    import ipaddress

    from sandbox import declaration

    daum = next(bot for bot in common()["bots"] if bot["id"] == "daum")
    kakao = next(origin for origin in declaration.read().origins if origin.id == daum["origin"])
    published = [ipaddress.ip_network(prefix) for prefix in ("211.249.246.98/31", "211.249.246.100/31")]

    assert "compatible; Daum/4.1;" in daum["agent"] and daum["robots"] is True
    assert kakao.operator == "Kakao" and ipaddress.ip_network(kakao.subnet) in published


def test_a_bot_with_no_spare_address_in_its_origin_is_left_out():
    declared = {**common(), "bots": [{"id": "yeti", "kind": "crawler", "origin": "jp", "agent": "Yeti",
                                      "share": 1, "actions": {"crawl": 1}}]}

    lone = [{"id": "jp", "addresses": ["106.128.0.11"]}]

    assert customers.bots_placed(declared, lone, TARGET) == ([], set())


def test_bots_take_their_share_of_the_flows_and_only_their_own_actions():
    declared = common()
    users = users_of(declared)
    bots = [user for user in users if user["kind"] != customers.PERSON]

    rendered = customers.flows(declared, benign_visits("board.yaml"), users, random.Random(3), count=20000)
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
    declared = common()
    users = users_of(declared)
    visits = benign_visits("board.yaml")
    scanner = next(index for index, user in enumerate(users) if user["id"] == "censys")
    limit, rate = 900, customers.rate_of(declared)

    positions = []
    for seed in range(200):
        plan = customers.plan(declared, visits, users, HOST, str(seed), rate=rate, seconds=limit)
        placed = [at for at, flow in enumerate(plan["flows"]) if flow["user"] == scanner]
        assert len(placed) == 1 and placed[0] < limit * rate, (seed, placed)
        positions.append(placed[0])

    assert len(set(positions)) > 150, "the moment is drawn anew each round"
    assert min(positions) < limit * rate / 4 and max(positions) > limit * rate * 3 / 4
    unlimited = customers.plan(declared, visits, users, HOST, "7", rate=rate)
    assert [flow["user"] for flow in unlimited["flows"]].count(scanner) == 1


def test_the_monitor_comes_on_its_fixed_interval_from_a_random_first_moment():
    declared = common()
    users = users_of(declared)
    visits = benign_visits("board.yaml")
    monitor = next(index for index, user in enumerate(users) if user["id"] == "uptimerobot")
    rate = customers.rate_of(declared)

    firsts = set()
    for seed in range(20):
        flows = customers.plan(declared, visits, users, HOST, str(seed), rate=rate)["flows"]
        placed = [at for at, flow in enumerate(flows) if flow["user"] == monitor]
        assert {later - earlier for earlier, later in zip(placed, placed[1:])} == {round(300 * rate)}
        assert placed[0] < 300 * rate
        firsts.add(placed[0])
    assert len(firsts) > 10


def test_a_bot_comes_either_by_share_or_per_round():
    one = {"id": "x", "kind": "scanner", "origin": "us", "agent": "A", "actions": {"banner": 1}}
    for wrong in ({}, {"share": 1, "per_round": 1}, {"per_round": 0}, {"per_round": 1.5}, {"share": 0},
                  {"every_s": 0}, {"every_s": 300, "share": 1}):
        with pytest.raises(TrafficRefused):
            checked({**common(), "bots": [{**one, **wrong}]})
    assert checked({**common(), "bots": [{**one, "per_round": 2}]})


def test_the_common_file_names_people_origins_and_browsers():
    for missing in ("users", "origins", "agents"):
        with pytest.raises(TrafficRefused, match=f"missing {missing}"):
            checked({key: value for key, value in common().items() if key != missing})


def test_the_customers_program_sends_a_bot_no_cookie_referer_or_language():
    loaded = program()
    box = loaded.Customers.__new__(loaded.Customers)
    box.jars = {0: {"sessionid": "a"}, 1: {"sessionid": "b"}}
    box.pages = {0: f"{TARGET}/", 1: f"{TARGET}/"}
    plan = {"host": HOST, "users": [{"agent": "Chrome", "language": "ko-KR", "kind": "person"},
                                    {"agent": "Googlebot", "language": "", "kind": "crawler"}]}

    person = box.headers(plan, {"user": 0}, "m1", {})
    bot = box.headers(plan, {"user": 1}, "m2", {})

    assert {"Cookie", "Referer", "Accept-Language"} <= set(person)
    assert not {"Cookie", "Referer", "Accept-Language"} & set(bot) and bot["User-Agent"] == "Googlebot"
    assert person["Accept-Encoding"] == "gzip, deflate"


def test_the_scanner_grabs_the_banner_by_address_with_its_own_headers():
    bots, _ = customers.bots_placed(common(), ORIGINS, TARGET)
    scanner = next(bot for bot in bots if bot["id"] == "censys")

    assert scanner["kind"] == "scanner" and scanner["host"] == "121.134.88.42"
    assert scanner["agent"] == "Mozilla/5.0 (compatible; CensysInspect/1.1; +https://about.censys.io/)"
    assert scanner["accept"] == "*/*" and scanner["encoding"] == "gzip"
    assert all(bot["host"] == "" for bot in bots if bot is not scanner)


def test_the_customers_program_sends_a_bot_its_own_host_and_accept():
    loaded = program()
    box = loaded.Customers.__new__(loaded.Customers)
    box.jars, box.pages = {}, {}
    plan = {"host": HOST, "users": [{"agent": "Chrome", "kind": "person"},
                                    {"agent": "CensysInspect", "kind": "scanner", "host": "121.134.88.42",
                                     "accept": "*/*", "encoding": "gzip"}]}

    person = box.headers(plan, {"user": 0}, "m1", {})
    scanner = box.headers(plan, {"user": 1}, "m2", {})

    assert person["Host"] == HOST and person["Accept"] == loaded.ACCEPT
    assert scanner["Host"] == "121.134.88.42" and scanner["Accept"] == "*/*" and scanner["Accept-Encoding"] == "gzip"


class Exchanged:
    def __init__(self, loaded, answers):
        self.loaded, self.answers, self.sent = loaded, list(answers), []

    def __call__(self, user, method, path, headers, body, timeout):
        self.sent.append({"method": method, "path": path, "headers": headers, "body": body, "timeout": timeout})
        answer = self.loaded.Answer(source="175.192.0.11")
        answer.status, answer.head, answer.page = self.answers.pop(0)
        return answer


def performed(flow: dict, answers: list) -> Exchanged:
    loaded = program()
    box = loaded.Customers.__new__(loaded.Customers)
    box.jars, box.pages, box.records = {}, {}, []
    box.stopping = __import__("threading").Event()
    box.pace = type("Now", (), {"wait": lambda self: None})()
    box.record = box.records.append
    exchanged = Exchanged(loaded, answers)
    box.exchange = exchanged
    plan = {"host": HOST, "rate": 1.0, "users": [{"id": "u01", "origin": "kr", "agent": "Chrome", "kind": "person",
                                                  "target": TARGET, "bind": "175.192.0.11"}]}
    box.perform(plan, {"user": 0, **flow})
    return exchanged


def test_the_customers_program_fills_a_request_from_the_named_groups_its_prefetch_page_matched():
    [visit] = [visit for visit in benign_visits("board.yaml") if visit["case"] == "board-normal-comment"]
    page = b'<form><input name="csrfmiddlewaretoken" value="Tok3n"></form>'

    sent = performed({"action": visit["case"], "steps": visit["steps"]},
                     [(200, "Set-Cookie: csrftoken=C00kie; Path=/\r\n", page), (302, "Location: /posts/7/\r\n", b""),
                      (200, "", b"")])

    assert [(one["method"], one["path"]) for one in sent.sent] == [
        ("GET", "/posts/7/"), ("POST", "/posts/7/comments/"), ("GET", "/posts/7/")]
    posted = sent.sent[1]
    assert posted["headers"]["Cookie"] == "csrftoken=C00kie"
    assert b"csrfmiddlewaretoken=Tok3n" in posted["body"]
    assert posted["headers"]["Content-Type"] == "application/x-www-form-urlencoded"


def test_the_customers_program_takes_the_first_group_as_the_nonce_and_sends_the_case_s_timeout():
    [visit] = [visit for visit in benign_visits("corp.yaml", "w2.range.fsl.aps.or.kr")
               if visit["case"] == "corp-normal-registration"]

    sent = performed({"action": visit["case"], "steps": visit["steps"]},
                     [(200, "", b'<input name="_wpnonce" value="abc123">'), (200, "", b"")])

    assert b"_wpnonce=abc123" in sent.sent[1]["body"] and sent.sent[1]["timeout"] == 30


def test_the_customers_program_leaves_a_request_unsent_when_its_prefetch_page_holds_no_match():
    [visit] = [visit for visit in benign_visits("board.yaml") if visit["case"] == "board-normal-comment"]

    sent = performed({"action": visit["case"], "steps": visit["steps"]}, [(403, "", b"refused")])

    assert [one["path"] for one in sent.sent] == ["/posts/7/"]


def test_the_customers_program_sends_query_parameters_as_a_browser_encodes_them():
    sent = performed({"action": "corp-normal-search-careers",
                      "steps": [{"step": "request", "method": "GET", "path": "/", "params": {"s": "C#/.NET 개발자 채용"}}]},
                     [(200, "", b"")])

    assert sent.sent[0]["path"] == "/?s=C%23%2F.NET+%EA%B0%9C%EB%B0%9C%EC%9E%90+%EC%B1%84%EC%9A%A9"


def test_a_customer_record_keeps_the_whole_name_of_the_benign_request_it_sent():
    from training.models import CustomerRequest, Round

    longest = max(catalog.read(REPO, "w2").benign_cases, key=len)
    row = customers.row_of(Round(), {"marker": "m1", "action": longest, "status": 200})

    assert row.action == longest and len(longest) > 32
    assert CustomerRequest._meta.get_field("action").max_length >= len(longest)
