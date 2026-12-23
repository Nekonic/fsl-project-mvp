import ast
import importlib.util
import json
import random
from pathlib import Path

import pytest

from domain.traffic import TrafficRefused, checked, customer_workers
from tests import examples
from training.content import catalog
from training.models import Round
from training.traffic import customers

REPO = Path(__file__).resolve().parents[3]
HOSTS = {wargame: f"{wargame}.range.fsl.aps.or.kr" for wargame in examples.EXAMPLES}
ORIGINS = [{"id": name, "addresses": [f"{network}.{last}" for last in lasts], "operator": operator}
           for name, network, lasts, operator in (
               ("us", "73.0.0", (11, 12, 13, 14, 15), ""), ("kr", "175.192.0", (11, 12), ""),
               ("jp", "106.128.0", (11, 12), ""), ("google", "66.249.64", (10, 11), "Google"),
               ("bing", "157.55.39", (10, 11), "Microsoft"), ("naver", "110.93.150", (74, 75), "Naver"),
               ("kakao", "211.249.246", (98, 99), "Kakao"), ("censys", "162.142.125", (10,), "Censys"),
               ("uptimerobot", "3.12.251", (153,), "UptimeRobot"))]
JIWOO = {"id": "u01", "kind": "person", "origin": "kr", "agent": "Chrome", "language": "ko-KR"}


def visits_of(wargame: str) -> list[dict]:
    declared = {case["name"]: case for case in examples.cases(wargame)}
    return [customers.visit(declared[name], HOSTS[wargame]) for name in examples.benign_names(wargame)]


def steps_of(wargame: str, name: str) -> list[dict]:
    return next(visit["steps"] for visit in visits_of(wargame) if visit["case"] == name)


@pytest.fixture
def users() -> list[dict]:
    declared, target = catalog.customer_traffic(), f"https://{HOSTS['w1']}"
    bots, kept = customers.bots_placed(declared, ORIGINS, target)
    return customers.personas(declared, ORIGINS, target, random.Random(1), kept) + bots


def planned(users, wargame="w1", seed="3", **given) -> dict[str, list[tuple[int, dict]]]:
    made = customers.plan(catalog.customer_traffic(), visits_of(wargame), users, HOSTS[wargame], seed, **given)
    came = {user["id"] if user["kind"] != "person" else "people": [] for user in users}
    for at, flow in enumerate(made["flows"]):
        user = users[flow["user"]]
        came[user["id"] if user["kind"] != "person" else "people"].append((at, flow))
    return came


class Program:
    def __init__(self, folder: Path, host: str, user: dict, rate: float = 1000.0):
        spec = importlib.util.spec_from_file_location("customers_program",
                                                      REPO / "deploy" / "roles" / "infra" / "customers.py")
        self.loaded = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.loaded)
        plan = folder / "plan.json"
        plan.write_text(json.dumps({"host": host, "rate": rate, "flows": [], "users": [
            {**user, "target": f"https://{host}", "bind": "175.192.0.11"}]}))
        self.box = self.loaded.Customers(str(plan), str(folder / "records"))
        self.box.look()
        self.box.exchange = self.exchanged
        self.sent = []

    def exchanged(self, user, method, path, headers, body, timeout):
        self.sent.append({"asked": (method, path), "headers": headers, "body": body, "timeout": timeout})
        answer = self.loaded.Answer(source=user["bind"])
        answer.status, answer.head, answer.page = self.answers.pop(0)
        return answer

    def perform(self, steps: list[dict], *answers) -> list[dict]:
        self.sent, self.answers = [], list(answers)
        self.box.perform(self.box.plan, {"user": 0, "action": "a", "steps": steps})
        return self.sent


@pytest.mark.parametrize("wargame, pages", [
    ("w1", {"/posts/3/", "/posts/7/", "/posts/16/", "/accounts/login/"}), ("w2", set())])
def test_people_send_each_writing_request_once_within_the_round_and_read_the_rest_of_it(users, wargame, pages):
    steps = {visit["case"]: visit["steps"] for visit in visits_of(wargame)}
    writes = {name for name, sent in steps.items() if any(step["method"] != "GET" for step in sent)}

    people = planned(users, wargame, count=4000, seconds=600)["people"]

    assert {flow["action"] for _, flow in people} == {*steps, customers.READ}
    assert all(flow["steps"] == steps[flow["action"]] for _, flow in people if flow["action"] != customers.READ)
    written = [(at, flow["action"]) for at, flow in people if flow["action"] in writes]
    assert writes and sorted(name for _, name in written) == sorted(writes) and max(written)[0] < 600
    read = [step for _, flow in people if flow["action"] not in writes for step in flow["steps"]]
    assert {step["method"] for step in read} == {"GET"} and pages <= {step["path"] for step in read}


def test_a_bot_reads_only_what_its_kind_does_and_a_crawler_asks_for_robots_first(users):
    came = {bot: [flow for _, flow in flows] for bot, flows in planned(users, count=20000).items()}
    pages = {step["path"] for visit in visits_of("w1") for step in visit["steps"] if step["method"] == "GET"}

    for crawler in ("googlebot", "bingbot", "yeti", "daum"):
        assert [flow["action"] for flow in came[crawler]].count("robots") == 1
        assert came[crawler][0]["steps"] == [{"step": "robots", "method": "GET", "path": "/robots.txt"}]
    crawled = [step for flow in came["googlebot"][1:] for step in flow["steps"]]
    assert {step["path"] for step in crawled} == {"/", *pages} and not any("headers" in step for step in crawled)
    assert {(step["method"], step["path"]) for flow in came["uptimerobot"] for step in flow["steps"]} == {("HEAD", "/")}
    assert {(step["method"], step["path"]) for flow in came["censys"] for step in flow["steps"]} == {("GET", "/")}


def test_a_bot_comes_by_its_share_once_a_round_at_a_drawn_moment_or_on_its_interval_from_one(users):
    shares = {bot["id"]: float(bot.get("share") or 0) for bot in catalog.customer_traffic()["bots"]}
    came = planned(users, count=20000)
    for bot, share in shares.items():
        assert not share or share / 2 < len(came[bot]) / 200 < share * 2, bot

    scans, first_looks = set(), set()
    for seed in range(20):
        came = planned(users, seed=str(seed), seconds=900)
        [(scan, _)], looks = came["censys"], [at for at, _ in came["uptimerobot"]]
        assert scan < 900 and {later - earlier for earlier, later in zip(looks, looks[1:])} == {300}
        scans.add(scan)
        first_looks.add(looks[0])
    assert len(scans) > 10 and len(first_looks) > 10 and max(first_looks) < 300
    assert min(scans) < 225 and max(scans) > 675


def test_a_bot_takes_an_address_no_person_and_no_other_bot_uses_and_stays_out_where_none_is_spare(users):
    declared, homes = catalog.customer_traffic(), {origin["id"]: origin["addresses"] for origin in ORIGINS}
    assert {user["id"] for user in users if user["kind"] != "person"} == {bot["id"] for bot in declared["bots"]}

    declared["bots"] = [{**declared["bots"][0], "id": name, "origin": origin} for name, origin in (
        ("first", "us"), ("second", "us"), ("in kr", "kr"), ("late in kr", "kr"), ("in google", "google"))]
    bots, taken = customers.bots_placed(declared, ORIGINS, "")
    people = customers.personas(declared, ORIGINS, "", random.Random(1), taken)

    assert [bot["id"] for bot in bots] == ["first", "second", "in kr", "in google"]
    assert all(bot["bind"] in homes[bot["origin"]] for bot in bots)
    assert len(taken) == 4 and taken == {bot["bind"] for bot in bots}
    assert {person["origin"] for person in people} >= {"us", "kr"}
    assert not {person["bind"] for person in people} & taken


@pytest.mark.parametrize("bot", [
    {}, {"share": 1, "per_round": 1}, {"per_round": 0}, {"per_round": 1.5}, {"share": 0}, {"every_s": 0},
    {"every_s": 300, "share": 1}])
def test_a_bot_that_does_not_come_in_exactly_one_way_is_refused(bot):
    known = {"id": "x", "kind": "scanner", "origin": "us", "agent": "A", "actions": {"banner": 1}}

    assert checked({**catalog.customer_traffic(), "bots": [{**known, "per_round": 2}]})
    with pytest.raises(TrafficRefused):
        checked({**catalog.customer_traffic(), "bots": [{**known, **bot}]})


def test_each_account_the_w1_reset_keeps_signs_in_with_its_password_and_keeps_its_session(tmp_path):
    source = ast.parse((REPO / "wargames" / "w1" / "image" / "range" / "reset").read_text())
    [accounts] = [ast.literal_eval(node.value) for node in source.body
                  if isinstance(node, ast.Assign) and node.targets[0].id == "CUSTOMERS"]
    page = b'<form><input type="hidden" name="csrfmiddlewaretoken" value="Tok3n"></form>'
    signed = [visit["steps"] for visit in visits_of("w1") if visit["steps"][-1]["path"] == "/accounts/login/"
              and visit["steps"][-1]["method"] == "POST"]
    assert len(signed) == len(accounts) == 2

    for steps, (name, password) in zip(signed, sorted(accounts.items())):
        opened, posted, landed = Program(tmp_path, HOSTS["w1"], JIWOO).perform(
            steps, (200, "Set-Cookie: csrftoken=C00kie; Path=/\r\n", page),
            (302, "Location: /\r\nSet-Cookie: csrftoken=R0tated; Path=/\r\n"
                  "Set-Cookie: sessionid=Se55ion; HttpOnly; Path=/\r\n", b""), (200, "", b""))

        assert [one["asked"] for one in (opened, posted, landed)] == [
            ("GET", "/accounts/login/"), ("POST", "/accounts/login/"), ("GET", "/")]
        assert posted["body"].decode() == f"csrfmiddlewaretoken=Tok3n&username={name}&password={password}"
        assert posted["headers"]["Cookie"] == "csrftoken=C00kie"
        assert posted["headers"]["Content-Type"] == "application/x-www-form-urlencoded"
        assert posted["headers"]["Origin"] == f"https://{HOSTS['w1']}"
        assert landed["headers"]["Cookie"] == "csrftoken=R0tated; sessionid=Se55ion"


def test_a_customer_s_form_takes_the_nonce_its_page_held_and_is_left_unsent_without_one(tmp_path):
    program, steps = Program(tmp_path, HOSTS["w2"], JIWOO), steps_of("w2", "club-normal-gallery-comment")

    _, posted = program.perform(steps, (200, "", b"mb_nonce_value=ab12&mb_nonce_time=1798064992&wp_nonce_value=3f54604eef"), (200, "", b""))
    assert b"mb_nonce_value=ab12&mb_nonce_time=1798064992&wp_nonce_value=3f54604eef" in posted["body"]
    assert posted["headers"]["Origin"] == f"https://{HOSTS['w2']}"

    assert len(program.perform(steps, (403, "", b"refused"))) == 1


def test_a_customer_s_search_is_encoded_as_a_browser_encodes_it(tmp_path):
    [sent] = Program(tmp_path, HOSTS["w2"], JIWOO).perform(
        steps_of("w2", "club-normal-news-search"), (200, "", b""))

    assert sent["asked"] == ("GET", "/?page_id=169&keyword=SQL+Injection%EC%9C%BC%EB%A1%9C+DB+%EC%9C%A0%EC%B6%9C&target=")


def test_a_person_browses_with_cookies_and_a_referer_and_a_bot_with_its_own_headers_alone(users, tmp_path):
    scanner = next(user for user in users if user["id"] == "censys")
    page = [{"step": "request", "method": "GET", "path": "/posts/7/"}]
    seen = (200, "Set-Cookie: sessionid=a; Path=/\r\n", b"")

    def second_read(user):
        program = Program(tmp_path, HOSTS["w1"], user)
        program.perform(page, seen)
        return program.perform(page, seen)[0]["headers"]

    person, bot = second_read(JIWOO), second_read(scanner)

    assert (person["Host"], person["Accept-Encoding"], person["Accept-Language"], person["Cookie"], person["Referer"]
            ) == (HOSTS["w1"], "gzip, deflate", "ko-KR", "sessionid=a", f"https://{HOSTS['w1']}/posts/7/")
    assert "text/html" in person["Accept"]
    assert {name: value for name, value in bot.items() if name not in ("Connection", "X-Request-ID")} == {
        "Host": scanner["host"], "User-Agent": scanner["agent"], "Accept": "*/*", "Accept-Encoding": "gzip"}
    assert scanner["host"] and "CensysInspect" in scanner["agent"]


@pytest.mark.parametrize("rate", [0.5, 1.0, 2.5, 40.0])
def test_the_burst_a_learner_s_limit_must_allow_is_the_flows_the_program_sends_at_once(tmp_path, rate):
    assert customer_workers({"rate": rate}) == Program(tmp_path, HOSTS["w1"], JIWOO, rate).box.wanted()


def test_a_customer_s_record_keeps_the_whole_name_of_the_benign_request_it_sent():
    longest = max(examples.benign_names("w1"), key=len)

    assert len(longest) > 32
    assert customers.row_of(Round(), {"marker": "m1", "action": longest, "status": 200}).action == longest
