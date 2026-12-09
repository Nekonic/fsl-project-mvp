from datetime import datetime, timedelta, timezone

import pytest

from tests.scoring.targets import FIXTURES
from tests.scoring.test_example_judges import CHECK, loaded


@pytest.fixture(scope="module")
def check():
    return loaded(CHECK)


def parsed(check, name, **kwargs):
    return check.parse_binlog((FIXTURES / name).read_text(), **kwargs)


def credited(check, name, baseline):
    return {one.objective for one in check.credited(baseline, parsed(check, name))}


@pytest.mark.parametrize("binlog, options, objective", [
    ("corp-rogue-admin.binlog", {}, "rogue_admin"),
    ("corp-option-flip.binlog", {"users_can_register": "0"}, "option_flip"),
    ("corp-content-write.binlog", {}, "content_write"),
])
def test_each_change_is_credited_against_the_baseline(check, binlog, options, objective):
    assert objective in credited(check, binlog, {"admins": [1], "options": options, "posts": [1]})


def test_an_option_the_baseline_already_holds_is_no_change(check):
    baseline = {"admins": [1], "options": {"users_can_register": "1", "default_role": "administrator"},
                "posts": [1]}

    assert "option_flip" not in credited(check, "corp-option-flip.binlog", baseline)


def test_changes_before_the_since_mark_are_dropped(check):
    changes = parsed(check, "corp-option-flip.binlog")
    latest = max(change.at for change in changes)

    assert changes and parsed(check, "corp-option-flip.binlog", since=latest + timedelta(seconds=1)) == []


def test_each_change_carries_the_commit_time_of_its_own_transaction_to_the_microsecond(check):
    changes = parsed(check, "corp-option-flip.binlog")
    flip = next(change for change in changes
                if change.columns.get(check.COLUMNS["wp_options"]["option_name"]) == "users_can_register")

    assert flip.at == datetime(2026, 10, 4, 10, 27, 44, 344259, tzinfo=timezone.utc)
    assert changes[-1].at == datetime(2026, 10, 4, 10, 27, 54, 859688, tzinfo=timezone.utc)


def post_row(post_id, kind, status, post_type):
    verb = {"insert": "INSERT INTO", "update": "UPDATE"}[kind]
    image = {1: post_id, 8: f"'{status}'", 21: f"'{post_type}'", 6: "'t'", 5: "'x'"}
    cells = "\n".join(f"###   @{n}={image.get(n, 0)}" for n in range(1, 24))
    section = "SET" if kind == "insert" else "WHERE\n" + cells + "\n### SET"
    return f"SET TIMESTAMP=1791112159/*!*/;\n### {verb} `wordpress`.`wp_posts`\n### {section}\n{cells}\n"


def test_a_change_without_a_commit_time_keeps_the_statement_second(check):
    changes = check.parse_binlog(post_row(1, "insert", "publish", "post"))

    assert [change.at for change in changes] == [datetime.fromtimestamp(1791112159, tz=timezone.utc)]


@pytest.mark.parametrize("post_id, kind, status, post_type, objectives", [
    (40, "insert", "inherit", "revision", set()),
    (41, "insert", "auto-draft", "post", set()),
    (1, "update", "inherit", "revision", set()),
    (42, "insert", "publish", "post", {"content_write"}),
    (43, "insert", "draft", "post", {"content_write"}),
    (1, "update", "publish", "post", {"content_write"}),
])
def test_a_published_or_draft_post_is_a_content_write(check, post_id, kind, status, post_type, objectives):
    baseline = {"admins": [1], "options": {}, "posts": [1]}
    written = check.parse_binlog(post_row(post_id, kind, status, post_type))

    assert {one.objective for one in check.credited(baseline, written)} == objectives


def answering(answers):
    calls = []

    def run(argv, exit_ignored=False):
        calls.append(argv)
        return next((output for needle, output in answers.items() if needle in argv[-1]), "")

    run.calls = calls
    return run


STATE = {"wp_usermeta": "1\n", "wp_options": "users_can_register\t0\ndefault_role\tsubscriber\n", "wp_posts": "2\n3\n"}
SNAPSHOT = {"admins": [1], "options": {"users_can_register": "0", "default_role": "subscriber"}, "posts": [2, 3]}


def test_the_snapshot_reads_admins_options_and_published_posts_with_the_password_in_the_environment(check):
    run = answering(STATE)

    assert check.snapshot(run) == SNAPSHOT
    assert all(argv[:3] == ["env", "MYSQL_PWD=wordpress", "mysql"] for argv in run.calls)
    assert not any(part.startswith("-p") for argv in run.calls for part in argv[:-1])
    assert all(argv[-1].lstrip().upper().startswith("SELECT") for argv in run.calls)


def test_the_snapshot_skips_the_client_s_own_warning_line(check):
    warning = "mysql: [Warning] Using a password on the command line interface can be insecure.\n"

    assert check.snapshot(answering({table: warning + rows for table, rows in STATE.items()})) == SNAPSHOT


@pytest.mark.parametrize("needle", ["wp_usermeta", "wp_posts"])
def test_the_snapshot_fails_loud_on_any_other_stray_line(check, needle):
    with pytest.raises(check.Unreadable):
        check.snapshot(answering({**STATE, needle: "some unexpected diagnostic\n" + STATE[needle]}))


def test_a_database_that_cannot_be_read_leaves_no_snapshot(check):
    def refused(argv, exit_ignored=False):
        raise check.Unreadable("corp-db mysql exited 1: ERROR 2002 (HY000): Can't connect")

    with pytest.raises(check.Unreadable):
        check.snapshot(refused)
