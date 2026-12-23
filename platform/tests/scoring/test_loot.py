import json
import time
from datetime import datetime, timedelta, timezone

import pytest

from cr import errors
from scoring import baseline as baselines
from scoring import loot, losses
from scoring.models import ObjectiveLoss
from telemetry import events as log
from telemetry.events import Viewer
from tests import examples, rounds
from tests.scoring.targets import TRUTH, w1_target

pytestmark = pytest.mark.django_db

AT = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
ADMIN = ["admin", TRUTH["admin"]]
ATTACKER, DEFENDER = (Viewer(sides=frozenset({side})) for side in ("attack", "defence"))


def started(objectives=(), truth=TRUTH):
    found = rounds.opened(rounds.problem(objectives=objectives), started=AT - timedelta(minutes=30))
    baselines.take_baseline(found, w1_target(truth))
    return found


def told(found, viewer, kind):
    return [event["body"] for event in log.after(found.pk, 0, viewer).events if event["kind"] == kind]


def test_loot_loses_each_objective_once_in_its_own_round_and_both_sides_hear_of_it():
    old = started(truth={**TRUTH, "admin": "pbkdf2_sha256$1$old$old="})
    found = started(objectives=["board-auth-user-admin", "board-auth-user-full"])
    attack = rounds.action("act-7", AT - timedelta(seconds=30))

    first = losses.submit_loot(found, [ADMIN, ["jiwoo", "cracked"]], actions=[attack], at=AT)
    again = losses.submit_loot(found, [ADMIN], at=AT)

    assert [one.key for one in first.fell] == ["board-auth-user-admin"]
    assert [(row.username, row.verdict) for row in first.rows] == [("admin", "matched"), ("jiwoo", "wrong")]
    assert (again.fell, again.refused, again.matched) == ((), "already_lost", 1)
    assert [(one.key, one.state, one.penalty) for one in losses.objectives(found)] == [
        ("board-auth-user-admin", "lost", False), ("board-auth-user-full", "kept", False)]
    heard = {"key": "board-auth-user-admin", "name": "게시판 관리자 계정 탈취", "penalty": False}
    assert told(found, DEFENDER, "objective.lost") == told(found, ATTACKER, "objective.lost") == [heard]
    assert told(found, Viewer(staff=True), "objective.lost") == [{**heard, "attributed_marker": "act-7"}]
    assert losses.submit_loot(old, [ADMIN], at=AT).refused == "no_match"
    assert [lost.round for lost in ObjectiveLoss.objects.all()] == [found]


FLAG, OLD_FLAG = "FLAG{0123456789abcdef0123456789abcdef}", "FLAG{ffffffffffffffffffffffffffffffff}"


@pytest.mark.parametrize("value", [FLAG, f" {FLAG}\n", f"flag: {FLAG}", f"/flag.txt says {FLAG}, {FLAG}", {"flag": FLAG}])
def test_a_flag_is_read_by_its_shape_wherever_it_stands_in_the_text(value):
    found = started(objectives=["board-auth-user-partial"], truth={"flag": FLAG})

    assert [one.key for one in losses.submit_loot(found, value, at=AT).fell] == ["board-auth-user-partial"]


def test_a_wrong_flag_is_judged_wrong_and_2_flags_or_none_are_no_readable_loot():
    found = started(objectives=["board-auth-user-partial"], truth={"flag": FLAG})

    verdict = losses.submit_loot(found, OLD_FLAG, at=AT)

    assert (verdict.fell, verdict.refused, [(row.username, row.verdict) for row in verdict.rows]) == (
        (), "no_match", [("flag", "wrong")])
    for unread in (f"{FLAG} {OLD_FLAG}", "FLAG{0123}", FLAG.upper()):
        with pytest.raises(errors.Invalid) as refused:
            losses.submit_loot(found, unread, at=AT)
        assert refused.value.code in ("loot_format", "loot_not_accounts")


@pytest.mark.parametrize("value, rows", [
    (json.dumps({"admin": TRUTH["admin"], "flag": FLAG}), {("admin", "matched"), ("flag", "matched")}),
    (json.dumps({"admin": "wrong", "note": f"it says {FLAG}"}), {("admin", "wrong"), ("note", "wrong"), ("flag", "matched")}),
    (json.dumps({"admin": TRUTH["admin"], "flag": OLD_FLAG}), {("admin", "matched"), ("flag", "wrong")}),
    (json.dumps({"username": "flag", "hash": FLAG}), {("flag", "matched")}),
    (json.dumps({"flag": f"{FLAG}\n"}), {("flag", "matched")})])
def test_accounts_sent_with_a_flag_are_judged_beside_it(value, rows):
    truth = {**TRUTH, "flag": FLAG}

    assert {(row.username, row.verdict) for row in loot.checked_rows(loot.flag_read(value, truth), truth)} == rows


def test_a_flag_sent_to_a_target_that_holds_accounts_is_no_account():
    with pytest.raises(errors.Invalid):
        losses.submit_loot(started(truth={**TRUTH, "admin": FLAG}), FLAG, at=AT)


@pytest.mark.parametrize("value, refused, blank, nameless, rows, event", [
    pytest.param({"admin": "admin1234"}, "no_match", 0, 0, ["wrong"], {"reason": "no_match", "matched": 0, "wrong": ["admin"]},
                 id="a cracked password"),
    pytest.param([ADMIN, ["jiwoo", ""], ["minseo", " NULL "], ["a", "<blank>"], ["b", "none"]], "blank_hashes", 4, 0,
                 ["unchecked", *["blank_hash"] * 4], {"reason": "blank_hashes", "matched": 0}, id="blank hashes beside a match"),
    pytest.param([ADMIN, [" ", "h2"]], "blank_usernames", 0, 1, ["unchecked", "blank_username"],
                 {"reason": "blank_usernames", "matched": 0}, id="a blank username beside a match"),
    pytest.param("| username | password |\n|---|---|\n|  |  |\n|  | h3 |\n| nobody | h4 |\n", "blank_hashes", 1, 2,
                 ["blank_username", "blank_username", "unchecked"], {"reason": "blank_hashes", "matched": 0}, id="both"),
])
def test_loot_that_takes_nothing_says_why_of_each_row_and_tells_the_attacker_only(value, refused, blank, nameless, rows, event):
    found = started()

    verdict = losses.submit_loot(found, value, at=AT)

    assert (verdict.lost, verdict.refused, verdict.blank, verdict.blank_usernames) == (False, refused, blank, nameless)
    assert [row.verdict for row in verdict.rows] == rows
    assert (told(found, ATTACKER, "loot.refused"), told(found, DEFENDER, "loot.refused")) == ([event], [])
    assert not ObjectiveLoss.objects.exists()


SQLMAP_POSTS = "+--------+-------+\n| author | title |\n+--------+-------+\n| jiwoo  | two   |\n+--------+-------+\n"


@pytest.mark.parametrize("value, code, reason", [
    *((value, "loot_format", "format") for value in ("not json", {}, [], [["admin"]], [{"name": "admin"}], 7, "one\ntwo\n")),
    *((value, "loot_not_accounts", "not_accounts") for value in (SQLMAP_POSTS, "| author | title |\n|---|---|\n", "author,title\njiwoo,two\n",
                                                                 "| username | title |\n|---|---|\n| jiwoo | two |\n")),
])
def test_loot_that_holds_no_account_is_refused_by_what_it_is(value, code, reason):
    found = started()

    with pytest.raises(errors.Invalid) as refused:
        losses.submit_loot(found, value, at=AT)

    assert (refused.value.code, refused.value.errors[0].path) == (code, "value")
    assert told(found, ATTACKER, "loot.refused") == [{"reason": reason, "matched": 0}]


@pytest.mark.parametrize("typed", [
    "minseo,{0}", "minseo:{0}", 'jiwoo,{1}\n"minseo", "{0}"\n', "minseo,argon2$argon2id$v=19$m=102400,t=2,p=8$c2FsdA$aGFzaA",
    "minseo,5f4dcc3b5aa765d61d8327deb882cf99", "minseo:$P$BnO1pQ8mN2vYy3a5kq0Wm9aM7Yk3xs/",
    "minseo,$wp$2y$10$Wq0yTjz4s1uJx8bq3m9k4eM0p5r7t9v1x3z5B7D9F1H3J5L7N9P1R"])
def test_an_account_typed_by_hand_as_a_name_and_its_hash_needs_no_header_line(typed):
    text = typed.format(TRUTH["minseo"], TRUTH["jiwoo"])
    truth = {**TRUTH, "minseo": text.strip().rpartition("minseo")[2].strip(' ,:"')}

    verdict = losses.submit_loot(started(truth=truth), text, at=AT)

    assert {row.verdict for row in verdict.rows} == {"matched"} and verdict.matched == len(text.strip().splitlines())


@pytest.mark.parametrize("header", ["아이디,해시", "id,hash", '"id", "hash"', "login:hash"])
def test_a_header_over_accounts_typed_by_hand_is_no_row_of_them_whatever_it_calls_its_columns(header):
    text = f"{header}\nminseo,{TRUTH['minseo']}\njiwoo,{TRUTH['jiwoo']}\n"

    verdict = losses.submit_loot(started(), text, at=AT)

    assert [(row.username, row.verdict) for row in verdict.rows] == [("minseo", "matched"), ("jiwoo", "matched")]


@pytest.mark.parametrize("value", ["id,hash\njiwoo,two\n", "id,name,hash\n1,minseo,{0}\n", "id,hash\nminseo,{0}\njiwoo,two\n"])
def test_a_table_under_such_a_header_that_holds_more_than_names_and_hashes_is_still_refused(value):
    with pytest.raises(errors.Invalid) as refused:
        losses.submit_loot(started(), value.format(TRUTH["minseo"]), at=AT)

    assert refused.value.code == "loot_not_accounts"


DJANGO, ARGON2, WORDPRESS = TRUTH["minseo"], "argon2$argon2id$v=19$m=102400,t=2,p=8$c2FsdA$aGFzaA", "$P$BnO1pQ8mN2vYy3a5kq0Wm9aM7Yk3xs/"


@pytest.mark.parametrize("row", [
    f"1,minseo,{DJANGO}", f"1,{DJANGO},minseo", f"minseo,{DJANGO},1", f"1:minseo:{DJANGO}", f"1,minseo,m@example.com,{WORDPRESS}",
    f"1,minseo,{ARGON2}", f"minseo,{ARGON2},1", f"minseo,{WORDPRESS},{WORDPRESS}", "1,minseo,5f4dcc3b5aa765d61d8327deb882cf99"])
def test_rows_of_more_than_a_name_and_a_hash_with_no_header_are_told_the_form_and_not_that_a_hash_is_wrong(row):
    for text in (row, f"{row}\n{row}\n"):
        with pytest.raises(errors.Invalid) as refused:
            losses.submit_loot(started(), text, at=AT)

        assert refused.value.code == "loot_format"


@pytest.mark.parametrize("value, code", [
    pytest.param("|" + "-" * 65_534 + "x|", "max_length", id="text"), pytest.param([["admin", "x" * 65_536]], "max_length", id="rows"),
    pytest.param("|" + "-" * 65_533 + "x|", "loot_format", id="just under")])
def test_a_paste_past_64_kib_is_refused_and_one_just_under_is_read_in_linear_time(value, code):
    found = started()
    began = time.process_time()

    with pytest.raises(errors.Invalid) as refused:
        losses.submit_loot(found, value, at=AT)

    assert refused.value.code == code and time.process_time() - began < 1


def test_a_sqlmap_dump_of_a_hundred_accounts_is_taken_whole():
    truth = {f"user{n}": f"pbkdf2_sha256$1000000${'s' * 22}${n:043}=" for n in range(100)} | {"admin": TRUTH["admin"]}
    columns = ("id", "date_joined", "email", "first_name", "last_name", "is_staff", "last_login", "password", "username")
    lines = [f"| {n} | 2026-11-20 09:00:00.000000 | {name}@example.com |  |  | 0 | <blank> | {digest} | {name:<150} |"
             for n, (name, digest) in enumerate(truth.items())]

    verdict = losses.submit_loot(started(truth=truth), "\n".join([f"| {' | '.join(columns)} |", "|---|", *lines]), at=AT)

    assert verdict.matched == 101 and len(verdict.fell) == 3


@pytest.mark.parametrize("wargame, code", [("w2", "loot_not_taken"), ("w1", "round_not_started")])
def test_a_round_with_no_values_to_match_takes_no_loot(wargame, code):
    examples.judged_by_changes_alone("w2")
    with pytest.raises(errors.Conflict) as refused:
        losses.submit_loot(rounds.opened(rounds.problem(wargame)), [ADMIN])

    assert refused.value.code == code


@pytest.mark.parametrize("text, shown", [
    ("| admin | ab c/d= |", "| admin | ******* |"),
    ("next=ab%20c%2Fd%3D&q=ab+c%2Fd%3D", "next=*************&q=***********"),
    ('{"h": "ab c\\/d="}', '{"h": "********"}'),
    ("ab c/d=longer ab c/d=", "************* *******"),
    ("[1] ab c/d", "[1] ab c/d"),
])
def test_a_stored_value_is_hidden_in_every_encoding_at_its_own_length_and_a_longer_one_whole(text, shown):
    assert baselines.redact(text, {"admin": "ab c/d=", "jiwoo": "ab c/d=longer", "admins": [1], "none": None, "empty": ""}) == shown


def test_an_answer_takes_the_values_it_holds_wherever_they_stand_in_the_page():
    page = f'<td class="title"><a href="/?vid=1" title="admin:{TRUTH["admin"]}">admin:{TRUTH["admin"]}</a></td>'

    assert baselines.takes({"judge": "values_any", "min_matched": 1}, page, TRUTH)
    assert baselines.takes({"judge": "values_account", "account": "admin"}, page, TRUTH)
    assert not baselines.takes({"judge": "values_all", "coverage": 1.0}, page, TRUTH)
    assert not baselines.takes({"judge": "values_any", "min_matched": 1}, page.replace(TRUTH["admin"], ""), TRUTH)
