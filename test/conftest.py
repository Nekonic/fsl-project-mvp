import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import plays

pytest_plugins = ["shared_rounds"]

plays.LISTENERS.append(lambda played: plays.listed_for_tidying("CR_ACCEPTANCE_ALLOCATIONS", played.allocation))


def close_refused(played: plays.Played) -> str:
    try:
        closed = plays.close(played)
    except requests.RequestException as failed:
        return str(failed)
    return "" if plays.shut(closed) else f"{closed.status} {closed.text}"


@pytest.fixture(scope="session", autouse=True)
def the_run_leaves_no_allocation_open():
    yield
    left = {played.allocation: said for played in plays.OPENED if (said := close_refused(played))}
    assert not left, f"allocations that would not close at the end of the run: {left}"
