from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from django.db import connection

logger = logging.getLogger(__name__)


def done(name: str, work: Callable[[], object]) -> None:
    try:
        work()
    except Exception:
        logger.exception("%s failed", name)


def threaded(name: str, work: Callable[[], object]) -> None:
    def run() -> None:
        try:
            done(name, work)
        finally:
            connection.close()

    threading.Thread(target=run, name=name, daemon=True).start()


run = threaded
