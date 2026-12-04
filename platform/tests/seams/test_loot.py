from pathlib import Path

import pytest

from cr.config import GroundTruthConfig
from scoring import loot

BOARD = GroundTruthConfig(board_port=8000)
READ = "/internal/auth-users"

TRUTH = {
    "admin": "pbkdf2_sha256$600000$aaa$AAAADMIN=",
    "jiwoo": "pbkdf2_sha256$600000$bbb$BBBJIWOO=",
    "minseo": "pbkdf2_sha256$600000$ccc$CCCMINSEO=",
}

SPEC = {
    "secret": {"read_path": "/internal/auth-users"},
    "tiers": [
        {"key": "board-auth-user-partial", "name": "partial", "difficulty": 2,
         "min_matched": 1},
        {"key": "board-auth-user-admin", "name": "admin", "difficulty": 4,
         "account": "admin"},
        {"key": "board-auth-user-full", "name": "full", "difficulty": 5,
         "coverage": 1.0},
    ],
}


def test_canonicalize_accepts_dicts_pairs_and_mappings():
    pairs = loot.canonicalize([{"username": "admin", "hash": "h1"},
                               {"username": "jiwoo", "password": "h2"},
                               ["minseo", "h3"]])
    assert pairs == {("admin", "h1"), ("jiwoo", "h2"), ("minseo", "h3")}
    assert loot.canonicalize({"admin": "h1"}) == {("admin", "h1")}
    assert loot.canonicalize("garbage") == set()
    assert loot.canonicalize([{"username": "admin"}, 7, None]) == set()


SQLMAP_DUMP = (Path(__file__).resolve().parents[1] / "fixtures" / "sqlmap-orderby-dump.out").read_text()
DUMPED = {
    ("admin", "pbkdf2_sha256$260000$NzjS44iZXo36rs43PeMe1a$GAGObvRNjv8oeVlJZjdQhjXkw5y2rjnEt5Pgtry3vLI="),
    ("jiwoo", "pbkdf2_sha256$260000$qlyC5jWXiy2xOOq62CRP7v$AN0icP51NM0zIkRBTb3HQKuXWtpz0faJwK+xWsPY8yc="),
    ("minseo", "pbkdf2_sha256$260000$UNz69g527hJj0fXMo9rq7d$foxacxncYYEP2gnJdOpeSldynlbyrnlzU8mDp8/8DzM="),
}


def test_the_table_sqlmap_prints_is_read_from_its_whole_output():
    assert loot.canonicalize(SQLMAP_DUMP) == DUMPED


def test_the_table_sqlmap_prints_is_read_from_the_last_thirty_lines_and_without_borders():
    last_thirty = "\n".join(SQLMAP_DUMP.splitlines()[-30:])
    assert loot.canonicalize(last_thirty) == DUMPED
    rows_only = "\n".join(line for line in SQLMAP_DUMP.splitlines() if line.startswith("| "))
    assert loot.canonicalize(rows_only) == DUMPED


def test_the_columns_are_found_by_their_names_in_any_order():
    table = ("+----+----------+-----------+\n| id | password | username  |\n+----+----------+-----------+\n"
             "| 1  | h1       | admin     |\n| 2  | <blank>  | jiwoo     |\n+----+----------+-----------+\n")
    assert loot.canonicalize(table) == {("admin", "h1"), ("jiwoo", "<blank>")}
    assert loot.blank_hashes(table) == 1


def test_csv_and_json_text_are_read_too():
    assert loot.canonicalize("username,password\nadmin,h1\n\"jiwoo\",\"h,2\"\n") == {("admin", "h1"), ("jiwoo", "h,2")}
    assert loot.canonicalize('{"admin": "h1"}') == {("admin", "h1")}
    assert loot.canonicalize('[{"username": "admin", "hash": "h1"}]') == {("admin", "h1")}
    assert loot.canonicalize("| a | b | c |\n| d | e | f |") == set()


def test_sqlmap_s_rows_pasted_without_the_header_are_read_by_position_as_sqlmap_prints_them():
    rows_only = "\n".join(line for line in SQLMAP_DUMP.splitlines() if line.startswith("| ") and "username" not in line)
    assert loot.canonicalize(rows_only) == DUMPED, (
        "review r39 2.8: round 1030's learner pasted sqlmap's rows without the header line and was refused")
    assert loot.canonicalize("| minseo   | h1 |") == {("minseo", "h1")}


def test_matched_requires_the_exact_stored_hash():
    submitted = [{"username": "admin", "hash": TRUTH["admin"]},
                 {"username": "jiwoo", "hash": "pbkdf2_sha256$600000$bbb$WRONG="},
                 {"username": "minseo", "password": "minseo1234"}]
    assert loot.matched(submitted, TRUTH) == {"admin"}


@pytest.mark.parametrize("taken, keys, share", [
    ({"jiwoo"}, ["board-auth-user-partial"], 1 / 3),
    ({"admin"}, ["board-auth-user-partial", "board-auth-user-admin"], 1 / 3),
    (set(TRUTH), ["board-auth-user-partial", "board-auth-user-admin", "board-auth-user-full"], 1.0),
])
def test_the_tiers_fired_follow_what_was_taken(taken, keys, share):
    fired, coverage = loot.tiers_fired(SPEC, taken, TRUTH)
    assert [t["key"] for t in fired] == keys
    assert coverage == pytest.approx(share)


def test_ground_truth_rejects_a_body_that_is_not_a_username_map():
    from sandbox.runner import Ran

    with pytest.raises(loot.GroundTruthUnavailable):
        loot.ground_truth(READ, BOARD, inside=lambda argv, stdin=None, timeout=60.0: Ran(0, '[{"username": "admin"}]'))


def test_without_a_way_inside_the_board_there_is_no_ground_truth():
    with pytest.raises(loot.GroundTruthUnavailable):
        loot.ground_truth(READ, BOARD, inside=None)


def test_on_the_range_host_the_ground_truth_is_read_inside_the_board_s_own_container():
    from sandbox.runner import Ran

    seen = []

    def inside(argv, stdin=None, timeout=60.0):
        seen.append(argv)
        return Ran(0, '{"admin": "h1"}')

    assert loot.ground_truth(READ, BOARD, inside=inside) == {"admin": "h1"}
    assert seen[0][:2] == ["python", "-c"] and seen[0][3] == "http://127.0.0.1:8000/internal/auth-users", (
        "the board's network is internal to its slot, so the platform reads it through docker exec")


def test_a_board_that_cannot_be_reached_from_inside_is_unavailable_ground_truth():
    from sandbox.runner import RangeUnavailable

    def inside(argv, stdin=None, timeout=60.0):
        raise RangeUnavailable("ssh: connect timed out")

    with pytest.raises(loot.GroundTruthUnavailable) as refused:
        loot.ground_truth(READ, BOARD, inside=inside)
    assert refused.value.code == "ground_truth_unavailable"


def test_one_parse_classifies_every_row_as_sent_before_any_objective_is_checked():
    submitted = [["admin", TRUTH["admin"]], ["jiwoo", "wrong"], ["minsu", "<blank>"], ["", "h4"], ["", ""]]

    rows = loot.checked_rows(submitted, TRUTH)

    assert [(row.username, row.verdict) for row in rows] == [
        ("admin", loot.ROW_MATCHED), ("jiwoo", loot.ROW_WRONG), ("minsu", loot.ROW_BLANK_HASH),
        ("", loot.ROW_BLANK_USERNAME), ("", loot.ROW_BLANK_USERNAME)], (
        "review r37 A2: blank rows were counted after the paste was judged, so a fall skipped the blank check")
    assert loot.blanks(rows) == (2, 2)
