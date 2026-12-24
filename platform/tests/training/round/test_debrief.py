from datetime import UTC, datetime, timedelta

import pytest

from telemetry import edge_log
from telemetry import events as log
from telemetry.edge_log import OriginRequest
from telemetry.models import Detection, KeptRequests
from tests import rounds
from training.models import Action, BotNote, BotRun, RuleSet
from training.round import records

pytestmark = pytest.mark.django_db

AT = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
ORIGIN, NEXT_ORIGIN = "5.188.10.10", "181.8.0.10"


def after(seconds: float) -> datetime:
    return AT + timedelta(seconds=seconds)


def stamp(seconds: float) -> str:
    return after(seconds).isoformat()


def ended_round():
    found = rounds.opened(rounds.problem("w1"), started=after(-1800), ended=after(600), phase="ended")
    rounds.playing(found, "attack", bot_name="b")
    KeptRequests.objects.create(round=found, requests=[])
    return found


@pytest.fixture
def found():
    beside = ended_round()
    beside.allocation.slot = 2
    beside.allocation.save()
    acted(beside, "request", "beside", 1, method="GET", path="/beside/")
    alert(beside, "beside", 1, "942100")
    version(beside, 7, 90)
    log.append(beside.pk, "origin.switched", {"ip": ORIGIN, "by": "deny"}, player_side="attack")
    return ended_round()


def acted(found, kind: str, marker: str, seconds: float, case: str | None = None, **meta) -> None:
    Action.objects.create(round=found, player=found.players.get(side="attack"), kind=kind, case_id=case,
                          malicious=True if case else None, marker=marker, correlation="marker", source_ip=ORIGIN,
                          started=after(seconds), ended=after(seconds), meta=meta)


def version(found, number: int, seconds: float, engine: str = "waf", source: str = "console") -> None:
    RuleSet.objects.create(round=found, engine=engine, version=number, sha=str(number) * 64, source=source, files={},
                           applied_at=after(seconds + 2), reloaded=after(seconds).timestamp())


def logged(name: str, seconds: float, path: str, *, ip: str = ORIGIN, status: int = 200, marker: str | None = None) -> dict:
    return edge_log.kept(OriginRequest(id=name, at=after(seconds), ip=ip, method="GET", host="w1", path=path,
                                       status=status), marker)


def alert(found, name: str, seconds: float, rule: str, signature: str = "SQLi", *, blocked: bool = False,
          engine: str = "waf", ip: str = ORIGIN) -> None:
    Detection.objects.create(round=found, detection_id=name, engine=engine, rule=rule, signature=signature,
                             timestamp=after(seconds), src_ip=ip, uri="/", blocked=blocked)


def test_the_log_keeps_every_event_of_both_sides_as_it_was_written_but_the_ones_it_lists_as_requests_and_alerts(found):
    written = [("command.run", "attack", {"command": "sqlmap -u x", "typed": "sqlmap -u x", "ran_at": stamp(3)}),
               ("tool.started", "attack", {"run": 1, "tool": "sqlmap", "args": ["-u", "x"]}),
               ("defence.mistake", "defence", {"mistake": "customer_refused", "engine": "waf", "count": 1, "left": 2}),
               ("objective.lost", None, {"key": "a", "name": "A", "attributed_marker": "m"}),
               ("round.ended", None, {"reason": "time_limit"})]
    log.append(found.pk, "action.sent", {"action": 1, "kind": "request", "status": 200}, player_side="attack")
    log.append(found.pk, "alert.seen", {"alert": 1, "engine": "waf", "signature": "s"}, player_side="defence")
    for kind, side, body in written:
        log.append(found.pk, kind, body, player_side=side)

    kept = records.log_of(found)["events"]

    assert [(one["kind"], one["side"], one["body"]) for one in kept] == written
    assert [one["at"] for one in kept] == sorted(one["at"] for one in kept)


def test_the_log_lists_every_request_of_the_attacker_in_the_order_it_was_sent_with_the_case_or_action_it_was_sent_by(found):
    acted(found, "case", "m-case", 1, case="board-sqli-orderby-sqlmap", tool="sqlmap")
    acted(found, "request", "m-lost", 4, method="POST", path="/login/", status=500)
    acted(found, "case", "m-customer", 5, case="board-normal-search")
    Action.objects.filter(marker="m-customer").update(malicious=False)
    KeptRequests.objects.filter(round=found).update(requests=[
        logged("typed", 2, "/?q=1", ip=NEXT_ORIGIN), logged("c2", 3, "/?sort=b", marker="m-case", status=403),
        logged("c1", 1, "/?sort=a", marker="m-case")])

    kept = records.log_of(found)["requests"]

    by_case = {"kind": "case", "case": "board-sqli-orderby-sqlmap", "marker": "m-case", "ip": ORIGIN, "method": "GET"}
    assert kept == [
        {**by_case, "at": stamp(1), "path": "/?sort=a", "status": 200},
        {"at": stamp(2), "kind": "origin_request", "case": None, "marker": "log:typed", "ip": NEXT_ORIGIN, "method": "GET",
         "path": "/?q=1", "status": 200},
        {**by_case, "at": stamp(3), "path": "/?sort=b", "status": 403},
        {"at": stamp(4), "kind": "request", "case": None, "marker": "m-lost", "ip": ORIGIN, "method": "POST",
         "path": "/login/", "status": 500}]


def test_the_log_counts_the_alerts_of_each_rule_and_source_with_the_first_and_the_last_time(found):
    for n, blocked in enumerate((False, True, True)):
        alert(found, f"w{n}", 10 + n, "942100", blocked=blocked)
        alert(found, f"d{n}", 20 + n, "403", f"403 GET /{n} HTTP/1.1", blocked=True)
    alert(found, "other", 30, "942100", ip=NEXT_ORIGIN)
    alert(found, "ids", 5, "942100", "seen on the wire", engine="ids")

    kept = records.log_of(found)["alerts"]

    assert kept == [
        {"at": stamp(at), "last_at": stamp(last), "engine": engine, "rule": rule, "ip": ip, "signature": signature,
         "count": count, "blocked": blocked}
        for at, last, engine, rule, ip, signature, count, blocked in (
            (5, 5, "ids", "942100", ORIGIN, "seen on the wire", 1, 0), (10, 12, "waf", "942100", ORIGIN, "SQLi", 3, 2),
            (20, 22, "waf", "403", ORIGIN, "", 3, 3), (30, 30, "waf", "942100", NEXT_ORIGIN, "SQLi", 1, 0))]


def test_the_log_dates_each_version_by_when_it_took_effect(found):
    version(found, 1, -1920, source="setup")
    version(found, 1, -1910, engine="ids", source="setup")
    version(found, 2, 54, source="terminal")

    assert records.log_of(found)["versions"] == [
        {"at": stamp(-1920), "engine": "waf", "version": 1, "source": "setup"},
        {"at": stamp(-1910), "engine": "ids", "version": 1, "source": "setup"},
        {"at": stamp(54), "engine": "waf", "version": 2, "source": "terminal"}]


def test_the_log_keeps_each_note_a_bot_wrote_in_order(found):
    said = (("call", "python -m bots.cli attack_send --json '{\"path\":\"/\"}'"), ("text", "**Meanwhile**, look at `sort`."),
            ("error", "API Error: 529 Overloaded"), ("refused", "pace_limited POST /api/rounds/480/attack/requests/"),
            ("error", "API Error: 529 Overloaded"))
    run = BotRun.objects.create(player=found.players.get(), model="claude-sonnet-5-5", status="failed", exit="error")
    BotNote.objects.bulk_create(BotNote(run=run, at=after(n), kind=kind, text=text) for n, (kind, text) in enumerate(said))

    assert records.log_of(found)["notes"] == [{"at": stamp(n), "side": "attack", "kind": kind, "text": text}
                                              for n, (kind, text) in enumerate(said)]


@pytest.mark.parametrize("phase, applied", [("starting", None), ("running", "2026-11-20T08:30:00Z"),
                                            ("ended", "2026-11-20T08:30:00Z")])
def test_the_console_dates_the_starting_rules_from_the_round_s_start_and_not_before_it(as_learner, learner, found, phase,
                                                                                      applied):
    rounds.playing(found, "defence", user=learner)
    version(found, 1, -1920, source="setup")
    found.phase, found.ended = phase, found.ended if phase == "ended" else None
    found.save()

    [listed] = as_learner.get(f"/api/rounds/{found.pk}/defence/waf/versions/").json()

    assert listed["applied_at"] == applied
