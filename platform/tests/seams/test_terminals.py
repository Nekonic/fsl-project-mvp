import subprocess

from sandbox import terminals


def test_closing_a_round_s_terminals_kills_the_tmux_server_of_each_seat_and_names_the_ones_that_were_open():
    asked = []

    def run(argv, **given):
        asked.append(argv)
        return subprocess.CompletedProcess(argv, 0 if argv[2] == "defence-7" else 1, b"", b"no server running")

    closed = terminals.close(7, run=run)

    assert asked == [["tmux", "-L", f"{side}-7", "kill-server"] for side in ("attack", "defence", "ids")]
    assert closed == ["defence"]


def test_a_platform_without_tmux_or_a_tmux_that_hangs_closes_nothing_and_raises_nothing():
    def missing(argv, **given):
        raise FileNotFoundError("tmux")

    def hanging(argv, **given):
        raise subprocess.TimeoutExpired(argv, given["timeout"])

    assert terminals.close(7, run=missing) == [] and terminals.close(7, run=hanging) == []
