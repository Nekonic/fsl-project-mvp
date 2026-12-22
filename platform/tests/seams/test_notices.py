import socket
import threading
from datetime import datetime, timezone

import pytest

from sandbox import notices
from sandbox.notices import Notice


def relayed(sender: str, message: str, app: str = "cr_notice", at: str = "2026-12-13T11:20:01.5+09:00") -> str:
    return f"<14>1 {at} {sender} {app} - - - {message}\n"


@pytest.mark.parametrize("line, heard", [
    (relayed("waf-3", " waf-reload"), Notice("waf", 3, notices.WAF_RELOAD)),
    (relayed("kali-12", "run-exited 4071"), Notice("kali", 12, notices.RUN_EXITED, "4071")),
    (relayed("infra-1", "ready", at="-"), Notice("infra", 1, notices.READY)),
    (relayed("waf-3", "waf-reload", app="modsecurity"), None),
    (relayed("kali-3", "waf-reload"), None),
    (relayed("waf-3", "reboot"), None),
    (relayed("target-3", "ready"), None),
    (relayed("waf-0", "ready"), None),
    (relayed("kali-3", "run-exited 1;reboot"), None),
    (relayed("kali-3", "run-exited 1 2"), None),
    (relayed("waf-3", ""), None),
    ("waf-3 cr_notice waf-reload\n", None),
])
def test_only_a_kind_its_role_sends_is_heard_with_its_slot_and_argument(line, heard):
    assert notices.parsed(line) == heard


def test_a_notice_carries_the_time_its_box_stamped_it():
    at = datetime(2026, 12, 13, 2, 20, 1, 500000, tzinfo=timezone.utc).timestamp()

    assert notices.parsed(relayed("waf-3", "ready")).stamped == at
    assert notices.parsed(relayed("waf-3", "ready", at="-")).stamped is None


def test_the_listener_hands_over_each_notice_past_a_line_over_its_limit_and_a_handler_that_fails():
    heard, both = [], threading.Event()

    def handled(notice):
        heard.append(notice)
        if len(heard) == 2:
            both.set()
        raise RuntimeError("the first handler fails")

    server = notices.hearing(handled, "127.0.0.1", 0)
    try:
        with socket.create_connection(server.server_address, timeout=5) as sending:
            sending.sendall((relayed("waf-2", "waf-reload") + "x" * (notices.LONGEST_LINE + 10) + "\n"
                             + relayed("infra-3", "edge-loaded")).encode())
        assert both.wait(5)
    finally:
        server.shutdown()
        server.server_close()

    assert heard == [Notice("waf", 2, notices.WAF_RELOAD), Notice("infra", 3, notices.EDGE_LOADED)]
