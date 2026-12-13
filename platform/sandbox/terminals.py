from __future__ import annotations

import logging
import subprocess
from collections.abc import Callable

SIDES = ("attack", "defence", "ids")
CLOSE_SECONDS = 10

logger = logging.getLogger(__name__)
runner: Callable[..., subprocess.CompletedProcess] = subprocess.run


def server(side: str, round_id: int) -> str:
    return f"{side}-{round_id}"


def close(round_id: int, run: Callable[..., subprocess.CompletedProcess] | None = None) -> list[str]:
    closed = []
    for side in SIDES:
        try:
            ran = (run or runner)(["tmux", "-L", server(side, round_id), "kill-server"], capture_output=True,
                                  timeout=CLOSE_SECONDS)
        except (OSError, subprocess.SubprocessError) as failed:
            logger.warning("round %s: the %s terminal could not be closed: %s", round_id, side, failed)
            continue
        if ran.returncode == 0:
            closed.append(side)
    return closed
