import importlib
from datetime import datetime, timezone

import pytest

from tests import rounds
from training.models import Allocation
from training.round import site

pytestmark = pytest.mark.django_db

HOST = "w1.range.fsl.aps.or.kr"
AT = datetime(2026, 12, 11, 5, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def empty_pane_state():
    site.kept.clear()
    site.jars.clear()
    yield
    site.kept.clear()
    site.jars.clear()


def browsed(found, path):
    site.remember(found, site.BROWSE_PANE, "GET", HOST, path, 200, 10, "10.0.0.5", AT)
    site.keep_cookies(found.pk, site.BROWSE_PANE, HOST, [("Set-Cookie", "sessionid=abc")])


def test_the_platform_process_lets_go_of_a_round_s_list_once_another_process_deleted_the_round():
    gone = rounds.opened(rounds.problem())
    standing = rounds.opened(rounds.problem())
    browsed(gone, "/gone")
    browsed(standing, "/standing")

    Allocation.objects.filter(pk=gone.allocation_id).delete()
    listed = [one["url"] for one in site.requests_of(standing, [])]

    assert listed == [f"https://{HOST}/standing"]
    assert [key[0] for key in site.kept] == [standing.pk]
    assert [key[0] for key in site.jars] == [standing.pk]


def test_a_request_after_a_platform_restart_is_listed_after_the_newest_one_the_page_already_holds():
    found = rounds.opened(rounds.problem())
    browsed(found, "/before")
    newest = max(one["id"] for one in site.requests_of(found, []))

    importlib.reload(site)
    browsed(found, "/after")

    assert [one["url"] for one in site.requests_of(found, [], after=newest)] == [f"https://{HOST}/after"]
