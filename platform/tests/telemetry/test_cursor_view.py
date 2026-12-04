import pytest
from rest_framework.test import APIClient

from telemetry import events as log
from tests import rounds
from tests.shape import refused


@pytest.fixture
def found(db):
    return rounds.opened(rounds.problem())


def test_staff_follow_a_round_s_events_by_cursor(as_staff, found):
    log.append(found.pk, "round.started", {"ends_at": None})
    log.append(found.pk, "player.joined", {"side": "attack", "client": "bot"})

    page = as_staff.get(f"/api/rounds/{found.pk}/events/").json()
    after = as_staff.get(f"/api/rounds/{found.pk}/events/?after={page['next']}").json()

    assert [event["kind"] for event in page["events"]] == ["round.started", "player.joined"]
    assert set(page["events"][0]) == {"id", "kind", "at", "player_side", "body"}
    assert after == {"events": [], "next": page["next"], "more": False, "judged": False}


@pytest.mark.parametrize("cursor, code", [("-1", "min_value"), ("soon", "invalid")])
def test_a_bad_cursor_is_refused_by_path(as_staff, found, cursor, code):
    refused(as_staff.get(f"/api/rounds/{found.pk}/events/?after={cursor}"), 400, code, path="after")


def test_the_feed_can_be_narrowed_to_some_kinds_and_refuses_an_unknown_one(as_staff, found):
    log.append(found.pk, "round.started", {"ends_at": None})
    log.append(found.pk, "player.joined", {"side": "attack", "client": "bot"})

    page = as_staff.get(f"/api/rounds/{found.pk}/events/?kinds=round.started,round.ended").json()

    assert [event["kind"] for event in page["events"]] == ["round.started"]
    refused(as_staff.get(f"/api/rounds/{found.pk}/events/?kinds=round.paused"), 400, "invalid", path="kinds")


def test_the_tail_skips_the_backlog_and_names_the_newest_event(as_staff, found):
    log.append(found.pk, "round.started", {"ends_at": None})
    last = log.append(found.pk, "player.joined", {"side": "attack", "client": "bot"})

    page = as_staff.get(f"/api/rounds/{found.pk}/events/?tail=true").json()

    assert page == {"events": [], "next": last.pk, "more": False, "judged": False}


def test_a_learner_without_a_player_is_refused_the_feed(as_learner, found):
    refused(as_learner.get(f"/api/rounds/{found.pk}/events/"), 403, "not_a_player")


def test_each_player_reads_only_its_side_s_kinds(browser, found, make_user):
    attacker, defender = make_user("red"), make_user("blue")
    rounds.playing(found, "attack", attacker)
    rounds.playing(found, "defence", defender)
    log.append(found.pk, "origin.spent", {"ip": "5.188.10.10", "by": "deny", "spent_at": None}, player_side="attack")
    log.append(found.pk, "rule.applied", {"engine": "ids", "version": 1, "source": "console"}, player_side="defence")
    log.append(found.pk, "round.ended", {"reason": "time_limit"})

    browser.force_authenticate(attacker)
    seen_by_attack = [event["kind"] for event in browser.get(f"/api/rounds/{found.pk}/events/").json()["events"]]
    browser.force_authenticate(defender)
    seen_by_defence = [event["kind"] for event in browser.get(f"/api/rounds/{found.pk}/events/").json()["events"]]

    assert seen_by_attack == ["origin.spent", "round.ended"]
    assert seen_by_defence == ["rule.applied", "round.ended"]


@pytest.mark.django_db
def test_a_stranger_must_sign_in(found):
    refused(APIClient().get(f"/api/rounds/{found.pk}/events/"), 401, "not_signed_in")


def test_a_page_read_after_the_final_judge_says_so_so_a_reader_that_skipped_the_backlog_stops(as_staff, db):
    from django.utils import timezone

    judged = rounds.opened(rounds.problem(), phase="ended", ended=timezone.now())
    judged.judged_at = timezone.now()
    judged.save(update_fields=["judged_at"])
    log.append(judged.pk, "round.judged", {})

    page = as_staff.get(f"/api/rounds/{judged.pk}/events/?tail=true").json()

    assert page["judged"] is True, "review r24 A7: the result page polled the events 15 times in 30 s after the judge"
