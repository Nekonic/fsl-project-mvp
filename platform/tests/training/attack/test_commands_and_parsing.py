import json
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from pathlib import Path

import pytest
from django.utils import timezone

from telemetry import events as log
from telemetry.events import Viewer
from telemetry.models import AccessCursor, Event
from training.attack import actions as service
from training.attack import tools

pytestmark = pytest.mark.django_db


def shipped_exec(at, serial, pid, ppid, exe, argv, key="commands"):
    stamp = f"{at.timestamp():.3f}:{round(at.timestamp() * 1000) * 100000 + serial}"
    arguments = " ".join(f'a{index}="{argument}"' for index, argument in enumerate(argv))
    return [f'type=SYSCALL msg=audit({stamp}): syscall=59 success=yes ppid={ppid} pid={pid} auid=1000 ses=4 '
            f'exe="{exe}" key="{key}"', f"type=EXECVE msg=audit({stamp}): argc={len(argv)} {arguments}"]


def beats(start, seconds):
    return [line for at in seconds for line in shipped_exec(start + timedelta(seconds=at), 9000 + at, 7000 + at, 1,
                                                            "/usr/local/libexec/command-heartbeat",
                                                            ["/usr/local/libexec/command-heartbeat"], key="heartbeat")]


@pytest.fixture
def shipped(attacker, monkeypatch):
    found = attacker.round
    found.started = (timezone.now() - timedelta(minutes=10)).replace(microsecond=0)
    found.save(update_fields=["started"])
    held = []
    monkeypatch.setattr(service.command_log, "records", lambda slot, since, until: list(held))
    return found, held


def test_commands_shipped_in_the_round_become_command_events_once_at_the_time_they_ran(shipped):
    found, held = shipped
    start = found.started
    held += [*shipped_exec(start - timedelta(minutes=6), 0, 5, 1, "/usr/bin/dash",
                           ["/bin/sh", "/usr/local/libexec/command-mark", "typed", "1"], key="mark"),
             *shipped_exec(start - timedelta(minutes=5), 1, 10, 1, "/usr/bin/ls", ["ls", "before"]),
             *shipped_exec(start + timedelta(seconds=2), 2, 11, 1, "/usr/bin/curl", ["curl", "https://w1.range.fsl.aps.or.kr/"]),
             *shipped_exec(start + timedelta(seconds=4), 3, 12, 1, "/usr/bin/sqlmap", ["sqlmap", "-u", "x"]),
             *beats(start, range(0, 600, 30))]

    first, again = service.read_commands(found), service.read_commands(found)

    run = [event["body"] for event in log.after(found.pk, 0, Viewer(staff=True)).events
           if event["kind"] == "command.run"]
    assert (first, again) == (2, 0)
    assert [(body["command"], body["session"]) for body in run] == [("curl https://w1.range.fsl.aps.or.kr/", "4"),
                                                                    ("sqlmap -u x", "4")]
    assert run[0]["ran_at"] == (start + timedelta(seconds=2)).isoformat()
    assert [event for event in log.after(found.pk, 0, Viewer(staff=True)).events
            if event["kind"] == "commands.stopped"] == []


def test_a_command_stamped_at_the_last_read_s_cursor_is_written_once(shipped, monkeypatch):
    found, held = shipped
    start = found.started
    ran = start + timedelta(seconds=30)
    held += [*shipped_exec(start - timedelta(minutes=6), 0, 5, 1, "/usr/bin/dash",
                           ["/bin/sh", "/usr/local/libexec/command-mark", "typed", "1"], key="mark"),
             *shipped_exec(ran, 1, 11, 1, "/usr/bin/curl", ["curl", "https://w1.range.fsl.aps.or.kr/"]),
             *beats(start, range(0, 600, 30))]
    clock = [ran + service.command_log.SETTLE]
    monkeypatch.setattr(service.timezone, "now", lambda: clock[0])

    first = service.read_commands(found)
    clock[0] = ran + service.command_log.SETTLE + timedelta(seconds=30)
    again = service.read_commands(found)

    assert (first, again) == (1, 0), "the read after the cursor wrote the command stamped at the cursor again"
    assert [event["body"]["command"] for event in log.after(found.pk, 0, Viewer(staff=True)).events
            if event["kind"] == "command.run"] == ["curl https://w1.range.fsl.aps.or.kr/"]


def test_a_silent_record_shows_as_stopped_with_its_time_once_and_an_unended_one_only_after_the_round(shipped):
    found, held = shipped
    start = found.started
    held += beats(start, [*range(0, 120, 30), *range(300, 420, 30)])

    service.read_commands(found)
    service.read_commands(found)
    stopped = [event["body"] for event in log.after(found.pk, 0, Viewer(staff=True)).events
               if event["kind"] == "commands.stopped"]
    assert stopped == [{"since": (start + timedelta(seconds=90)).isoformat(),
                        "until": (start + timedelta(seconds=300)).isoformat()}]

    found.ended = timezone.now() - timedelta(minutes=1)
    found.save(update_fields=["ended"])
    service.read_commands(found)
    stopped = [event["body"] for event in log.after(found.pk, 0, Viewer(staff=True)).events
               if event["kind"] == "commands.stopped"]
    assert stopped[1:] == [{"since": (start + timedelta(seconds=390)).isoformat(), "until": None}]


def test_a_session_that_never_marked_its_prompt_is_told_once_from_its_first_command_in_the_round(shipped):
    found, held = shipped
    start = found.started
    held += [*shipped_exec(start - timedelta(minutes=2), 1, 20, 19, "/usr/bin/bash", ["bash", "-c", "id"]),
             *shipped_exec(start + timedelta(seconds=3), 2, 21, 19, "/usr/bin/bash", ["bash", "-c", "nmap x"]),
             *shipped_exec(start + timedelta(seconds=3), 3, 21, 19, "/usr/bin/nmap", ["nmap", "x"]),
             *beats(start, range(0, 600, 30))]

    service.read_commands(found)
    service.read_commands(found)

    events = log.after(found.pk, 0, Viewer(staff=True)).events
    assert [event["body"]["command"] for event in events if event["kind"] == "command.run"] == ["bash -c 'nmap x'",
                                                                                                "nmap x"]
    assert [event["body"] for event in events if event["kind"] == "commands.unmarked"] == [
        {"since": start.isoformat(), "session": "4"}]


ROUND_792 = Path(__file__).parents[2] / "fixtures" / "round-792-kali-audit.jsonl"
ROUND_792_ROWS = [
    ("02:49:53.604000", "9", "curl -s -o /dev/null -w 'board %{http_code}\\n' https://w1.range.fsl.aps.or.kr/"),
    ("02:49:55.224000", "9", "sudo -i"),
    ("02:49:56.780000", "9", "id -u"),
    ("02:50:03.152000", "9", "id -u"),
    ("02:50:04.928000", "9", "bash -c 'id -u'"),
    ("02:50:04.932000", "9", "id -u"),
    ("02:50:12.052000", "9", "uname -m"),
    ("02:50:13.724000", "9", "hostname"),
    ("02:50:19.704000", "10", "bash -c 'id -u'"),
    ("02:50:19.716000", "10", "id -u"),
]


def round_792_rows(found):
    events = log.after(found.pk, 0, Viewer(staff=True)).events
    return ([(event["body"]["ran_at"][11:26], event["body"]["session"], event["body"]["command"])
             for event in events if event["kind"] == "command.run"],
            [event["body"] for event in events if event["kind"] == "commands.unmarked"])


def test_round_792_read_split_at_any_record_gives_the_rows_of_one_read_after_the_round(attacker, monkeypatch):
    found = attacker.round
    found.started = datetime(2026, 12, 1, 2, 49, 16, 920373, tzinfo=dt_timezone.utc)
    found.ended = datetime(2026, 12, 1, 2, 50, 31, 783013, tzinfo=dt_timezone.utc)
    found.save(update_fields=["started", "ended"])
    shipped = [(datetime.fromisoformat(line["received"].replace("Z", "+00:00")), line["record"])
               for line in map(json.loads, ROUND_792.read_text().splitlines())]
    clock = [found.ended]
    monkeypatch.setattr(service.timezone, "now", lambda: clock[0])
    monkeypatch.setattr(service.command_log, "records", lambda slot, since, until: [
        record for received, record in shipped if since - service.command_log.LOOKBACK <= received < until])
    after_round = found.ended + service.command_log.SETTLE + timedelta(seconds=1)

    def read_at(*moments):
        Event.objects.filter(round_id=found.pk).delete()
        AccessCursor.objects.filter(allocation=found.allocation).delete()
        for moment in moments:
            clock[0] = moment
            service.read_commands(found)
        return round_792_rows(found)

    whole = read_at(after_round)
    assert whole == (ROUND_792_ROWS, [{"since": "2026-12-01T02:50:19.704000+00:00", "session": "10"}])
    splits = sorted({received for received, _ in shipped if found.started < received <= after_round})
    assert [moment for moment in splits if read_at(moment, after_round) != whole] == []


ROUND_936 = Path(__file__).parents[2] / "fixtures" / "round-936-kali-audit.jsonl"
ROUND_936_PIPELINE = ("sqlmap -u 'https://w1.range.fsl.aps.or.kr/?sort=posts_post.id*' --technique=BT --level=5 --risk=3 "
                      "--dbms=mysql -D board -T auth_user -C username,password --dump --batch --answers=crack=N "
                      "--flush-session | grep --color=auto -vE 'INFO\\] (testing|checking)' | tail -30")


def test_round_936_a_pipeline_read_while_it_still_runs_is_one_line(attacker, monkeypatch):
    found = attacker.round
    found.started = datetime(2026, 12, 3, 2, 46, 42, 644474, tzinfo=dt_timezone.utc)
    found.ended = datetime(2026, 12, 3, 2, 57, 0, 281208, tzinfo=dt_timezone.utc)
    found.save(update_fields=["started", "ended"])
    shipped = [(datetime.fromisoformat(line["received"].replace("Z", "+00:00")), line["record"])
               for line in map(json.loads, ROUND_936.read_text().splitlines())]
    clock = [datetime(2026, 12, 3, 2, 47, 34, 200000, tzinfo=dt_timezone.utc)]
    monkeypatch.setattr(service.timezone, "now", lambda: clock[0])
    monkeypatch.setattr(service.command_log, "records", lambda slot, since, until: [
        record for received, record in shipped if since - service.command_log.LOOKBACK <= received < until])

    service.read_commands(found)
    clock[0] = found.ended + service.command_log.SETTLE + timedelta(seconds=1)
    service.read_commands(found)

    rows, _ = round_792_rows(found)
    assert [command for _, _, command in rows] == [ROUND_936_PIPELINE,
                                                   "clear; cat /home/kali/.local/share/sqlmap/output/w1.range.fsl.aps.or.kr/dump/"
                                                   "board/auth_user.csv"], "review r20: one typed line showed as three"


def test_the_answer_parser_splits_status_headers_and_body():
    parsed = tools.answered(b"HTTP/1.1 302 Found\r\nLocation: /next/\r\nX-Empty:\r\n\r\nline one\r\n\r\nline two"
                            b"\ncr.status=302\n")

    assert parsed.status == 302
    assert parsed.headers == (("Location", "/next/"), ("X-Empty", ""))
    assert parsed.body == b"line one\r\n\r\nline two"


def test_the_answer_parser_keeps_a_body_that_is_not_utf8_byte_for_byte():
    image = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\xfe\x80\r\n\r\n\xc3"
    parsed = tools.answered(b"HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\n\r\n" + image + b"\ncr.status=200\n")

    assert parsed.status == 200 and parsed.body == image


def test_a_send_that_never_answered_parses_as_no_status():
    assert tools.answered(b"curl: (28) Operation timed out\ncr.status=000\n").status == 0
    assert tools.answered(b"").status == 0


def test_the_request_argv_reads_the_body_from_stdin_and_never_from_a_file():
    argv = tools.request_argv("POST", "https://w1.range.fsl.aps.or.kr/x", {"Host": "w1.range.fsl.aps.or.kr"}, True, 30)

    assert argv[argv.index("--data-binary") + 1] == "@-"
    assert "--path-as-is" in argv and argv[-1] == "https://w1.range.fsl.aps.or.kr/x"
    with pytest.raises(ValueError):
        tools.request_argv("TRACE", "https://w1.range.fsl.aps.or.kr/", {}, False, 30)
