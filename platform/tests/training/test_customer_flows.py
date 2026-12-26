import ast
import json
import os
import random
import re
import shutil
import signal
import ssl
import subprocess
import sys
import threading
import time
import tomllib
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from domain.traffic import TrafficRefused, checked, customer_workers
from tests import examples
from training.content import catalog
from training.models import Round
from training.traffic import customers

REPO = Path(__file__).resolve().parents[3]
INFRA = REPO / "deploy" / "roles" / "infra"
UNIT = (INFRA / "cr-customers.service").read_text()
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


class Site(ThreadingHTTPServer):
    def __init__(self, answers=(), certificate: Path | None = None):
        super().__init__(("127.0.0.1", 0), Visited)
        self.answers, self.sent, self.held, self.under_way = list(answers), [], threading.Event(), 0
        self.held.set()
        if certificate:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certificate)
            self.socket = context.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)
        self.url = f"{'https' if certificate else 'http'}://127.0.0.1:{self.server_port}"

    def __enter__(self):
        threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()
        return self

    def __exit__(self, *failed):
        self.held.set()
        self.shutdown()
        self.server_close()

    def handle_error(self, request, client_address):
        pass


class Visited(BaseHTTPRequestHandler):
    def do_GET(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.sent.append({"asked": (self.command, self.path), "headers": dict(self.headers), "body": body,
                                 "ip": self.client_address[0], "at": time.monotonic()})
        self.server.under_way += 1
        self.server.held.wait(30)
        status, head, page = self.server.answers.pop(0) if self.server.answers else (200, "", b"")
        self.wfile.write(f"HTTP/1.0 {status} Answer\r\n{head}Content-Length: {len(page)}\r\n\r\n".encode() + page)
        self.server.under_way -= 1

    do_POST = do_HEAD = do_GET

    def log_message(self, *line):
        pass


@contextmanager
def program(folder: Path, plan: dict, **env):
    (folder / "plan.json").write_text(json.dumps(plan))
    (folder / "records.jsonl").unlink(missing_ok=True)
    given = shutil.copy(INFRA / "locustfile.py", folder)
    [command] = re.findall(r"^ExecStart=/usr/local/lib/locust/bin/locust -f \S+ (.+)$", UNIT, re.M)
    with open(folder / "log", "w") as log:
        started = subprocess.Popen([Path(sys.executable).with_name("locust"), "-f", given, *command.split()],
                                   cwd=folder, env={**os.environ, **env}, stdout=log, stderr=log,
                                   stdin=subprocess.DEVNULL)
    try:
        yield started
    finally:
        started.kill()
        started.wait()


def until(done, what: str, seconds: float = 30.0):
    ends = time.monotonic() + seconds
    while not (found := done()):
        assert time.monotonic() < ends, f"no {what} within {seconds} s"
        time.sleep(0.02)
    return found


def records_in(folder: Path) -> list[dict]:
    path = folder / "records.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def performed(folder: Path, host: str, user: dict, steps: list[dict], *answers) -> list[dict]:
    after = {"step": "after", "method": "GET", "path": "/after-the-flow"}
    with Site(answers) as site:
        plan = {"host": host, "rate": 1000.0, "users": [{**user, "target": site.url, "bind": "127.0.0.11"}],
                "flows": [{"user": 0, "action": "a", "steps": sent} for sent in (steps, [after])]}
        with program(folder, plan):
            until(lambda: any(one["asked"][1] == after["path"] for one in site.sent), "end of the flow")
            return site.sent[:[one["asked"][1] for one in site.sent].index(after["path"])]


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
        opened, posted, landed = performed(
            tmp_path, HOSTS["w1"], JIWOO, steps, (200, "Set-Cookie: csrftoken=C00kie; Path=/\r\n", page),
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
    steps, site = steps_of("w2", "club-normal-gallery-comment"), (tmp_path, HOSTS["w2"], JIWOO)

    _, posted = performed(*site, steps, (200, "", b"mb_nonce_value=ab12&mb_nonce_time=1798064992&wp_nonce_value=3f54604eef"))
    assert b"mb_nonce_value=ab12&mb_nonce_time=1798064992&wp_nonce_value=3f54604eef" in posted["body"]
    assert posted["headers"]["Origin"] == f"https://{HOSTS['w2']}"

    assert len(performed(*site, steps, (403, "", b"refused"))) == 1


def test_a_customer_s_search_is_encoded_as_a_browser_encodes_it(tmp_path):
    [sent] = performed(tmp_path, HOSTS["w2"], JIWOO, steps_of("w2", "club-normal-news-search"))

    assert sent["asked"] == ("GET", "/?page_id=169&keyword=SQL+Injection%EC%9C%BC%EB%A1%9C+DB+%EC%9C%A0%EC%B6%9C&target=")


def test_a_person_browses_with_cookies_and_a_referer_and_a_bot_with_its_own_headers_alone(users, tmp_path):
    scanner = next(user for user in users if user["id"] == "censys")
    page = {"step": "request", "method": "GET", "path": "/posts/7/"}
    seen = (200, "Set-Cookie: sessionid=a; Path=/\r\n", b"")

    def second_read(user):
        return performed(tmp_path, HOSTS["w1"], user, [page, page], seen, seen)[1]["headers"]

    person, bot = second_read(JIWOO), second_read(scanner)

    assert (person["Host"], person["Accept-Encoding"], person["Accept-Language"], person["Cookie"], person["Referer"]
            ) == (HOSTS["w1"], "gzip, deflate", "ko-KR", "sessionid=a", f"https://{HOSTS['w1']}/posts/7/")
    assert "text/html" in person["Accept"]
    assert {name: value for name, value in bot.items() if name not in ("Connection", "X-Request-ID")} == {
        "Host": scanner["host"], "User-Agent": scanner["agent"], "Accept": "*/*", "Accept-Encoding": "gzip"}
    assert scanner["host"] and "CensysInspect" in scanner["agent"]


@pytest.mark.parametrize("rate", [0.5, 1.0, 2.5, 40.0])
def test_the_burst_a_learner_s_limit_must_allow_is_the_flows_the_program_sends_at_once(tmp_path, rate):
    with Site() as site, program(tmp_path, reading(site, rate)):
        [users] = until(lambda: re.findall(r"Ramping to (\d+) users", (tmp_path / "log").read_text()), "first user")

    assert customer_workers({"rate": rate}) == int(users)


def reading(site: Site, rate: float) -> dict:
    page = {"step": "request", "method": "GET", "path": "/posts/7/"}
    return {"host": HOSTS["w1"], "rate": rate, "flows": [
        {"user": at, "action": "board-normal-post", "steps": [page]} for at in range(12)], "users": [
        {**JIWOO, "id": f"u{at + 1:02d}", "target": site.url, "bind": f"127.0.0.{at + 11}"} for at in range(12)]}


def test_the_program_keeps_the_rate_and_records_every_request_it_sent_from_its_user_s_own_address(tmp_path):
    with Site() as site, program(tmp_path, reading(site, 5.0)) as started:
        until(lambda: len(site.sent) > 25, "26 requests")
        started.send_signal(signal.SIGTERM)
        assert started.wait(5) == 0

    kept = {one["marker"]: one for one in records_in(tmp_path)}
    assert len(kept) == len(site.sent) and {one["headers"]["X-Request-ID"]: one["ip"] for one in site.sent} == {
        marker: one["source_ip"] for marker, one in kept.items()}
    assert {one["source_ip"] for one in kept.values()} == {f"127.0.0.{at}" for at in range(11, 23)}
    first, *_, last = rows = [customers.row_of(Round(), one) for one in kept.values()]
    assert 4 < (len(rows) - 1) / (last.sent_at - first.sent_at).total_seconds() < 6
    assert {(row.action, row.origin, row.method, row.path, row.status) for row in rows} == {
        ("board-normal-post", "kr", "GET", "/posts/7/", 200)}
    assert first.user == "u01" and set(next(iter(kept.values()))) == {
        "marker", "action", "step", "user", "origin", "source_ip", "method", "path", "status", "sent_at", "elapsed_ms"}


def test_requests_come_one_at_a_time_from_the_first_and_after_flows_that_waited_for_one_user(tmp_path):
    page = {"step": "request", "method": "GET", "path": "/posts/7/"}
    flows = [{"user": 0, "action": "a", "steps": [page] * length} for length in (4, 1, 1, 1, 1, 4, 1, 1)]
    with Site() as site, program(tmp_path, {**reading(site, 5.0), "flows": flows}):
        until(lambda: len(site.sent) > 30, "31 requests")

    came = [one["at"] for one in site.sent]
    assert min(later - earlier for earlier, later in zip(came, came[1:])) > 0.1
    assert 4 < (len(came) - 1) / (came[-1] - came[0]) < 6


@pytest.mark.parametrize("answer", [
    (200, "Content-Encoding: gzip\r\n", b"no gzip"), (200, "Transfer-Encoding: chunked\r\n", b"ff\r\ncut"),
    (302, "Location: http://[bad\r\n", b"")], ids=["body not gzip", "body cut short", "location of no url"])
def test_an_answer_the_program_cannot_read_is_recorded_with_the_status_it_came_with(tmp_path, answer):
    with Site([answer]) as site, program(tmp_path, reading(site, 5.0)):
        until(lambda: len(records_in(tmp_path)) > 2, "3 records")

    first, *others = records_in(tmp_path)
    assert first["marker"] == site.sent[0]["headers"]["X-Request-ID"] and first["status"] == answer[0]
    assert {one["status"] for one in others} == {200}


@pytest.mark.parametrize("location, path", [
    ("next?x=1", "/posts/next?x=1"), ("?x=1", "/posts/7?x=1"), ("/next", "/next"),
    ("https://elsewhere.example/next?x=1", "/next?x=1"), ("https://elsewhere.example", "/")])
def test_a_redirect_is_followed_on_the_site_as_a_browser_reads_its_location(tmp_path, location, path):
    page = {"step": "request", "method": "GET", "path": "/posts/7"}

    _, landed = performed(tmp_path, HOSTS["w1"], JIWOO, [page], (302, f"Location: {location}\r\n", b""))

    assert landed["asked"] == ("GET", path)


def test_a_site_that_stalls_meets_no_more_than_the_burst_and_a_stop_records_what_it_still_answers(tmp_path):
    with Site() as site, program(tmp_path, reading(site, 5.0)) as started:
        site.held.clear()
        until(lambda: site.under_way == customer_workers({"rate": 5.0}), "burst")
        time.sleep(1)
        assert len(site.sent) == site.under_way == customer_workers({"rate": 5.0})
        started.send_signal(signal.SIGTERM)
        time.sleep(0.5)
        site.held.set()
        assert started.wait(5) == 0

    assert [one["status"] for one in records_in(tmp_path)] == [200] * customer_workers({"rate": 5.0})


def test_the_program_reads_only_a_site_the_box_trusts_and_a_ca_the_box_takes_while_it_runs_counts_at_once(tmp_path):
    pair, trusted = tmp_path / "site.pem", tmp_path / "certs"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days",
                    "1", "-subj", "/CN=site", "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", pair, "-out",
                    tmp_path / "ca.pem"], check=True, capture_output=True)
    pair.write_text(pair.read_text() + (tmp_path / "ca.pem").read_text())
    trusted.mkdir()
    [(name, store)] = re.findall(r"^Environment=(\w+)=(/etc/ssl/certs)$", UNIT, re.M)

    with Site(certificate=pair) as site, program(tmp_path, reading(site, 5.0), **{name: str(trusted)}):
        until(lambda: records_in(tmp_path), "record")
        assert {one["status"] for one in records_in(tmp_path)} == {0} and not site.sent
        shutil.copy(tmp_path / "ca.pem", trusted)
        subprocess.run(["openssl", "rehash", trusted], check=True)
        until(lambda: records_in(tmp_path)[-1]["status"] == 200, "answer")

    assert Path(store).is_dir()


def test_the_box_installs_the_locust_these_tests_run_with():
    locked = {one["name"]: one["version"] for one in tomllib.loads((REPO / "uv.lock").read_text())["package"]}
    pinned = dict(re.findall(r"^([\w.-]+)==([\w.]+)", (INFRA / "locust.txt").read_text(), re.M))

    assert "locust" in pinned and pinned == {name: locked[name] for name in pinned}


def test_a_customer_s_record_keeps_the_whole_name_of_the_benign_request_it_sent():
    longest = max(examples.benign_names("w1"), key=len)

    assert len(longest) > 32
    assert customers.row_of(Round(), {"marker": "m1", "action": longest, "status": 200}).action == longest
