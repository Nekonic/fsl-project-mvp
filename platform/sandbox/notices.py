from __future__ import annotations

import logging
import re
import socketserver
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

TAG = "cr_notice"
PORT = 5141
LONGEST_LINE = 4096
READY = "ready"
FAILED = "failed"
WAF_RELOAD = "waf-reload"
WAF_FLOOR = "waf-floor"
IDS_RELOAD = "ids-reload"
EDGE_LOADED = "edge-loaded"
RUN_EXITED = "run-exited"
REQUEST_DONE = "request-done"
SENT_BY = {
    "kali": frozenset({READY, FAILED, RUN_EXITED}),
    "waf": frozenset({READY, FAILED, WAF_RELOAD, WAF_FLOOR}),
    "infra": frozenset({READY, FAILED, IDS_RELOAD, EDGE_LOADED, REQUEST_DONE}),
}
KINDS = frozenset().union(*SENT_BY.values())
ARGUMENT = re.compile(r"[A-Za-z0-9._:-]{1,64}")
RELAYED = re.compile(r"<\d{1,3}>1 (?P<stamped>\S+) (?P<role>[a-z]+)-(?P<slot>[1-9]\d{0,3}) "
                     r"(?P<app>\S+) \S+ \S+ (?:-|(?:\[[^\]]*\])+)(?: (?P<message>.*))?")

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Notice:
    role: str
    slot: int
    kind: str
    argument: str = ""
    stamped: float | None = field(default=None, compare=False)


def command(kind: str, argument: str = "") -> str:
    if kind not in KINDS:
        raise ValueError(f"no notice kind {kind!r}")
    if argument and not ARGUMENT.fullmatch(argument):
        raise ValueError(f"a notice argument is a plain word, not {argument!r}")
    return " ".join(("logger", "-t", TAG, kind, *((argument,) if argument else ())))


def stamp_of(text: str) -> float | None:
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def parsed(line: str) -> Notice | None:
    found = RELAYED.fullmatch(line.rstrip("\r\n"))
    if found is None or found["app"] != TAG:
        return None
    words = (found["message"] or "").split()
    if not 1 <= len(words) <= 2:
        return None
    kind, argument = words[0], words[1] if len(words) == 2 else ""
    if kind not in SENT_BY.get(found["role"], ()) or (argument and not ARGUMENT.fullmatch(argument)):
        return None
    return Notice(role=found["role"], slot=int(found["slot"]), kind=kind, argument=argument,
                  stamped=stamp_of(found["stamped"]))


class _Lines(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        while True:
            line = self.rfile.readline(LONGEST_LINE + 1)
            if not line:
                return
            if not line.endswith(b"\n") and len(line) > LONGEST_LINE:
                while line and not line.endswith(b"\n"):
                    line = self.rfile.readline(LONGEST_LINE + 1)
                continue
            notice = parsed(line.decode("utf-8", "replace"))
            if notice is None:
                continue
            try:
                self.server.heard(notice)
            except Exception:
                logger.exception("handing over the %s notice of slot %s failed", notice.kind, notice.slot)


class Listener(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, heard: Callable[[Notice], None], address: tuple[str, int]):
        self.heard = heard
        super().__init__(address, _Lines)


def hearing(heard: Callable[[Notice], None], host: str = "0.0.0.0", port: int = PORT) -> Listener:
    server = Listener(heard, (host, port))
    threading.Thread(target=server.serve_forever, name="cr-notices", daemon=True).start()
    return server
