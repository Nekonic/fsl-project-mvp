def test_only_the_commands_typed_in_the_attacker_s_shell_reach_the_round_s_feed_in_order(terminal_round):
    commands = terminal_round["commands"]

    assert commands == ["uname -m", "ls --color=auto /", "grep --color=auto -c etc"], commands
