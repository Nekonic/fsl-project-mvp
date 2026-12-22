import re
import time
from collections import defaultdict
from pathlib import Path

import pytest

from sandbox import notices
from tests import host_box
from tests.nginx_container import docker

ROLES = Path(__file__).resolve().parents[2] / "deploy/roles"
SHIPPED = {"waf": "waf/log-shipper.conf", "kali": "kali/command-shipper.conf", "infra": "infra/log-relay.conf"}
READS = {"waf": ("modsecurity/audit/audit.log", "nginx/access.json", "nginx/error.log"), "kali": ("audit/audit.log",),
         "infra": ("suricata/eve.json", "nginx/edge-access.json", "nginx/edge-error.log", "nginx/edge-record.json")}
PLACED = {"slot": "3", "log_server": "127.0.0.2", "router": "127.0.0.3", "collector": "127.0.0.1"}
COMMANDS = 3000
RUN = """#!/bin/sh
rsyslogd -n -f /given/$1.conf -i /run/$1.pid > /proc/1/fd/1 2>&1 &
shift
for log; do until ls -l /proc/$!/fd | grep -q "/$log\\$"; do kill -0 $! || exit 1; sleep 0.02; done; done
"""
COLLECT = """#!/usr/bin/python3
import socketserver

class Kept(socketserver.StreamRequestHandler):
    def handle(self):
        for line in self.rfile:
            with open(f"/run/{self.server.server_address[1]}", "ab") as kept:
                kept.write(line)

import threading
for port in (5140, 5141):
    open(f"/run/{port}", "w").close()
    threading.Thread(target=socketserver.ThreadingTCPServer(("127.0.0.1", port), Kept).serve_forever).start()
"""


def config(role):
    text = (ROLES / SHIPPED[role]).read_text().replace('action.resumeInterval="5"', 'action.resumeInterval="1"')
    for name, value in PLACED.items():
        text = text.replace(f"@{name}@", value)
    return text


@pytest.fixture
def box(tmp_path):
    logs = " ".join(f"/var/log/{log}" for held in READS.values() for log in held)
    files = {"run.sh": RUN, "collect.py": COLLECT, **{f"{role}.conf": config(role) for role in SHIPPED}}
    with host_box.running(tmp_path, files, f'for log in {logs}; do mkdir -p "$(dirname $log)"; rm -f $log; touch $log; done',
                          ("rsyslogd", "python3", "logger")) as name:
        yield lambda script: docker("exec", name, "timeout", "20", "sh", "-ec", script)


def test_every_box_s_lines_reach_the_collector_whole_and_named_after_it_though_each_receiver_started_later(box):
    for role in ("waf", "kali"):
        box(f"run.sh {role} {' '.join(READS[role])}")
    box("cd /var/log; echo refused > modsecurity/audit/audit.log; echo asked > nginx/access.json; echo wrong > nginx/error.log; "
        f"for n in $(seq {COMMANDS}); do echo \"type=EXECVE n=$n\"; done > audit/audit.log")
    box(f"run.sh infra {' '.join(READS['infra'])}")
    box("cd /var/log; echo alert > suricata/eve.json; "
        "for log in access.json error.log record.json; do echo $log > nginx/edge-$log; done; "
        "logger -n 127.0.0.2 -P 514 -T -t cr_notice waf-reload; "
        "logger -n 127.0.0.3 -P 514 -T -t cr_notice run-exited 9; logger -n 127.0.0.3 -P 514 -T -t cr_notice waf-reload; "
        "collect.py > /dev/null 2>&1 &")

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and int(box("cat /run/514? | sort -u -k3 | wc -l")) < COMMANDS + 10:
        time.sleep(0.2)
    kept = defaultdict(dict)
    for line in box("cat /run/5140").splitlines():
        sender, tag, said = re.fullmatch(r"<\d+>1 \S+ (\S+) (\S+) \S+ \S+ \S+ ?(.*)", line).groups()
        kept[sender, tag][said] = True

    assert list(kept.pop(("kali-3", "kali-audit"))) == [f"type=EXECVE n={n}" for n in range(1, COMMANDS + 1)]
    assert {place: list(said) for place, said in kept.items()} == {
        ("waf-3", "modsecurity"): ["refused"], ("waf-3", "nginx-access"): ["asked"], ("waf-3", "nginx-error"): ["wrong"],
        ("infra-3", "suricata"): ["alert"], ("edge-3", "nginx-access"): ["access.json"],
        ("edge-3", "nginx-error"): ["error.log"], ("edge-3", "edge-record"): ["record.json"]}
    assert {notices.parsed(line) for line in box("cat /run/5141").splitlines()} == {
        notices.Notice("waf", 3, "waf-reload"), notices.Notice("kali", 3, "run-exited", "9"), None}, (
        "a notice is named after the input it came in on, so kali tells of no reload")
