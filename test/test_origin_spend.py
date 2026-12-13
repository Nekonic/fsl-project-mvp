import shlex
import time
import uuid
from datetime import datetime

import pytest

import plays
from range import ATTACKER, run

SETUP = plays.Setup(wargame="w1", title="Acceptance origin spend board")
MOST_SENDS = 60
HELD_FOR_S = 240
EVERY_S = 2
GRACE_S = 10.0
CUSTOMER_WAIT = 2 * plays.BENIGN_EVERY_S + 60.0
LIMIT_REFUSED = ("429", "503")
SWITCH_WAIT = 60.0
BURST = 40
SLOW_RPM = 30
FAST_RPM = 600
GEO_HTTP = "geo $acceptance_refused {{ default 0; {ip}/32 1; }}\n"
GEO_SITE = "if ($acceptance_refused) { return 403; }\n"
ZONE_HTTP = "limit_req_zone $binary_remote_addr zone={zone}:1m rate={rpm}r/m;\n"
ZONE_SITE = "limit_req zone={zone} burst={burst};\n"
FAST_BURST = 8
FLOOR_REFUSED = "limit_req 하한보다 낮음"
KEEP_ALIVE = """
import http.client, ssl, sys, time
log = open(sys.argv[1], "a", buffering=1)
connection = http.client.HTTPSConnection(sys.argv[4], 443, timeout=5, context=ssl.create_default_context())
deadline = time.time() + float(sys.argv[2])
while time.time() < deadline:
    try:
        connection.request("GET", "/", headers={"Connection": "keep-alive"})
        answered = connection.getresponse()
        answered.read()
        log.write(f"{time.time():.3f} {answered.status}\\n")
    except Exception as failed:
        log.write(f"{time.time():.3f} {type(failed).__name__}\\n")
        break
    time.sleep(float(sys.argv[3]))
log.write("end\\n")
"""


def held_connection(allocation: int, log: str) -> None:
    started = run(ATTACKER, ["sh", "-c", f"nohup python3 -c {shlex.quote(KEEP_ALIVE)} {shlex.quote(log)} "
                                         f"{HELD_FOR_S} {EVERY_S} {plays.site_name('w1')} >/dev/null 2>&1 &"], allocation=allocation)
    assert started.ok, f"could not open the held connection on the attacker box: {started.stderr}"


def connection_log(allocation: int, log: str) -> list[tuple[float, str]]:
    read = run(ATTACKER, ["cat", log], allocation=allocation)
    return [(float(at), said) for at, _, said in (line.partition(" ") for line in read.stdout.splitlines())
            if at.replace(".", "", 1).isdigit()]


def denied_at_the_waf(played: plays.Played, ip: str) -> None:
    denied = plays.tune_waf(played, plays.appended(played, plays.SITE_CONF, f"deny {ip};\n"))
    assert denied.ok, f"the defender's deny rule did not load on the WAF: {denied.text}"


def spend_the_first_origin(played: plays.Played) -> tuple[dict, list[plays.Answer]]:
    first = plays.attack_seen(played)["remaining"]["origin"]
    denied_at_the_waf(played, first["ip"])
    answers = []
    for _ in range(MOST_SENDS):
        answer = plays.send(played, "GET", "/")
        answers.append(answer)
        spent = ((answer.body or {}).get("remaining") or {}).get("spent", [])
        if first["ip"] in spent or "origins_spent" in answer.codes:
            break
        time.sleep(plays.POLL)
    return first, answers


def events_of(played: plays.Played, kind: str) -> list[dict]:
    deadline = time.monotonic() + SWITCH_WAIT
    while True:
        seen = plays.events(played, {"origin.spent", "origin.switched"})
        if kind in {event["kind"] for event in seen} or time.monotonic() >= deadline:
            return seen
        time.sleep(plays.POLL)


def at(stamp: str) -> float:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def first_at(events: list[dict], kind: str) -> float:
    return min((at(event["at"]) for event in events if event["kind"] == kind), default=time.time())


def spent_after(events: list[dict]) -> float:
    return first_at(events, "origin.spent")


def customers_after(played: plays.Played, attack_ips: set[str], since: float) -> list[dict]:
    deadline = time.monotonic() + CUSTOMER_WAIT
    while True:
        seen = [line for line in plays.traffic(played)["by_origin"]
                if line["ip"] not in attack_ips and line["last_at"] and at(line["last_at"]) > since]
        if seen or time.monotonic() >= deadline:
            return seen
        time.sleep(plays.POLL)


@pytest.fixture(scope="module")
def spent_round():
    with plays.Round("w1", SETUP) as played:
        log = f"/tmp/cr-held-{uuid.uuid4().hex[:8]}.log"
        held_connection(played.allocation, log)
        time.sleep(3 * EVERY_S)
        first, answers = spend_the_first_origin(played)
        events_of(played, "origin.spent")
        time.sleep(GRACE_S + 2 * EVERY_S)
        worn = plays.attack_seen(played)
        refused_while_worn = plays.send(played, "GET", "/")
        before_switch = plays.events(played, {"origin.spent", "origin.switched"})
        chosen = [origin["ip"] for origin in worn["origins"] if not origin["spent_at"]][-1]
        plays.choose_origin(played, chosen)
        spent_events = events_of(played, "origin.switched")
        time.sleep(GRACE_S + 2 * EVERY_S)
        held = connection_log(played.allocation, log)
        state = plays.attack_seen(played)
        attack_ips = {origin["ip"] for origin in state["origins"]}
        customers = customers_after(played, attack_ips, spent_after(spent_events) + GRACE_S)
        yield {"first": first, "answers": answers, "events": spent_events, "held": held, "customers": customers,
               "state": state, "worn": worn, "refused_while_worn": refused_while_worn,
               "before_switch": before_switch, "chosen": chosen}


def test_every_attack_answer_names_the_origins_left(spent_round):
    assert spent_round["answers"]
    for answer in spent_round["answers"]:
        assert "x-origins-left" in {name.lower() for name in answer.headers}, answer.headers


def test_a_spent_origin_stays_worn_and_nginx_answers_it_until_the_player_moves_on(spent_round):
    worn = spent_round["worn"]["remaining"]
    refused = spent_round["refused_while_worn"]

    assert (worn["origin"]["ip"], worn["origin_spent"]) == (spent_round["first"]["ip"], True), worn
    assert "origin.switched" not in {event["kind"] for event in spent_round["before_switch"]}, (
        f"the platform moved the box by itself: {spent_round['before_switch']}")
    assert refused.ok and refused.body["status"] == 403, refused.text


def test_the_first_origin_is_spent_and_the_box_wears_the_ip_the_player_chose(spent_round):
    kinds = [event["kind"] for event in spent_round["events"]]
    spent = [event for event in spent_round["events"] if event["kind"] == "origin.spent"]

    assert "origin.spent" in kinds and "origin.switched" in kinds, kinds
    assert (spent[0]["body"]["ip"], spent[0]["body"]["by"]) == (spent_round["first"]["ip"], "deny"), spent[0]
    assert spent[0]["body"]["spent_at"], spent[0]
    assert spent_round["state"]["remaining"]["origin"]["ip"] == spent_round["chosen"]
    assert spent_round["first"]["ip"] in spent_round["state"]["remaining"]["spent"]


def test_the_edge_drops_the_left_origin_including_a_connection_held_open_before_the_switch(spent_round):
    left_at = first_at(spent_round["events"], "origin.switched")
    held = spent_round["held"]
    answered_before = [when for when, said in held if said == "200" and when < left_at]
    answered_after = [when for when, said in held if said.isdigit() and when > left_at + GRACE_S]

    assert answered_before, f"the held connection never got an answer before the spend: {held}"
    assert answered_after == [], (
        f"the keep-alive connection opened from {spent_round['first']['ip']} still got answers "
        f"{GRACE_S:.0f}s after the box left it: {held}. The infra edge must drop @spent before the established accept")
    assert held and not held[-1][1].isdigit(), f"the held connection never failed: {held}"


def test_the_held_connection_kept_its_403s_after_the_deny_until_the_box_left_the_origin(spent_round):
    spent_at = first_at(spent_round["events"], "origin.spent")
    left_at = first_at(spent_round["events"], "origin.switched")
    before_switch = [(when, said) for when, said in spent_round["held"] if when < left_at]
    refused = [when for when, said in before_switch if said == "403" and when >= spent_at]

    assert refused, f"the held connection got no 403 between the deny and the switch: {spent_round['held']}"
    assert before_switch[-1][1] == "403", (
        f"the held connection ended before the box left {spent_round['first']['ip']}, so the edge check after the "
        f"switch tested nothing: {spent_round['held']}")


def test_customers_keep_reaching_the_target_after_the_spend(spent_round):
    assert spent_round["customers"], (
        "no customer address reached the WAF after an attack origin was spent; the spend reached the customers")


def burst(played: plays.Played) -> list[str]:
    sent = run(ATTACKER, ["sh", "-c", f"for i in $(seq {BURST}); do curl -s -o /dev/null -w '%{{http_code}}\\n' "
                                      f"--max-time 10 https://{plays.site_name('w1')}/ & done; wait"],
               timeout=120, allocation=played.allocation)
    assert sent.ok, f"the attacker box could not send its burst: {sent.stderr}"
    return sent.stdout.split()


def with_lines(played: plays.Played, base: dict[str, str], http: str, site: str) -> plays.Reloaded:
    return plays.tune_waf(played, {plays.HTTP_CONF: base[plays.HTTP_CONF].rstrip("\n") + "\n" + http,
                                   plays.SITE_CONF: base[plays.SITE_CONF].rstrip("\n") + "\n" + site})


@pytest.fixture(scope="module")
def limited_round():
    with plays.Round("w1", SETUP) as played:
        first = plays.attack_seen(played)["remaining"]["origin"]["ip"]
        base = plays.waf_files(played)
        geo_applied = with_lines(played, base, GEO_HTTP.format(ip=first), GEO_SITE)
        assert geo_applied.ok, geo_applied.text
        geo = plays.send(played, "GET", "/")
        below = with_lines(played, base, ZONE_HTTP.format(zone="acceptance_slow", rpm=SLOW_RPM),
                           ZONE_SITE.format(zone="acceptance_slow", burst=FAST_BURST))
        live_after_below = plays.waf_files(played)
        spent_before_fast = plays.events(played, {"origin.spent"})
        fast = with_lines(played, base, ZONE_HTTP.format(zone="acceptance_fast", rpm=FAST_RPM),
                          ZONE_SITE.format(zone="acceptance_fast", burst=FAST_BURST))
        assert fast.ok, fast.text
        answered = burst(played)
        time.sleep(GRACE_S)
        yield {"first": first, "geo": geo, "below": below, "live_after_below": live_after_below,
               "spent_before_fast": spent_before_fast, "answered": answered,
               "spent_after_fast": plays.events(played, {"origin.spent"}),
               "remaining": plays.attack_seen(played)["remaining"]}


def test_a_geo_return_403_spends_nothing_and_a_limit_below_the_floor_is_refused_at_reload(limited_round):
    below = limited_round["below"]

    assert limited_round["geo"].ok and limited_round["geo"].body["status"] == 403, limited_round["geo"].text
    assert not below.ok and FLOOR_REFUSED in below.said, f"a limit_req below the floor was reloaded: {below.text}"
    assert "acceptance_slow" not in limited_round["live_after_below"][plays.HTTP_CONF], (
        "the refused limit_req zone stayed in the recorded WAF files")
    assert limited_round["spent_before_fast"] == [], (
        f"a geo 403 spent an origin: {limited_round['spent_before_fast']}")


def test_a_limit_above_the_floor_goes_live_refuses_the_burst_and_spends_no_origin(limited_round):
    refused = [code for code in limited_round["answered"] if code in LIMIT_REFUSED]

    assert refused, f"the limit_req above the floor refused none of the burst: {limited_round['answered']}"
    assert limited_round["spent_after_fast"] == [], (
        "user-orders #210, owner 12-13 \"reload 순간 (추천)\": only a reloaded version's nginx deny spends an origin, "
        f"a limit_req spends nothing: {limited_round['spent_after_fast']}")
    assert limited_round["first"] not in limited_round["remaining"]["spent"], limited_round["remaining"]
