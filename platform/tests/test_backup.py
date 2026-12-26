import importlib.util
import os
import re
import shlex
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WAYS = {"CR_STORE_EXEC": "store", "CR_PROBES_EXEC": "probes", "CR_KEYS_EXEC": "keys", "CR_CERTIFICATES_EXEC": "certificates"}
PG = {
    "pg_dump": 'for out; do :; done; (printf PGDMP; cat "$VM/store") > "$out"',
    "pg_restore": 'case "$1" in --list) head -c5 "$2" | grep -qx PGDMP;; *) tail -c +6 "$5" > "$4";; esac',
    "psql": 'case "$*" in *single-transaction*) for given; do :; done; cp "$given" "$VM/store";; *) cat "$VM/store";; esac',
}
WAY_IN = """
import os, subprocess, sys
root = os.environ["VM"] = sys.argv[1]
given = sys.stdin.buffer.read()
for moved in (b"/data", b"/etc", b"/usr/local/sbin"):
    given = given.replace(moved, root.encode() + moved)
os.environ["PATH"] = root + "/shims:" + os.environ["PATH"]
raise SystemExit(subprocess.run(["bash", "-s"], input=given).returncode)
"""
SECRET = {"data/jump/ssh_host_ed25519_key": "jump key", "data/secret-key": "session secret", "data/ssh/id_ed25519": "range key",
          "data/ssh/known_hosts": "10.0.0.5 ssh-ed25519 AAAA\n"}
HELD = {"store": "auth_user 3\ntraining_round 2\n", "data/probes/w1/v1/manifest.json": "{}", **SECRET,
        "etc/letsencrypt/live/range-sites/fullchain.pem": "chain of range-sites",
        "etc/letsencrypt/renewal/range-sites.conf": "authenticator = dns-cloudflare",
        "etc/letsencrypt/live/range.example.org/fullchain.pem": "chain of range.example.org"}
OLD = {f"{name}-2026120{day}T040000+0900.{kind}": b"PGDMP" for day in (1, 2) for name, kind in (
    ("store", "pgdump"), ("probes", "tar"), ("keys", "tar"), ("certificates", "tar"))}


class Vm:
    def __init__(self, root: Path, held: dict[str, str]):
        self.root = root
        for name, text in held.items():
            self.write(name, text)
        for name, body in PG.items():
            self.command(f"shims/{name}", body)
        self.command("usr/local/sbin/cr-tls-install", f'echo "$RENEWED_LINEAGE" >> {root}/served')
        self.write("way-in.py", WAY_IN)
        self.way = shlex.join([sys.executable, str(root / "way-in.py"), str(root)])

    def write(self, name: str, text: str) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def command(self, name: str, body: str) -> None:
        self.write(name, f"#!/bin/sh\n{body}\n").chmod(0o755)

    def held(self) -> dict[str, str]:
        kept = [self.root / "store", *(path for tree in ("data", "etc") for path in (self.root / tree).rglob("*"))]
        return {str(path.relative_to(self.root)): path.read_text() for path in kept if path.is_file()}


@pytest.fixture
def backup(tmp_path, monkeypatch, capsys):
    loader = SourceFileLoader("backup", str(ROOT / "bin/backup"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("backup", loader))
    loader.exec_module(module)
    monkeypatch.setattr(module, "BACKUPS", tmp_path / "backups")
    monkeypatch.setattr(module, "TIMEOUT", 20)
    module.BACKUPS.mkdir()

    def invoke(vm, *asked, **ways):
        for variable, part in WAYS.items():
            monkeypatch.setenv(variable, ways.get(part, vm.way))
        monkeypatch.setattr(sys, "argv", ["backup", *asked])
        module.main()
        return capsys.readouterr().out

    invoke.module = module
    invoke.folder = module.BACKUPS
    invoke.kept = lambda: {path.name: path.read_bytes() for path in module.BACKUPS.iterdir()}
    return invoke


def newest(folder):
    return max(folder.glob("store-*.pgdump"))


def test_a_new_platform_gets_back_from_a_backup_everything_the_old_one_held(backup, tmp_path):
    old = Vm(tmp_path / "old", HELD)
    new = Vm(tmp_path / "new", {"store": "auth_user 1\n", "data/secret-key": "new secret", "data/jump/stale": "stale",
                                "data/probes/w9/stale.json": "{}", "data/other": "kept",
                                "etc/letsencrypt/live/stale/fullchain.pem": "stale"})

    printed = backup(old)
    kept = newest(backup.folder)
    backup(new, "--restore", str(kept))

    kept_by_the_new = {name: text for name, text in HELD.items() if "/range-sites" not in name}
    assert new.held() == {**kept_by_the_new, "data/other": "kept"} and old.held() == HELD
    assert sorted(Path(line).name for line in (new.root / "served").read_text().split()) == [
        "range.example.org"], "the ranges' former public certificate would fail every renewal"
    stamp = kept.name.removeprefix("store-").removesuffix(".pgdump")
    beside = {name: backup.folder / f"{name}-{stamp}.tar" for name in ("probes", "keys", "certificates")}
    assert set(backup.kept()) == {kept.name, *(path.name for path in beside.values())}
    assert str(kept) in printed and all(str(path) in printed for path in beside.values())
    assert re.search(r"^  rounds +2$", printed, re.M) and not re.search("jump key|session secret|range key$", printed, re.M)
    for name in ("keys", "certificates"):
        assert beside[name].stat().st_mode & 0o077 == 0, "it holds private keys"


@pytest.mark.parametrize("store, kept", [
    ("auth_user 0\n", False),
    ("auth_user 1\ntraining_wargame 2\ntraining_wargameversion 3\n", False),
    ("auth_user 2\n", True),
    ("auth_user 1\ntraining_round 1\n", True),
    ("auth_user 1\ntraining_problem 3\n", True),
])
def test_a_store_that_holds_only_what_a_deploy_puts_there_replaces_no_older_backup(backup, tmp_path, store, kept):
    for name, held in OLD.items():
        (backup.folder / name).write_bytes(held)

    printed = backup(Vm(tmp_path / "vm", {**HELD, "store": store}), "--keep", "1")

    assert ("holds no round data" in printed) is not kept
    assert (set(backup.kept()).isdisjoint(OLD)) if kept else (backup.kept() == OLD)


@pytest.mark.parametrize("part", WAYS.values())
@pytest.mark.parametrize("broken, said", [("cat > /dev/null; echo refused >&2; exit 1", "refused"),
                                          ("cat > /dev/null; echo refused >&2; exit 255", "refused"),
                                          ("cat > /dev/null; echo a login banner; echo 'rows auth_user 2' >&2", "archive")])
def test_a_backup_that_misses_one_part_keeps_nothing_and_removes_no_older_one(backup, tmp_path, part, broken, said):
    for name, held in OLD.items():
        (backup.folder / name).write_bytes(held)

    with pytest.raises(SystemExit) as failed:
        backup(Vm(tmp_path / "vm", HELD), "--keep", "1", **{part: shlex.join(["sh", "-c", broken])})

    assert said in failed.value.code and backup.kept() == OLD


def test_the_nightly_backup_finds_the_store_and_as_root_the_keys_without_being_told_the_way(backup, monkeypatch, tmp_path):
    vm, new = Vm(tmp_path / "vm", HELD), Vm(tmp_path / "new", {"store": "auth_user 1\n"})
    ran = f"compose -f {ROOT}/compose.yaml run --rm --no-deps -T --user"
    vm.command("shims/docker", f"""case "$*" in
  "exec -i cr-postgres bash -s"|"{ran} root --entrypoint bash data -s") exec {vm.way};;
  "{ran} cr --entrypoint bash data -s") chmod 000 "$0/../../data/jump"; {vm.way}; said=$?
    chmod 700 "$0/../../data/jump"; exit $said;;
esac
exit 1""".replace("$0/../..", str(vm.root)))
    monkeypatch.setenv("PATH", f"{vm.root}/shims:{os.environ['PATH']}")

    backup(vm, store="", probes="", keys="", certificates="")
    backup(new, "--restore", str(newest(backup.folder)))

    assert new.held() == {name: text for name, text in HELD.items() if not name.startswith("etc/")}


def test_a_dump_of_another_database_is_no_backup(backup, tmp_path):
    with pytest.raises(SystemExit, match="none of its tables"):
        backup(Vm(tmp_path / "vm", {**HELD, "store": "other_table 3\n"}))
    assert backup.kept() == {}


@pytest.mark.parametrize("into", [None, "daily"])
def test_a_backup_leaves_the_newest_by_the_instant_of_their_stamp_and_every_one_named_by_hand(backup, tmp_path, into):
    folder = tmp_path / into if into else backup.folder
    folder.mkdir(exist_ok=True)
    for stamp in ("20261127T200000Z", "20261128T053345+0900", "20261127T210000Z"):
        (folder / f"store-{stamp}.pgdump").write_bytes(b"PGDMP")
        for name in ("probes", "keys", "certificates"):
            (folder / f"{name}-{stamp}.tar").write_bytes(b"")
    (folder / "store-before-the-move.pgdump").write_bytes(b"PGDMP")
    (backup.folder / "store-20261101T000000Z.pgdump").write_bytes(b"PGDMP")

    backup(Vm(tmp_path / "vm", HELD), "--keep", "2", *(["--into", str(folder)] if into else []))

    taken = max(path.name for path in folder.glob("store-202[0-9]*"))
    stamps = ["20261127T210000Z", taken.removeprefix("store-").removesuffix(".pgdump")]
    assert {path.name for path in folder.iterdir()} == {"store-before-the-move.pgdump", *(
        f"store-{stamp}.pgdump" for stamp in stamps), *(
        f"{name}-{stamp}.tar" for name in ("probes", "keys", "certificates") for stamp in stamps)}
    assert (backup.folder / "store-20261101T000000Z.pgdump").exists() is bool(into)


def test_a_store_is_waited_for_as_long_as_it_keeps_arriving_and_given_up_on_when_it_falls_silent(
        backup, monkeypatch, tmp_path):
    monkeypatch.setattr(backup.module, "TIMEOUT", 1.0)
    slow = "cat > /dev/null; printf PGDMP; for part in 1 2 3 4; do sleep 0.4; printf part; done; echo 'rows auth_user 2' >&2"

    backup(Vm(tmp_path / "vm", HELD), store=shlex.join(["sh", "-c", slow]))
    kept, began = backup.kept(), time.monotonic()
    with pytest.raises(SystemExit, match="nothing from"):
        backup(Vm(tmp_path / "vm", HELD), store=shlex.join(["sh", "-c", "cat > /dev/null; printf PGDMP; exec sleep 20"]))

    assert time.monotonic() - began < 15, "a locked store holds the nightly backup and the replace behind it"
    assert newest(backup.folder).read_bytes() == b"PGDMP" + b"part" * 4 and backup.kept() == kept


def test_a_platform_without_every_part_keeps_what_it_has_and_a_restore_of_that_leaves_the_rest_as_it_was(backup, tmp_path):
    bare = Vm(tmp_path / "old", {name: text for name, text in HELD.items() if name not in (
        "data/secret-key", "data/probes/w1/v1/manifest.json") and not name.startswith("etc/")})
    running = {"store": "auth_user 1\n", "data/secret-key": "the running secret",
               "etc/letsencrypt/live/range-sites/fullchain.pem": "the running chain"}
    new = Vm(tmp_path / "new", running)

    printed = backup(bare)
    assert "/data/jump, /data/ssh" in printed and "/data/secret-key" not in printed
    backup(new, "--restore", str(newest(backup.folder)))

    assert new.held() == {**running, **bare.held()}


def test_a_restore_says_which_parts_no_archive_was_given_for_and_leaves_them_alone(backup, tmp_path):
    backup(Vm(tmp_path / "old", HELD))
    whole = newest(backup.folder)
    by_hand = whole.rename(tmp_path / "before-the-move.pgdump")
    alone = tmp_path / "store-20261101T000000+0900.pgdump"
    alone.write_bytes(by_hand.read_bytes())
    running = {"store": "auth_user 1\n", "data/secret-key": "the running secret"}

    for archive, said in ((by_hand, f"no probes archive goes with {by_hand}"),
                          (alone, f"no probes-20261101T000000+0900.tar beside {alone}")):
        new = Vm(tmp_path / f"new-{archive.stem}", running)
        printed = backup(new, "--restore", str(archive))

        assert new.held() == {**running, "store": HELD["store"]}
        assert said in printed and f"no keys archive beside {archive}" in printed


@pytest.mark.parametrize("part", WAYS.values())
def test_a_restore_that_fails_on_one_part_says_so_and_leaves_that_part_as_it_was(backup, tmp_path, part):
    backup(Vm(tmp_path / "old", HELD))
    archive = newest(backup.folder)
    broken = archive if part == "store" else archive.with_name(archive.name.replace("store", part).replace("pgdump", "tar"))
    broken.write_bytes(b"cut short")
    running = {name: f"running {text}" for name, text in HELD.items()}
    new = Vm(tmp_path / "new", running)

    with pytest.raises(SystemExit) as failed:
        backup(new, "--restore", str(archive))

    assert str(broken) in failed.value.code
    parts = {"store": "store", "probes": "data/probes/", "keys": tuple(SECRET), "certificates": "etc/letsencrypt/"}
    assert {name: text for name, text in new.held().items() if name.startswith(parts[part])} == {
        name: text for name, text in running.items() if name.startswith(parts[part])}


def test_only_a_store_with_no_round_data_is_owed_the_newest_backup_that_is_an_archive(backup, tmp_path):
    for name, held in {**OLD, "store-20261203T040000+0900.pgdump": b"cut short"}.items():
        (backup.folder / name).write_bytes(held)

    def owed(store, **ways):
        return backup(Vm(tmp_path / f"vm-{abs(hash(store))}", {"store": store}), "--owed", **ways)

    newest_archive = f"{backup.folder}/store-20261202T040000+0900.pgdump\n"
    assert owed("") == owed("auth_user 1\ntraining_wargame 2\n") == newest_archive, "a new store holds no table at all"
    assert owed("auth_user 1\ntraining_round 1\n") == ""
    vm = Vm(tmp_path / "broken", {"store": "auth_user 3\n"})
    vm.command("shims/psql", "echo the database system is starting up >&2; exit 2")
    with pytest.raises(SystemExit, match="starting up"):
        backup(vm, "--owed")


def test_a_restore_cut_short_leaves_the_store_empty_so_the_next_up_restores_it_again(backup, tmp_path):
    backup(Vm(tmp_path / "old", HELD))
    new = Vm(tmp_path / "new", {"store": "auth_user 1\n"})

    with pytest.raises(SystemExit, match="keys-.* was not restored"):
        backup(new, "--restore", str(newest(backup.folder)), keys="sh -c 'cat > /dev/null; exit 1'")

    assert backup(new, "--owed").splitlines()[-1] == str(newest(backup.folder))


@pytest.mark.parametrize("asked, deletes", [([], False), (["--apply"], True)])
def test_a_prune_deletes_the_named_allocations_only_when_told_to_apply_and_says_which_it_did(tmp_path, asked, deletes):
    docker = tmp_path / "docker"
    docker.write_text('#!/bin/sh\n[ ! -e "$0.down" ] || { echo "no such container" >&2; exit 1; }\necho "$*" >> "$0.log"\n'
                      'echo "2 allocations"\n')
    docker.chmod(0o755)
    (tmp_path / "ids").write_text("12\n7\n\n")

    def prune():
        return subprocess.run([ROOT / "bin/prune", "--ids", tmp_path / "ids", *asked], capture_output=True, text=True,
                              env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"})

    ran = prune()
    assert ran.returncode == 0 and ran.stdout.startswith("2 allocations\n")
    assert ("nothing was deleted" in ran.stdout) is not deletes
    [given] = (tmp_path / "docker.log").read_text().splitlines()
    assert "prune --allocations 7 12" in given and ("--dry-run" in given) is not deletes

    (tmp_path / "docker.down").touch()
    ran = prune()
    assert (ran.returncode, ran.stdout, ran.stderr) == (1, "", "no such container\n")
