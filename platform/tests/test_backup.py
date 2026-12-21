import importlib.util
import os
import re
import shlex
import subprocess
import sys
import tarfile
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
    monkeypatch.delenv("CR_STORE_EXEC", raising=False)
    monkeypatch.delenv("CR_PROBES_EXEC", raising=False)
    monkeypatch.delenv("CR_CERTIFICATES_EXEC", raising=False)
    keys_answering(monkeypatch, tmp_path)

    def invoke(*asked):
        monkeypatch.setattr(sys, "argv", ["backup", *asked])
        module.main()
        return capsys.readouterr().out

    def kept():
        return sorted(path.name for path in backups.iterdir()) if backups.exists() else []

    invoke.module = module
    invoke.kept = kept
    return invoke


def archive_answering(monkeypatch, tmp_path, rows=None, body=b"PGDMP archive"):
    answer = tmp_path / "answer"
    answer.write_bytes(body)
    said = "".join(f"rows {table} {count}\\n" for table, count in (ROWS if rows is None else rows).items())
    monkeypatch.setenv("CR_STORE_EXEC", shlex.join(
        ["sh", "-c", f"cat > /dev/null; cat {shlex.quote(str(answer))}; printf '{said}' >&2"]))
    no_probes(monkeypatch, tmp_path)
    return answer


def no_probes(monkeypatch, tmp_path):
    (tmp_path / "probes").mkdir(exist_ok=True)
    monkeypatch.setenv("CR_PROBES_EXEC", shlex.join(
        ["sh", "-c", f"cat > /dev/null; tar -C {shlex.quote(str(tmp_path))} -cf - probes"]))


def platform_data(folder):
    for name, text in (("jump/ssh_host_ed25519_key", "jump key"), ("jump/ssh_host_ed25519_key.pub", "jump public key"),
                       ("jump/authorized_keys", ""), ("secret-key", "session secret"), ("ssh/id_ed25519", "range key"),
                       ("ssh/id_ed25519.pub", "range public key"), ("ssh/known_hosts", "10.0.0.5 ssh-ed25519 AAAA\n")):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return folder


def keys_answering(monkeypatch, tmp_path):
    data = platform_data(tmp_path / "platform-data")
    monkeypatch.setenv("CR_KEYS_EXEC", shlex.join(
        ["sh", "-c", f"cat > /dev/null; tar -C {shlex.quote(str(data))} -cf - jump secret-key ssh"]))


def failure(backup):
    with pytest.raises(SystemExit) as failed:
        backup()
    assert isinstance(failed.value.code, str) and failed.value.code, (
        "SystemExit with a message exits 1 and says why; anything else can "
        "look like success to a script that runs this"
    )
    return failed.value.code


def test_a_database_holding_none_of_the_platform_s_tables_is_not_kept(backup, monkeypatch, tmp_path):
    archive_answering(monkeypatch, tmp_path, rows={"other_table": 3})

    said = failure(backup)

    assert "none of its tables" in said
    assert backup.kept() == []


@pytest.mark.parametrize("name", ["store-20261126T000000Z.pgdump", "keys-20261222T040000+0900.tar"])
def test_backups_stay_out_of_git(name):
    listed = load_backup().BACKUPS / name

    ignored = subprocess.run(
        ["git", "check-ignore", "-q", str(listed.relative_to(ROOT))], cwd=ROOT
    )

    assert ignored.returncode == 0, f"{listed.parent.name}/ is not ignored"


def test_nothing_is_named_like_a_backup_until_it_has_passed_the_check(backup, monkeypatch, tmp_path):
    archive_answering(monkeypatch, tmp_path)
    present_while_checking = []
    is_archive = backup.module.is_archive

    def watched(path):
        present_while_checking.extend(entry.name for entry in path.parent.iterdir())
        return is_archive(path)

    monkeypatch.setattr(backup.module, "is_archive", watched)

    backup()

    assert present_while_checking
    assert not [name for name in present_while_checking if name.endswith(".pgdump")]
    assert len([name for name in backup.kept() if name.endswith(".pgdump")]) == 1


def test_a_store_that_keeps_arriving_is_kept_however_long_the_whole_takes(backup, monkeypatch, tmp_path):
    store = tmp_path / "store"
    store.write_bytes(b"PGDMP" + bytes(range(256)) * 24)
    size = store.stat().st_size
    said = "".join(f"rows {table} {count}\\n" for table, count in ROWS.items())
    monkeypatch.setattr(backup.module, "TIMEOUT", 2.0)
    no_probes(monkeypatch, tmp_path)
    monkeypatch.setenv("CR_STORE_EXEC", shlex.join([
        "sh", "-c",
        f"cat > /dev/null; for skip in 0 1 2 3 4 5; do sleep 0.5; dd if={shlex.quote(str(store))} bs={size // 6} "
        f"skip=$skip count=1 2>/dev/null; done; "
        f"dd if={shlex.quote(str(store))} bs={size // 6} skip=6 2>/dev/null; printf '{said}' >&2",
    ]))

    printed = backup()

    assert f"{size} bytes" in printed, (
        "a store of gigabytes takes minutes to cross ssh; only silence is given up on"
    )
    kept = [name for name in backup.kept() if name.endswith(".pgdump")]
    assert (backup.module.BACKUPS / kept[0]).read_bytes() == store.read_bytes()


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
    archive_answering(monkeypatch, tmp_path)
    backups = backup.module.BACKUPS
    backups.mkdir()
    for name in ("store-20261001T000000Z.pgdump", "store-20261002T000000Z.pgdump", "store-before-the-move.pgdump"):
        (backups / name).write_bytes(b"PGDMP older")
    monkeypatch.setattr(sys, "argv", ["backup", "--keep", "2"])

    backup.module.main()

    left = [name for name in backup.kept() if name.endswith(".pgdump")]
    assert "store-20261002T000000Z.pgdump" in left and "store-before-the-move.pgdump" in left and len(left) == 3, (
        f"six 6 GB copies piled up locally; --keep 2 leaves the new one and the newest older one, "
        f"and never a backup someone named by hand: {left}"
    )


def test_a_backup_of_an_empty_store_removes_no_older_backup(backup, monkeypatch, tmp_path):
    archive_answering(monkeypatch, tmp_path, rows={table: 0 for table in ROWS})
    backups = backup.module.BACKUPS
    backups.mkdir()
    (backups / "store-20261001T000000Z.pgdump").write_bytes(b"PGDMP older")

    said = backup()

    assert backup.kept() == ["store-20261001T000000Z.pgdump"], (
        "a replacement VM that never took its hand-over holds a new, empty store; backing it up "
        "with --keep 1 removed the only copy of the store it was meant to receive"
    )
    assert "holds no round data" in said


def test_a_store_holding_only_the_account_its_first_migration_made_is_not_a_backup(backup, monkeypatch, tmp_path):
    archive_answering(monkeypatch, tmp_path, rows={"auth_user": 1, **{table: 0 for table in ROWS}})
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


def test_a_new_archive_thins_the_older_backups_by_their_stamp(backup, monkeypatch, tmp_path):
    backups = backup.module.BACKUPS
    backups.mkdir()
    for name in ("store-20261001T000000Z.pgdump", "store-20261002T000000Z.pgdump", "store-20261003T000000Z.pgdump",
                 "store-before-the-move.pgdump"):
        (backups / name).write_bytes(b"older")
    kept = backups / "store-20261126T000000Z.pgdump"
    kept.write_bytes(b"PGDMP")

    gone = backup.module.thin(kept, 2)

    assert [path.name for path in gone] == ["store-20261001T000000Z.pgdump", "store-20261002T000000Z.pgdump"]
    assert backup.kept() == ["store-20261003T000000Z.pgdump", kept.name, "store-before-the-move.pgdump"]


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


def test_a_backup_keeps_the_jump_host_keys_the_session_secret_and_the_range_key_beside_the_store_for_root_alone(
        backup, monkeypatch, tmp_path):
    archive_answering(monkeypatch, tmp_path)

    printed = backup()

    [store] = [name for name in backup.kept() if name.startswith("store-")]
    keys = backup.module.BACKUPS / store.replace("store-", "keys-").replace(".pgdump", ".tar")
    assert str(keys) in printed and keys.stat().st_mode & 0o077 == 0, (
        "the archive holds the jump host's private key, the key that signs every session and the range key")
    with tarfile.open(keys) as archive:
        assert {"jump/ssh_host_ed25519_key", "secret-key", "ssh/id_ed25519"} <= set(archive.getnames())


def test_the_keys_are_taken_as_root_through_a_new_container_of_the_platform_service(backup, tmp_path):
    command = shlex.split(backup.module.KEYS_EXEC)
    data = platform_data(tmp_path / "data")
    program = backup.module.TAKE_KEYS.replace(b"/data", str(data).encode())

    done = subprocess.run(["bash", "-s"], input=program, capture_output=True, timeout=30)

    assert command[:4] == ["docker", "compose", "-f", str(ROOT / "compose.yaml")]
    assert command[4:] == ["run", "--rm", "--no-deps", "-T", "--user", "root", "--entrypoint", "bash", "platform", "-s"], (
        "the jump host's key is root's, mode 0600, and a replace stops the platform before its backup")
    assert done.returncode == 0, done.stderr.decode()
    (tmp_path / "taken.tar").write_bytes(done.stdout)
    with tarfile.open(tmp_path / "taken.tar") as archive:
        assert {"jump/ssh_host_ed25519_key", "jump/authorized_keys", "secret-key", "ssh/id_ed25519",
                "ssh/known_hosts"} <= set(archive.getnames())


def test_the_keys_program_read_by_bash_from_stdin_puts_the_three_back_whole(backup, tmp_path):
    data = tmp_path / "volume"
    (data / "jump").mkdir(parents=True)
    (data / "jump" / "stale").write_text("stale")
    (data / "secret-key").write_text("the new VM's secret")
    (data / "probes").mkdir()
    given = platform_data(tmp_path / "given")
    archive = tmp_path / "keys.tar"
    with tarfile.open(archive, "w") as kept:
        for name in ("jump", "secret-key", "ssh"):
            kept.add(given / name, arcname=name)
    program = backup.module.PUT_KEYS.replace(b"/data", str(data).encode())

    done = subprocess.run(["bash", "-s"], input=program + archive.read_bytes(), capture_output=True, timeout=30)

    assert done.returncode == 0, done.stderr.decode()
    assert (data / "secret-key").read_text() == "session secret"
    assert (data / "jump" / "ssh_host_ed25519_key").read_text() == "jump key" and not (data / "jump" / "stale").exists()
    assert (data / "ssh" / "id_ed25519").read_text() == "range key"
    assert (data / "probes").is_dir() and not (data / "keys.restoring").exists()


def test_a_platform_without_one_of_the_three_still_gets_its_store_and_keys_kept_with_the_others(backup, tmp_path):
    data = platform_data(tmp_path / "data")
    (data / "secret-key").unlink()
    program = backup.module.TAKE_KEYS.replace(b"/data", str(data).encode())

    done = subprocess.run(["bash", "-s"], input=program, capture_output=True, timeout=30)

    assert done.returncode == 0, (
        "a missing file fails no nightly backup, as a VM with no probes or no certificate fails none: "
        + done.stderr.decode())
    (tmp_path / "taken.tar").write_bytes(done.stdout)
    with tarfile.open(tmp_path / "taken.tar") as archive:
        assert {name.split("/")[0] for name in archive.getnames()} == {"jump", "ssh"}


def test_a_restore_from_a_keys_archive_without_one_of_the_three_leaves_that_one_as_it_was(backup, tmp_path):
    data = tmp_path / "volume"
    data.mkdir()
    (data / "secret-key").write_text("the running secret")
    given = platform_data(tmp_path / "given")
    archive = tmp_path / "keys.tar"
    with tarfile.open(archive, "w") as kept:
        for name in ("jump", "ssh"):
            kept.add(given / name, arcname=name)
    program = backup.module.PUT_KEYS.replace(b"/data", str(data).encode())

    done = subprocess.run(["bash", "-s"], input=program + archive.read_bytes(), capture_output=True, timeout=30)

    assert done.returncode == 0, done.stderr.decode()
    assert (data / "secret-key").read_text() == "the running secret"
    assert (data / "jump" / "ssh_host_ed25519_key").read_text() == "jump key"
    assert not (data / "keys.restoring").exists()


def test_a_backup_names_what_its_keys_archive_holds(backup, monkeypatch, tmp_path):
    archive_answering(monkeypatch, tmp_path)
    data = platform_data(tmp_path / "held")
    (data / "secret-key").unlink()
    monkeypatch.setenv("CR_KEYS_EXEC", shlex.join(
        ["sh", "-c", f"cat > /dev/null; tar -C {shlex.quote(str(data))} -cf - jump ssh"]))

    printed = backup()

    assert "/data/jump, /data/ssh" in printed and "/data/secret-key" not in printed


def test_thinning_removes_the_keys_of_every_store_backup_it_removes(backup):
    backups = backup.module.BACKUPS
    backups.mkdir()
    for stamp in ("20261209T000000+0900", "20261210T000000+0900"):
        (backups / f"store-{stamp}.pgdump").write_bytes(b"PGDMP")
        (backups / f"keys-{stamp}.tar").write_bytes(b"tar")

    backup.module.thin(backups / "store-20261210T000000+0900.pgdump", 1)

    assert backup.kept() == ["keys-20261210T000000+0900.tar", "store-20261210T000000+0900.pgdump"]


def test_a_backup_whose_keys_archive_fails_keeps_no_store_or_probes_archive_and_removes_no_older_set(
        backup, monkeypatch, tmp_path):
    store_answering(monkeypatch, tmp_path)
    monkeypatch.setenv("CR_PROBES_EXEC", shlex.join(["sh", "-c", f"cat > /dev/null; cat {probes_tar(tmp_path / 'p.tar')}"]))
    monkeypatch.setenv("CR_KEYS_EXEC", shlex.join(["sh", "-c", "cat > /dev/null; echo 'no such service: platform' >&2; exit 1"]))
    backups = backup.module.BACKUPS
    backups.mkdir()
    older = ["keys-20261201T000000+0900.tar", "probes-20261201T000000+0900.tar", "store-20261201T000000+0900.pgdump"]
    for name in older:
        (backups / name).write_bytes(b"PGDMP")

    with pytest.raises(SystemExit, match="no such service"):
        backup("--keep", "1")

    assert backup.kept() == older, (
        f"the failed backup left {backup.kept()}; a later restore would bring the store back with a new jump host "
        "key and a new session secret")


def test_a_restore_hands_the_keys_archive_beside_the_store_to_the_platform_and_says_when_there_is_none(
        backup, monkeypatch, tmp_path):
    received = tmp_path / "received"
    store_answering(monkeypatch, tmp_path)
    monkeypatch.setenv("CR_PROBES_EXEC", shlex.join(["sh", "-c", "cat > /dev/null; exit 1"]))
    monkeypatch.setenv("CR_KEYS_EXEC", shlex.join(["sh", "-c", f"cat > {received}"]))
    backups = backup.module.BACKUPS
    backups.mkdir()
    archive = backups / "store-20261210T090000+0900.pgdump"
    archive.write_bytes(b"PGDMP")
    keys = backups / "keys-20261210T090000+0900.tar"
    with tarfile.open(keys, "w") as kept:
        kept.add(platform_data(tmp_path / "given") / "secret-key", arcname="secret-key")
    alone = backups / "store-20261101T000000+0900.pgdump"
    alone.write_bytes(b"PGDMP")

    printed = backup("--restore", str(archive))

    sent = received.read_bytes()
    assert sent.startswith(backup.module.PUT_KEYS) and sent[len(backup.module.PUT_KEYS):] == keys.read_bytes()
    assert f"restored {keys} into /data/jump, /data/secret-key and /data/ssh" in printed
    received.unlink()
    printed = backup("--restore", str(alone))
    assert not received.exists()
    assert (f"no keys archive beside {alone}, so the jump host's keys, the session secret and the range key were "
            "left as they were") in printed
