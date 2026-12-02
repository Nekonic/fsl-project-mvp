#!/usr/bin/env python3
import sys
import urllib.error
import urllib.request

ASKED = "http://127.0.0.1:8001/terminal-shell/{terminal}/{round_id}/"
WAIT_SECONDS = 30


def main(terminal: str, round_id: str) -> None:
    try:
        with urllib.request.urlopen(ASKED.format(terminal=terminal, round_id=round_id), timeout=WAIT_SECONDS) as answer:
            print(answer.read().decode().strip())
    except urllib.error.HTTPError as refused:
        sys.exit(f"round {round_id} gives no {terminal} terminal: {refused.read().decode().strip()[:200]}")
    except OSError as failed:
        sys.exit(f"the platform did not answer the {terminal} terminal lookup of round {round_id}: {failed}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
