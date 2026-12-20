import socket
import threading
from datetime import datetime, timezone

import pytest

from sandbox import notices


def relayed(sender: str, message: str, app: str = "cr_notice") -> str:
    return f"<14>1 2026-12-13T11:20:01.123456+09:00 {sender} {app} - - - {message}\n"


def test_a_relayed_line_names_its_role_slot_kind_and_argument():
    assert notices.parsed(relayed("waf-3", " waf-reload")) == notices.Notice("waf", 3, notices.WAF_RELOAD)
    assert notices.parsed(relayed("kali-12", "run-exited 4071")) == notices.Notice("kali", 12, notices.RUN_EXITED,
                                                                                   "4071")
    assert notices.parsed(relayed("infra-1", "request-done")) == notices.Notice("infra", 1, notices.REQUEST_DONE)


def test_a_relayed_line_carries_the_time_its_box_stamped_it_and_a_line_with_no_time_carries_none():
    stamped = notices.parsed(relayed("waf-3", notices.READY)).stamped
    assert stamped == datetime(2026, 12, 13, 2, 20, 1, 123456, tzinfo=timezone.utc).timestamp()
    nil = notices.parsed(f"<14>1 - waf-3 cr_notice - - - {notices.READY}\n")
    assert nil == notices.Notice("waf", 3, notices.READY) and nil.stamped is None


@pytest.mark.parametrize("line", [
    relayed("waf-3", "waf-reload", app="modsecurity"),
    relayed("waf-3", "reboot"),
    relayed("kali-3", "waf-reload"),
    relayed("kali-3", "request-done"),
    relayed("waf-3", "ids-reload"),
    relayed("target-3", "ready"),
    relayed("waf-0", "ready"),
    relayed("waf-3", "run-exited 1; reboot"),
    relayed("kali-3", "run-exited 1 2"),
    relayed("waf-3", ""),
    "waf-3 cr_notice waf-reload\n",
])
def test_a_line_of_another_program_an_unknown_kind_or_a_kind_its_role_never_sends_is_dropped(line):
    assert notices.parsed(line) is None


def test_the_command_a_box_runs_is_logger_under_the_notice_tag_and_takes_only_a_known_kind():
    assert notices.command(notices.READY) == "logger -t cr_notice ready"
    assert notices.command(notices.RUN_EXITED, "17") == "logger -t cr_notice run-exited 17"
    with pytest.raises(ValueError):
        notices.command("reboot")
    with pytest.raises(ValueError):
        notices.command(notices.RUN_EXITED, "1; reboot")


def test_every_kind_a_box_sends_is_a_kind_some_role_is_heard_sending():
    assert notices.KINDS == {notices.READY, notices.FAILED, notices.WAF_RELOAD, notices.WAF_FLOOR,
                             notices.IDS_RELOAD, notices.EDGE_LOADED, notices.RUN_EXITED, notices.REQUEST_DONE}
    assert notices.READY in notices.SENT_BY["kali"] and notices.READY in notices.SENT_BY["waf"]
    assert notices.READY in notices.SENT_BY["infra"] and "target" not in notices.SENT_BY, (
        "Part 1 S3: the target has no way to the infra, so it sends nothing")


def test_the_listener_hands_each_relayed_line_to_its_handler_and_skips_a_line_past_its_limit():
    heard, both = [], threading.Event()

    def handled(notice):
        heard.append(notice)
        if len(heard) == 2:
            both.set()

    server = notices.hearing(handled, "127.0.0.1", 0)
    try:
        with socket.create_connection(server.server_address, timeout=5) as sending:
            sending.sendall((relayed("waf-2", "waf-reload") + "x" * (notices.LONGEST_LINE + 10) + "\n"
                             + relayed("infra-2", "edge-loaded")).encode())
        assert both.wait(5)
    finally:
        server.shutdown()
        server.server_close()

    assert heard == [notices.Notice("waf", 2, notices.WAF_RELOAD), notices.Notice("infra", 2, notices.EDGE_LOADED)]
