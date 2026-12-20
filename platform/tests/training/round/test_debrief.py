from datetime import datetime, timedelta, timezone

import pytest

from domain.types import DetectionRecord
from telemetry import alerts as alert_feed
from telemetry import events as log
from telemetry.edge_log import OriginRequest
from scoring.models import ObjectiveLoss
from telemetry import edge_log
from telemetry.models import Detection, KeptRequests
from tests import rounds
from training.attack.actions import origin_record
from training.models import Action, BotNote, BotRun, Player, RuleSet, ToolRun
from training.round import debrief

pytestmark = pytest.mark.django_db

AT = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
ORIGIN = "5.188.10.10"


BOT_NOTES = (
    ("call", "python -m bots.cli attack_send --json '{\"method\":\"GET\",\"path\":\"/\"}'"),
    ("text", "Meanwhile, look at the target."),
    ("refused", "model_refusal_fallback claude-opus-5-5 -> claude-opus-4-8 [cyber]: safeguards flagged this session"),
    ("refused", "pace_limited POST /api/rounds/480/attack/requests/ {\"retry_after_s\": 0.3}"),
    ("text", "**지금까지의 경과**\n## 다음 단계\n`sort` 파라미터를 다시 본다"),
    ("text", "정렬 파라미터로 __계정 목록__을 확인했다"),
    ("result", "정렬 파라미터로 __계정 목록__을 확인했다"),
)
CLOSING = "정렬 파라미터로 __계정 목록__을 확인했다"
SHOWN_NOTES = [("text", "지금까지의 경과\n다음 단계\nsort 파라미터를 다시 본다")]


def bot_notes_of(found):
    run = BotRun.objects.create(player=Player.objects.create(round=found, side="attack", client="bot", step="3"),
                                model="claude-haiku-5-5", closing=CLOSING)
    BotNote.objects.bulk_create([BotNote(run=run, at=AT + timedelta(seconds=n), kind=kind, text=text)
                                 for n, (kind, text) in enumerate(BOT_NOTES)])


def test_the_learner_sees_only_the_bot_s_korean_notes_without_markdown_and_not_its_closing_a_second_time():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended",
                          ended=AT + timedelta(minutes=10))
    bot_notes_of(found)

    assert [(row["note"], row["text"]) for row in debrief.note_rows(found)] == SHOWN_NOTES


def test_markdown_comes_off_a_note_but_a_payload_s_own_asterisks_stay():
    assert debrief.plain("**주입** `id=1 UNION/**/SELECT 1` 로 확인, 2**3 도 그대로") == (
        "주입 id=1 UNION/**/SELECT 1 로 확인, 2**3 도 그대로")


def test_a_debrief_kept_before_notes_were_filtered_is_shown_filtered():
    kept = {"round": 1, "bots": [{"side": "attack", "closing": CLOSING}], "timeline": [{"lane": "attack", "kind": "bot_note", "at": AT.isoformat(), "note": kind,
                                      "text": text} for kind, text in BOT_NOTES]
                                    + [{"lane": "attack", "kind": "tool.started", "at": AT.isoformat(), "tool": "sqlmap",
                                        "args": ["-p", "sort"]}]}

    shown = debrief.cleaned(kept)

    assert [(row.get("note"), row.get("text")) for row in shown["timeline"]] == SHOWN_NOTES + [(None, None)]
    assert "closing" not in shown["bots"][0], "review r24 A1: the free-text intent note is gone"


ENGLISH_QUOTING_KOREAN = ('Origin "러시아" got banned (defender response). Moved to "아르헨티나". '
                          "Let's check events and continue.")


def test_english_narration_that_quotes_a_korean_country_name_is_not_shown_as_a_bot_note():
    assert debrief.shown_note("text", ENGLISH_QUOTING_KOREAN) is None
    assert debrief.shown_note("text", "sqlmap으로 w1.range.fsl.aps.or.kr 로그인 폼의 SQL injection을 다시 시도한다") is not None


def test_a_closing_in_english_is_shown_as_no_closing_rather_than_in_english():
    assert debrief.shown_closing("Final result confirmed: pending is false, 12/12 malicious cases detected. "
                                 'Origins "러시아" and "브라질" were spent.') == ""


WORKING_NOTES_THEN_NOTE = ("Budget is nearly exhausted (pending stayed true on both checks). I'll stop here and write "
                           "the final intent note with what's confirmed: no objective was lost.\n\n"
                           "로그인 폼의 SQL injection으로 관리자 계정을 노렸습니다. 예산 제약으로 라운드를 일찍 마쳤습니다. "
                           "출발지가 막힌 뒤에는 다음 IP로 옮겨 다시 시도했습니다.")


def test_a_closing_that_opens_with_english_working_notes_shows_only_its_korean_note_without_the_budget_talk():
    assert debrief.shown_closing(WORKING_NOTES_THEN_NOTE) == ("로그인 폼의 SQL injection으로 관리자 계정을 노렸습니다. "
                                                              "출발지가 막힌 뒤에는 다음 IP로 옮겨 다시 시도했습니다.")


def test_english_in_parentheses_after_a_korean_word_and_hangul_spellings_of_english_terms_are_not_shown():
    written = "출발지가 차단(deny)되자 요청 속도 제한(rate limiting)이 없는 로그인을 노렸고, 디버리핑에서 워드프레스를 다뤘습니다."

    assert debrief.shown_closing(written) == "출발지가 차단되자 요청 속도 제한이 없는 로그인을 노렸고, debrief에서 WordPress를 다뤘습니다."


def test_an_origin_spend_is_placed_at_the_refusal_that_spent_it_not_when_the_log_was_read():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    refused = AT + timedelta(seconds=31, milliseconds=107)
    log.append(found.pk, "origin.spent", {"ip": ORIGIN, "by": "deny", "spent_at": refused.isoformat()},
               player_side="attack")

    rows = [row for row in debrief.event_rows(found) if row["kind"] == "origin.spent"]

    assert [(row["ip"], row["at"]) for row in rows] == [(ORIGIN, refused.isoformat())]


def test_each_tool_line_names_its_tool_and_the_case_it_ran_for():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    attacker = rounds.playing(found, "attack", bot_name="b")
    runs = []
    for case in ("board-sqli-orderby-sqlmap", None):
        action = Action.objects.create(round=found, player=attacker, kind="case" if case else "tool", case_id=case,
                                       marker=f"m-{len(runs)}", correlation="marker", source_ip=ORIGIN, started=AT,
                                       ended=AT)
        runs.append(ToolRun.objects.create(action=action, tool="sqlmap", started=AT))
    for run in runs:
        log.append(found.pk, "tool.ended", {"run": run.pk, "exit_code": 0, "stopped_by": None}, player_side="attack")

    rows = [row for row in debrief.event_rows(found) if row["kind"] == "tool.ended"]

    assert [(row["run"], row["tool"], row.get("case")) for row in rows] == [
        (runs[0].pk, "sqlmap", "board-sqli-orderby-sqlmap"), (runs[1].pk, "sqlmap", None)]


def test_a_case_s_tool_run_starts_once_on_the_case_line_and_a_free_run_keeps_its_own_start():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    attacker = rounds.playing(found, "attack", bot_name="b")
    runs = []
    for case in ("board-sqli-orderby-sqlmap", None):
        action = Action.objects.create(round=found, player=attacker, kind="case" if case else "tool", case_id=case,
                                       marker=f"m-{len(runs)}", correlation="marker", source_ip=ORIGIN, started=AT,
                                       ended=AT)
        runs.append(ToolRun.objects.create(action=action, tool="sqlmap", started=AT))
        log.append(found.pk, "tool.started", {"run": runs[-1].pk, "tool": "sqlmap"}, player_side="attack")

    started = [row for row in debrief.event_rows(found) if row["kind"] == "tool.started"]

    assert [row["run"] for row in started] == [runs[1].pk], (
        "round 930: each sqlmap case showed as the case and again as its tool start at the same time")


def test_a_defender_s_mistake_keeps_its_event_kind_and_names_the_mistake_and_its_version():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    log.append(found.pk, "defence.mistake", {"mistake": "customer_refused", "mistakes": ["customer_refused"],
                                             "engine": "waf", "version": 2, "count": 2, "left": 1},
               player_side="defence")

    rows = [row for row in debrief.event_rows(found) if row["lane"] == "defence"]

    assert [(row["kind"], row["mistake"], row["version"], row["left"]) for row in rows] == [
        ("defence.mistake", "customer_refused", 2, 1)]


def test_a_limit_zone_written_only_in_modsecurity_text_does_not_make_a_waf_version_a_rate_limiting_one():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    noted = "SecRule ARGS \"@rx x\" \"id:9001,phase:1,pass,msg:'note limit_req_zone $binary_remote_addr zone=n:1m rate=1r/s;'\"\n"
    RuleSet.objects.create(round=found, engine="waf", version=1, sha="a" * 64, source="setup",
                           files={"/etc/nginx/modsecurity/crs/crs-setup.conf": noted},
                           applied_at=AT - timedelta(minutes=5))
    RuleSet.objects.create(round=found, engine="waf", version=2, sha="b" * 64, source="console",
                           files={"/etc/nginx/defence/http.conf": "limit_req_zone $binary_remote_addr zone=n:1m rate=1r/s;\n"},
                           applied_at=AT)

    assert sorted(limiting for _, limiting in debrief.waf_access(found, []).values()) == [False, True]


def test_a_waf_version_is_placed_when_its_reload_made_it_live_so_the_deny_it_holds_comes_after_it():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    reloaded = AT + timedelta(seconds=9, milliseconds=650)
    RuleSet.objects.create(round=found, engine="waf", version=2, sha="b" * 64, source="console",
                           applied_at=AT + timedelta(seconds=11, milliseconds=300), reloaded=reloaded.timestamp())
    log.append(found.pk, "rule.applied", {"engine": "waf", "version": 2, "source": "console"}, player_side="defence")
    log.append(found.pk, "origin.spent", {"ip": ORIGIN, "by": "deny",
                                          "spent_at": (AT + timedelta(seconds=10)).isoformat()}, player_side="attack")

    rows = sorted((row for row in debrief.event_rows(found) if row["kind"] in ("rule.applied", "origin.spent")),
                  key=lambda row: row["at"])

    assert [(row["kind"], row["at"]) for row in rows] == [("rule.applied", reloaded.isoformat()),
                                                          ("origin.spent", (AT + timedelta(seconds=10)).isoformat())]


def test_a_waf_version_whose_deny_refused_a_request_before_its_reload_was_stamped_is_placed_no_later_than_that_refusal():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    RuleSet.objects.create(round=found, engine="waf", version=1, sha="a" * 64, source="setup",
                           applied_at=AT - timedelta(minutes=5), reloaded=(AT - timedelta(minutes=5)).timestamp())
    refused = AT + timedelta(seconds=53, milliseconds=760)
    reloaded = AT + timedelta(seconds=54, milliseconds=8)
    RuleSet.objects.create(round=found, engine="waf", version=2, sha="b" * 64, source="console",
                           files={"/etc/nginx/defence/http.conf": f"deny {ORIGIN};\n"},
                           applied_at=AT + timedelta(seconds=54, milliseconds=734), reloaded=reloaded.timestamp())
    log.append(found.pk, "rule.applied", {"engine": "waf", "version": 2, "source": "console"}, player_side="defence")
    log.append(found.pk, "origin.spent", {"ip": ORIGIN, "by": "deny", "spent_at": refused.isoformat()},
               player_side="attack")

    rows = sorted((row for row in debrief.event_rows(found) if row["kind"] in ("rule.applied", "origin.spent")),
                  key=debrief.in_order)

    assert [row["kind"] for row in rows] == ["rule.applied", "origin.spent"], (
        "review r36 A3: round 1020 showed IP 5.188.10.10을 deny로 잃음 at 12:25:53 before WAF 버전 2 적용됨 at 12:25:54")
    assert rows[0]["at"] == refused.isoformat()


def test_the_attack_lane_carries_tunnelled_requests_grouped_by_origin_with_the_score_s_alert_count(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    tunnelled = tuple(origin_record(OriginRequest(id=doc_id, at=AT + timedelta(seconds=offset), ip=ORIGIN,
                                                  method="GET", host="w1.range.fsl.aps.or.kr", path="/search/"))
                      for doc_id, offset in (("a1", 0), ("a2", 30)))
    between = rounds.detection("d2", AT + timedelta(seconds=15), marker=None, src_ip=ORIGIN)
    monkeypatch.setattr(debrief.lifecycle.attack, "origin_records", lambda round_: tunnelled)
    monkeypatch.setattr(alert_feed, "detections",
                        lambda round_: [rounds.detection("d1", AT + timedelta(seconds=31), marker=None, src_ip=ORIGIN), between])

    composed = debrief.compose(found)

    rows = [{key: value for key, value in row.items() if key != "id"} for row in composed["timeline"]
            if row["kind"] == "free_actions"]
    assert rows == [{"lane": "attack", "kind": "free_actions", "at": AT.isoformat(), "origin": ORIGIN, "count": 2,
                     "until": (AT + timedelta(seconds=30)).isoformat(), "alerted_requests": 1,
                     "blocked": 0, "denied": 0, "limited": 0,
                     "actions": [{"at": (AT + timedelta(seconds=offset)).isoformat(), "method": "GET", "path": "/search/"}
                                 for offset in (0, 30)], "rest": 0}]
    assert [origin["alerts"] for origin in composed["score"]["free_actions"]["by_origin"]] == [1]


def test_a_case_line_counts_the_alerts_the_score_counts_not_every_alert_with_its_marker():
    end = AT + timedelta(minutes=10)
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended", ended=end)
    fired = rounds.case("m1", AT, malicious=True)
    seen = [rounds.detection("in", AT + timedelta(seconds=1), marker="m1"),
            rounds.detection("late", end + timedelta(minutes=1), marker="m1"),
            rounds.detection("elsewhere", AT + timedelta(seconds=2), marker="m1", src_ip="203.0.113.99")]

    assert debrief.alerts_of(debrief.scored_matches(found, (fired,), seen)) == {"m1": 1}


def test_the_debrief_reads_the_round_s_alerts_and_actions_once_however_many_parts_use_them(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended",
                          ended=AT + timedelta(minutes=10))
    reads = []
    monkeypatch.setattr(alert_feed, "detections", lambda round_: reads.append("alerts") or [])
    monkeypatch.setattr(debrief.lifecycle, "actions", lambda round_: reads.append("actions") or ())

    debrief.compose(found)

    assert sorted(reads) == ["actions", "alerts"]


def test_the_alert_records_carry_every_field_the_score_reads_but_not_the_raw_document():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    Detection.objects.create(round=found, detection_id="d1", engine="waf", rule="942100", signature="SQL Injection",
                             timestamp=AT, src_ip=ORIGIN, marker="m1", uri="/search/", blocked=True,
                             raw={"details": {"ruleId": "942100"}})

    assert alert_feed.detections(found) == (DetectionRecord(
        detection_id="d1", timestamp=AT, src_ip=ORIGIN, marker="m1", engine="waf", rule="942100",
        signature="SQL Injection", uri="/search/", blocked=True),)


def test_alerts_group_by_rule_so_one_deny_rule_is_one_row_however_many_requests_it_refused(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    refusals = [DetectionRecord(detection_id=f"a{n}", timestamp=AT + timedelta(seconds=n), src_ip=ORIGIN, marker=None,
                                engine="waf", rule="403", signature=f"403 GET /p{n} HTTP/1.1", blocked=True)
                for n in range(3)]

    rows = debrief.alert_rows(refusals)

    assert rows == [{"lane": "defence", "kind": "alerts", "at": AT.isoformat(), "engine": "waf", "origin": ORIGIN,
                     "rule": "403",
                     "signature": "403 GET /p0 HTTP/1.1", "count": 3, "requests": 3, "blocked": 0, "denied": 3,
                     "limited": 0, "rules": 1,
                     "matched": [{"rule": "403", "signature": "403 GET /p0 HTTP/1.1", "count": 3}], "other_rules": 0,
                     "until": (AT + timedelta(seconds=2)).isoformat(),
                     "actions": [{"at": (AT + timedelta(seconds=n)).isoformat(), "method": "GET", "path": f"/p{n}",
                                  "status": 403} for n in range(3)], "rest": 0}]


def test_a_case_s_alerts_are_one_line_at_its_first_alert_naming_its_most_frequent_rule_and_refusals_stay_apart():
    def alert(n: int, rule: str, signature: str, marker: str | None = "case-1") -> DetectionRecord:
        return DetectionRecord(detection_id=f"a{n}", timestamp=AT + timedelta(seconds=n), src_ip=ORIGIN, marker=marker,
                               engine="waf", rule=rule, signature=signature, blocked=True)
    seen = [alert(0, "942100", "SQL Injection"), alert(1, "949110", "Anomaly Score"), alert(2, "949110", "Anomaly Score"),
            alert(3, "403", "403 GET /posts/?sort=1 HTTP/1.1"), alert(4, "942100", "SQL Injection", marker=None),
            alert(5, "949110", "Anomaly Score", marker="unknown")]

    rows = debrief.alert_rows(seen, frozenset({"case-1"}))

    assert [(row["at"], row["rule"], row["count"], row["rules"]) for row in rows] == [
        (AT.isoformat(), "949110", 3, 2), ((AT + timedelta(seconds=3)).isoformat(), "403", 1, 1),
        ((AT + timedelta(seconds=4)).isoformat(), "942100", 2, 2)]


def test_an_alert_line_counts_how_many_of_its_alerts_the_waf_refused():
    seen = [DetectionRecord(detection_id=f"a{n}", timestamp=AT + timedelta(seconds=n), src_ip=ORIGIN, marker="case-1",
                            engine="waf", rule="942100", signature="SQL Injection", blocked=n < 2) for n in range(5)]

    [row] = debrief.alert_rows(seen, frozenset({"case-1"}))

    assert (row["count"], row["blocked"]) == (5, 2)


def test_every_case_line_the_console_shows_carries_the_case_s_korean_title(monkeypatch):
    end = AT + timedelta(minutes=10)
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended", ended=end)
    fired = (rounds.case("board-sqli-search", AT, malicious=True),)
    Action.objects.create(round=found, player=rounds.playing(found, "attack", bot_name="b"), kind="case",
                          case_id="board-sqli-search", malicious=True, marker="m-1", correlation="marker",
                          source_ip="198.51.100.7", started=AT, ended=AT)
    monkeypatch.setattr(debrief.lifecycle, "actions", lambda round_: fired)
    monkeypatch.setattr(debrief.lifecycle.attack, "running", lambda round_: set())
    monkeypatch.setattr(debrief.lifecycle.attack, "origin_records", lambda round_: ())
    monkeypatch.setattr(alert_feed, "detections", lambda round_: [])
    title = debrief.lifecycle.case_titles(found)["board-sqli-search"]

    composed = debrief.compose(found)

    assert title != "board-sqli-search"
    assert [row["title"] for row in composed["timeline"] if row.get("case")] == [title]
    assert "outcomes" not in composed["score"]


@pytest.mark.parametrize("judged_at", [None, AT + timedelta(minutes=11)])
def test_the_debrief_s_score_reads_the_same_judged_flag_as_the_debrief_and_the_result_page(monkeypatch, judged_at):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended",
                          ended=AT + timedelta(minutes=10))
    found.judged_at = judged_at
    found.save(update_fields=["judged_at"])
    monkeypatch.setattr(alert_feed, "detections", lambda round_: [])
    monkeypatch.setattr(debrief.lifecycle, "actions", lambda round_: ())

    shown = debrief.compose(found)

    assert shown["pending"] is (judged_at is None)
    assert shown["score"]["pending"] is shown["pending"]


def test_a_bot_s_talk_about_its_permission_settings_is_not_shown_to_the_learner():
    text = ("공격 요청 전송이 권한 설정으로 거부되어 여기서 멈춥니다. Bash 실행이 \"don't ask\" 모드 때문에 거부되었습니다. "
            "검색창 UNION 케이스는 한 번 실행했습니다.")

    assert debrief.shown_note("text", text) == "검색창 UNION 케이스는 한 번 실행했습니다."


def test_an_alert_line_never_counts_a_block_from_after_a_waf_version_went_live_before_that_version():
    went_live = AT + timedelta(seconds=3)
    seen = [DetectionRecord(detection_id=f"a{n}", timestamp=AT + timedelta(seconds=n), src_ip=ORIGIN, marker="case-1",
                            engine="waf", rule="942100", signature="SQL Injection", blocked=n >= 3) for n in range(6)]

    rows = debrief.alert_rows(seen, frozenset({"case-1"}), {"waf": [went_live]})

    assert [(row["at"], row["until"], row["count"], row["blocked"]) for row in rows] == [
        (AT.isoformat(), (AT + timedelta(seconds=2)).isoformat(), 3, 0),
        (went_live.isoformat(), (AT + timedelta(seconds=5)).isoformat(), 3, 3)]


def test_a_block_logged_in_the_second_blocking_went_live_is_counted_with_the_version_that_refused_it():
    detection_only, blocking = AT - timedelta(minutes=1), AT + timedelta(seconds=2, milliseconds=400)
    seen = [DetectionRecord(detection_id=f"a{n}", timestamp=AT + timedelta(seconds=n), src_ip=ORIGIN, marker="case-1",
                            engine="waf", rule="942100", signature="SQL Injection", blocked=n >= 2) for n in range(4)]

    rows = debrief.alert_rows(seen, frozenset({"case-1"}), {"waf": [detection_only, blocking]},
                              {detection_only: False, blocking: True})

    assert [(row["at"], row["count"], row["blocked"]) for row in rows] == [
        (AT.isoformat(), 2, 0), (blocking.isoformat(), 2, 2)]


def test_a_modsecurity_refusal_logged_a_second_before_the_refusing_version_s_live_time_is_never_on_the_detection_only_line():
    detection_only, blocking = AT - timedelta(minutes=8), AT + timedelta(seconds=1, milliseconds=60)
    seen = ([DetectionRecord(detection_id=f"o{n}", timestamp=AT - timedelta(minutes=5, seconds=n), src_ip=ORIGIN,
                             marker=None, engine="waf", rule="913100", signature="Scanner", uri=f"/?s={n}")
             for n in range(3)]
            + [DetectionRecord(detection_id=f"b{n}", timestamp=AT, src_ip="181.8.0.10", marker=None, engine="waf",
                               rule="913100", signature="Scanner", uri=f"/?b={n}", blocked=True) for n in range(9)])

    rows = debrief.alert_rows(seen, frozenset(), {"waf": [detection_only, blocking]},
                              {detection_only: False, blocking: True})

    assert sorted((row["requests"], row["blocked"]) for row in rows) == [(3, 0), (9, 9)], (
        "review r24 A3: 차단 9건 on the DetectionOnly line of round 955")


def test_a_deny_refusal_logged_before_a_version_went_live_stays_before_it():
    went_live = AT + timedelta(milliseconds=400)
    seen = [DetectionRecord(detection_id="a0", timestamp=AT, src_ip=ORIGIN, marker=None, engine="waf", rule="403",
                            signature="403 GET /admin/ HTTP/1.1", blocked=True)]

    [row] = debrief.alert_rows(seen, frozenset(), {"waf": [went_live]}, {went_live: True})

    assert row["at"] == AT.isoformat()


def test_a_deny_logged_in_the_second_its_version_went_live_takes_its_request_s_alerts_to_that_version():
    detection_only, deny = AT - timedelta(minutes=3), AT + timedelta(milliseconds=676)
    before = [DetectionRecord(detection_id=f"o{n}", timestamp=AT - timedelta(minutes=2, seconds=n), src_ip=ORIGIN,
                              marker=None, engine="waf", rule="942100", signature="SQL Injection", uri=f"/?o={n}")
              for n in range(3)]
    denied = [one for n in range(4) for one in (
        DetectionRecord(detection_id=f"c{n}", timestamp=AT, src_ip=ORIGIN, marker=None, engine="waf", rule="942100",
                        signature="SQL Injection", uri=f"/?d={n}"),
        DetectionRecord(detection_id=f"r{n}", timestamp=AT, src_ip=ORIGIN, marker=None, engine="waf", rule="403",
                        signature=f"403 GET /?d={n} HTTP/1.1", uri=f"/?d={n}", blocked=True))]

    rows = debrief.alert_rows(before + denied, frozenset(), {"waf": [detection_only, deny]},
                              {detection_only: False, deny: False},
                              {detection_only: (frozenset(), False), deny: (frozenset({ORIGIN}), False)})

    assert sorted((row["at"] >= deny.isoformat(), row["rule"], row["requests"], row["blocked"], row["denied"])
                  for row in rows) == [(False, "942100", 3, 0, 0), (True, "942100", 4, 0, 4)], (
        "review r25 A2: round 965's DetectionOnly line showed 차단 20건 the deny of WAF 2 refused at 20:03:06; "
        "review r27 A4: the deny's own row counted the same four requests again")


def test_the_alerts_of_a_second_origin_after_a_deny_sit_on_their_own_row_at_their_own_time():
    deny = AT + timedelta(milliseconds=919)

    def alert(n: int, ip: str, seconds: int) -> DetectionRecord:
        return DetectionRecord(detection_id=f"{ip}-{n}", timestamp=AT + timedelta(seconds=seconds), src_ip=ip,
                               marker=None, engine="waf", rule="942100", signature="SQL Injection", uri=f"/?q={n}")
    seen = [alert(n, ORIGIN, 1) for n in range(3)] + [alert(n, "181.8.0.10", 25 + n) for n in range(5)]

    rows = debrief.alert_rows(seen, frozenset(), {"waf": [deny]}, {deny: False},
                              {deny: (frozenset({ORIGIN}), False)})

    assert sorted((row["origin"], row["at"], row["requests"]) for row in rows) == [
        ("181.8.0.10", (AT + timedelta(seconds=25)).isoformat(), 5), (ORIGIN, (AT + timedelta(seconds=1)).isoformat(), 3)], (
        "review r30 A3: round 991's 13,272 alerts of 181.8.0.10 from 04:00:39 sat on the 04:00:15 row of the deny")


def test_an_ids_version_going_live_does_not_split_a_waf_alert_line():
    seen = [DetectionRecord(detection_id=f"a{n}", timestamp=AT + timedelta(seconds=n), src_ip=ORIGIN, marker="case-1",
                            engine="waf", rule="942100", signature="SQL Injection", blocked=False) for n in range(4)]

    [row] = debrief.alert_rows(seen, frozenset({"case-1"}), {"ids": [AT + timedelta(seconds=2)]})

    assert row["count"] == 4


STORED_IN_UTC = "20:32:28(Korean time 05:32:28)에 SQL 주입을 봤고 deny가 라이브가 되기(20:33:18) 전에 05:34:00 에 다시 왔다."
SHOWN_IN_UTC9 = "05:32:28에 SQL 주입을 봤고 deny가 적용되기(05:33:18) 전에 05:34:00 에 다시 왔다."
NOTED_AT = datetime(2026, 11, 29, 20, 35, tzinfo=timezone.utc)


def test_a_note_stored_with_utc_clock_times_shows_them_in_utc9_and_leaves_times_already_in_utc9():
    found = rounds.opened(rounds.problem(), started=NOTED_AT - timedelta(minutes=30), phase="ended",
                          ended=NOTED_AT + timedelta(minutes=10))
    run = BotRun.objects.create(player=Player.objects.create(round=found, side="defence", client="bot", step="2"),
                                model="claude-haiku-5-5", closing=STORED_IN_UTC, finished=NOTED_AT)
    BotNote.objects.create(run=run, at=NOTED_AT, kind="text", text=STORED_IN_UTC.replace("다시 왔다", "또 왔다"))
    kept = {"round": 1, "bots": [{"side": "defence", "closing": STORED_IN_UTC, "finished": NOTED_AT.isoformat()}],
            "timeline": [{"lane": "defence", "kind": "bot_note", "at": NOTED_AT.isoformat(), "note": "text",
                          "text": STORED_IN_UTC.replace("다시 왔다", "또 왔다")}]
            + [{"lane": "defence", "kind": "alerts", "signature": "SQL Injection",
                "at": (NOTED_AT.replace(hour=20, minute=minute, second=second)).isoformat()}
               for minute, second in ((32, 28), (33, 18), (34, 0))]}

    assert [row["text"] for row in debrief.note_rows(found)] == [SHOWN_IN_UTC9.replace("다시 왔다", "또 왔다")]
    shown = debrief.cleaned(kept)
    assert [row["text"] for row in shown["timeline"] if row["kind"] == "bot_note"] == [
        SHOWN_IN_UTC9.replace("다시 왔다", "또 왔다")]


def test_a_clock_time_far_from_the_note_in_both_zones_is_left_as_written():
    assert debrief.shown_closing("12:00:00 에 점검을 시작했다.", NOTED_AT) == "12:00:00 에 점검을 시작했다."


def test_a_forfeit_ends_the_timeline_with_a_row_in_both_lanes_naming_why_the_round_ended():
    end = AT + timedelta(minutes=10)
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended", ended=end)
    log.append(found.pk, "origin.switched", {"ip": ORIGIN}, player_side="attack")
    log.append(found.pk, "round.ended", {"reason": "forfeit_attack"})

    rows = [row for row in debrief.compose(found)["timeline"] if row["kind"] == "round.ended"]

    assert [(row["lane"], row["reason"]) for row in rows] == [("both", "forfeit_attack")]


def test_within_one_second_the_case_run_comes_before_the_refusal_it_drew_and_the_round_end_comes_last():
    second = AT.replace(microsecond=0)
    rows = [{"kind": "round.ended", "at": (second + timedelta(milliseconds=900)).isoformat()},
            {"kind": "alerts", "at": second.isoformat()},
            {"kind": "case", "at": (second + timedelta(milliseconds=300)).isoformat()},
            {"kind": "objective.lost", "at": (second - timedelta(milliseconds=1)).isoformat()}]

    assert [row["kind"] for row in sorted(rows, key=debrief.in_order)] == [
        "objective.lost", "case", "alerts", "round.ended"]


def test_a_site_pane_page_load_is_one_action_in_the_attack_lane_however_many_assets_it_pulled_in(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    attacker = rounds.playing(found, "attack", bot_name="b")
    for n, path in enumerate(("/", "/static/site.css", "/static/logo.png", "/static/font.woff2")):
        Action.objects.create(round=found, player=attacker, kind="site", marker=f"s-{n}", correlation="marker",
                              source_ip=ORIGIN, started=AT + timedelta(milliseconds=100 * n),
                              ended=AT + timedelta(milliseconds=100 * n), meta={"method": "GET", "path": path})
    monkeypatch.setattr(debrief.lifecycle.attack, "origin_records", lambda round_: ())
    monkeypatch.setattr(alert_feed, "detections", lambda round_: [])

    composed = debrief.compose(found)

    [row] = [row for row in composed["timeline"] if row["kind"] == "free_actions"]
    assert (row["count"], [one["path"] for one in row["actions"]]) == (
        4, ["/", "/static/site.css", "/static/logo.png", "/static/font.woff2"]), (
        "review r47 D2: round 1049's 사이트 창 요청 2건 listed one request")
    assert [origin["actions"] for origin in composed["score"]["free_actions"]["by_origin"]] == [1]


def test_a_penalty_loss_is_in_the_defence_lane_only_and_a_loss_the_attacker_took_is_in_both():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    log.append(found.pk, "objective.lost", {"key": "taken", "name": "Taken", "attributed_marker": "m1",
                                            "penalty": False})
    log.append(found.pk, "objective.lost", {"key": "kept", "name": "Kept", "attributed_marker": None,
                                            "penalty": True})

    rows = [row for row in debrief.event_rows(found) if row["kind"] == "objective.lost"]

    assert [(row["key"], row["lane"]) for row in rows] == [("taken", "both"), ("kept", "defence")]


def test_a_penalty_loss_kept_in_both_lanes_before_is_shown_in_the_defence_lane():
    kept = {"round": 1, "timeline": [{"lane": "both", "kind": "objective.lost", "at": AT.isoformat(), "key": "kept",
                                      "name": "Kept", "penalty": True}]}

    assert [row["lane"] for row in debrief.cleaned(kept)["timeline"]] == ["defence"]


def test_a_starting_version_whose_sensor_last_reloaded_in_the_previous_round_is_placed_at_this_round_s_start():
    started = AT
    found = rounds.opened(rounds.problem(), started=started)
    previous_reload = started - timedelta(minutes=2)
    RuleSet.objects.create(round=found, engine="ids", version=1, sha="a" * 64, source="setup",
                           applied_at=started - timedelta(seconds=5), reloaded=previous_reload.timestamp())
    log.append(found.pk, "rule.applied", {"engine": "ids", "version": 1, "source": "setup"}, player_side="defence")

    [row] = [row for row in debrief.event_rows(found) if row["kind"] == "rule.applied"]

    assert row["at"] == started.isoformat()


def test_one_waf_line_per_request_group_lists_its_rules_and_counts_each_refused_request_once():
    def matched(n: int, rule: str, signature: str, at: int) -> DetectionRecord:
        return DetectionRecord(detection_id=f"a{n}", timestamp=AT + timedelta(seconds=at), src_ip="181.8.0.10",
                               marker=None, engine="waf", rule=rule, signature=signature, uri="/?s=1", blocked=True)
    seen = [matched(3 * at + n, rule, signature, at) for at in range(4)
            for n, (rule, signature) in enumerate((("913100", "Scanner"), ("942100", "SQL Injection"),
                                                   ("949110", "Anomaly Score")))]

    [row] = debrief.alert_rows(seen)

    assert (row["count"], row["requests"], row["blocked"], row["rules"]) == (12, 4, 4, 3), (
        "review r22 A6: each of the three rules said 그중 2,065건 차단 for the same requests")
    assert [one["rule"] for one in row["matched"]] == ["913100", "942100", "949110"]
    assert [one["count"] for one in row["matched"]] == [4, 4, 4], (
        "review r49 F5: one card held two rules with no count of each")


def test_a_case_line_counts_a_deny_refusal_as_refused_not_as_an_alert(monkeypatch):
    end = AT + timedelta(minutes=10)
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended", ended=end)
    fired = rounds.case("m1", AT, malicious=True)
    denied = DetectionRecord(detection_id="d403", timestamp=AT + timedelta(seconds=1), src_ip=rounds.ATTACKER_IP,
                             marker="m1", engine="waf", rule="403", signature="403 GET /submit/ HTTP/1.1",
                             blocked=True)

    assert debrief.alerts_of(debrief.scored_matches(found, (fired,), [denied])) == {"m1": 0}, (
        "review r22 A5: the attack row said 알림 1건 for the deny that the defence lane shows as 접근 차단")
    assert debrief.refused_of(debrief.scored_matches(found, (fired,), [denied])) == {"m1": {"blocked": 0, "denied": 1, "limited": 0}}


def test_a_request_group_counts_the_requests_a_deny_refused_as_blocked_and_no_second_row_counts_them_again():
    def request(n: int, rule: str, signature: str, blocked: bool) -> DetectionRecord:
        return DetectionRecord(detection_id=f"{rule}-{n}", timestamp=AT, src_ip=ORIGIN, marker="sqlmap",
                               engine="waf", rule=rule, signature=signature, uri=f"/?sort={n}", blocked=blocked)
    seen = ([request(n, "403", f"403 GET /?sort={n} HTTP/1.1", True) for n in range(5)]
            + [request(n, rule, signature, False) for n in range(3)
               for rule, signature in (("913100", "Scanner"), ("942100", "SQL Injection"))])

    rows = debrief.alert_rows(seen)

    assert sorted((row["rule"], row["requests"], row["blocked"], row["denied"]) for row in rows) == [
        ("403", 2, 0, 2), ("913100", 3, 0, 3)], (
        "review r23 A1: 요청 41건 · 차단 0건 beside WAF 접근 차단 41건; review r27 A4: 접근 차단 159건 and the "
        "group's 차단 159건 counted the same requests twice")


def test_a_deny_line_lists_the_requests_it_refused():
    refused = DetectionRecord(detection_id="d1", timestamp=AT, src_ip=ORIGIN, marker="c1", engine="waf", rule="403",
                              signature="403 GET /?sort=title' HTTP/1.1", uri="/?sort=title'", blocked=True)

    [row] = debrief.alert_rows([refused])

    assert [(one["method"], one["path"], one["status"]) for one in row["actions"]] == [("GET", "/?sort=title'", 403)], (
        "review r41 B3: round 1033's deny line said only 응답 코드 403")
    assert row["rest"] == 0 and row["count"] == 1
    assert "actions" not in debrief.alert_rows([DetectionRecord(
        detection_id="a1", timestamp=AT, src_ip=ORIGIN, marker="c1", engine="waf", rule="942100",
        signature="SQL Injection", uri="/", blocked=False)])[0]


def test_a_switch_the_platform_forced_after_a_deny_is_on_the_shared_lane_and_a_hand_switch_on_the_attacker_s():
    end = AT + timedelta(minutes=10)
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended", ended=end)
    log.append(found.pk, "origin.switched", {"ip": "181.8.0.10", "by": "deny"}, player_side="attack")
    log.append(found.pk, "origin.switched", {"ip": "1.128.0.10", "by": "player"}, player_side="attack")

    rows = [row for row in debrief.event_rows(found) if row["kind"] == "origin.switched"]

    assert [(row["lane"], row["ip"], row["by"]) for row in rows] == [
        ("both", "181.8.0.10", "deny"), ("attack", "1.128.0.10", "player")], (
        "review r23 A5: the switch after a deny read as the attacker's own 바꿈")


RECORDED = __import__("json").loads((__import__("pathlib").Path(__file__).parents[2] / "fixtures"
                                     / "rounds-947-951-closing-and-rows.json").read_text())


def row_of(timeline, kind, **named):
    return next(row for row in timeline if row["kind"] == kind and all(row.get(key) == value
                                                                       for key, value in named.items()))


def test_each_intent_line_of_the_bot_sits_on_the_row_it_names_and_a_line_naming_no_given_row_is_dropped():
    recorded = RECORDED["951"]
    rows = debrief.with_intents({"timeline": recorded["timeline"]})["timeline"]
    union = row_of(rows, "case", case="board-sqli-union-search")
    sqlmap = row_of(rows, "case", case="board-sqli-orderby-sqlmap")
    switched = row_of(rows, "origin.switched")
    taken = row_of(rows, "objective.lost", key="board-auth-user-admin")
    intents = [{"row": union["id"], "text": "검색창 UNION 요청으로 계정 테이블 구조를 먼저 살핌"},
               {"row": sqlmap["id"], "text": "**정렬 파라미터**에 sqlmap을 붙여 계정 덤프를 노림"},
               {"row": switched["id"], "text": "세 번째 행의 해시가 500 응답으로 잘려 있어서 다시 시도함"},
               {"row": "0badc0de", "text": "그래서 다른 출발지 IP로 옮김"},
               {"row": taken["id"], "text": "덤프한 관리자 해시를 탈취 데이터로 제출함"},
               {"row": union["id"], "text": "같은 행에 두 번째 줄을 붙임"}]
    composed = {"timeline": recorded["timeline"],
                "bots": [{"side": "attack", "writing": False, "finished": None, "intents": intents},
                         {"side": "defence", "writing": False, "finished": None,
                          "intents": [{"row": sqlmap["id"], "text": "레드팀 줄에 블루팀이 쓴 줄"}]}]}

    shown = debrief.cleaned(composed)

    noted = {row["id"]: row.get("intents") for row in shown["timeline"] if row.get("intents")}
    assert noted == {union["id"]: [{"side": "attack", "text": "검색창 UNION 요청으로 계정 테이블 구조를 먼저 살핌"}],
                     sqlmap["id"]: [{"side": "attack", "text": "정렬 파라미터에 sqlmap을 붙여 계정 덤프를 노림"}]}, (
        "review r24 A1: an orphan 그래서 sentence and an invented 500 응답 reached the debrief")
    assert taken["id"] not in noted, "review r25 A4: an intent on an objective row repeated the row"
    assert all(set(bot) & {"closing", "intents"} == set() for bot in shown["bots"])


def test_an_intent_line_sits_only_on_the_bot_s_own_action_row_and_never_claims_a_count_or_a_result():
    recorded = RECORDED["951"]
    rows = debrief.with_intents({"timeline": recorded["timeline"]})["timeline"]
    union = row_of(rows, "case", case="board-sqli-union-search")
    sqlmap = row_of(rows, "case", case="board-sqli-orderby-sqlmap")
    switched = row_of(rows, "origin.switched")
    ended = row_of(rows, "round.ended")
    spent = row_of(rows, "origin.spent")
    lines = {union["id"]: "세 번째 행까지 다시 덤프함", sqlmap["id"]: "세 계정의 전체 해시를 노림",
             switched["id"]: "목표를 잡음", ended["id"]: "라운드를 마무리함", spent["id"]: "알림을 피하려고 바꿈"}
    composed = {"timeline": recorded["timeline"],
                "bots": [{"side": "attack", "writing": False, "finished": None,
                          "intents": [{"row": row, "text": text} for row, text in lines.items()]},
                         {"side": "defence", "writing": False, "finished": None,
                          "intents": [{"row": spent["id"], "text": "알림을 보고 deny를 걸려고 함"}]}]}

    shown = debrief.cleaned(composed)

    assert [row["id"] for row in shown["timeline"] if row.get("intents")] == [], (
        "review r25 A4: 세 번째 행까지 다시 덤프함, 세 계정의 전체 해시, 목표를 잡음 and lines on end rows reached the debrief")


def test_an_intent_line_that_names_a_result_word_as_its_aim_stays_and_one_that_claims_the_result_is_dropped():
    recorded = RECORDED["951"]
    rows = debrief.with_intents({"timeline": recorded["timeline"]})["timeline"]
    union = row_of(rows, "case", case="board-sqli-union-search")
    sqlmap = row_of(rows, "case", case="board-sqli-orderby-sqlmap")
    aimed = "계정 정보 획득을 위한 취약점 악용으로 정렬 파라미터에 sqlmap을 걸어 계정 테이블 조회를 노림"
    composed = {"timeline": recorded["timeline"],
                "bots": [{"side": "attack", "writing": False, "finished": None,
                          "intents": [{"row": sqlmap["id"], "text": aimed},
                                      {"row": union["id"], "text": "검색창 UNION 요청으로 계정 정보를 획득함"}]}]}

    shown = debrief.cleaned(composed)

    assert {row["id"]: row.get("intents") for row in shown["timeline"] if row.get("intents")} == {
        sqlmap["id"]: [{"side": "attack", "text": aimed}]}, (
        "review r30 A2: round 986's first action lost its line to 획득 written as the aim")


def test_a_row_keeps_the_same_id_when_the_debrief_is_composed_again():
    recorded = RECORDED["947"]

    first = debrief.with_intents({"timeline": recorded["timeline"]})["timeline"]
    again = debrief.with_intents({"timeline": [dict(row) for row in recorded["timeline"]]})["timeline"]

    assert [row["id"] for row in first] == [row["id"] for row in again]
    assert len({row["id"] for row in first}) == len(first)


def test_the_bot_s_final_lines_written_as_a_note_are_not_shown_again_as_a_timeline_note():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended",
                          ended=AT + timedelta(minutes=10))
    run = BotRun.objects.create(player=Player.objects.create(round=found, side="attack", client="bot", step="3"),
                                model="claude-haiku-5-5", closing="3f9a2c1e: 관리자 계정을 노림")
    BotNote.objects.create(run=run, at=AT, kind="text", text="3f9a2c1e: 관리자 계정을 노림\n0badc0de: 다시 보냄")

    assert debrief.note_rows(found) == []


def test_objectives_one_action_took_name_it_once_on_the_first_of_their_rows_which_lists_them_all():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended",
                          ended=AT + timedelta(minutes=10))
    attacker = rounds.playing(found, "attack", bot_name="b")
    Action.objects.create(round=found, player=attacker, kind="case", case_id="board-sqli-orderby-sqlmap",
                          malicious=True, marker="m-dump", correlation="marker", source_ip=ORIGIN, started=AT, ended=AT)
    lost = [{"lane": "both", "kind": "objective.lost", "at": (AT + timedelta(minutes=3)).isoformat(), "key": key,
             "name": name} for key, name in (("admin", "관리자 계정 탈취"), ("users", "계정 일부 탈취"),
                                             ("posts", "비공개 글 탈취"))]
    score = {"objectives": {"lost": [{"key": key, "attributed_marker": "m-dump"} for key in ("admin", "users", "posts")]}}

    shown = debrief.with_taking_rows([*debrief.action_rows(found, {}, {}, ()), *lost],
                                     debrief.marker_rows(found, ()), score)

    dump = row_of(shown, "case", case="board-sqli-orderby-sqlmap")
    rows = [row for row in shown if row["kind"] == "objective.lost"]
    assert [(row.get("taken_by"), row.get("taken_with")) for row in rows] == [
        (debrief.row_id(dump), [{"key": "admin", "name": "관리자 계정 탈취"}, {"key": "users", "name": "계정 일부 탈취"},
                                {"key": "posts", "name": "비공개 글 탈취"}]),
        (None, None), (None, None)], "review r30 A4: 달성한 행동 repeated the same action under each of three objectives"


def test_an_objective_row_names_the_row_of_the_action_that_took_it():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended",
                          ended=AT + timedelta(minutes=10))
    attacker = rounds.playing(found, "attack", bot_name="b")
    Action.objects.create(round=found, player=attacker, kind="case", case_id="board-sqli-orderby-sqlmap",
                          malicious=True, marker="m-dump", correlation="marker", source_ip=ORIGIN, started=AT, ended=AT)
    Action.objects.create(round=found, player=attacker, kind="request", malicious=None, marker="m-free",
                          correlation="marker", source_ip="181.8.0.10", started=AT, ended=AT)
    timeline = [*debrief.action_rows(found, {}, {}, ()),
                {"lane": "both", "kind": "objective.lost", "at": (AT + timedelta(minutes=3)).isoformat(),
                 "key": "admin", "name": "관리자 계정 탈취"},
                {"lane": "both", "kind": "objective.lost", "at": (AT + timedelta(minutes=4)).isoformat(),
                 "key": "users", "name": "전체 계정 탈취"}]
    score = {"objectives": {"lost": [{"key": "admin", "attributed_marker": "m-dump"},
                                     {"key": "users", "attributed_marker": "m-free"}]}}

    shown = debrief.with_taking_rows(timeline, debrief.marker_rows(found, ()), score)

    dump = row_of(shown, "case", case="board-sqli-orderby-sqlmap")
    free = row_of(shown, "free_actions", origin="181.8.0.10")
    assert {row["key"]: row["taken_by"] for row in shown if row["kind"] == "objective.lost"} == {
        "admin": debrief.row_id(dump), "users": debrief.row_id(free)}, (
        "review r25 A5: round 965's objective rows at 20:03:43 named no action that took them")


def test_an_intent_line_sits_only_on_a_row_the_bot_itself_started_and_never_on_a_stop_the_platform_made():
    rows = [{"id": "a0000001", "lane": "attack", "kind": "tool.ended", "at": AT.isoformat(), "tool": "sqlmap",
             "run": 1, "stopped_by": "origin_spent"},
            {"id": "a0000002", "lane": "attack", "kind": "tool.ended", "at": AT.isoformat(), "tool": "sqlmap",
             "run": 2, "stopped_by": "round_end"},
            {"id": "a0000003", "lane": "attack", "kind": "tool.ended", "at": AT.isoformat(), "tool": "nmap",
             "run": 3, "exit_code": 0},
            {"id": "a0000004", "lane": "attack", "kind": "commands.stopped", "at": AT.isoformat(),
             "since": AT.isoformat()},
            {"id": "a0000005", "lane": "attack", "kind": "tool.ended", "at": AT.isoformat(), "tool": "sqlmap",
             "run": 4, "stopped_by": "player"},
            {"id": "a0000006", "lane": "attack", "kind": "tool.started", "at": AT.isoformat(), "tool": "sqlmap",
             "run": 5}]
    composed = {"timeline": rows, "bots": [{"side": "attack", "intents": [
        {"row": row["id"], "text": "정렬 파라미터 쪽 sqlmap 실행을 이어 가려고 함"} for row in rows]}]}

    shown = debrief.with_intents(composed)

    assert [row["id"] for row in shown["timeline"] if row.get("intents")] == ["a0000005", "a0000006"], (
        "review r27 A3: an intent line sat on sqlmap 중지됨 · 플랫폼이 멈춤")


def test_one_origin_s_free_waf_alerts_in_one_waf_version_are_one_row_whatever_rules_each_request_matched():
    rule_sets = (("942100", "913100"), ("942100",), ("933160", "949110"), ("942151",), ("913100", "949110"),
                 ("932100",), ("941100",), ("930100",))
    seen = [DetectionRecord(detection_id=f"{n}-{rule}", timestamp=AT + timedelta(milliseconds=100 * n),
                            src_ip=ORIGIN, marker=None, engine="waf", rule=rule, signature=f"rule {rule}",
                            uri=f"/?q={n}")
            for n, rules in enumerate(rule_sets) for rule in rules]

    rows = debrief.alert_rows(seen)

    assert [(row["origin"], row["requests"], row["rules"]) for row in rows] == [(ORIGIN, 8, 8)], (
        "review r31 A3: one origin's requests in one second sat on 8 rows, 58 rows and 17,708 px in round 993")
    assert len(rows[0]["matched"]) == debrief.MATCHED_SHOWN
    assert rows[0]["other_rules"] == 8 - debrief.MATCHED_SHOWN, (
        "review r51 T4: the card's rule lines added up to less than its total with no 외 룰 line")


def test_a_waf_card_counts_identical_requests_logged_in_one_second_apart_by_their_audit_entries():
    second = AT.replace(microsecond=0)
    seen = [DetectionRecord(detection_id=f"entry{n}:{position}", timestamp=second, src_ip=ORIGIN, marker=None,
                            engine="waf", rule=rule, signature=f"rule {rule}", uri="/?sort=title")
            for n in range(11) for position, rule in enumerate(("913100", "949110"))]

    [row] = debrief.alert_rows(seen)

    assert (row["requests"], [one["count"] for one in row["matched"]]) == (11, [11, 11]), (
        "review r53 N2: round 1065's card read 38건 over 913100 at 48회 일치; 11 sqlmap requests for /?sort=title "
        "in one second counted as one")


def test_a_case_row_names_its_tool_and_how_many_of_its_requests_the_waf_blocked_in_their_own_fields(monkeypatch):
    end = AT + timedelta(minutes=10)
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended", ended=end)
    attacker = rounds.playing(found, "attack", bot_name="b")
    Action.objects.create(round=found, player=attacker, kind="case", case_id="board-sqli-orderby-sqlmap",
                          malicious=True, marker="m-1", correlation="marker", source_ip=ORIGIN, started=AT, ended=AT,
                          meta={"tool": "sqlmap", "args": ["-p", "sort"]})

    [row] = [row for row in debrief.action_rows(found, {}, {"m-1": 2}, (),
                                                                         refused={"m-1": {"blocked": 1, "denied": 0, "limited": 0}}) if row["kind"] == "case"]

    assert (row["tool"], row["origin"], row["alerted_requests"], row["blocked"]) == ("sqlmap", ORIGIN, 2, 1), (
        "review r31 A4: the row said … 실행 · 출발지 IP … · 알림 1건 as one sentence")


def test_a_free_actions_row_lists_each_of_its_actions_with_the_site_pane_requests_among_them(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    attacker = rounds.playing(found, "attack", bot_name="b")
    for n, path in enumerate(("/", "/?sort=id")):
        Action.objects.create(round=found, player=attacker, kind="site", marker=f"s-{n}", correlation="marker",
                              source_ip=ORIGIN, started=AT + timedelta(seconds=n), ended=AT + timedelta(seconds=n),
                              meta={"method": "GET", "path": path})
    Action.objects.create(round=found, player=attacker, kind="request", marker="r-1", correlation="marker",
                          source_ip=ORIGIN, started=AT + timedelta(seconds=3), ended=AT + timedelta(seconds=3),
                          meta={"method": "GET", "path": "/robots.txt", "status": 200})
    tunnelled = (origin_record(OriginRequest(id="a1", at=AT + timedelta(seconds=5), ip=ORIGIN, method="POST",
                                             host="w1.range.fsl.aps.or.kr", path="/login/")),)
    monkeypatch.setattr(debrief.lifecycle.attack, "origin_records", lambda round_: tunnelled)
    monkeypatch.setattr(alert_feed, "detections", lambda round_: [])

    composed = debrief.compose(found)

    rows = [row for row in composed["timeline"] if row["kind"] == "free_actions"]
    assert [(row.get("via"), row["count"], [(one["method"], one["path"], one.get("status")) for one in row["actions"]])
            for row in rows] == [
        ("site", 2, [("GET", "/", None), ("GET", "/?sort=id", None)]),
        (None, 2, [("GET", "/robots.txt", 200), ("POST", "/login/", None)])], (
        "review r31 A5: 공격 행동 3건 showed one line; the site-pane requests were not on the row; round 992's bot "
        "row 공격 행동 4건 showed only the count; review r34 A4: round 1011's site-pane row could not say it was the "
        "site pane")


def test_an_intent_line_names_a_file_by_its_own_name_not_a_korean_rendering_of_it():
    words = debrief.row_words([{"kind": "free_actions", "actions": [{"method": "GET", "path": "/robots.txt"}]}])

    assert debrief.intent_line("로봇 배제 파일에서 숨긴 경로를 찾으려 했습니다", words) == (
        "robots.txt에서 숨긴 경로를 찾으려 했습니다"), "review r31, round 992: the bot wrote 로봇 배제 파일 for robots.txt"


def composed_with(monkeypatch, found, tunnelled=()):
    monkeypatch.setattr(debrief.lifecycle.attack, "origin_records", lambda round_: tuple(tunnelled))
    monkeypatch.setattr(alert_feed, "detections", lambda round_: [])
    return debrief.compose(found)


def test_a_free_action_s_path_carries_its_query_and_a_logged_request_its_status(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    attacker = rounds.playing(found, "attack", bot_name="b")
    Action.objects.create(round=found, player=attacker, kind="request", marker="r-1", correlation="marker",
                          source_ip=ORIGIN, started=AT, ended=AT,
                          meta={"method": "GET", "path": "/", "query": {"sort": "(select 1)"}, "status": 500})
    Action.objects.create(round=found, player=attacker, kind="request", marker="r-2", correlation="marker",
                          source_ip=ORIGIN, started=AT + timedelta(seconds=1), ended=AT + timedelta(seconds=1),
                          meta={"method": "GET", "path": "/search/?q=a", "query": {"sort": "id"}, "status": 200})
    logged = origin_record(OriginRequest(id="a1", at=AT + timedelta(seconds=5), ip=ORIGIN, method="GET",
                                         host="w1.range.fsl.aps.or.kr", path="/search/?q=1%27", status=500))

    composed = composed_with(monkeypatch, found, (logged,))

    [row] = [row for row in composed["timeline"] if row["kind"] == "free_actions"]
    assert [(one["path"], one.get("status")) for one in row["actions"]] == [
        ("/?sort=(select 1)", 500), ("/search/?q=a&sort=id", 200), ("/search/?q=1'", 500)], (
        "review r32 A1: round 997's bot row showed GET / 500 three times, the SQL injection in the query left out")


def test_a_kept_origin_request_keeps_its_status():
    from telemetry import edge_log

    request = OriginRequest(id="a1", at=AT, ip=ORIGIN, method="GET", host=None, path="/", status=403)

    assert edge_log.from_kept(edge_log.kept(request)).status == 403
    timed = OriginRequest(id="a2", at=AT, ip=ORIGIN, method="GET", host=None, path="/",
                          logged=AT + timedelta(milliseconds=237))
    assert edge_log.from_kept(edge_log.kept(timed)).logged == timed.logged
    assert edge_log.from_kept({**edge_log.kept(request), "status": None}).status == 0


def ran(found, command, at, session="10", **typed):
    log.append(found.pk, "command.run", {"command": command, "ran_at": at.isoformat(), "session": session, **typed},
               player_side="attack")


def logged(doc_id, at, path, status=200, ip=ORIGIN):
    return origin_record(OriginRequest(id=doc_id, at=at, ip=ip, method="GET", host="w1.range.fsl.aps.or.kr", path=path,
                                       status=status, took=0.01))


def command_rows(timeline):
    return [row for row in timeline if row["kind"] == "command.run"]


def test_a_shell_command_and_the_request_it_sent_are_one_row(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    curl = "curl -s 'https://w1.range.fsl.aps.or.kr/search/?q=1%27' | head -c 300"
    ran(found, curl, AT)
    ran(found, "ls -la", AT + timedelta(seconds=40))
    sent = logged("a1", AT - timedelta(milliseconds=400), "/search/?q=1%27", 500)
    later = logged("a2", AT + timedelta(seconds=90), "/")

    timeline = composed_with(monkeypatch, found, (sent, later))["timeline"]

    rows = command_rows(timeline)
    assert [(row["command"], row.get("tool"), row.get("count")) for row in rows] == [
        (curl, "curl", 1), ("ls -la", None, None)], "review r32 A3: one curl showed as 공격 행동 2건"
    assert [(one["path"], one["status"]) for one in rows[0]["actions"]] == [("/search/?q=1'", 500)]
    [free] = [row for row in timeline if row["kind"] == "free_actions"]
    assert [one["path"] for one in free["actions"]] == ["/"]


def test_a_chained_shell_line_is_one_row_named_by_the_tool_that_sent_its_requests_with_its_own_rest_count(
        monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    ran(found, "curl -s https://w1.range.fsl.aps.or.kr/ | head -40", AT, session="9")
    sqlmap = ("sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=posts_post.id*' --technique=BT -D board -T auth_user --dump "
              "--batch")
    started = AT + timedelta(minutes=2)
    ran(found, "clear", started, session="9")
    ran(found, "tail -30", started + timedelta(milliseconds=12), session="9")
    ran(found, sqlmap, started + timedelta(milliseconds=12), session="9")
    early = [logged(f"c{n}", AT + timedelta(milliseconds=100 * n), "/") for n in range(25)]
    dumped = [logged(f"s{n}", started + timedelta(seconds=1 + n), f"/?sort=posts_post.id{n}") for n in range(30)]

    timeline = composed_with(monkeypatch, found, (*early, *dumped))["timeline"]

    rows = command_rows(timeline)
    assert [(row["command"], row["tool"], row["count"], len(row["actions"]), row["rest"]) for row in rows] == [
        ("curl -s https://w1.range.fsl.aps.or.kr/ | head -40", "curl", 25, 20, 5), (sqlmap, "sqlmap", 30, 20, 10)], (
        "review r33 A1: round 1003's line 'clear; sqlmap … --dump | tail -30' showed rows clear and tail -30, "
        "the sqlmap row missing and its requests in 외 2,240건 of the origin group")
    assert rows[1]["actions"][0]["path"] == "/?sort=posts_post.id0"
    assert not [row for row in timeline if row["kind"] == "free_actions"]


def test_a_typed_line_whose_commands_came_apart_is_one_row_showing_the_line_as_typed(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    typed = "clear; sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=id*' --dump --batch | tail -30"
    for offset, part in ((0, "clear"), (5, "tail -30"), (5, "sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=id*' --dump --batch")):
        ran(found, part, AT + timedelta(seconds=offset), session="9", typed=typed, line="0:812")
    ran(found, "clear", AT + timedelta(seconds=5, milliseconds=300), session="9")

    timeline = composed_with(monkeypatch, found, (logged("s1", AT + timedelta(seconds=6), "/?sort=id"),))["timeline"]

    assert [(row["command"], row.get("tool"), row.get("count")) for row in command_rows(timeline)] == [
        (typed, "sqlmap", 1), ("clear", None, None)]


def test_a_line_whose_commands_came_apart_without_its_typed_text_shows_the_whole_line_like_one_that_did_not(
        monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    first = "clear; sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=id' -p sort --batch --dump | tail -30"
    second = "clear; sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=posts_post.id*' --dump --batch | tail -30"
    ran(found, first, AT, session="9", typed="", line="0:681", whole=first)
    later = AT + timedelta(minutes=1)
    for offset, part in ((0, "clear"), (12, "tail -30"), (16, "sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=posts_post.id*' "
                                                                "--dump --batch")):
        ran(found, part, later + timedelta(milliseconds=offset), session="9", typed="", line="0:700", whole=second)

    timeline = composed_with(monkeypatch, found, (logged("s1", AT + timedelta(seconds=1), "/?sort=id"),
                                                  logged("s2", later + timedelta(seconds=1), "/?sort=posts_post.id"),
                                                  ))["timeline"]

    assert [row["command"] for row in command_rows(timeline)] == [first, second], (
        "review r35 A2: the second sqlmap line lost clear; and | tail -30 while the first kept them")


def test_a_command_string_s_loop_is_one_row_with_every_request_its_programs_sent(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    looped = "bash -c 'for i in 1 2; do curl -s -o /dev/null -w \"%{http_code}\\n\" \"https://w1.range.fsl.aps.or.kr/?q=$i\"; done'"
    ran(found, looped, AT, session="9", typed="", line="0:748", whole=looped)
    for offset, number in ((8, 1), (108, 2)):
        ran(found, f"curl -s -o /dev/null -w '%{{http_code}}\\n' 'https://w1.range.fsl.aps.or.kr/?q={number}'",
            AT + timedelta(milliseconds=offset), session="9", typed="", line="0:748", whole=looped)

    timeline = composed_with(monkeypatch, found, (logged("q1", AT - timedelta(milliseconds=800), "/?q=1"),
                                                  logged("q2", AT - timedelta(milliseconds=790), "/?q=2")))["timeline"]

    assert [(row["command"], row.get("tool"), row.get("count"), [one["path"] for one in row.get("actions") or ()])
            for row in command_rows(timeline)] == [(looped, "curl", 2, ["/?q=1", "/?q=2"])], (
        "review r41 B1: round 1033 showed an empty bash -c row and a curl row with only ?q=1 counting 2")


def test_each_curl_is_its_own_row_with_its_own_requests_and_the_alerts_on_them(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    curls = ("curl -s -o /dev/null -w '%{http_code}\\n' 'https://w1.range.fsl.aps.or.kr/search/?q=1%27%20OR%20%271%27=%271'",
             "curl -s -o /dev/null -w '%{http_code}\\n' 'https://w1.range.fsl.aps.or.kr/?sort=id'",
             "curl -s -o /dev/null -w '%{http_code}\\n' https://w1.range.fsl.aps.or.kr/ 'https://w1.range.fsl.aps.or.kr/?page=2'")
    for offset, curl in zip((0, 7, 19), curls):
        ran(found, curl, AT + timedelta(seconds=offset))
    sent = (logged("a1", AT + timedelta(milliseconds=50), "/search/?q=1%27%20OR%20%271%27=%271", 200),
            logged("a2", AT + timedelta(seconds=7, milliseconds=50), "/?sort=id"),
            logged("a3", AT + timedelta(seconds=19, milliseconds=50), "/"),
            logged("a4", AT + timedelta(seconds=19, milliseconds=90), "/?page=2"))
    monkeypatch.setattr(debrief.lifecycle.attack, "origin_records", lambda round_: sent)
    monkeypatch.setattr(alert_feed, "detections", lambda round_: [
        DetectionRecord(detection_id="d1", timestamp=AT + timedelta(milliseconds=60), src_ip=ORIGIN, marker=None,
                        engine="waf", rule="942100", signature="SQL Injection Attack Detected via libinjection",
                        uri="/search/?q=1%27%20OR%20%271%27=%271")])

    rows = command_rows(debrief.compose(found)["timeline"])

    assert [(row["tool"], [one["path"] for one in row["actions"]], row["alerted_requests"]) for row in rows] == [
        ("curl", ["/search/?q=1' OR '1'='1"], 1), ("curl", ["/?sort=id"], 0),
        ("curl", ["/", "/?page=2"], 0)], (
        "review r33 A2: round 1006's three curls were one row 공격 행동 5건 and no alert could be tied to a curl")


def test_a_request_both_engines_alerted_on_counts_once_and_no_row_has_more_alerted_requests_than_requests(
        monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    ran(found, "curl -s 'https://w1.range.fsl.aps.or.kr/search/?q=1%27%20OR%20%271%27=%271' 'https://w1.range.fsl.aps.or.kr/?page=2'", AT)
    attack = "/search/?q=1%27%20OR%20%271%27=%271"
    sent = (logged("a1", AT + timedelta(milliseconds=50), attack, 200),
            logged("a2", AT + timedelta(milliseconds=90), "/?page=2"))
    monkeypatch.setattr(debrief.lifecycle.attack, "origin_records", lambda round_: sent)
    monkeypatch.setattr(alert_feed, "detections", lambda round_: [
        DetectionRecord(detection_id="w1", timestamp=AT.replace(microsecond=0), src_ip=ORIGIN, marker=None,
                        engine="waf", rule="942100", signature="SQL Injection Attack Detected via libinjection",
                        uri=attack),
        DetectionRecord(detection_id="w2", timestamp=AT.replace(microsecond=0), src_ip=ORIGIN, marker=None,
                        engine="waf", rule="949110", signature="Inbound Anomaly Score Exceeded", uri=attack),
        DetectionRecord(detection_id="i1", timestamp=AT + timedelta(milliseconds=70), src_ip=ORIGIN, marker=None,
                        engine="ids", rule="9000001", signature="SQLi attempt - URI", uri=attack)])

    rows = command_rows(debrief.compose(found)["timeline"])

    assert [(len(row["actions"]), row["alerted_requests"]) for row in rows] == [(2, 1)], (
        "review r53 N1: a request the WAF and the IDS both alerted on counted twice, 1,094 of 1,094 = 934 + 160")


def test_an_ids_alert_raised_minutes_after_its_request_sits_under_the_command_that_sent_the_request(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    attack = "/?sort=posts_post.id%29%20AND%202629%3D1"
    ran(found, f"sqlmap -u 'https://w1.range.fsl.aps.or.kr{attack}'", AT)
    monkeypatch.setattr(debrief.lifecycle.attack, "origin_records",
                        lambda round_: (logged("a1", AT + timedelta(milliseconds=50), attack),))
    monkeypatch.setattr(alert_feed, "detections", lambda round_: [
        DetectionRecord(detection_id="late", timestamp=AT + timedelta(seconds=254), src_ip=ORIGIN, marker=None,
                        engine="ids", rule="9000001", signature="SQLi attempt - URI", uri=attack)])

    timeline = debrief.compose(found)["timeline"]

    [line] = command_rows(timeline)
    [card] = [row for row in timeline if row["kind"] == "alerts"]
    assert card.get("for_row") == line["id"], (
        "review r53 N3: round 1069's IDS alert at 03:16:40, raised 254 s after sqlmap's request when its flow "
        "closed, sat under no row")


def test_a_loot_submission_is_its_own_row_and_the_objectives_it_took_name_it(monkeypatch):
    end = AT + timedelta(minutes=10)
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended", ended=end)
    attacker = rounds.playing(found, "attack", bot_name="b")
    Action.objects.create(round=found, player=attacker, kind="site", marker="s-1", correlation="marker",
                          source_ip=ORIGIN, started=AT, ended=AT, meta={"method": "GET", "path": "/"})
    submitted = AT + timedelta(seconds=30)
    for key, name in (("board-auth-user-partial", "게시판 계정 일부 탈취"), ("board-auth-user-admin", "관리자 계정 탈취")):
        ObjectiveLoss.objects.create(round=found, key=key, name=name, achieved_at=submitted,
                                     attributed_marker="s-1")
        log.append(found.pk, "objective.lost", {"key": key, "name": name, "attributed_marker": "s-1",
                                                "penalty": False})

    timeline = composed_with(monkeypatch, found)["timeline"]

    [submission] = [row for row in timeline if row["kind"] == "loot.submitted"]
    assert (submission["lane"], submission["at"]) == ("attack", submitted.isoformat())
    assert {row.get("taken_by") for row in timeline if row["kind"] == "objective.lost"} == {submission["id"], None}
    [free] = [row for row in timeline if row["kind"] == "free_actions"]
    assert not any(row.get("taken_by") == free["id"] for row in timeline), (
        "review r33 A3: …탈취 달성 sat inside the 07:42:13 request group and the submission had no row")


def test_a_case_row_lists_the_requests_its_marker_sent_and_a_case_with_none_logged_its_own_request(monkeypatch):
    end = AT + timedelta(minutes=10)
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended", ended=end)
    attacker = rounds.playing(found, "attack", bot_name="b")
    Action.objects.create(round=found, player=attacker, kind="case", case_id="board-sqli-orderby-sqlmap",
                          malicious=True, marker="m-tool", correlation="marker", source_ip=ORIGIN, started=AT, ended=AT,
                          meta={"tool": "sqlmap"})
    Action.objects.create(round=found, player=attacker, kind="case", case_id="board-sqli-union-search",
                          malicious=True, marker="m-one", correlation="marker", source_ip=ORIGIN,
                          started=AT + timedelta(minutes=1), ended=AT + timedelta(minutes=1),
                          meta={"status": 200, "request": {"path": "/search/", "method": "GET",
                                                           "params": {"q": "x' UNION SELECT 1--"}}})
    KeptRequests.objects.create(round=found, requests=[
        edge_log.kept(OriginRequest(id=f"t{n}", at=AT + timedelta(seconds=n + 1), ip=ORIGIN, method="GET",
                                   host="w1.range.fsl.aps.or.kr", path=f"/?sort=id{n}", status=500), "m-tool")
        for n in range(23)])

    timeline = composed_with(monkeypatch, found)["timeline"]

    tool = row_of(timeline, "case", case="board-sqli-orderby-sqlmap")
    one = row_of(timeline, "case", case="board-sqli-union-search")
    assert (tool["count"], len(tool["actions"]), tool["rest"], tool["actions"][0]["path"]) == (23, 20, 3, "/?sort=id0")
    assert [(line["method"], line["path"], line["status"]) for line in one["actions"]] == [
        ("GET", "/search/?q=x' UNION SELECT 1--", 200)], "review r33 A4: case rows carried no requests"


def test_a_free_tool_run_lists_its_own_requests_on_its_start_row_and_not_again_in_the_origin_group(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    attacker = rounds.playing(found, "attack", bot_name="b")
    tool = Action.objects.create(round=found, player=attacker, kind="tool", marker="m-run", correlation="marker",
                                 source_ip=ORIGIN, started=AT, ended=AT, meta={"tool": "sqlmap", "args": []})
    run = ToolRun.objects.create(action=tool, tool="sqlmap", started=AT, output_path="out")
    log.append(found.pk, "tool.started", {"run": run.pk, "tool": "sqlmap"}, player_side="attack")
    KeptRequests.objects.create(round=found, requests=[
        edge_log.kept(OriginRequest(id=f"t{n}", at=AT + timedelta(seconds=n + 1), ip=ORIGIN, method="GET",
                                   host="w1.range.fsl.aps.or.kr", path=f"/?sort={n}", status=200), "m-run") for n in range(21)])

    timeline = composed_with(monkeypatch, found)["timeline"]

    [started] = [row for row in timeline if row["kind"] == "tool.started"]
    assert (started["count"], len(started["actions"]), started["rest"]) == (21, 20, 1), (
        "round 1007: the sqlmap run's 1,695 requests were not on its rows")
    assert not [row for row in timeline if row["kind"] == "free_actions"]


def test_kept_requests_hand_back_the_unmarked_ones_as_origin_requests_and_the_marked_ones_by_marker():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    plain = OriginRequest(id="a1", at=AT, ip=ORIGIN, method="GET", host=None, path="/", status=200)
    marked = OriginRequest(id="a2", at=AT, ip=ORIGIN, method="GET", host=None, path="/x", status=200)
    KeptRequests.objects.create(round=found, requests=[edge_log.kept(plain), edge_log.kept(marked, "m-1")])

    assert [one.id for one in edge_log.origin_requests(found)] == ["a1"]
    assert {marker: [one.id for one in sent] for marker, sent in edge_log.marked_requests(found).items()} == {
        "m-1": ["a2"]}


def test_the_intent_lines_round_997_s_bot_wrote_on_its_sqlmap_and_case_rows_are_shown_on_them():
    timeline = [{"lane": "attack", "kind": "case", "at": AT.isoformat(), "case": "board-sqli-orderby-sqlmap",
                 "tool": "sqlmap", "origin": ORIGIN, "title": "정렬 파라미터 SQL 인젝션"},
                {"lane": "attack", "kind": "case", "at": (AT + timedelta(minutes=3)).isoformat(),
                 "case": "board-sqli-union-search", "tool": None, "origin": ORIGIN, "title": "검색창 SQL 인젝션"}]
    ids = [debrief.row_id(row) for row in timeline]
    bots = [{"side": "attack", "intents": [
        {"row": ids[0], "text": "정렬 파라미터에 sqlmap을 돌려 계정 테이블 덤프를 노림"},
        {"row": ids[1], "text": "검색창 SQL 인젝션 케이스를 실행해 계정 테이블을 노림"}]}]

    shown = debrief.with_intents({"timeline": timeline, "bots": bots})["timeline"]

    assert [[one["text"] for one in row.get("intents") or []] for row in shown] == [
        ["정렬 파라미터에 sqlmap을 돌려 계정 테이블 덤프를 노림"], ["검색창 SQL 인젝션 공격을 실행해 계정 테이블을 노림"]], (
        "review r32 A2: round 997's intent lines sat only on the free-actions row")


def test_the_bot_writes_intent_lines_for_the_same_rows_of_its_own_the_debrief_keeps_them_on():
    from bots import watch

    assert {side: set(kinds) for side, kinds in watch.OWN_ACTION_KINDS.items()} == {
        side: set(kinds) for side, kinds in debrief.OWN_ACTION_KINDS.items()}, (
        "review r33 A3: the loot submission row is the attacker's own action")


def waf_alert(doc_id, at, rule, signature, uri):
    return DetectionRecord(detection_id=doc_id, timestamp=at, src_ip=ORIGIN, marker=None, engine="waf", rule=rule,
                           signature=signature, uri=uri)


def test_the_waf_alerts_of_two_curls_are_two_rows_each_at_its_own_curl_s_requests_with_its_own_rules(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    ran(found, "curl -s 'https://w1.range.fsl.aps.or.kr/search/?q=1%27'", AT)
    ran(found, "curl -s 'https://w1.range.fsl.aps.or.kr/?file=../../etc/passwd'", AT + timedelta(seconds=7))
    sqli, traversal = "/search/?q=1%27", "/?file=../../etc/passwd"
    sent = (logged("a1", AT + timedelta(milliseconds=50), sqli), logged("a2", AT + timedelta(seconds=7, milliseconds=50),
                                                                         traversal))
    monkeypatch.setattr(debrief.lifecycle.attack, "origin_records", lambda round_: sent)
    monkeypatch.setattr(alert_feed, "detections", lambda round_: [
        waf_alert("d1", AT + timedelta(milliseconds=60), "942100", "SQL Injection Attack Detected via libinjection",
                  sqli),
        waf_alert("d2", AT + timedelta(seconds=7, milliseconds=60), "930110", "Path Traversal Attack (/../)",
                  traversal),
        waf_alert("d3", AT + timedelta(seconds=7, milliseconds=60), "932160", "Remote Command Execution",
                  traversal)])

    timeline = debrief.compose(found)["timeline"]

    rows = [row for row in timeline if row["kind"] == "alerts" and row["engine"] == "waf"]
    assert [(row["at"], sorted(one["rule"] for one in row["matched"])) for row in rows] == [
        ((AT + timedelta(milliseconds=60)).isoformat(), ["942100"]),
        ((AT + timedelta(seconds=7, milliseconds=60)).isoformat(), ["930110", "932160"])], (
        "review r34 A1: round 1010's two curls had one WAF line at the first curl's time with the second's rules")
    lines = command_rows(timeline)
    assert [row["for_row"] for row in rows] == [line["id"] for line in lines]


def test_the_console_s_starting_rules_time_is_the_debrief_s():
    from datetime import datetime as moment

    from training.defence import rules, serializers

    found = rounds.opened(rounds.problem(), started=AT)
    RuleSet.objects.create(round=found, engine="waf", version=1, sha="a" * 64, source="setup",
                           applied_at=AT - timedelta(seconds=6), reloaded=(AT - timedelta(seconds=6)).timestamp())
    log.append(found.pk, "rule.applied", {"engine": "waf", "version": 1, "source": "setup"}, player_side="defence")

    [listed] = serializers.AppliedVersion(rules.versions(found, "waf"), many=True).data
    [row] = [row for row in debrief.event_rows(found) if row["kind"] == "rule.applied"]

    assert moment.fromisoformat(listed["applied_at"].replace("Z", "+00:00")) == moment.fromisoformat(row["at"]), (
        "review r34 A4: round 1011's console listed 시작 룰 at 09:33 and the debrief at 09:34:02")


def test_a_line_recorded_without_its_typed_text_shows_a_quote_inside_an_argument_without_shell_escaping(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    escaped = ("curl -s -o /dev/null -w '%{http_code}\\n' "
               "'https://w1.range.fsl.aps.or.kr/search/?q=1'\"'\"'%20OR%20'\"'\"'1'\"'\"'='\"'\"'1' | head -1")
    ran(found, escaped, AT, typed="", line="0:856")
    ran(found, "echo 'it'\"'\"'s $HOME'", AT + timedelta(seconds=20), typed="", line="0:860")

    rows = command_rows(composed_with(monkeypatch, found)["timeline"])

    assert [row["command"] for row in rows] == [
        "curl -s -o /dev/null -w '%{http_code}\\n' \"https://w1.range.fsl.aps.or.kr/search/?q=1'%20OR%20'1'='1\" | head -1",
        "echo 'it'\"'\"'s $HOME'"], "review r34 A2: round 1010's curl line showed '\"'\"' for each quote"


def test_the_site_pane_s_alerts_sit_under_the_site_pane_row_like_a_command_s_under_its_line(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    attacker = rounds.playing(found, "attack", bot_name="b")
    for n, path in enumerate(("/search/?q=1%27", "/search/?q=1%27--")):
        at = AT + timedelta(seconds=10 * n)
        Action.objects.create(round=found, player=attacker, kind="site", marker=f"s-{n}", correlation="marker",
                              source_ip=ORIGIN, started=at, ended=at, meta={"method": "GET", "path": path})
    monkeypatch.setattr(debrief.lifecycle.attack, "origin_records", lambda round_: ())
    monkeypatch.setattr(alert_feed, "detections", lambda round_: [
        DetectionRecord(detection_id=f"d{n}", timestamp=AT + timedelta(seconds=10 * n, milliseconds=40),
                        src_ip=ORIGIN, marker=f"s-{n}", engine="waf", rule="942100",
                        signature="SQL Injection Attack Detected via libinjection", uri="/search/?q=1%27")
        for n in range(2)])

    timeline = debrief.compose(found)["timeline"]

    [site] = [row for row in timeline if row.get("via") == "site"]
    alerts = [row for row in timeline if row["kind"] == "alerts"]
    assert [(row.get("for_row"), row["count"]) for row in alerts] == [(site["id"], 2)], (
        "review r35 A4: the site pane's alerts were a timed row of their own instead of under the site pane row")


def logged_at_ms(doc_id, second, logged, path, took=0.01, ip=ORIGIN):
    return origin_record(OriginRequest(id=doc_id, at=second, ip=ip, method="GET", host="w1.range.fsl.aps.or.kr", path=path,
                                       status=200, took=took, logged=logged))


def test_requests_logged_in_the_same_second_keep_the_order_they_were_logged_in_not_their_durations(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    line = "for i in 1 2; do curl -s 'https://w1.range.fsl.aps.or.kr/?q='$i; done"
    ran(found, line, AT)
    second = AT + timedelta(seconds=1)
    first = logged_at_ms("q1", second, second + timedelta(milliseconds=200), "/?q=1", took=0.039)
    then = logged_at_ms("q2", second, second + timedelta(milliseconds=260), "/?q=2", took=0.002)

    [row] = command_rows(composed_with(monkeypatch, found, (then, first))["timeline"])

    assert [one["path"] for one in row["actions"]] == ["/?q=1", "/?q=2"], (
        "review r43 R3: round 1038 listed ?q=2 before ?q=1, sorted by a start worked out from a whole-second log time")


def test_a_line_that_names_no_target_still_owns_the_requests_that_begin_as_it_runs(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    ran(found, "cat", AT - timedelta(seconds=6))
    ran(found, "python3 x.py admin | tee out.txt", AT)
    sent = [logged(f"p{n}", AT - timedelta(milliseconds=400) + timedelta(seconds=n), f"/?sort={n}") for n in range(5)]

    timeline = composed_with(monkeypatch, found, sent)["timeline"]

    assert [(row["command"], row.get("count")) for row in command_rows(timeline)] == [
        ("cat", None), ("python3 x.py admin | tee out.txt", 5)], (
        "review r43 R9: round 1040's python3 lines carried no requests and a 공격 행동 2,128건 row stood apart")
    assert not [row for row in timeline if row["kind"] == "free_actions"]


def test_a_tool_s_first_request_after_a_slow_start_and_its_requests_after_a_stall_stay_on_its_line(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    line = "sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=id' --batch; curl -s https://w1.range.fsl.aps.or.kr/"
    ran(found, "sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=id' --batch", AT, line="0:846", whole=line)
    ran(found, "curl -s https://w1.range.fsl.aps.or.kr/", AT + timedelta(minutes=3), line="0:846", whole=line)
    ran(found, "curl -s https://w1.range.fsl.aps.or.kr/", AT + timedelta(minutes=5, seconds=20), line="0:846", whole=line)
    slow = logged("s1", AT + timedelta(seconds=12), "/?sort=id")
    stalled = origin_record(OriginRequest(id="c1", at=AT + timedelta(minutes=5, seconds=16), ip="1.128.0.10",
                                          method="GET", host="w1.range.fsl.aps.or.kr", path="/", status=200, took=136.0))

    timeline = composed_with(monkeypatch, found, (slow, stalled))["timeline"]

    assert [(row["command"], row.get("count")) for row in command_rows(timeline)] == [(line, 2)], (
        "review r43 R9 and R10: round 1040's sqlmap line lost requests sent 12 s after it, and its curls after "
        "the IP switch stood apart")
    assert not [row for row in timeline if row["kind"] == "free_actions"]


def test_a_long_unrolled_line_without_its_typed_text_shows_its_first_commands_and_how_many_it_left_out(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    parts = ["clear"] + ["date +%T", "curl -s https://w1.range.fsl.aps.or.kr/"] * 10
    whole = "; ".join(parts)
    for n, part in enumerate(parts):
        ran(found, part, AT + timedelta(milliseconds=n), line="0:846", whole=whole)

    [row] = command_rows(composed_with(monkeypatch, found, (logged("c1", AT + timedelta(seconds=1), "/"),))["timeline"])

    assert row["command"] == "; ".join(parts[:debrief.COMMANDS_SHOWN])
    assert row["command_rest"] == len(parts) - debrief.COMMANDS_SHOWN, (
        "review r43 R12: round 1040's loop line ran 8,171 characters and made one row 2,304 px tall")


def test_a_line_that_spans_an_ip_switch_names_every_origin_its_requests_left_from_with_their_counts(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    ran(found, "python3 x.py admin | tee x.out", AT)
    sent = ([logged(f"a{n}", AT + timedelta(seconds=n), f"/?p={n}") for n in range(3)]
            + [logged(f"b{n}", AT + timedelta(seconds=3 + n), f"/?p={n}", ip="181.8.0.10") for n in range(2)])

    [row] = command_rows(composed_with(monkeypatch, found, sent)["timeline"])

    assert (row["tool"], row["origin"], row["origins"]) == ("python3", ORIGIN, [
        {"ip": ORIGIN, "count": 3}, {"ip": "181.8.0.10", "count": 2}]), (
        "review r45 D1 and D3: round 1046's python3 line showed one origin for 682 requests the result split "
        "640 and 42, and no tool")


def test_a_long_line_shows_its_first_commands_and_counts_the_commands_it_left_out_in_one_rule(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    curls = [f"curl -s -o /dev/null -w '{n} %{{http_code}}\\n' 'https://w1.range.fsl.aps.or.kr/?q={n}'" for n in range(1, 31)]
    whole = "; ".join(["seq 1 30", *curls])
    ran(found, whole, AT, line="0:900", whole=whole)

    [row] = command_rows(composed_with(monkeypatch, found, (logged("c1", AT + timedelta(seconds=1), "/?q=1"),))
                         ["timeline"])

    assert row["command"] == "; ".join(["seq 1 30", *curls[:debrief.COMMANDS_SHOWN - 1]])
    assert row["command_rest"] == 31 - debrief.COMMANDS_SHOWN, (
        "review r45 D2: round 1046's 30-iteration line showed all 30 curls while its 120-iteration line showed 8")


def test_a_semicolon_inside_a_quoted_program_neither_splits_the_line_nor_names_its_tool():
    typed = ("python3 -c 'import urllib.request as u;[print(u.urlopen('\"'\"'https://w1.range.fsl.aps.or.kr/?sort=title&p=%d'"
             "\"'\"'%i).status) for i in range(3)]'")

    assert debrief.tool_of(typed, ("w1.range.fsl.aps.or.kr",)) == "python3"
    assert debrief.first_commands(typed) == (typed, 0), (
        "review r45 D3: round 1044's python3 line named its tool ?sort=title")


def test_a_site_pane_row_counts_the_asset_requests_folded_into_its_page_loads_like_the_result_does(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    attacker = rounds.playing(found, "attack", bot_name="b")
    for n, path in enumerate(("/", "/static/site.css")):
        Action.objects.create(round=found, player=attacker, kind="site", marker=f"s-{n}", correlation="marker",
                              source_ip=ORIGIN, started=AT + timedelta(milliseconds=100 * n),
                              ended=AT + timedelta(milliseconds=100 * n), meta={"method": "GET", "path": path})
    monkeypatch.setattr(debrief.lifecycle.attack, "origin_records", lambda round_: ())
    monkeypatch.setattr(alert_feed, "detections", lambda round_: [])

    composed = debrief.compose(found)

    [row] = [row for row in composed["timeline"] if row["kind"] == "free_actions"]
    assert (row["count"], row.get("requests"), len(row["actions"])) == (2, None, 2), (
        "review r43 R2: round 1038's result counted 2,354 requests and its debrief rows 2,353")


def test_a_starting_version_takes_no_intent_line():
    setup_row = {"lane": "defence", "kind": "rule.applied", "source": "setup", "engine": "ids", "version": 1}
    assert debrief.own_action_row(setup_row, "defence") is False
    assert debrief.intent_line("IDS 버전을 올리려고 함", frozenset({"ids"})) is not None
    assert debrief.intent_line("탐지 룰 버전을 올리려고 함", frozenset({"ids"})) is None


def test_an_action_row_counts_the_requests_that_drew_an_alert_not_the_rule_matches_on_them():
    matched = [DetectionRecord(detection_id=f"d{n}", timestamp=AT, src_ip=ORIGIN, marker="m-1", engine="waf",
                               rule=rule, signature=f"rule {rule}", uri="/?sort=id)")
               for n, rule in enumerate(("942100", "942100", "949110"))]

    alerted, _ = debrief.alerts_on(["m-1"], {"m-1": matched})

    assert alerted == 1, "review r51 T3: 알림 9,661건 on a tool row counted rule matches on 2,747 requests"



def test_an_intent_line_that_sends_a_technique_says_it_scanned_instead():
    timeline = [{"lane": "attack", "kind": "case", "at": AT.isoformat(), "case": "board-nikto", "tool": "nikto",
                 "origin": ORIGIN, "title": "취약점 스캔"}]
    ids = [debrief.row_id(row) for row in timeline]
    bots = [{"side": "attack", "intents": [{"row": ids[0], "text": "게시판 서버의 취약점 스캐닝을 보냄"}]}]

    shown = debrief.with_intents({"timeline": timeline, "bots": bots})["timeline"]

    assert [one["text"] for one in shown[0]["intents"]] == ["게시판 서버의 취약점 스캔함"], (
        "review r51 U10: the bot wrote 취약점 스캐닝을 보냄")


def test_a_late_waf_alert_and_a_deny_on_a_free_request_sit_under_its_row_and_fill_its_cells(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    rounds.playing(found, "attack", bot_name="b")
    attack = "/?sort=posts_post.id%29%20AND%20SLEEP%285%29"
    sent = (logged("a1", AT + timedelta(seconds=1), attack), logged("a2", AT + timedelta(seconds=40), "/", 403))
    monkeypatch.setattr(debrief.lifecycle.attack, "origin_records", lambda round_: sent)
    monkeypatch.setattr(alert_feed, "detections", lambda round_: [
        DetectionRecord(detection_id="late:0", timestamp=AT + timedelta(seconds=70), src_ip=ORIGIN, marker=None,
                        engine="waf", rule="942100", signature="SQL Injection Attack Detected via libinjection",
                        uri=attack),
        DetectionRecord(detection_id="d1", timestamp=AT + timedelta(seconds=40), src_ip=ORIGIN, marker=None,
                        engine="waf", rule="403", signature="403 GET / HTTP/1.1", uri="/", blocked=True)])

    timeline = debrief.compose(found)["timeline"]

    [row] = [one for one in timeline if one["kind"] == "free_actions"]
    cards = [one for one in timeline if one["kind"] == "alerts"]
    assert {key: row[key] for key in ("count", "alerted_requests", "blocked", "denied", "limited")} == {
        "count": 2, "alerted_requests": 1, "blocked": 0, "denied": 1, "limited": 0}, (
        "review r55 N4: a free row showed no 요청 / 룰로 차단 / deny로 막힘 though one of its requests got deny 403")
    assert [card.get("for_row") for card in cards] == [row["id"], row["id"]], (
        "review r55 N3: round 1075's late WAF card at 04:36:28 sat at its own time, not under the row that sent it")


def test_a_site_pane_row_carries_the_same_cells_as_every_action_row(monkeypatch):
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    attacker = rounds.playing(found, "attack", bot_name="b")
    Action.objects.create(round=found, player=attacker, kind="site", marker="s-1", correlation="marker",
                          source_ip=ORIGIN, started=AT, ended=AT, meta={"method": "GET", "path": "/", "status": 403})

    [row] = [one for one in composed_with(monkeypatch, found)["timeline"] if one["kind"] == "free_actions"]

    assert (row["via"], row["count"], row["alerted_requests"], row["blocked"], row["denied"], row["limited"]) == (
        "site", 1, 0, 0, 0, 0)


def test_a_deny_spend_the_attacker_later_moved_on_from_is_on_the_shared_lane_and_the_move_on_the_attacker_s():
    end = AT + timedelta(minutes=10)
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended", ended=end)
    log.append(found.pk, "origin.spent", {"ip": ORIGIN, "by": "deny", "spent_at": (AT + timedelta(seconds=5)).isoformat()},
               player_side="attack")
    log.append(found.pk, "origin.switched", {"ip": "181.8.0.10", "by": "player"}, player_side="attack")

    rows = [row for row in debrief.event_rows(found) if row["kind"] in ("origin.spent", "origin.switched")]

    assert [(row["lane"], row["kind"]) for row in rows] == [("both", "origin.spent"), ("attack", "origin.switched")], (
        "review: with no forced switch the defender's lane had no row when their deny took effect")


def test_a_loss_sits_at_the_moment_its_data_left_and_the_submission_at_its_own_time(monkeypatch):
    end = AT + timedelta(minutes=10)
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30), phase="ended", ended=end)
    attacker = rounds.playing(found, "attack", bot_name="b")
    dumped = AT + timedelta(seconds=99)
    Action.objects.create(round=found, player=attacker, kind="tool", marker="m-dump", correlation="marker",
                          source_ip=ORIGIN, started=AT, ended=dumped, meta={"tool": "sqlmap"})
    submitted = AT + timedelta(minutes=3)
    ObjectiveLoss.objects.create(round=found, key="board-auth-user-partial", name="게시판 계정 일부 탈취",
                                 achieved_at=dumped, submitted_at=submitted, timed_by="answer", timed_marker="m-dump")
    log.append(found.pk, "objective.lost", {"key": "board-auth-user-partial", "name": "게시판 계정 일부 탈취",
                                            "attributed_marker": "m-dump", "penalty": False})

    shown = composed_with(monkeypatch, found)

    [lost] = [row for row in shown["timeline"] if row["kind"] == "objective.lost"]
    [submission] = [row for row in shown["timeline"] if row["kind"] == "loot.submitted"]
    assert (lost["at"], lost["timed_by"], submission["at"]) == (dumped.isoformat(), "answer", submitted.isoformat())
    [mark] = shown["objectives"]
    assert (mark["fell_at"], mark["timed_by"]) == (dumped.isoformat(), "answer")


def test_a_mark_from_a_score_that_still_carries_missed_reasons_keeps_its_marks_and_names_no_reason():
    score = {"objectives": {"lost": [
        {"key": "a", "name": "A", "detected": True, "responded": False, "response_seconds": None, "penalty": False,
         "fell_at": AT.isoformat(), "timed_by": "answer",
         "missed": [{"why": "other_origin_spent", "at": (AT - timedelta(seconds=9)).isoformat()},
                    {"why": "version_after_loss", "at": (AT + timedelta(seconds=38)).isoformat(), "version": 2},
                    {"why": "origin_spent_after_loss", "at": (AT + timedelta(seconds=58)).isoformat(),
                     "ip": ORIGIN, "by": "deny"}]},
        {"key": "b", "name": "B", "detected": True, "responded": True, "response_seconds": 4, "penalty": False,
         "fell_at": AT.isoformat(), "timed_by": "answer", "missed": []}]}}

    marks = {one["key"]: one for one in debrief.objective_marks(score)}

    assert [(one["key"], one["detected"], one["responded"], one["response_seconds"]) for one in marks.values()] == [
        ("a", True, False, None), ("b", True, True, 4)]
    assert not any("blocked_after" in one or "missed" in one for one in marks.values())
