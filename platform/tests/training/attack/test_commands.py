import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from django.utils import timezone

from telemetry import events as log
from telemetry.events import Viewer
from telemetry.models import AccessCursor, Event
from training.attack import actions as service

pytestmark = pytest.mark.django_db

FIXTURES = Path(__file__).parents[2] / "fixtures"
SITE = "https://w1.range.fsl.aps.or.kr/"
ROUND_792 = ("2026-12-01T02:49:16.920373+00:00", "2026-12-01T02:50:31.783013+00:00", [
    ("02:49:53.604", "9", f"curl -s -o /dev/null -w 'board %{{http_code}}\\n' {SITE}"),
    ("02:49:55.224", "9", "sudo -i"),
    ("02:49:56.780", "9", "id -u"),
    ("02:50:03.152", "9", "id -u"),
    ("02:50:04.928", "9", "bash -c 'id -u'"),
    ("02:50:04.932", "9", "id -u"),
    ("02:50:12.052", "9", "uname -m"),
    ("02:50:13.724", "9", "hostname"),
    ("02:50:19.704", "10", "bash -c 'id -u'"),
    ("02:50:19.716", "10", "id -u"),
], [{"since": "2026-12-01T02:50:19.704000+00:00", "session": "10"}])
ROUND_936 = ("2026-12-03T02:46:42.644474+00:00", "2026-12-03T02:57:00.281208+00:00", [
    ("02:47:15.825", "13", f"sqlmap -u '{SITE}?sort=posts_post.id*' --technique=BT --level=5 --risk=3 --dbms=mysql "
     "-D board -T auth_user -C username,password --dump --batch --answers=crack=N --flush-session "
     "| grep --color=auto -vE 'INFO\\] (testing|checking)' | tail -30"),
    ("02:56:20.513", "13", "clear; cat /home/kali/.local/share/sqlmap/output/w1.range.fsl.aps.or.kr/dump/board/"
     "auth_user.csv"),
], [])


def bodies(found, kind: str) -> list[dict]:
    return [event["body"] for event in log.after(found.pk, 0, Viewer(staff=True)).events if event["kind"] == kind]


@pytest.mark.parametrize("number, recorded", [
    (792, ROUND_792), (792, (ROUND_792[0], "2026-12-01T02:50:10+00:00", ROUND_792[2][:6], [])), (936, ROUND_936)])
def test_the_commands_read_as_their_records_arrive_are_those_of_one_read_after_the_round(attacker, monkeypatch, number,
                                                                                         recorded):
    found, (started, ended, rows, unmarked) = attacker.round, recorded
    found.started, found.ended = datetime.fromisoformat(started), datetime.fromisoformat(ended)
    found.save(update_fields=["started", "ended"])
    lines = map(json.loads, (FIXTURES / f"round-{number}-kali-audit.jsonl").read_text().splitlines())
    shipped = [(datetime.fromisoformat(line["received"].replace("Z", "+00:00")), line["record"]) for line in lines]
    clock = [found.ended]
    monkeypatch.setattr(service.timezone, "now", lambda: clock[0])
    monkeypatch.setattr(service.command_log, "records", lambda slot, since, until: [
        record for received, record in shipped if since - service.command_log.LOOKBACK <= received < until])
    after = found.ended + service.command_log.SETTLE + timedelta(minutes=1)

    def read_at(moments):
        Event.objects.filter(round_id=found.pk).delete()
        AccessCursor.objects.filter(allocation=found.allocation).delete()
        for moment in moments:
            clock[0] = moment
            service.read_commands(found)
        return ([(one["ran_at"][11:23], one["session"], one["command"]) for one in bodies(found, "command.run")],
                bodies(found, "commands.unmarked"))

    assert read_at([after]) == (rows, unmarked)
    arrived = sorted({received for received, _ in shipped if found.started < received})[::4]
    settled = [datetime.fromisoformat(one["ran_at"]) + service.command_log.SETTLE
               for one in bodies(found, "command.run")]
    assert read_at(sorted({one for one in [*arrived, *settled] if one < after}) + [after]) == (rows, unmarked)


def test_a_silence_in_the_command_record_is_told_once_and_an_open_one_after_the_round(attacker, monkeypatch):
    found, beat = attacker.round, "/usr/local/libexec/command-heartbeat"
    start = found.started = (timezone.now() - timedelta(minutes=10)).replace(microsecond=0)
    found.save(update_fields=["started"])
    stamps = [(at, f"{(start + timedelta(seconds=at)).timestamp():.3f}:{9000 + at}")
              for at in (*range(0, 120, 30), *range(300, 420, 30))]
    beats = [line for at, stamp in stamps for line in (
        f'type=SYSCALL msg=audit({stamp}): syscall=59 success=yes ppid=1 pid={7000 + at} auid=1000 ses=4 exe="{beat}" '
        'key="heartbeat"', f'type=EXECVE msg=audit({stamp}): argc=1 a0="{beat}"')]
    monkeypatch.setattr(service.command_log, "records", lambda slot, since, until: beats)

    def silences():
        service.read_commands(found)
        return [tuple(one[edge] and (datetime.fromisoformat(one[edge]) - start).total_seconds()
                      for edge in ("since", "until")) for one in bodies(found, "commands.stopped")]

    assert [silences(), silences()] == [[(90, 300)], [(90, 300)]]
    found.ended = timezone.now() - timedelta(minutes=1)
    found.save(update_fields=["ended"])
    assert silences() == [(90, 300), (390, None)]
