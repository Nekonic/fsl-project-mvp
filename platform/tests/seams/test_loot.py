from pathlib import Path

import pytest

from scoring import loot

SQLMAP_DUMP = (Path(__file__).resolve().parents[1] / "fixtures/sqlmap-orderby-dump.out").read_text()
DUMP_ROWS = [line for line in SQLMAP_DUMP.splitlines() if line.startswith("| ")]
DUMPED = {
    ("admin", "pbkdf2_sha256$260000$NzjS44iZXo36rs43PeMe1a$GAGObvRNjv8oeVlJZjdQhjXkw5y2rjnEt5Pgtry3vLI="),
    ("jiwoo", "pbkdf2_sha256$260000$qlyC5jWXiy2xOOq62CRP7v$AN0icP51NM0zIkRBTb3HQKuXWtpz0faJwK+xWsPY8yc="),
    ("minseo", "pbkdf2_sha256$260000$UNz69g527hJj0fXMo9rq7d$foxacxncYYEP2gnJdOpeSldynlbyrnlzU8mDp8/8DzM="),
}
TRUTH = dict(DUMPED)


@pytest.mark.parametrize("pasted, read", [
    (SQLMAP_DUMP, DUMPED),
    ("\n".join(SQLMAP_DUMP.splitlines()[-30:]), DUMPED),
    ("\n".join(DUMP_ROWS), DUMPED),
    ("\n".join(line for line in DUMP_ROWS if "username" not in line), DUMPED),
    ("| minseo   | h1 |", {("minseo", "h1")}),
    ("+--+\n| id | password | username  |\n+--+\n| 1  | h1  | admin |\n| 2  | <blank>  | jiwoo |\n",
     {("admin", "h1"), ("jiwoo", "<blank>")}),
    ('username,password\nadmin,h1\n"jiwoo","h,2"\n', {("admin", "h1"), ("jiwoo", "h,2")}),
    ('{"admin": "h1"}', {("admin", "h1")}),
    ('[{"username": "admin", "hash": "h1"}]', {("admin", "h1")}),
    ([{"username": "admin", "hash": "h1"}, {"username": "jiwoo", "password": "h2"}, ["minseo", "h3"], {"x": 1}, 7],
     {("admin", "h1"), ("jiwoo", "h2"), ("minseo", "h3")}),
    ("garbage", set()),
    ("| a | b | c |\n| d | e | f |", set()),
], ids=["whole-output", "last-thirty-lines", "no-borders", "no-header", "one-row", "columns-in-any-order", "csv", "json-object",
        "json-list", "api-rows", "garbage", "no-known-column"])
def test_a_dump_is_read_in_every_form_a_learner_pastes_it(pasted, read):
    assert loot.canonicalize(pasted) == read


def test_only_the_exact_stored_hash_takes_an_account_and_every_other_row_is_told_why_it_does_not():
    rows = loot.checked_rows([["admin", TRUTH["admin"]], ["jiwoo", TRUTH["admin"]], ["minseo", "minseo1234"],
                              ["minsu", "<blank>"], ["", "h4"], ["", ""]], TRUTH)

    assert [(row.username, row.verdict) for row in rows] == [
        ("admin", loot.ROW_MATCHED), ("jiwoo", loot.ROW_WRONG), ("minseo", loot.ROW_WRONG),
        ("minsu", loot.ROW_BLANK_HASH), ("", loot.ROW_BLANK_USERNAME), ("", loot.ROW_BLANK_USERNAME)]
    assert loot.blanks(rows) == (2, 2)


@pytest.mark.parametrize("taken, fired", [
    (set(), []),
    ({"jiwoo"}, ["partial"]),
    ({"admin"}, ["partial", "admin"]),
    ({"admin", "jiwoo"}, ["partial", "admin"]),
    (set(TRUTH), ["partial", "admin", "full"]),
])
def test_an_objective_falls_only_to_the_accounts_its_judge_asks_for(taken, fired):
    spec = {"tiers": [{"key": "partial", "judge": "values_any", "min_matched": 1},
                      {"key": "admin", "judge": "values_account", "account": "admin"},
                      {"key": "full", "judge": "values_all", "coverage": 1.0}]}

    tiers, coverage = loot.tiers_fired(spec, taken, TRUTH)

    assert [tier["key"] for tier in tiers] == fired and coverage == pytest.approx(len(taken) / 3)
