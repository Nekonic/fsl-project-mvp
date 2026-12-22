import time
import uuid

import pytest

import plays
from range import ATTACKER, run

SQLI = "board-sqli-search"
UNION = "board-sqli-union-search"
DUMP = "board-sqli-orderby-sqlmap"
SQLI_URL = f"https://{plays.site_name('w1')}/search/?q=%27%20OR%201%3D1--%20{{token}}"
LIMIT_S = 120
TIMED = plays.Setup(wargame="w1", title="Acceptance time limit w1", time_limit_s=LIMIT_S)
ENDS_WITHIN_S = 5.0
JUDGED_WITHIN_S = 15.0


def new_token() -> str:
    return f"zz{uuid.uuid4().hex[:10]}"


def typed(played: plays.Played, line: str) -> None:
    ran = run(ATTACKER, ["bash", "-c", f"printf '{line}\\nexit\\n' | sudo -i -u kali bash -i"], timeout=120,
              allocation=played.allocation)
    assert ran.ok, ran.output


def commands_in_the_feed(played: plays.Played) -> list[str]:
    plays.attack_seen(played)
    return [event["body"]["command"] for event in plays.events(played, "command.run")]


def sent_from_the_terminal(played: plays.Played) -> tuple[str, list[float]]:
    token = new_token()
    ran = plays.in_shell(played, "attack", "date +%s.%N && curl -s -o /dev/null --max-time 20 "
                                           f"'{SQLI_URL.format(token=token)}' && date +%s.%N")
    assert ran["ok"], ran
    return token, [float(stamp) for stamp in ran["stdout"].split()]


def sent_by_a_tool(played: plays.Played) -> str:
    token = new_token()
    begun = plays.done("attack_start_tool", played.attack, {"tool": "whatweb", "args": [SQLI_URL.format(token=token)]},
                       round_id=played.round)
    plays.finished_run(played, begun["run"])
    return token


def ended_with_no_request(played: plays.Played) -> dict:
    for stamp, slack in (("ends_at", ENDS_WITHIN_S), ("judge_at", JUDGED_WITHIN_S)):
        due = plays.round_shown(played)[stamp]
        time.sleep(max(0.0, plays.at(due) + slack - time.time()) if due else 0.0)
    return {"shown": plays.round_shown(played), "events": plays.events(played, "round.ending", "round.judged")}


@pytest.fixture(scope="session")
def full_run():
    with plays.Round("w1") as played:
        attacks = [case["name"] for case in plays.example("w1")["attack_requests"] if not case.get("tool")]
        first = plays.attack_seen(played)["remaining"]["origin"]["ip"]
        markers = {name: plays.fired(played, name)["marker"] for name in attacks}
        dump = plays.fired(played, DUMP)
        markers[DUMP] = dump["marker"]
        ran = plays.finished_run(played, dump["run"])
        seen = {"markers": markers, "dump": ran, "objectives": plays.objectives(plays.attack_seen(played)),
                "topology": plays.done("round_topology", plays.operator(), round_id=played.round)}

        typed(played, "uname -m")
        typed(played, "ls / | grep -c etc")
        seen["commands"] = plays.eventually(lambda: commands_in_the_feed(played), lambda told: len(told) > 1,
                                            plays.ALERT_WAIT)

        from_first, between = sent_from_the_terminal(played)
        sent = {"a case": (first, markers[SQLI]), "the terminal": (first, from_first)}
        moved = plays.done("attack_next_origin", played.attack, round_id=played.round)["origin"]["ip"]
        fired_again = plays.fired(played, SQLI)["marker"]
        from_moved, later = sent_from_the_terminal(played)
        sent |= {"a case after the move": (moved, fired_again), "the terminal after the move": (moved, from_moved),
                 "a tool after the move": (moved, sent_by_a_tool(played))}
        seen |= {"first": first, "moved": moved, "sent": sent, "typed": {from_first: between, from_moved: later}}

        table = ran["output"].rpartition("Table: auth_user")[2]
        seen["loot"] = plays.ask("attack_loot", played.attack, {"value": table}, round_id=played.round)
        plays.end(played)
        seen["score"] = plays.score(played)
        seen["alerts"] = plays.alerts(played)

        played.setup = TIMED
        plays.next_round(played)
        seen["stale_loot"] = plays.ask("attack_loot", played.attack, {"value": table}, round_id=played.round)
        seen["stale_objectives"] = plays.objectives(plays.attack_seen(played))
        seen["timed"] = ended_with_no_request(played)
    return seen
