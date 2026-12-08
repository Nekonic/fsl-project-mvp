import pathlib
import shlex
import shutil
import subprocess

import pytest

CONF = pathlib.Path(__file__).resolve().parents[1] / "tmux.conf"
KEY_TABLES = {"root", "prefix", "copy-mode", "copy-mode-vi"}


def statements():
    return [shlex.split(line) for line in CONF.read_text().splitlines() if line.strip()]


def options_set():
    return {words[-2]: words[-1] for words in statements() if words[0] in ("set", "set-option") and len(words) >= 3}


def test_the_terminal_s_tmux_has_no_prefix_key_so_no_tmux_command_is_reachable_from_the_keyboard():
    assert options_set().get("prefix") == "None"
    assert options_set().get("prefix2") == "None"


def test_the_terminal_s_tmux_unbinds_every_key_table_and_binds_nothing_back():
    cleared = {words[words.index("-T") + 1] for words in statements()
               if words[0] in ("unbind-key", "unbind") and "-a" in words and "-T" in words}
    assert cleared >= KEY_TABLES
    assert not [words for words in statements() if words[0] in ("bind-key", "bind")]


def test_the_terminal_s_tmux_leaves_the_mouse_off_so_no_click_or_wheel_reaches_a_tmux_binding():
    assert options_set().get("mouse", "off") == "off"


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is not installed here")
def test_a_tmux_server_started_with_the_terminal_s_config_lists_no_key_binding_at_all(tmp_path):
    socket = str(tmp_path / "s")
    subprocess.run(["tmux", "-S", socket, "-f", str(CONF), "new-session", "-d", "-s", "probe", "sleep 30"], check=True)
    try:
        keys = subprocess.run(["tmux", "-S", socket, "list-keys"], capture_output=True, text=True, check=True).stdout
        prefix = subprocess.run(["tmux", "-S", socket, "show-options", "-g", "prefix"],
                                capture_output=True, text=True, check=True).stdout
    finally:
        subprocess.run(["tmux", "-S", socket, "kill-server"], capture_output=True)
    assert keys == ""
    assert prefix.split() == ["prefix", "None"]
