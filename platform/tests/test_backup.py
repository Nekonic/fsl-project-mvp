import importlib.util
import io
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import tarfile
import threading
from contextlib import closing
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

ROWS = {
    "training_allocation": 3,
    "training_action": 5,
    "telemetry_detection": 7,
    "training_customerrequest": 4,
    "scoring_objective": 2,
    "training_ruleset": 1,
    "training_disabledrule": 0,
}


def load_backup():
    loader = SourceFileLoader("backup", str(ROOT / "bin/backup"))
    module = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("backup", loader)
    )
    loader.exec_module(module)
    return module


@pytest.fixture
def backup(tmp_path, monkeypatch, capsys):
    module = load_backup()
    backups = tmp_path / "backups"
    monkeypatch.setattr(module, "BACKUPS", backups)
    monkeypatch.delenv("CR_PLATFORM_EXEC", raising=False)
    monkeypatch.delenv("CR_STORE_EXEC", raising=False)
    monkeypatch.delenv("CR_PROBES_EXEC", raising=False)
    monkeypatch.delenv("CR_CERTIFICATES_EXEC", raising=False)

    def invoke(*asked):
        monkeypatch.setattr(sys, "argv", ["backup", *(asked or ("--sqlite",))])
        module.main()
        return capsys.readouterr().out

    def kept():
        return sorted(path.name for path in backups.iterdir()) if backups.exists() else []

    invoke.module = module
    invoke.kept = kept
    return invoke


def made_store(path):
    with closing(sqlite3.connect(path)) as db:
        for table, count in ROWS.items():
            db.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, note TEXT)")
            db.executemany(
                f"INSERT INTO {table} (note) VALUES (?)",
                [(f"{table} {n}",) for n in range(count)],
            )
        db.commit()
    return path


def snapshot_of(module, store):
    image = io.BytesIO()
    module.snapshot(str(store), image)
    return image.getvalue()


def read(image, query):
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(image)
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        return db.execute(query).fetchall()


def dump(path):
    with closing(sqlite3.connect(path)) as db:
        return list(db.iterdump())


def answering(monkeypatch, tmp_path, data):
    answer = tmp_path / "answer"
    answer.write_bytes(data)
    monkeypatch.setenv("CR_PLATFORM_EXEC", shlex.join(["cat", str(answer)]))


def failure(backup):
    with pytest.raises(SystemExit) as failed:
        backup()
    assert isinstance(failed.value.code, str) and failed.value.code, (
        "SystemExit with a message exits 1 and says why; anything else can "
        "look like success to a script that runs this"
    )
    return failed.value.code


def test_a_writer_holding_a_transaction_open_is_neither_waited_for_nor_copied(
    backup, tmp_path
):
    store = made_store(tmp_path / "db.sqlite3")
    writer = sqlite3.connect(store, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("INSERT INTO training_allocation (note) VALUES ('not committed')")

    image = snapshot_of(backup.module, store)

    writer.execute("COMMIT")
    writer.close()
    assert read(image, "SELECT count(*) FROM training_allocation") == [(3,)]
    assert read(snapshot_of(backup.module, store), "SELECT count(*) FROM training_allocation") == [(4,)], (
        "the snapshot left a lock behind and the platform's next write waited on it")


def test_a_writer_already_writing_into_the_file_is_waited_out_not_copied_half_done(
    backup, tmp_path
):
    store = tmp_path / "db.sqlite3"
    with closing(sqlite3.connect(store)) as db:
        db.execute("CREATE TABLE training_allocation (id INTEGER PRIMARY KEY, label TEXT)")
        db.executemany(
            "INSERT INTO training_allocation (label) VALUES (?)", [("committed",)] * 3000
        )
        db.commit()
    writer = sqlite3.connect(store, isolation_level=None)
    writer.execute("PRAGMA cache_size = 1")
    writer.execute("BEGIN")
    writer.execute("UPDATE training_allocation SET label = printf('%0200d', id)")

    taken = {}
    taking = threading.Thread(
        target=lambda: taken.update(image=snapshot_of(backup.module, store)),
        daemon=True,
    )
    taking.start()
    taking.join(0.5)
    waited = taking.is_alive()
    writer.execute("ROLLBACK")
    writer.close()
    taking.join(10)

    assert waited, "the writer had already spilled into the file, so a copy made now is half its work"
    assert read(taken["image"], "SELECT label, count(*) FROM training_allocation GROUP BY label") == [
        ("committed", 3000)]


def test_a_platform_reached_some_other_way_is_backed_up_the_same(
    backup, tmp_path, monkeypatch
):
    store = made_store(tmp_path / "db.sqlite3")
    monkeypatch.chdir(ROOT / "platform")
    monkeypatch.setenv("DJANGO_DB_PATH", str(store))
    monkeypatch.setenv("CR_DB_HOST", "")
    monkeypatch.setenv("CR_PLATFORM_EXEC", shlex.join([sys.executable, "-"]))

    printed = backup()

    [kept] = backup.module.BACKUPS.iterdir()
    assert re.fullmatch(r"db-\d{8}T\d{6}\+0900\.sqlite3", kept.name)
    assert str(kept) in printed
    assert dump(kept) == dump(store)


def test_a_database_holding_none_of_the_platform_s_tables_is_not_kept(
    backup, monkeypatch, tmp_path
):
    other = tmp_path / "other.sqlite3"
    with closing(sqlite3.connect(other)) as db:
        db.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, note TEXT)")
        db.execute("INSERT INTO notes (note) VALUES ('not the platform')")
        db.commit()
    answering(monkeypatch, tmp_path, other.read_bytes())

    said = failure(backup)

    assert "not the platform's store" in said
    assert backup.kept() == []


@pytest.mark.parametrize("name", ["db-20260925T000000Z.sqlite3", "store-20261126T000000Z.pgdump"])
def test_backups_stay_out_of_git(name):
    listed = load_backup().BACKUPS / name

    ignored = subprocess.run(
        ["git", "check-ignore", "-q", str(listed.relative_to(ROOT))], cwd=ROOT
    )

    assert ignored.returncode == 0, f"{listed.parent.name}/ is not ignored"


@pytest.mark.parametrize("answer", [
    b"",
    b"Traceback (most recent call last):\n",
    b"a warning printed ahead of the image\nSQLite format 3\x00",
], ids=["nothing", "text", "text-before-the-image"])
def test_an_answer_that_is_not_the_store_is_not_kept(
    backup, monkeypatch, tmp_path, answer
):
    answering(monkeypatch, tmp_path, answer)

    failure(backup)

    assert backup.kept() == []


def test_a_snapshot_failing_integrity_check_is_not_kept(backup, monkeypatch, tmp_path):
    store = made_store(tmp_path / "db.sqlite3")
    with closing(sqlite3.connect(store)) as db:
        db.execute("CREATE INDEX detection_note ON telemetry_detection (note)")
        db.commit()
        db.execute("PRAGMA writable_schema = ON")
        db.execute("DELETE FROM sqlite_master WHERE name = 'detection_note'")
        db.commit()
    answering(monkeypatch, tmp_path, store.read_bytes())

    said = failure(backup)

    assert "integrity_check" in said
    assert backup.kept() == []


def test_nothing_is_named_like_a_backup_until_it_has_passed_the_check(
    backup, monkeypatch, tmp_path
):
    answering(monkeypatch, tmp_path, made_store(tmp_path / "db.sqlite3").read_bytes())
    present_while_checking = []
    check = backup.module.check

    def watched(path):
        present_while_checking.extend(entry.name for entry in path.parent.iterdir())
        return check(path)

    monkeypatch.setattr(backup.module, "check", watched)

    backup()

    assert present_while_checking
    assert not [name for name in present_while_checking if name.endswith(".sqlite3")]
    assert len(backup.kept()) == 1 and backup.kept()[0].endswith(".sqlite3")


def test_a_store_that_keeps_arriving_is_kept_however_long_the_whole_takes(
    backup, monkeypatch, tmp_path
):
    store = made_store(tmp_path / "db.sqlite3")
    size = store.stat().st_size
    monkeypatch.setattr(backup.module, "TIMEOUT", 2.0)
    monkeypatch.setenv("CR_PLATFORM_EXEC", shlex.join([
        "sh", "-c",
        f"for skip in 0 1 2 3 4 5; do sleep 0.5; dd if={shlex.quote(str(store))} bs={size // 6} "
        f"skip=$skip count=1 2>/dev/null; done; "
        f"dd if={shlex.quote(str(store))} bs={size // 6} skip=6 2>/dev/null",
    ]))

    printed = backup()

    assert f"{size} bytes" in printed, (
        "a store of gigabytes takes minutes to cross ssh; only silence is given up on"
    )
    assert dump(backup.module.BACKUPS / backup.kept()[0]) == dump(store)


def test_a_way_in_that_answers_without_reading_the_program_is_still_heard(backup):
    read_end, write_end = os.pipe()
    os.close(read_end)
    stdin = os.fdopen(write_end, "wb")

    backup.module.hand_over(stdin, b"program" * 10000)

    assert stdin.closed, (
        "a command that answers from elsewhere and never reads the program, like the "
        "tests' cat, must not turn the backup into a broken pipe; its output decides"
    )


def test_a_new_backup_leaves_the_newest_keep_and_any_backup_named_by_hand(backup, monkeypatch, tmp_path):
    answering(monkeypatch, tmp_path, made_store(tmp_path / "db.sqlite3").read_bytes())
    backups = backup.module.BACKUPS
    backups.mkdir()
    for name in ("db-20261001T000000Z.sqlite3", "db-20261002T000000Z.sqlite3", "db-20261014-pre-p6.sqlite3"):
        (backups / name).write_bytes(b"older")
    monkeypatch.setattr(sys, "argv", ["backup", "--sqlite", "--keep", "2"])

    backup.module.main()

    left = backup.kept()
    assert "db-20261002T000000Z.sqlite3" in left and "db-20261014-pre-p6.sqlite3" in left and len(left) == 3, (
        f"six 6 GB copies piled up locally; --keep 2 leaves the new one and the newest older one, "
        f"and never a backup someone named by hand: {left}"
    )


def test_the_snapshot_leaves_the_space_of_deleted_rows_behind(backup, tmp_path):
    store = made_store(tmp_path / "db.sqlite3")
    with closing(sqlite3.connect(store)) as db:
        db.executemany("INSERT INTO telemetry_detection (note) VALUES (?)", [("x" * 1000,)] * 2000)
        db.commit()
        db.execute("DELETE FROM telemetry_detection")
        db.commit()

    image = snapshot_of(backup.module, store)

    assert len(image) < store.stat().st_size / 10, (
        "pruned allocations leave free pages in the store; shipping them made every rebuild copy 6 GB"
    )


def test_a_backup_of_an_empty_store_removes_no_older_backup(backup, monkeypatch, tmp_path):
    empty = tmp_path / "empty.sqlite3"
    with closing(sqlite3.connect(empty)) as db:
        for table in ROWS:
            db.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, note TEXT)")
        db.commit()
    answering(monkeypatch, tmp_path, empty.read_bytes())
    backups = backup.module.BACKUPS
    backups.mkdir()
    (backups / "db-20261001T000000Z.sqlite3").write_bytes(b"older")

    said = backup()

    assert backup.kept() == ["db-20261001T000000Z.sqlite3"], (
        "a replacement VM that never took its hand-over holds a new, empty store; backing it up "
        "with --keep 1 removed the only copy of the store it was meant to receive"
    )
    assert "holds no round data" in said


def test_a_store_holding_only_the_account_its_first_migration_made_is_not_a_backup(backup, monkeypatch, tmp_path):
    fresh = tmp_path / "fresh.sqlite3"
    with closing(sqlite3.connect(fresh)) as db:
        for table in ("auth_user", *ROWS):
            db.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, note TEXT)")
        db.execute("INSERT INTO auth_user (note) VALUES ('admin')")
        db.commit()
    answering(monkeypatch, tmp_path, fresh.read_bytes())
    backups = backup.module.BACKUPS
    backups.mkdir()
    (backups / "store-20261130T153631+0900.pgdump").write_bytes(b"PGDMP older")

    said = backup()

    assert backup.kept() == ["store-20261130T153631+0900.pgdump"], (
        "a new VM's store holds the admin its migration makes; kept as the newest backup, it made "
        "thin() remove the store it was meant to receive"
    )
    assert "holds no round data" in said


def test_a_store_with_a_second_account_or_any_round_record_is_kept():
    module = load_backup()
    tables = {table: 0 for _, table in module.TABLES}

    assert not module.worth_keeping({**tables, "auth_user": 1})
    assert module.worth_keeping({**tables, "auth_user": 2})
    assert module.worth_keeping({**tables, "auth_user": 1, "training_round": 1})
    assert module.worth_keeping({**tables, "training_problem": 3})
    assert not module.worth_keeping({**tables, "auth_user": 1, "training_wargame": 2, "training_wargameversion": 2}), (
        "bin/cloud up imports the example wargames into a new store; that alone holds nothing to keep")
    assert not module.worth_keeping({table: None for table in tables})


@pytest.mark.parametrize("answer", [b"", b"Traceback (most recent call last):\n", b"SQLite format 3\x00"],
                         ids=["nothing", "text", "a-sqlite-file"])
def test_an_answer_that_is_not_a_pg_dump_archive_is_not_kept(backup, monkeypatch, tmp_path, answer):
    given = tmp_path / "answer"
    given.write_bytes(answer)
    monkeypatch.setenv("CR_STORE_EXEC", shlex.join(["cat", str(given)]))

    said = failure(lambda: backup("--keep", "1"))

    assert "pg_dump" in said
    assert backup.kept() == []


def test_a_new_archive_thins_the_older_backups_of_both_kinds_by_their_stamp(backup, monkeypatch, tmp_path):
    backups = backup.module.BACKUPS
    backups.mkdir()
    for name in ("db-20261001T000000Z.sqlite3", "db-20261002T000000Z.sqlite3", "store-20261003T000000Z.pgdump",
                 "db-20261014-pre-p6.sqlite3"):
        (backups / name).write_bytes(b"older")
    kept = backups / "store-20261126T000000Z.pgdump"
    kept.write_bytes(b"PGDMP")

    gone = backup.module.thin(kept, 2)

    assert [path.name for path in gone] == ["db-20261001T000000Z.sqlite3", "db-20261002T000000Z.sqlite3"]
    assert backup.kept() == ["db-20261014-pre-p6.sqlite3", "store-20261003T000000Z.pgdump", kept.name]


def test_a_new_backup_is_stamped_in_utc9_and_sorts_by_its_instant_beside_the_older_utc_names(backup):
    from datetime import datetime, timezone

    backups = backup.module.BACKUPS
    backups.mkdir()
    stamp = backup.module.stamp_now(datetime(2026, 11, 27, 20, 33, 45, tzinfo=timezone.utc))
    for name in ("store-20261127T210000Z.pgdump", f"store-{stamp}.pgdump", "store-20261127T200000Z.pgdump"):
        (backups / name).write_bytes(b"PGDMP")

    assert stamp == "20261128T053345+0900"
    assert [path.name for path in backup.module.stamped(backups)] == [
        "store-20261127T200000Z.pgdump", "store-20261128T053345+0900.pgdump", "store-20261127T210000Z.pgdump"]


def test_a_backup_counts_the_wargames_and_every_version_they_hold():
    tables = {table for _, table in load_backup().TABLES}

    assert {"training_wargame", "training_wargameversion"} <= tables, (
        "a wargame lives only in the store since its versions left the repo; a backup that never counts them "
        "cannot show they were kept")


def test_a_restore_waits_on_a_lock_inside_the_store_for_less_time_than_bin_backup_waits_for_its_answer():
    module = load_backup()
    waits = re.findall(r"SET lock_timeout = '(\d+)s'", module.RESTORE)

    assert len(waits) == 1 and 0 < int(waits[0]) < module.TIMEOUT, (
        f"bin/backup gives up after {module.TIMEOUT}s of silence and kills only its own docker exec; a restore "
        f"still waiting on a lock inside cr-postgres then replaces the store after the report said it failed")


def probes_tar(path):
    import tarfile

    folder = path.parent / "data" / "probes" / "w1" / "v1"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text("{}")
    with tarfile.open(path, "w") as archive:
        archive.add(path.parent / "data" / "probes", arcname="probes")
    return path


def test_a_backup_archives_the_recorded_probes_beside_the_store_under_the_same_stamp(backup, monkeypatch, tmp_path):
    answer = probes_tar(tmp_path / "answer.tar")
    monkeypatch.setenv("CR_PROBES_EXEC", shlex.join(["sh", "-c", f"cat > /dev/null; cat {answer}"]))
    backups = backup.module.BACKUPS
    backups.mkdir()
    kept = backups / "store-20261210T090000+0900.pgdump"
    kept.write_bytes(b"PGDMP")

    beside, size = backup.module.take_probes(kept)

    assert beside.name == "probes-20261210T090000+0900.tar" and size == answer.stat().st_size
    assert beside.read_bytes() == answer.read_bytes()


def test_an_answer_that_is_not_a_tar_keeps_no_probes_archive(backup, monkeypatch, tmp_path):
    monkeypatch.setenv("CR_PROBES_EXEC", shlex.join(["sh", "-c", "cat > /dev/null; echo refused"]))
    backups = backup.module.BACKUPS
    backups.mkdir()
    kept = backups / "store-20261210T090000+0900.pgdump"
    kept.write_bytes(b"PGDMP")

    with pytest.raises(SystemExit, match="not a tar archive"):
        backup.module.take_probes(kept)
    assert backup.kept() == [kept.name]


def test_thinning_removes_the_probes_of_every_store_backup_it_removes(backup):
    backups = backup.module.BACKUPS
    backups.mkdir()
    for stamp in ("20261208T000000+0900", "20261209T000000+0900", "20261210T000000+0900"):
        (backups / f"store-{stamp}.pgdump").write_bytes(b"PGDMP")
        (backups / f"probes-{stamp}.tar").write_bytes(b"tar")

    backup.module.thin(backups / "store-20261210T000000+0900.pgdump", 2)

    assert backup.kept() == ["probes-20261209T000000+0900.tar", "probes-20261210T000000+0900.tar",
                             "store-20261209T000000+0900.pgdump", "store-20261210T000000+0900.pgdump"]


def test_a_restore_hands_the_probes_archive_beside_the_store_to_the_platform(backup, monkeypatch, tmp_path):
    received = tmp_path / "received"
    monkeypatch.setenv("CR_PROBES_EXEC", shlex.join(["sh", "-c", f"cat > {received}"]))
    backups = backup.module.BACKUPS
    backups.mkdir()
    archive = backups / "store-20261210T090000+0900.pgdump"
    archive.write_bytes(b"PGDMP")
    probes_tar(backups / "probes-20261210T090000+0900.tar")

    assert backup.module.put_probes(archive) == backups / "probes-20261210T090000+0900.tar"
    sent = received.read_bytes()
    assert sent.startswith(backup.module.PUT_PROBES)
    assert sent[len(backup.module.PUT_PROBES):] == (backups / "probes-20261210T090000+0900.tar").read_bytes()
    assert backup.module.put_probes(backups / "store-20261101T000000+0900.pgdump") is None


def test_the_probes_program_read_by_bash_from_stdin_leaves_the_whole_archive_to_tar(backup, tmp_path):
    data = tmp_path / "volume"
    (data / "probes" / "w9").mkdir(parents=True)
    archive = probes_tar(tmp_path / "given" / "probes.tar")
    program = backup.module.PUT_PROBES.replace(b"/data", str(data).encode())

    done = subprocess.run(["bash", "-s"], input=program + archive.read_bytes(), capture_output=True, timeout=30)

    assert done.returncode == 0, (
        "bash runs each line as it reads it, so tar reads the lines after its own before the archive unless the "
        f"program is one compound command; the 12-10 replace failed so: {done.stderr.decode()}")
    assert (data / "probes" / "w1" / "v1" / "manifest.json").read_text() == "{}"
    assert not (data / "probes" / "w9").exists() and not (data / "probes.restoring").exists()


def test_the_probes_are_reached_through_a_new_container_of_the_platform_service_so_a_stopped_platform_is_no_bar(backup):
    command = shlex.split(backup.module.PROBES_EXEC)

    assert command[:4] == ["docker", "compose", "-f", str(ROOT / "compose.yaml")]
    assert command[4:] == ["run", "--rm", "--no-deps", "-T", "--user", "cr", "--entrypoint", "bash", "platform", "-s"], (
        "a replace stops platform and refill before the backup, and a restore runs while they are stopped, so "
        "docker exec into cr-platform has no container to reach")


def store_answering(monkeypatch, tmp_path):
    answer = tmp_path / "store-answer.sh"
    answer.write_text("cat > /dev/null; printf 'PGDMP archive'; printf 'rows auth_user 3\\nrows training_round 2\\n' >&2\n")
    monkeypatch.setenv("CR_STORE_EXEC", shlex.join(["sh", str(answer)]))


def test_a_backup_whose_probes_archive_fails_keeps_no_store_archive_and_removes_no_older_pair(
        backup, monkeypatch, tmp_path):
    store_answering(monkeypatch, tmp_path)
    monkeypatch.setenv("CR_PROBES_EXEC", shlex.join(["sh", "-c", "cat > /dev/null; echo 'permission denied' >&2; exit 1"]))
    backups = backup.module.BACKUPS
    backups.mkdir()
    older = ["probes-20261201T000000+0900.tar", "store-20261201T000000+0900.pgdump"]
    for name in older:
        (backups / name).write_bytes(b"PGDMP")

    with pytest.raises(SystemExit, match="permission denied"):
        backup("--keep", "1")

    assert backup.kept() == older, (
        f"the failed backup left {backup.kept()}; a later replace restores the newest store archive and no "
        "probes beside it, silently")


def test_a_backup_kept_into_another_directory_thins_that_directory_alone(backup, monkeypatch, tmp_path):
    store_answering(monkeypatch, tmp_path)
    monkeypatch.setenv("CR_PROBES_EXEC", shlex.join(["sh", "-c", f"cat > /dev/null; cat {probes_tar(tmp_path / 'p.tar')}"]))
    daily = tmp_path / "var-backups-cr"
    daily.mkdir()
    for day in ("01", "02", "03"):
        (daily / f"store-202612{day}T040000+0900.pgdump").write_bytes(b"PGDMP")
        (daily / f"probes-202612{day}T040000+0900.tar").write_bytes(b"")
    backups = backup.module.BACKUPS
    backups.mkdir()
    (backups / "store-20261130T000000+0900.pgdump").write_bytes(b"PGDMP")

    said = backup("--into", str(daily), "--keep", "3")

    kept = sorted(path.name for path in daily.iterdir() if path.name.startswith("store-"))
    assert len(kept) == 3 and kept[0] == "store-20261202T040000+0900.pgdump", kept
    assert said.splitlines()[0] == str(daily / kept[-1])
    assert sorted(path.name for path in daily.iterdir() if path.name.startswith("probes-"))[0] == (
        "probes-20261202T040000+0900.tar")
    assert backup.kept() == ["store-20261130T000000+0900.pgdump"], "the dev host's own backups are another set"


def test_a_restore_of_a_store_archive_with_no_probes_archive_beside_it_says_the_probes_were_left_alone(
        backup, monkeypatch, tmp_path):
    store_answering(monkeypatch, tmp_path)
    monkeypatch.setenv("CR_PROBES_EXEC", shlex.join(["sh", "-c", "cat > /dev/null; exit 1"]))
    backups = backup.module.BACKUPS
    backups.mkdir()
    archive = backups / "store-20261201T000000+0900.pgdump"
    archive.write_bytes(b"PGDMP")

    printed = backup("--restore", str(archive))

    assert f"no probes-20261201T000000+0900.tar beside {archive}, so /data/probes was left as it was" in printed, (
        f"the store came back without the recordings its checked wargame versions need, and nothing said so:\n{printed}")


def test_a_restore_of_an_archive_named_by_hand_restores_the_store_and_says_no_probes_archive_goes_with_it(
        backup, monkeypatch, tmp_path):
    store_answering(monkeypatch, tmp_path)
    monkeypatch.setenv("CR_PROBES_EXEC", shlex.join(["sh", "-c", "cat > /dev/null; exit 1"]))
    archive = tmp_path / "before-upgrade.pgdump"
    archive.write_bytes(b"PGDMP")

    printed = backup("--restore", str(archive))

    assert f"restored {archive}" in printed
    assert f"no probes archive goes with {archive}: its name holds no store-<stamp>.pgdump stamp" in printed


SET_UP_BY_THE_DEPLOY_SAID = {"auth_user": "첫 계정 하나", "training_wargame": "워게임(?! 버전)",
                             "training_wargameversion": "워게임 버전"}


def test_the_readme_names_every_table_the_deploy_alone_fills_where_it_says_which_store_is_not_backed_up():
    module = load_backup()
    [said] = [line for line in (ROOT / "README.md").read_text(encoding="utf-8").splitlines() if "백업하지 않고" in line]

    assert set(SET_UP_BY_THE_DEPLOY_SAID) == set(module.SET_UP_BY_THE_DEPLOY) and module.FIRST_ACCOUNTS == 1
    assert [table for table, words in SET_UP_BY_THE_DEPLOY_SAID.items() if not re.search(words, said)] == [], said


def letsencrypt_tar(path, lineages=("range-sites",)):
    root = path.parent / "made" / "letsencrypt"
    for lineage in lineages:
        (root / "live" / lineage).mkdir(parents=True, exist_ok=True)
        (root / "live" / lineage / "fullchain.pem").write_text(f"chain of {lineage}")
        (root / "renewal").mkdir(exist_ok=True)
        (root / "renewal" / f"{lineage}.conf").write_text("authenticator = dns-cloudflare\n")
    (root / "live" / "README").write_text("readme")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w") as archive:
        archive.add(root, arcname="letsencrypt")
    return path


def test_a_backup_keeps_the_platform_vm_s_letsencrypt_beside_the_store_readable_by_its_owner_alone(
        backup, monkeypatch, tmp_path):
    answer = letsencrypt_tar(tmp_path / "answer.tar")
    monkeypatch.setenv("CR_CERTIFICATES_EXEC", shlex.join(["sh", "-c", f"cat > /dev/null; cat {answer}"]))
    backups = backup.module.BACKUPS
    backups.mkdir()
    kept = backups / "store-20261211T090000+0900.pgdump"
    kept.write_bytes(b"PGDMP")

    beside, size = backup.module.take_certificates(kept)

    assert beside.name == "certificates-20261211T090000+0900.tar" and size == answer.stat().st_size
    assert beside.read_bytes() == answer.read_bytes()
    assert beside.stat().st_mode & 0o077 == 0, "the archive holds the account key and every certificate key"


def test_a_vm_with_no_letsencrypt_or_no_way_into_it_keeps_no_certificates_archive(backup, monkeypatch, tmp_path):
    backups = backup.module.BACKUPS
    backups.mkdir()
    kept = backups / "store-20261211T090000+0900.pgdump"
    kept.write_bytes(b"PGDMP")
    etc = tmp_path / "etc"
    etc.mkdir()
    program = backup.module.TAKE_CERTIFICATES.replace(b"/etc", str(etc).encode())

    assert backup.module.take_certificates(kept) is None
    monkeypatch.setenv("CR_CERTIFICATES_EXEC", shlex.join(["sh", "-c", f"cat > /dev/null; printf %s {shlex.quote(program.decode())} | bash -s"]))
    assert backup.module.take_certificates(kept) is None
    assert backup.kept() == [kept.name]


def test_thinning_removes_the_certificates_of_every_store_backup_it_removes(backup):
    backups = backup.module.BACKUPS
    backups.mkdir()
    for stamp in ("20261209T000000+0900", "20261210T000000+0900"):
        (backups / f"store-{stamp}.pgdump").write_bytes(b"PGDMP")
        (backups / f"certificates-{stamp}.tar").write_bytes(b"tar")

    backup.module.thin(backups / "store-20261210T000000+0900.pgdump", 1)

    assert backup.kept() == ["certificates-20261210T000000+0900.tar", "store-20261210T000000+0900.pgdump"]


def test_the_certificates_program_replaces_letsencrypt_whole_and_installs_every_lineage_again(backup, tmp_path):
    etc = tmp_path / "etc"
    (etc / "letsencrypt" / "live" / "stale").mkdir(parents=True)
    hook = tmp_path / "cr-tls-install"
    installed = tmp_path / "installed"
    hook.write_text(f'#!/bin/sh\necho "$RENEWED_LINEAGE" >> {installed}\n')
    hook.chmod(0o755)
    archive = letsencrypt_tar(tmp_path / "given" / "certificates.tar", ("range-sites", "cr.example.org"))
    program = (backup.module.PUT_CERTIFICATES.replace(b"/usr/local/sbin/cr-tls-install", str(hook).encode())
               .replace(b"/etc", str(etc).encode()))

    done = subprocess.run(["bash", "-s"], input=program + archive.read_bytes(), capture_output=True, timeout=30)

    assert done.returncode == 0, done.stderr.decode()
    assert (etc / "letsencrypt" / "live" / "range-sites" / "fullchain.pem").read_text() == "chain of range-sites"
    assert not (etc / "letsencrypt" / "live" / "stale").exists() and not (etc / "letsencrypt.restoring").exists()
    assert sorted(installed.read_text().split()) == sorted(
        str(etc / "letsencrypt" / "live" / lineage) for lineage in ("cr.example.org", "range-sites"))


def test_a_restore_leaves_the_certificates_where_they_are_when_no_way_into_the_vm_is_named(backup, capsys):
    backups = backup.module.BACKUPS
    backups.mkdir()
    archive = backups / "store-20261211T090000+0900.pgdump"
    (backups / "certificates-20261211T090000+0900.tar").write_bytes(b"tar")

    assert backup.module.put_certificates(archive) is None
    assert "CR_CERTIFICATES_EXEC names no way into the platform VM" in capsys.readouterr().out



def test_a_backup_whose_certificates_archive_fails_keeps_no_store_or_probes_archive_and_removes_no_older_set(
        backup, monkeypatch, tmp_path):
    store_answering(monkeypatch, tmp_path)
    probes = tmp_path / "probes-answer.tar"
    with tarfile.open(probes, "w") as archive:
        archive.add(tmp_path / "store-answer.sh", arcname="probes/w1.json")
    monkeypatch.setenv("CR_PROBES_EXEC", shlex.join(["sh", "-c", f"cat > /dev/null; cat {probes}"]))
    monkeypatch.setenv("CR_CERTIFICATES_EXEC", shlex.join(["sh", "-c", "cat > /dev/null; echo 'sudo: a password is required' >&2; exit 1"]))
    backups = backup.module.BACKUPS
    backups.mkdir()
    older = ["certificates-20261201T000000+0900.tar", "probes-20261201T000000+0900.tar",
             "store-20261201T000000+0900.pgdump"]
    for name in older:
        (backups / name).write_bytes(b"PGDMP")

    with pytest.raises(SystemExit, match="a password is required"):
        backup("--keep", "1")

    assert backup.kept() == older, (
        f"the failed backup left {backup.kept()}; a later replace restores the newest store archive with no "
        "certificate beside it and asks Let's Encrypt for a new one")
