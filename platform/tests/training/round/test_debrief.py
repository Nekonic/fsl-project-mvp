from datetime import UTC, datetime, timedelta

import pytest

from scoring.models import ObjectiveLoss
from telemetry import edge_log
from telemetry import events as log
from telemetry.edge_log import OriginRequest
from telemetry.models import Detection, KeptRequests
from tests import rounds
from training.content import problems as content
from training.models import Action, BotNote, BotRun, Origin, RuleSet, ToolRun
from training.round import records

pytestmark = pytest.mark.django_db

AT = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
ORIGIN, NEXT_ORIGIN = "5.188.10.10", "181.8.0.10"
SITE = "https://w1.range.fsl.aps.or.kr"
CONFIG = "/etc/nginx/modsecurity/crs/crs-setup.conf"
ACCESS = "/etc/nginx/defence/http.conf"
SQLI = "/search/?q=1%27"
ANOMALY = ("949110", "Inbound Anomaly Score Exceeded")
SQL = ("942100", "SQL Injection Attack Detected via libinjection")
SORT_BY_TOOL = "board-sqli-orderby-sqlmap"


def after(seconds: float) -> datetime:
    return AT + timedelta(seconds=seconds)


def ended_round(wargame: str = "w1"):
    found = rounds.opened(rounds.problem(wargame), started=after(-1800), ended=after(600), phase="ended")
    rounds.playing(found, "attack", bot_name="b")
    KeptRequests.objects.create(round=found, requests=[])
    return found


@pytest.fixture
def found():
    beside = ended_round()
    beside.allocation.slot = 2
    beside.allocation.save()
    acted(beside, "request", "beside", 1, meta={"method": "GET", "path": "/beside/"})
    waf_version(beside, 1, 1, f"deny {ORIGIN};\n", engine_on=True)
    waf_version(beside, 7, 90.5)
    kept_requests(beside, sent("beside", 1, "/beside/"))
    alert(beside, "beside", 1, *SQL, uri=SQLI)
    log.append(beside.pk, "origin.switched", {"ip": ORIGIN, "by": "deny"}, player_side="attack")
    return ended_round()


def acted(found, kind: str, marker: str, seconds: float, *, case: str | None = None, ip: str = ORIGIN,
          meta: dict | None = None, until: float | None = None) -> Action:
    return Action.objects.create(
        round=found, player=found.players.get(side="attack"), kind=kind, case_id=case, malicious=True if case else None,
        marker=marker, correlation="marker", source_ip=ip, started=after(seconds),
        ended=after(seconds if until is None else until), meta=meta or {})


def waf_version(found, version: int, seconds: float, access: str = "", *, engine_on: bool = False,
                engine: str = "waf", source: str = "console") -> None:
    RuleSet.objects.create(
        round=found, engine=engine, version=version, sha=str(version) * 64, source=source,
        files={CONFIG: f"SecRuleEngine {'On' if engine_on else 'DetectionOnly'}\n", ACCESS: access},
        applied_at=after(seconds + 2), reloaded=after(seconds).timestamp())
    log.append(found.pk, "rule.applied", {"engine": engine, "version": version, "source": source}, player_side="defence")


def sent(doc_id: str, seconds: float, path: str = "/", *, status: int = 200, ip: str = ORIGIN, marker: str | None = None,
         logged: float | None = None, took: float = 0.01) -> dict:
    return edge_log.kept(OriginRequest(id=doc_id, at=after(seconds), ip=ip, method="GET", host=SITE[8:], path=path,
                                       status=status, took=took,
                                       logged=None if logged is None else after(logged)), marker)


def kept_requests(found, *requests: dict) -> None:
    KeptRequests.objects.filter(round=found).update(requests=list(requests))


def alert(found, alert_id: str, seconds: float, rule: str, signature: str = "", *, uri: str = "/", blocked: bool = False,
          marker: str | None = None, engine: str = "waf", ip: str = ORIGIN) -> None:
    Detection.objects.create(round=found, detection_id=alert_id, engine=engine, rule=rule,
                             signature=signature or f"{rule} GET {uri} HTTP/1.1", timestamp=after(seconds), src_ip=ip,
                             marker=marker, uri=uri, blocked=blocked)


def ran(found, command: str, seconds: float, session: str = "10", **typed) -> None:
    log.append(found.pk, "command.run", {"command": command, "ran_at": after(seconds).isoformat(), "session": session,
                                         **typed}, player_side="attack")


def timeline(found, *kinds: str) -> list[dict]:
    return [row for row in records.log_of(found)["timeline"] if not kinds or row["kind"] in kinds]


CURL, SQLMAP = f"curl -s '{SITE}/search/?q=1%27' | head -c 300", f"sqlmap -u '{SITE}/?sort=id*' --dump --batch"
LOOP = f"bash -c 'for i in 1 2; do curl -s \"{SITE}/?q=$i\"; done'"
SCRIPT = "python3 x.py admin | tee out.txt"
MANY = "; ".join(["clear", *[f"curl -s {SITE}/?n={n}" for n in range(20)]])
WHOLE = {"typed": "", "line": "0:846"}


@pytest.mark.parametrize("typed, requests, lines, unowned", [
    ([(CURL, 0, {}), ("ls -la", 40, {})], [(-0.4, SQLI), (90, "/")], [(CURL, "curl", 1), ("ls -la", None, None)], ["/"]),
    ([(CURL, 0, {}), (SQLMAP, 7, {})], [(0.1, SQLI), (27, "/?sort=id"), (28, "/?sort=id2")],
     [(CURL, "curl", 1), (SQLMAP, "sqlmap", 2)], []),
    ([(CURL, 60, {})], [(20, "/before/"), (60.2, SQLI)], [(CURL, "curl", 1)], ["/before/"]),
    ([("clear", 0, {}), ("tail -30", 0.01, {}), (SQLMAP, 0.01, {})], [(1, "/?sort=id")], [(SQLMAP, "sqlmap", 1)], []),
    ([(part, at, {"typed": f"clear; {SQLMAP} | tail -30", "line": "0:812"})
      for part, at in (("clear", 0), ("tail -30", 5), (SQLMAP, 5))] + [("clear", 5.3, {})], [(6, "/?sort=id")],
     [(f"clear; {SQLMAP} | tail -30", "sqlmap", 1), ("clear", None, None)], []),
    ([(LOOP, 0, {**WHOLE, "whole": LOOP}), (f"curl -s '{SITE}/?q=1'", 0.01, {**WHOLE, "whole": LOOP}),
      (f"curl -s '{SITE}/?q=2'", 0.1, {**WHOLE, "whole": LOOP})], [(-0.8, "/?q=1"), (-0.7, "/?q=2")],
     [(LOOP, "curl", 2)], []),
    ([("cat", -6, {}), (SCRIPT, 0, {})], [(-0.4 + 5 * n, f"/?p={n}") for n in range(5)],
     [("cat", None, None), (SCRIPT, "python3", 5)], []),
    ([(part, at, {**WHOLE, "whole": f"{SQLMAP}; {CURL}"}) for part, at in ((SQLMAP, 0), (CURL, 180), (CURL, 320))],
     [(12, "/?sort=id"), (316, SQLI)], [(f"{SQLMAP}; {CURL}", "sqlmap", 2)], []),
    ([(f"curl -s '{SITE}/?q='\"'\"'1'\"'\"'' | head -1", 0, WHOLE)], [(1, "/?q=%271%27")],
     [(f"curl -s \"{SITE}/?q='1'\" | head -1", "curl", 1)], [])],
    ids=["a request long after a command", "a tool slow to start after another", "a request sent before the command",
         "a chain that came apart", "a typed line that came apart", "a loop in a command string",
         "a script that names no target", "a line that stalled between its commands", "a quote inside an argument"])
def test_each_line_typed_on_kali_is_one_row_with_the_requests_it_sent(found, typed, requests, lines, unowned):
    for command, at, given in typed:
        ran(found, command, at, **given)
    kept_requests(found, *(sent(f"r{n}", at, path) for n, (at, path) in enumerate(requests)))

    shown = timeline(found)

    assert [(row["command"], row.get("tool"), row.get("count")) for row in shown if row["kind"] == "command.run"] == lines
    assert [one["path"] for row in shown if row["kind"] == "free_actions" for one in row["actions"]] == unowned


def test_a_row_lists_its_first_requests_as_sent_counts_the_rest_and_names_each_address_they_left_from(found):
    ran(found, MANY, 0, **WHOLE, whole=MANY)
    kept_requests(found, sent("second", 1, "/?q=2", logged=1.26, took=0.002), sent("first", 1, SQLI, logged=1.2,
                                                                                took=0.039, status=500),
                  *(sent(f"r{n}", 2 + n / 10, f"/?n={n}", ip=ORIGIN if n < 3 else NEXT_ORIGIN) for n in range(21)))

    [row] = timeline(found, "command.run")

    assert row["command"] == "; ".join(MANY.split("; ")[:8]) and row["command_rest"] == 13
    assert (row["count"], len(row["actions"]), row["rest"]) == (23, 20, 3)
    assert [(one["path"], one["status"]) for one in row["actions"][:3]] == [("/search/?q=1'", 500), ("/?q=2", 200),
                                                                            ("/?n=0", 200)]
    assert row["origins"] == [{"ip": ORIGIN, "count": 5}, {"ip": NEXT_ORIGIN, "count": 18}]


def test_a_case_a_free_tool_run_and_the_site_pane_are_rows_of_their_own_with_their_own_requests(found):
    acted(found, "case", "m-tool", 0, case=SORT_BY_TOOL, meta={"tool": "sqlmap"})
    acted(found, "case", "m-one", 60, case="board-sqli-union-search", meta={"status": 200, "request": {
        "method": "GET", "path": "/search/", "params": {"q": "x' UNION SELECT 1--"}}})
    free = acted(found, "tool", "m-run", 120, meta={"tool": "sqlmap"})
    for action in (Action.objects.get(marker="m-tool"), free):
        run = ToolRun.objects.create(action=action, tool="sqlmap", started=action.started)
        for kind, body in (("tool.started", {"tool": "sqlmap"}), ("tool.ended", {"exit_code": 0, "stopped_by": None})):
            log.append(found.pk, kind, {"run": run.pk, **body}, player_side="attack")
    acted(found, "site", "s-1", 180, meta={"method": "GET", "path": "/"})
    acted(found, "site", "s-2", 180.1, meta={"method": "GET", "path": "/static/site.css"})
    acted(found, "request", "r-1", 200, meta={"method": "GET", "path": "/", "query": {"sort": "(select 1)"},
                                               "status": 500})
    kept_requests(found, *(sent(f"c{n}", 1 + n, f"/?sort=id{n}", marker="m-tool") for n in range(23)),
                  *(sent(f"t{n}", 121 + n, f"/?p={n}", marker="m-run") for n in range(2)))

    shown = timeline(found, "case", "tool.started", "tool.ended", "free_actions")

    titles = content.case_titles(found.snapshot)
    assert titles[SORT_BY_TOOL] != SORT_BY_TOOL
    assert [(row["title"], row["tool"], row["count"], row["rest"], row["actions"][0]["path"])
            for row in shown if row["kind"] == "case"] == [
        (titles[SORT_BY_TOOL], "sqlmap", 23, 3, "/?sort=id0"),
        (titles["board-sqli-union-search"], None, 1, 0, "/search/?q=x' UNION SELECT 1--")]
    assert [(row["run"], row["count"]) for row in shown if row["kind"] == "tool.started"] == [(run.pk, 2)]
    assert [(row["tool"], row.get("case")) for row in shown if row["kind"] == "tool.ended"] == [
        ("sqlmap", SORT_BY_TOOL), ("sqlmap", None)]
    assert [(row.get("via"), [(one["path"], one.get("status")) for one in row["actions"]])
            for row in shown if row["kind"] == "free_actions"] == [
        ("site", [("/", None), ("/static/site.css", None)]), (None, [("/?sort=(select 1)", 500)])]


def by_a_command(found):
    ran(found, CURL, 0)
    kept_requests(found, sent("r1", 0.1, SQLI), sent("r2", 0.2, "/"))
    return "command.run", None


def by_hand_over_the_tunnel(found):
    kept_requests(found, sent("r1", 0.1, SQLI), sent("r2", 0.2, "/"))
    return "free_actions", None


def by_the_site_pane(found):
    acted(found, "site", "m-1", 0, meta={"method": "GET", "path": SQLI})
    acted(found, "site", "m-2", 0.2, meta={"method": "GET", "path": "/"})
    return "free_actions", "m-1"


def by_a_case(found):
    acted(found, "case", "m-1", 0, case=SORT_BY_TOOL, meta={"tool": "sqlmap"}, until=5)
    kept_requests(found, sent("r1", 0.1, SQLI, marker="m-1"), sent("r2", 0.2, "/", marker="m-1"))
    return "case", "m-1"


@pytest.mark.parametrize("sending", [by_a_command, by_hand_over_the_tunnel, by_the_site_pane, by_a_case])
def test_the_alerts_a_request_drew_sit_under_the_row_that_sent_it_and_count_that_request_once(found, sending):
    kind, marker = sending(found)
    alert(found, "w1", 0, *SQL, uri=SQLI, marker=marker)
    alert(found, "w2", 0, *ANOMALY, uri=SQLI, marker=marker)
    alert(found, "i1", 254, "9000001", "SQLi attempt - URI", uri=SQLI, marker=marker, engine="ids")
    waf_version(found, 1, 1)

    shown = timeline(found, kind, "alerts")

    [row] = [one for one in shown if one["kind"] == kind]
    assert (row["count"], row["alerted_requests"], row["blocked"], row["denied"], row["limited"]) == (2, 1, 0, 0, 0)
    assert sorted((one["engine"], one["requests"], one["rules"], one["for_row"]) for one in shown
                  if one["kind"] == "alerts") == [("ids", 1, 1, row["id"]), ("waf", 1, 2, row["id"])]


def test_a_refused_request_counts_once_as_blocked_by_a_rule_a_deny_or_a_limit_and_a_deny_card_lists_what_it_refused(
        found):
    ran(found, f"for i in 1 2 3; do curl -s {SITE}/; done", 0)
    kept_requests(found, sent("r1", 1, SQLI, status=403), sent("r2", 2, "/admin/", status=403),
                  sent("r3", 3, "/login/", status=503))
    alert(found, "w1", 1, *SQL, uri=SQLI, blocked=True)
    alert(found, "w2", 1, *ANOMALY, uri=SQLI, blocked=True)
    alert(found, "d1", 2, "403", uri="/admin/", blocked=True)
    alert(found, "l1", 3, "503", uri="/login/", blocked=True)

    [line], cards = timeline(found, "command.run"), {row["rule"]: row for row in timeline(found, "alerts")}

    assert (line["alerted_requests"], line["blocked"], line["denied"], line["limited"]) == (1, 1, 1, 1)
    assert [(one["method"], one["path"], one["status"]) for one in cards["403"]["actions"]] == [("GET", "/admin/", 403)]
    assert (cards["942100"]["blocked"], cards["403"]["denied"], cards["503"]["limited"]) == (1, 1, 1)


def cards(found) -> list[tuple]:
    return sorted(((datetime.fromisoformat(row["at"]) - AT).total_seconds(), row["origin"], row["requests"],
                   row["blocked"], row["denied"]) for row in timeline(found, "alerts"))


def test_the_waf_s_refusals_stand_with_the_version_that_made_them_though_the_log_stamps_whole_seconds(found):
    waf_version(found, 1, -480)
    waf_version(found, 2, 1.06, engine_on=True)
    waf_version(found, 3, 60.676, f"deny {ORIGIN};\n")
    for n in range(3):
        alert(found, f"before{n}", -300 - n, *SQL, uri=f"/?before={n}")
        alert(found, f"blocked{n}", 0, *SQL, uri=f"/?on={n}", blocked=True)
        alert(found, f"denied{n}", 60, *SQL, uri=f"/?denied={n}")
        alert(found, f"deny{n}", 60, "403", uri=f"/?denied={n}", blocked=True)
        alert(found, f"other{n}", 90 + n, *SQL, uri=f"/?other={n}", ip=NEXT_ORIGIN)

    assert cards(found) == [(-302, ORIGIN, 3, 0, 0), (1.06, ORIGIN, 3, 3, 0), (60.676, ORIGIN, 3, 0, 3),
                            (90, NEXT_ORIGIN, 3, 0, 0)]


def test_a_waf_card_counts_requests_by_their_audit_entry_and_names_its_most_frequent_rules(found):
    for n in range(11):
        alert(found, f"entry{n}:0", 0, "913100", "Scanner", uri="/?sort=title")
        for at, rule in enumerate(("949110", "942100", "933160", "942151", "932100", "941100")[:1 + n % 6], start=1):
            alert(found, f"entry{n}:{at}", 0, rule, f"rule {rule}", uri="/?sort=title")

    [card] = timeline(found, "alerts")

    assert (card["requests"], card["rules"], card["other_rules"], card["rule"]) == (11, 7, 2, "913100")
    assert [(one["rule"], one["count"]) for one in card["matched"]] == [
        ("913100", 11), ("949110", 11), ("942100", 9), ("933160", 7), ("942151", 5)]


def test_a_version_stands_where_it_went_live_in_the_round_and_a_deny_no_later_than_its_first_refusal(found):
    for ip in (ORIGIN, NEXT_ORIGIN):
        Origin.objects.create(round=found, origin_id=ip, ip=ip, label="current")
    waf_version(found, 1, -1920, source="setup")
    waf_version(found, 1, -1920, engine="ids", source="setup")
    waf_version(found, 2, 9.65)
    waf_version(found, 3, 54.008, f"deny {ORIGIN};\n")
    waf_version(found, 4, 90, f"deny {ORIGIN};\ndeny {NEXT_ORIGIN};\n")
    log.append(found.pk, "origin.spent", {"ip": ORIGIN, "by": "deny", "spent_at": after(53.76).isoformat()},
               player_side="attack")

    shown = timeline(found, "rule.applied", "origin.spent")

    assert [((datetime.fromisoformat(row["at"]) - AT).total_seconds(), row.get("engine"), row.get("version"),
             row.get("denies"), row["lane"]) for row in shown] == [
        (-1800, "waf", 1, None, "defence"), (-1800, "ids", 1, None, "defence"), (9.65, "waf", 2, None, "defence"),
        (53.76, "waf", 3, [ORIGIN], "defence"), (53.76, None, None, None, "both"), (90, "waf", 4, [NEXT_ORIGIN], "defence")]


@pytest.mark.parametrize("phase, applied", [("starting", None), ("running", "2026-11-20T08:30:00Z"),
                                            ("ended", "2026-11-20T08:30:00Z")])
def test_the_console_dates_the_starting_rules_from_the_round_s_start_and_not_before_it(as_learner, learner, found, phase,
                                                                                      applied):
    rounds.playing(found, "defence", user=learner)
    waf_version(found, 1, -1920, source="setup")
    found.phase, found.ended = phase, found.ended if phase == "ended" else None
    found.save()

    [listed] = as_learner.get(f"/api/rounds/{found.pk}/defence/waf/versions/").json()

    assert listed["applied_at"] == applied


@pytest.mark.parametrize("kind, body, lane", [
    ("origin.switched", {"ip": NEXT_ORIGIN, "by": "deny"}, "both"),
    ("origin.switched", {"ip": NEXT_ORIGIN, "by": "player"}, "attack"),
    ("origin.spent", {"ip": ORIGIN, "by": "limit_req", "spent_at": AT.isoformat()}, "both"),
    ("objective.lost", {"key": "a", "name": "A", "penalty": True}, "defence"),
    ("objective.lost", {"key": "a", "name": "A", "penalty": False}, "both"),
    ("defence.mistake", {"mistake": "customer_refused", "mistakes": ["customer_refused"], "engine": "waf", "version": 2,
                         "count": 2, "left": 1}, "defence")])
def test_each_event_stands_on_the_side_it_happened_to_as_it_was_written(found, kind, body, lane):
    log.append(found.pk, kind, body, player_side="defence" if kind == "defence.mistake" else "attack")

    [row] = timeline(found)

    assert row["lane"] == lane and body.items() <= row.items()


def test_within_a_second_an_action_comes_before_what_it_drew_and_the_round_s_end_comes_last_with_its_reason(found):
    found.end_reason, found.ended = "forfeit_attack", after(0.9)
    found.save()
    acted(found, "case", "m-1", 0.3, case=SORT_BY_TOOL)
    alert(found, "w1", 0, *SQL, marker="m-1")
    log.append(found.pk, "round.ended", {"reason": "ended_by_operator"})

    shown = timeline(found)

    assert [row["kind"] for row in shown] == ["case", "alerts", "round.ended"]
    assert (shown[-1]["lane"], shown[-1]["reason"]) == ("both", "forfeit_attack")


def by_a_submission(found):
    acted(found, "case", "m-dump", 0, case=SORT_BY_TOOL, until=99)
    return "m-dump", 180


def by_a_case_the_target_judged(found):
    acted(found, "case", "m-dump", 0, case=SORT_BY_TOOL, until=99)
    return "m-dump", None


def by_a_request_over_the_tunnel(found):
    kept_requests(found, sent("r1", 0, "/", marker=None))
    return f"{edge_log.ORIGIN_MARKER}r1", None


@pytest.mark.parametrize("wargame, keys, taking, taker", [
    ("w1", ["board-auth-user-partial", "board-auth-user-admin"], by_a_submission, "loot.submitted"),
    ("w2", ["corp-rogue-admin", "corp-self-registration"], by_a_case_the_target_judged, "case"),
    ("w2", ["corp-rogue-admin", "corp-self-registration"], by_a_request_over_the_tunnel, "free_actions")])
def test_objectives_stand_when_their_data_left_and_the_first_names_the_row_that_took_them(wargame, keys, taking, taker):
    found = ended_round(wargame)
    marker, submitted = taking(found)
    for key in keys:
        ObjectiveLoss.objects.create(round=found, key=key, name=key, achieved_at=after(99), timed_by="answer",
                                     submitted_at=submitted and after(submitted), attributed_marker=marker,
                                     timed_marker=marker)
        log.append(found.pk, "objective.lost", {"key": key, "name": key, "attributed_marker": marker, "penalty": False})

    [took], lost = timeline(found, taker), timeline(found, "objective.lost")

    assert {(row["at"], row["timed_by"]) for row in lost} == {(after(99).isoformat(), "answer")}
    assert submitted is None or took["at"] == after(submitted).isoformat()
    assert [(row.get("taken_by"), [one["key"] for one in row.get("taken_with", ())]) for row in lost] == [
        (took["id"], keys), (None, [])]


def test_the_log_keeps_each_note_a_bot_wrote_in_order_and_the_errors_of_a_run_that_failed_once_each(found):
    said = (("call", "python -m bots.cli attack_send --json '{\"path\":\"/\"}'"), ("text", "**Meanwhile**, look at `sort`."),
            ("error", "API Error: 529 Overloaded"), ("refused", "pace_limited POST /api/rounds/480/attack/requests/"),
            ("error", "OAuth token revoked."), ("error", "API Error: 529 Overloaded"))
    failed = BotRun.objects.create(player=found.players.get(), model="claude-sonnet-5-5", status="failed", exit="error")
    finished = BotRun.objects.create(player=rounds.playing(found, "defence", bot_name="d"), model="claude-sonnet-5-5",
                                     status="finished", exit="success")
    BotNote.objects.bulk_create(BotNote(run=run, at=after(n), kind=kind, text=text) for run in (failed, finished)
                                for n, (kind, text) in enumerate(said))

    kept = records.log_of(found)

    assert [(row["note"], row["text"]) for row in kept["timeline"] if row["lane"] == "attack"] == list(said)
    assert {line["side"]: line.get("errors") for line in kept["bots"]} == {
        "attack": ["API Error: 529 Overloaded", "OAuth token revoked."], "defence": None}
