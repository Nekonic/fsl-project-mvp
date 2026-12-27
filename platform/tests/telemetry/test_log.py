import pytest

from telemetry import events as log
from telemetry.events import Viewer
from telemetry.models import Event

pytestmark = pytest.mark.django_db

ROUND, OTHER = 7, 8
ATTACKER, DEFENDER = (Viewer(sides=frozenset({side})) for side in ("attack", "defence"))
OPERATOR, STAFF = Viewer(operator=True), Viewer(staff=True)
TOLD_BOTH = {"round.starting", "round.start_refused", "round.started", "round.ending", "round.ended", "round.judged", "player.joined",
             "player.bot_run", "objective.lost"}
LOST = {"key": "secret", "name": "site secret"}


def rule_applied(version):
    log.append(ROUND, "rule.applied", {"engine": "ids", "version": version, "source": "console"}, player_side="defence")


def test_what_one_side_does_is_told_to_that_side_and_staff_only():
    told = {viewer: set(log.visible_kinds(viewer)) for viewer in (ATTACKER, DEFENDER, OPERATOR, STAFF)}

    assert told[OPERATOR] == TOLD_BOTH and told[STAFF] == set(log.KINDS)
    assert told[ATTACKER] - TOLD_BOTH == {
        "action.sent", "tool.started", "tool.ended", "command.run", "commands.stopped", "commands.unmarked", "origin.spent",
        "origin.switched", "origins.spent", "loot.refused"}
    assert told[DEFENDER] - TOLD_BOTH == {
        "origin.refused", "alert.seen", "rule.applied", "rule.refused", "rule.rolled_back", "defence.mistake"}


def test_each_viewer_reads_its_round_s_events_in_order_and_only_staff_whose_attack_took_an_objective():
    log.append(OTHER, "round.started", {"ends_at": None})
    log.append(ROUND, "round.started", {"ends_at": None})
    log.append(ROUND, "action.sent", {"action": 1, "kind": "request", "status": 200}, player_side="attack")
    log.append_all(ROUND, "alert.seen", [{"alert": n, "engine": "ids", "signature": "sqli"} for n in (4, 5)], player_side="defence")
    log.append(ROUND, "objective.lost", {**LOST, "attributed_marker": "case-1"})

    seen = {viewer: [(event["kind"], event["player_side"]) for event in log.after(ROUND, 0, viewer).events]
            for viewer in (ATTACKER, DEFENDER, OPERATOR, STAFF)}
    lost = {viewer: log.every(ROUND, viewer, frozenset({"objective.lost", "alert.seen"}))[-1]["body"] for viewer in (DEFENDER, STAFF)}

    start, sent, alert, fell = ("round.started", None), ("action.sent", "attack"), ("alert.seen", "defence"), ("objective.lost", None)
    assert seen == {ATTACKER: [start, sent, fell], DEFENDER: [start, alert, alert, fell], OPERATOR: [start, fell],
                    STAFF: [start, sent, alert, alert, fell]}
    assert lost == {DEFENDER: LOST, STAFF: {**LOST, "attributed_marker": "case-1"}}


@pytest.mark.parametrize("kinds", [None, frozenset({"rule.applied"})])
def test_a_page_says_whether_more_wait_and_the_next_goes_on_from_it_past_events_the_reader_did_not_ask_for(kinds):
    for version in range(5):
        rule_applied(version)
        log.append(OTHER, "rule.applied", {"engine": "ids", "version": 9, "source": "console"}, player_side="defence")
        log.append(ROUND, "tool.started", {"run": version, "tool": "sqlmap"}, player_side="attack")

    first = log.after(ROUND, 0, DEFENDER, limit=3, kinds=kinds)
    rest = log.after(ROUND, first.next, DEFENDER, limit=3, kinds=kinds)

    assert [[event["body"]["version"] for event in page.events] for page in (first, rest)] == [[0, 1, 2], [3, 4]]
    assert (first.more, rest.more, log.after(ROUND, 0, DEFENDER, limit=5, kinds=kinds).more) == (True, False, False)
    assert (log.after(ROUND, rest.next, DEFENDER, kinds=kinds).events, log.newest(ROUND, 0, DEFENDER).next) == ([], rest.next)


def test_a_reader_of_some_kinds_moves_its_cursor_past_the_others():
    rule_applied(1)
    log.append(ROUND, "round.ended", {"reason": "time_limit"})

    page = log.after(ROUND, 0, STAFF, kinds=frozenset({"rule.applied"}))

    assert [event["kind"] for event in page.events] == ["rule.applied"] and page.next == log.newest(ROUND, 0, STAFF).next


def test_a_stored_event_of_a_kind_removed_since_is_passed_over():
    first, _, last = (Event.objects.create(round_id=ROUND, kind=kind, body=body) for kind, body in (
        ("round.started", {"ends_at": None}), ("mission.done", {"key": "visit"}), ("round.judged", {})))

    page = log.after(ROUND, 0, STAFF)

    assert ([event["id"] for event in page.events], page.next, page.more) == ([first.pk, last.pk], last.pk, False)
    assert [event["id"] for event in log.every(ROUND, STAFF, frozenset(log.KINDS))] == [first.pk, last.pk]


@pytest.mark.parametrize("kind, body, player_side, raised", [
    ("round.paused", {}, None, LookupError),
    ("round.ended", {}, None, TypeError),
    ("round.ended", {"reason": "x", "extra": 1}, None, TypeError),
    ("rule.applied", {"engine": "ids", "version": "first", "source": "console"}, None, TypeError),
    ("rule.applied", {"engine": "ids", "version": True, "source": "console"}, None, TypeError),
    ("round.ended", {"reason": "x"}, "referee", TypeError),
])
def test_a_malformed_event_is_refused_and_nothing_is_stored(kind, body, player_side, raised):
    with pytest.raises(raised):
        log.append(ROUND, kind, body, player_side=player_side)

    assert not Event.objects.exists()


@pytest.mark.parametrize("told", [lambda: log.append(ROUND, "round.started", {"ends_at": None}),
                                  lambda: log.append_all(ROUND, "round.started", [{"ends_at": None}])])
def test_a_round_s_readers_are_woken_only_once_the_event_is_committed(django_capture_on_commit_callbacks, told):
    seen, others = log.generation(ROUND), log.generation(OTHER)

    with django_capture_on_commit_callbacks(execute=True):
        told()
        assert log.wait_for_change(ROUND, seen, 0.0) is False

    assert log.wait_for_change(ROUND, seen, 0.0) is True and log.generation(OTHER) == others
