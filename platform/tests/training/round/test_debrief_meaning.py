from datetime import datetime, timedelta, timezone

import pytest

from domain.types import DetectionRecord
from telemetry import events as log
from tests import rounds
from training.models import Action, Origin, RuleSet
from training.round import debrief

pytestmark = pytest.mark.django_db

AT = datetime(2026, 12, 4, 7, 50, tzinfo=timezone.utc)
ORIGIN = "5.188.10.10"
W1_HOSTS = ("w1.range.fsl.aps.or.kr",)


@pytest.mark.parametrize(("typed", "tool"), [
    ("bash -c 'for i in 1 2 3 4 5 6; do curl -s -o /dev/null \"https://w1.range.fsl.aps.or.kr/?sort=id\"; sleep 3; done; echo'",
     "curl"),
    ("bash -c 'curl -s https://w1.range.fsl.aps.or.kr/'", "curl"),
    ("timeout 10 curl https://w1.range.fsl.aps.or.kr/", "curl"),
    ("while true; do wget -q -O- https://w1.range.fsl.aps.or.kr/; done", "wget"),
    ("sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=id' --batch", "sqlmap"),
    ("clear; bash -c 'for i in $(seq 1 90); do echo $i $(curl -s -o /dev/null -w \"%{http_code}\" "
     "\"https://w1.range.fsl.aps.or.kr/?sort=title&page=$i\"); sleep 1; done'", "curl"),
    ("echo `wget -qO- https://w1.range.fsl.aps.or.kr/`", "wget"),
    ("curl \"https://w1.range.fsl.aps.or.kr/?q=$(echo x)\"", "curl"),
])
def test_the_tool_cell_names_the_program_that_sent_the_traffic_inside_loops_and_bash_c(typed, tool):
    assert debrief.tool_of(typed, W1_HOSTS) == tool, (
        "review r39 2.5: round 1028's debrief named the tool 'do' for a curl inside a bash -c loop")


@pytest.mark.parametrize(("typed", "tool"), [
    ("sudo -u root sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=id' --batch", "sqlmap"),
    ("sudo --user root curl https://w1.range.fsl.aps.or.kr/", "curl"),
    ("timeout -s KILL 10 curl https://w1.range.fsl.aps.or.kr/", "curl"),
    ("nice -n 5 nmap w1.range.fsl.aps.or.kr", "nmap"),
])
def test_the_tool_cell_skips_the_value_a_wrapper_option_takes(typed, tool):
    assert debrief.tool_of(typed, W1_HOSTS) == tool
    assert debrief.program_of(typed) == tool


@pytest.mark.parametrize(("typed", "program"), [
    ("for i in 1 2 3; do echo $i; done", "echo"),
    ("sudo -u root id", "id"),
])
def test_a_command_s_program_is_not_a_shell_keyword_or_an_option_value(typed, program):
    assert debrief.program_of(typed) == program


def test_the_debrief_shows_no_row_for_a_shell_that_does_not_mark_its_prompt():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    log.append(found.pk, "commands.unmarked", {"since": AT.isoformat(), "session": "s1"}, player_side="attack")

    assert [row for row in debrief.event_rows(found) if row["kind"] == "commands.unmarked"] == [], (
        "review r39 2.6: the learner's debrief carried an internal line about the shell's prompt four times")


def refusal(detection_id, rule, signature, marker="m1"):
    return DetectionRecord(detection_id=detection_id, timestamp=AT, src_ip=ORIGIN, marker=marker, engine="waf",
                           rule=rule, signature=signature, uri="/", blocked=True)


def test_a_refused_request_is_counted_once_by_the_rules_by_deny_or_by_limit_req():
    by_rules = [refusal("r1", "949110", "Inbound Anomaly Score Exceeded", marker="a"),
                refusal("r2", "942100", "SQL Injection", marker="a")]
    by_deny = [refusal("d1", "403", "403 GET / HTTP/1.1", marker="b")]
    by_limit = [refusal("l1", "503", "503 GET / HTTP/1.1", marker="c")]

    assert debrief.refusals_in(by_rules + by_deny + by_limit) == {"blocked": 1, "denied": 1, "limited": 1}, (
        "review r39 2.2: the debrief counted a deny's refusal under the same word as a refusal by the rules")


def test_a_waf_version_row_names_the_attacker_addresses_it_newly_denies():
    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    Origin.objects.create(round=found, origin_id="o1", ip=ORIGIN, label="current")
    Origin.objects.create(round=found, origin_id="o2", ip="181.8.0.10", label="next")
    for version, denied in ((1, ""), (2, f"deny {ORIGIN};\n")):
        RuleSet.objects.create(round=found, engine="waf", version=version, sha=str(version) * 64, source="console",
                               files={"/etc/nginx/defence/http.conf": denied}, applied_at=AT + timedelta(minutes=version))
        log.append(found.pk, "rule.applied", {"engine": "waf", "version": version, "source": "console"},
                   player_side="defence")

    rows = sorted((row for row in debrief.event_rows(found) if row["kind"] == "rule.applied"),
                  key=lambda row: row["version"])

    assert [row.get("denies") for row in rows] == [None, [ORIGIN]], (
        "review r39 2.7: the bot's note on its WAF version said 그 출발지 IP because the row it was given named none")


def test_an_intent_line_may_name_its_own_row_s_address_and_version_and_no_other_number():
    words = frozenset({"waf", "deny", "ip"})
    applied = {"kind": "rule.applied", "lane": "defence", "engine": "waf", "version": 2, "denies": [ORIGIN]}

    kept = debrief.intent_line(f"공격 요청을 보낸 출발지 IP {ORIGIN}을 deny하려고 WAF 버전 2를 적용함", words, applied)
    other_address = debrief.intent_line("출발지 IP 181.8.0.10을 deny하려고 적용함", words, applied)
    other_version = debrief.intent_line("WAF 버전 3을 다시 적용함", words, applied)

    assert kept is not None and ORIGIN in kept, (
        "review r39 2.7: a note naming the address it denied was dropped for its digits, so the bot wrote 그 출발지 IP")
    assert other_address is None and other_version is None


def test_the_starting_rules_have_no_time_while_the_round_prepares_and_one_time_once_it_runs():
    from training.defence import rules, serializers

    found = rounds.opened(rounds.problem(), started=AT, phase="starting")
    RuleSet.objects.create(round=found, engine="waf", version=1, sha="a" * 64, source="setup",
                           applied_at=AT + timedelta(seconds=20))

    [preparing] = serializers.AppliedVersion(rules.versions(found, "waf"), many=True).data
    found.phase, found.started = "running", AT + timedelta(minutes=1)
    found.save(update_fields=["phase", "started"])
    [running] = serializers.AppliedVersion(rules.versions(found, "waf"), many=True).data
    found.phase = "ended"
    found.save(update_fields=["phase"])
    [ended] = serializers.AppliedVersion(rules.versions(found, "waf"), many=True).data

    assert preparing["applied_at"] is None, (
        "review r39 2.4: round 1030 listed WAF 1 at 16:45 while preparing, kept it while running and showed 16:46 "
        "after the end, because the round's start moved after the first read")
    assert running["applied_at"] == ended["applied_at"]


def test_alerts_of_one_command_row_from_one_origin_and_rule_are_one_card_across_waf_versions():
    went_live = AT + timedelta(seconds=3)
    seen = [DetectionRecord(detection_id=f"a{n}", timestamp=AT + timedelta(seconds=n), src_ip=ORIGIN, marker=f"m{n}",
                            engine="waf", rule="942100", signature="SQL Injection", blocked=n >= 3) for n in range(6)]

    rows = debrief.alert_rows(seen, frozenset(), {"waf": [went_live]}, {went_live: True}, {},
                              {one.detection_id: "row1" for one in seen})

    assert [(row["at"], row["count"], row["blocked"], row["for_row"]) for row in rows] == [
        (AT.isoformat(), 6, 3, "row1")], (
        "review r45 D4: round 1046's cards under one command row split 5 and 2 for 181.8.0.10 with no reason shown")


def test_an_intent_line_on_a_version_row_that_says_the_step_was_started_is_dropped():
    row = {"kind": "rule.applied", "engine": "waf", "version": 2}
    words = frozenset({"waf", "deny", "ip"})

    assert debrief.intent_line("5.188.10.10 출발지 IP를 deny하려고 WAF 버전 적용을 시작함", words, row) is None
    assert debrief.intent_line("공격 출발지 IP를 deny하려고 적용함", words, row) == "공격 출발지 IP를 deny하려고 적용함", (
        "review r45 D5: round 1046's WAF row carried 테스트를 시작함, the step before it")


def test_a_case_row_s_alerts_are_one_card_per_origin_and_engine_under_that_row_across_waf_versions(monkeypatch):
    from telemetry import alerts as alert_feed

    found = rounds.opened(rounds.problem(), started=AT - timedelta(minutes=30))
    attacker = rounds.playing(found, "attack", bot_name="b")
    Action.objects.create(round=found, player=attacker, kind="case", case_id="board-sqli-orderby-sqlmap",
                          malicious=True, marker="m-1", correlation="marker", source_ip=ORIGIN, started=AT,
                          ended=AT + timedelta(minutes=3), meta={"tool": "sqlmap"})
    went_live = AT + timedelta(minutes=2)
    RuleSet.objects.create(round=found, engine="waf", version=2, sha="b" * 64, source="console",
                           applied_at=went_live, reloaded=went_live.timestamp())
    monkeypatch.setattr(debrief.lifecycle.attack, "origin_records", lambda round_: ())
    monkeypatch.setattr(alert_feed, "detections", lambda round_: [
        DetectionRecord(detection_id=f"d{n}", timestamp=AT + timedelta(seconds=40 * n), src_ip=ORIGIN, marker="m-1",
                        engine="waf", rule="942100", signature="SQL Injection", uri=f"/?sort={n}")
        for n in range(5)])

    timeline = debrief.compose(found)["timeline"]

    [case] = [row for row in timeline if row["kind"] == "case"]
    assert [(row.get("for_row"), row["count"]) for row in timeline if row["kind"] == "alerts"] == [(case["id"], 5)], (
        "review r47 D3: round 1048's sqlmap row had WAF cards of 6,926 and 254 for 5.188.10.10, split at version 2")


def test_an_attack_intent_line_that_repeats_its_row_s_origin_is_dropped():
    row = {"kind": "case", "lane": "attack", "origin": ORIGIN, "title": "SQL injection"}
    words = frozenset({"ip", "sql"})

    assert debrief.intent_line(f"출발지 IP {ORIGIN}에서 관리자 계정 해시를 노림", words, row) is None, (
        "review r53 W7: the bot's line repeated the origin IP its row shows right above it")
    assert debrief.intent_line("관리자 계정 해시를 노림", words, row) == "관리자 계정 해시를 노림"
