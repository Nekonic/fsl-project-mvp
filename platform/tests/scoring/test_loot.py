import base64
import hashlib
import secrets
import time
from datetime import datetime, timedelta, timezone

import pytest
from django.contrib.auth.hashers import get_hasher, make_password

from cr import errors
from scoring import baseline as baselines
from scoring import loot, losses
from scoring.models import ObjectiveLoss
from telemetry import events as log
from telemetry.events import Viewer
from tests import rounds
from training.models import Round
from tests.scoring import targets
from tests.scoring.targets import TRUTH

pytestmark = pytest.mark.django_db

AT = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)


def started(board_target, objectives=()):
    found = rounds.opened(rounds.problem(objectives=objectives), started=AT - timedelta(minutes=30))
    baselines.take_baseline(found, board_target)
    return found


def lost_events(found, viewer):
    return [event["body"] for event in log.after(found.pk, 0, viewer).events if event["kind"] == "objective.lost"]


def test_the_admin_s_exact_stored_hash_loses_the_partial_and_admin_objectives(board_target):
    found = started(board_target)

    verdict = losses.submit_loot(found, [{"username": "admin", "hash": TRUTH["admin"]}], at=AT)

    assert verdict.lost
    assert [fallen.key for fallen in verdict.fell] == ["board-auth-user-partial", "board-auth-user-admin"]
    assert verdict.objective.key == "board-auth-user-partial"
    assert sorted(ObjectiveLoss.objects.filter(round=found).values_list("key", flat=True)) == [
        "board-auth-user-admin", "board-auth-user-partial"]


def test_a_cracked_password_or_a_wrong_hash_loses_nothing():
    cracked = secrets.token_urlsafe(16)
    found = started(targets.board_target({**TRUTH, "admin": make_password(cracked)}))

    verdict = losses.submit_loot(found, [{"username": "admin", "password": cracked},
                                         {"username": "jiwoo", "hash": TRUTH["jiwoo"][:-2] + "x="}], at=AT)

    assert not verdict.lost and verdict.objective is None
    assert not ObjectiveLoss.objects.filter(round=found).exists()
    assert lost_events(found, Viewer(staff=True)) == []


def test_loot_is_judged_against_the_round_s_own_start_snapshot_and_not_a_round_before():
    first_truth, next_truth = ({**TRUTH, "admin": make_password(secrets.token_urlsafe(16))} for _ in range(2))
    first = started(targets.board_target(first_truth), objectives=["board-auth-user-admin"])

    assert losses.submit_loot(first, {"admin": first_truth["admin"]}, at=AT).objective.key == "board-auth-user-admin"

    following = Round.objects.create(allocation=first.allocation, problem=first.problem,
                                     matchup=first.matchup, phase="running", snapshot=first.snapshot,
                                     started=AT + timedelta(minutes=5))
    baselines.take_baseline(following, targets.board_target(next_truth))

    assert not losses.submit_loot(following, {"admin": first_truth["admin"]}, at=AT + timedelta(minutes=10)).lost
    assert not ObjectiveLoss.objects.filter(round=following).exists()


def test_the_same_loot_twice_loses_each_objective_once(board_target):
    found = started(board_target)
    taken = {name: digest for name, digest in TRUTH.items()}

    first = losses.submit_loot(found, taken, at=AT)
    second = losses.submit_loot(found, taken, at=AT + timedelta(minutes=1))

    assert len(first.fell) == 3 and second.fell == ()
    assert ObjectiveLoss.objects.filter(round=found).count() == 3
    assert len(lost_events(found, Viewer(staff=True))) == 3


def test_only_the_objectives_the_round_put_at_stake_can_fall(board_target):
    found = started(board_target, objectives=["board-auth-user-admin"])

    verdict = losses.submit_loot(found, [["jiwoo", TRUTH["jiwoo"]]], at=AT)

    assert not verdict.lost


def test_a_loss_is_announced_to_both_sides_and_its_attribution_only_to_staff(board_target):
    found = started(board_target)
    attack = rounds.action("act-7", AT - timedelta(seconds=30))

    losses.submit_loot(found, {"admin": TRUTH["admin"]}, actions=[attack], at=AT)

    assert lost_events(found, Viewer(sides=frozenset({"defence"})))[-1] == {"key": "board-auth-user-admin",
                                                                           "name": "게시판 관리자 계정 탈취",
                                                                           "penalty": False}
    assert lost_events(found, Viewer(staff=True))[-1]["attributed_marker"] == "act-7"


def test_the_loss_is_attributed_to_the_latest_attack_action_before_it_and_never_to_a_benign_case(board_target):
    found = started(board_target)
    actions = [rounds.action("long-before", AT - timedelta(minutes=10)),
               rounds.action("earlier", AT - timedelta(seconds=90)),
               rounds.case("customer", AT - timedelta(seconds=5), malicious=False),
               rounds.action("after", AT + timedelta(seconds=5))]

    losses.submit_loot(found, {"admin": TRUTH["admin"]}, actions=actions, at=AT)

    stored = ObjectiveLoss.objects.get(round=found, key="board-auth-user-admin")
    assert stored.attributed_marker == "earlier"
    assert (stored.earliest, stored.latest, stored.achieved_at, stored.submitted_at) == (
        None, None, actions[1].ended_at, AT)
    assert (stored.timed_by, stored.timed_marker) == ("action", "earlier")


def test_loot_with_no_attack_action_before_it_still_loses_the_objective_unattributed(board_target):
    found = started(board_target)

    losses.submit_loot(found, {"admin": TRUTH["admin"]}, at=AT)

    assert ObjectiveLoss.objects.get(round=found, key="board-auth-user-admin").attributed_marker is None


def test_every_objective_the_round_put_at_stake_starts_kept_and_shows_lost_once_it_falls(board_target):
    found = started(board_target, objectives=["board-auth-user-partial", "board-auth-user-admin"])
    before = losses.objectives(found)

    losses.submit_loot(found, {"jiwoo": TRUTH["jiwoo"]}, at=AT)

    assert [(one.key, one.state) for one in before] == [("board-auth-user-partial", "kept"),
                                                        ("board-auth-user-admin", "kept")]
    assert [(one.key, one.state, one.seen) for one in losses.objectives(found)] == [
        ("board-auth-user-partial", "lost", None), ("board-auth-user-admin", "kept", False)]


def test_a_wargame_judged_by_its_effects_takes_no_loot():
    found = rounds.opened(rounds.problem("w2"))

    with pytest.raises(errors.Conflict) as refused:
        losses.submit_loot(found, {"admin": "anything"})

    assert refused.value.code == "loot_not_taken"


def test_loot_before_the_baseline_is_taken_is_refused():
    with pytest.raises(errors.Conflict) as refused:
        losses.submit_loot(rounds.opened(rounds.problem()), {"admin": TRUTH["admin"]})

    assert refused.value.code == "round_not_started"


@pytest.mark.parametrize("value", ["not json", {}, [], [["admin"]], [{"name": "admin"}], 7])
def test_loot_that_holds_no_username_and_hash_pair_is_refused_as_a_format_error(board_target, value):
    found = started(board_target)

    with pytest.raises(errors.Invalid) as refused:
        losses.submit_loot(found, value, at=AT)

    assert (refused.value.code, refused.value.errors[0].path) == ("loot_format", "value")
    assert not ObjectiveLoss.objects.filter(round=found).exists()


def test_a_submission_that_takes_no_new_objective_is_kept_as_an_event_the_attacker_and_the_debrief_see(board_target):
    found = started(board_target)
    taken = {name: digest for name, digest in TRUTH.items()}

    losses.submit_loot(found, {"admin": "x" * 20}, at=AT)
    losses.submit_loot(found, taken, at=AT)
    losses.submit_loot(found, taken, at=AT + timedelta(minutes=1))
    with pytest.raises(errors.Invalid):
        losses.submit_loot(found, [["admin"]], at=AT)

    refusals = [event["body"] for event in log.after(found.pk, 0, Viewer(sides=frozenset({"attack"}))).events
                if event["kind"] == "loot.refused"]
    assert refusals == [{"reason": "no_match", "matched": 0, "wrong": ["admin"]}, {"reason": "already_lost", "matched": len(TRUTH)},
                        {"reason": "format", "matched": 0}]
    assert not [event for event in log.after(found.pk, 0, Viewer(sides=frozenset({"defence"}))).events
                if event["kind"] == "loot.refused"]


def test_a_submission_whose_hashes_are_blank_is_refused_as_blank_not_as_another_round_s(board_target):
    found = started(board_target)

    verdict = losses.submit_loot(found, [["admin", "<blank>"], ["jiwoo", ""], ["minsu", " NULL "]], at=AT)

    assert (verdict.lost, verdict.refused, verdict.blank) == (False, "blank_hashes", 3)
    refusals = [event["body"] for event in log.after(found.pk, 0, Viewer(sides=frozenset({"attack"}))).events
                if event["kind"] == "loot.refused"]
    assert refusals == [{"reason": "blank_hashes", "matched": 0}], (
        "review r25 A6: sqlmap's <blank> hashes were answered with 비밀번호는 라운드마다 바뀌므로")
    assert losses.submit_loot(found, {"admin": "x" * 20}, at=AT).refused == "no_match"


def test_a_refusal_counts_every_blank_row_and_names_the_blank_usernames_apart_from_the_blank_hashes(board_target):
    found = started(board_target)
    table = ("+----------+-----------+\n| username | password  |\n+----------+-----------+\n"
             "|          |           |\n|          |           |\n|          | h3        |\n"
             "| nobody   | h4        |\n+----------+-----------+\n")

    verdict = losses.submit_loot(found, table, at=AT)

    assert (verdict.refused, verdict.blank, verdict.blank_usernames) == ("blank_hashes", 2, 3), (
        "review r36 A4: 2 empty hashes and 3 empty usernames were refused as 제출한 해시 1개가 비어 있습니다.")
    assert losses.submit_loot(found, [["", "h1"], ["", "h2"]], at=AT).refused == "blank_usernames"


def test_a_paste_with_one_blank_hash_beside_a_matching_row_is_refused_with_the_count_and_loses_nothing(board_target):
    found = started(board_target)

    verdict = losses.submit_loot(found, [["admin", TRUTH["admin"]], ["jiwoo", ""]], at=AT)

    assert (verdict.lost, verdict.refused, verdict.blank, verdict.blank_usernames) == (False, "blank_hashes", 1, 0), (
        "review r37 A2: one blank hash beside admin's was accepted and the blank row silently dropped")
    assert not ObjectiveLoss.objects.filter(round=found).exists()


def test_a_paste_with_a_blank_username_beside_a_matching_row_is_refused_as_blank_usernames(board_target):
    found = started(board_target)

    verdict = losses.submit_loot(found, [["admin", TRUTH["admin"]], ["", "h2"]], at=AT)

    assert (verdict.lost, verdict.refused, verdict.blank_usernames) == (False, "blank_usernames", 1), (
        "review r37 A2: a row with a blank username read 의 해시가 맞지 않음")
    assert not ObjectiveLoss.objects.filter(round=found).exists()


def test_a_blank_field_is_refused_as_blank_even_when_the_other_rows_match_an_objective_already_lost(board_target):
    found = started(board_target)
    losses.submit_loot(found, [["admin", TRUTH["admin"]]], at=AT)

    verdict = losses.submit_loot(found, [["admin", TRUTH["admin"]], ["jiwoo", "<blank>"]], at=AT)

    assert (verdict.refused, verdict.blank) == ("blank_hashes", 1)


def test_a_refused_paste_names_each_row_s_verdict_and_judges_none_of_the_filled_rows(board_target):
    found = started(board_target)

    verdict = losses.submit_loot(found, [["admin", TRUTH["admin"]], ["", "h2"]], at=AT)

    assert [(row.username, row.verdict) for row in verdict.rows] == [("admin", "unchecked"), ("", "blank_username")]


@pytest.mark.parametrize("value", [
    "+--------+-------+\n| author | title |\n+--------+-------+\n| minseo | one   |\n| jiwoo  | two   |\n+--------+-------+\n",
    "| author | title |\n|---|---|\n| minseo | one |\n",
    "author,title\nminseo,one\njiwoo,two\n",
])
def test_a_table_with_no_username_and_hash_columns_is_refused_as_not_an_account_table(board_target, value):
    found = started(board_target)

    with pytest.raises(errors.Invalid) as refused:
        losses.submit_loot(found, value, at=AT)

    assert refused.value.code == "loot_not_accounts", "review r51 U4: author, minseo, jiwoo were read as usernames"
    refusals = [event["body"]["reason"] for event in log.after(found.pk, 0, Viewer(sides=frozenset({"attack"}))).events
                if event["kind"] == "loot.refused"]
    assert refusals == ["not_accounts"], (
        "review r55 N7: the debrief read the event's reason 'format' and said 받는 형식이 아니라서, while the console "
        "read the error's code loot_not_accounts and said 아이디와 해시 열이 없는 표")


def test_a_table_with_a_header_never_reads_the_header_as_a_row(board_target):
    found = started(board_target)
    table = f"| username | password |\n|---|---|\n| admin | {TRUTH['admin']} |\n"

    assert loot.submitted_rows(table) == [("admin", TRUTH["admin"])]
    assert loot.submitted_rows("| admin | h1 |\n| jiwoo | h2 |\n") == [("admin", "h1"), ("jiwoo", "h2")]
    assert losses.submit_loot(found, table, at=AT).lost


def stored_like_django(password: str) -> str:
    hasher = get_hasher("pbkdf2_sha256")
    digest = base64.b64encode(hashlib.sha256(password.encode()).digest()).decode()
    return f"{hasher.algorithm}${hasher.iterations}${'s' * 22}${digest}"


def sqlmap_auth_user_dump(accounts: int) -> str:
    columns = ["id", "date_joined", "email", "first_name", "is_active", "is_staff", "is_superuser", "last_login",
               "last_name", "password", "username"]
    rows = [[str(at), "2026-11-20 09:00:00.000000", f"user{at}@example.com", "", "1", "0", "0", "<blank>", "",
             stored_like_django(f"pw{at}"), f"user{at}"] for at in range(accounts)]
    widths = [max(len(row[at]) for row in [columns, *rows]) for at in range(len(columns))]
    rule = "+" + "+".join("-" * (width + 2) for width in widths) + "+"

    def line(cells):
        return "| " + " | ".join(cell.ljust(width) for cell, width in zip(cells, widths)) + " |"

    return "\n".join([rule, line(columns), rule, *map(line, rows), rule]) + "\n"


def test_a_full_sqlmap_dump_of_a_hundred_account_auth_user_table_fits_far_under_the_loot_cap():
    dump = sqlmap_auth_user_dump(100)

    assert len(dump) * 2 < loot.LONGEST_LOOT
    assert len(loot.canonicalize(dump)) == 100


def test_a_200_kb_line_of_dashes_is_refused_as_too_long_before_it_is_parsed(board_target):
    found = started(board_target)
    began = time.monotonic()

    with pytest.raises(errors.Invalid) as refused:
        losses.submit_loot(found, "|" + "-" * 200_000 + "x|", at=AT)

    assert time.monotonic() - began < 1
    assert (refused.value.code, refused.value.errors[0].path) == ("max_length", "value")
    with pytest.raises(errors.Invalid) as listed:
        losses.submit_loot(found, [["admin", "x" * 200_000]], at=AT)
    assert listed.value.code == "max_length"


def test_a_line_of_dashes_just_under_the_cap_is_read_in_linear_time(board_target):
    found = started(board_target)
    line = "|" + "-" * (loot.LONGEST_LOOT - 3) + "x|"
    began = time.monotonic()

    with pytest.raises(errors.Invalid) as refused:
        losses.submit_loot(found, line, at=AT)

    assert refused.value.code == "loot_format"
    assert time.monotonic() - began < 1, "secure review 12-08: the table rule regex backtracked quadratically"


@pytest.mark.parametrize("line, rule", [
    ("+----------+-----------+", True),
    ("|---|---|", True),
    ("| :--- | ---: |", True),
    ("-", True),
    ("|", False),
    ("+++", False),
    ("| admin | h1 |", False),
    ("|----x|", False),
    ("", False),
    ("|\t-\u3000|", True),
])
def test_a_table_rule_is_a_line_of_rule_characters_holding_at_least_one_dash(line, rule):
    assert loot.is_table_rule(line) is rule
