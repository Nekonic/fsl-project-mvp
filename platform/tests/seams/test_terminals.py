import subprocess

import pytest

from sandbox import terminals


@pytest.mark.parametrize("broken", [FileNotFoundError("tmux"), subprocess.TimeoutExpired("tmux", 5)])
def test_a_seat_whose_tmux_is_missing_or_hangs_leaves_the_other_seats_of_the_round_closed(broken):
    asked = []

    def run(argv, **given):
        asked.append(argv)
        if argv[2] == "attack-7":
            raise broken
        return subprocess.CompletedProcess(argv, 0 if argv[2] == "defence-7" else 1, b"", b"no server running")

    assert terminals.close(7, run=run) == ["defence"]
    assert asked == [["tmux", "-L", f"{seat}-7", "kill-server"] for seat in ("attack", "defence", "ids")]
