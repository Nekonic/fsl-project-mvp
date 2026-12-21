import fcntl
import importlib.util
import json
import os
import re
import shlex
import signal
import stat
import subprocess
import sys
import tarfile
import termios
import time
from argparse import Namespace
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest
import yaml

from tests import composed

WARGAMES = sorted(path.parent.name for path in (Path(__file__).resolve().parents[2] / "wargames").glob("*/compose.yaml"))

ROOT = composed.ROOT
WORKFLOW = ROOT / ".github/workflows/images.yml"
REBUILD = ROOT / "bin/platform-rebuild"
NAME = re.compile(r"ghcr\.io/nekonic/cr-([a-z0-9-]+):\$\{CR_IMAGE_TAG:-dev\}")


def workflow():
    return yaml.safe_load(WORKFLOW.read_text())


def matrix():
    [job] = workflow()["jobs"].values()
    return job["strategy"]["matrix"]["include"]


def steps():
    [job] = workflow()["jobs"].values()
    return job["steps"]


def built_by_compose():
    found = set()
    for path in composed.files():
        for service in (yaml.safe_load(path.read_text()).get("services") or {}).values():
            if "build" in service:
                build = service["build"]
                context = build if isinstance(build, str) else build["context"]
                name = NAME.fullmatch(service["image"]).group(1)
                found.add((name, str((path.parent / context).resolve().relative_to(ROOT))))
    return found


def rebuild():
    loader = SourceFileLoader("platform_rebuild", str(REBUILD))
    module = importlib.util.module_from_spec(
        importlib.util.spec_from_loader("platform_rebuild", loader)
    )
    loader.exec_module(module)
    module.TURNSTILE = ROOT / "no-turnstile-keys-in-tests.txt"
    module.CLOUDFLARE_TOKEN = ROOT / "no-cloudflare-token-in-tests.txt"
    return module


def clouds(tmp_path, **auth):
    written = tmp_path / "clouds.yaml"
    written.write_text(yaml.safe_dump({"clouds": {"fsl-range": {
        "auth": {"auth_url": "http://10.10.10.10:5000", "username": "fsl-range", "password": "secret",
                 "project_name": "fsl-range", "user_domain_name": "Default", "project_domain_name": "Default",
                 **auth},
        "region_name": "RegionOne", "interface": "public",
    }}}))
    return written


def written_cloud(tmp_path, **changed):
    document = yaml.safe_load((ROOT / "deploy/openstack/cloud.example.yaml").read_text())
    for dotted, value in changed.items():
        section, key = dotted.split("__")
        document[section][key] = value
    written = tmp_path / "cloud.yaml"
    written.write_text(yaml.safe_dump(document))
    return Namespace(cloud=written, ref=None)


def test_ci_publishes_exactly_the_images_compose_builds():
    published = {(entry["name"], entry["context"]) for entry in matrix()}

    assert published == built_by_compose(), (
        f"the workflow publishes {sorted(published)} and compose builds "
        f"{sorted(built_by_compose())}: a VM that only pulls would miss one, "
        f"or CI would publish an image nothing runs"
    )


def dockerfile_defaults(context: Path) -> dict[str, str]:
    found = {}
    for line in (context / "Dockerfile").read_text().splitlines():
        words = shlex.split(line) if line.startswith("ARG ") else ()
        if len(words) == 2 and "=" in words[1]:
            name, value = words[1].split("=", 1)
            found[name] = value
    return found


def recipe_builds():
    for path in composed.included():
        for service in (yaml.safe_load(path.read_text()).get("services") or {}).values():
            build = service.get("build")
            if isinstance(build, dict):
                yield path, NAME.fullmatch(service["image"]).group(1), (path.parent / build["context"]).resolve(), \
                    {key: str(value) for key, value in (build.get("args") or {}).items()}


def test_a_recipe_sharing_an_app_image_passes_exactly_the_app_s_defaults_and_any_other_setup_has_its_own_image():
    rows = {entry["name"]: entry for entry in matrix()}
    for path, name, context, args in recipe_builds():
        wargame = path.parent.name
        defaults = dockerfile_defaults(context)
        assert set(args) <= set(defaults), f"{wargame}: {sorted(set(args) - set(defaults))} are not ARGs of {context}"
        if name == wargame:
            continue
        assert {key: defaults[key] for key in args} == args, (
            f"{wargame} builds cr-{name} with {args}, but cr-{name} is published once from the app's defaults "
            f"{defaults}: a recipe with another version or setup names its own image cr-{wargame}")
        assert "build-args" not in rows[name], f"cr-{name} is the shared app image, built from the defaults"


def test_ci_pushes_x86_64_images_tagged_by_the_commit_the_vm_pulls():
    [push] = [step for step in steps() if "build-push-action" in step["uses"]]

    assert push["with"]["platforms"] == "linux/amd64"
    assert "${{ github.sha }}" in push["with"]["tags"]


def test_every_action_ci_uses_is_pinned_to_a_commit():
    floating = [step["uses"] for step in steps()
                if not re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", step["uses"])]

    assert not floating, f"a tag can be moved to other code under the same name: {floating}"


def test_a_build_context_narrowed_by_sources_holds_everything_its_dockerfile_copies():
    for entry in matrix():
        if "sources" not in entry:
            continue
        dockerfile = (ROOT / (entry.get("file") or f"{entry['context']}/Dockerfile")).read_text()
        copied = [words[-2] for words in (line.split() for line in dockerfile.splitlines())
                  if words and words[0] in ("COPY", "ADD") and not any(w.startswith("--from") for w in words)]
        outside = [path for path in copied
                   if not any(Path(entry["context"], path).is_relative_to(source) for source in entry["sources"].split())]
        assert copied and not outside, (
            f"{entry['name']}: {outside} change the image but not its sources, so the range host would keep "
            f"an image built from them")


FRONT_ALIASES = {"@strings/": "strings/", "@openapi/": "openapi/"}
FRONT_IMPORT = re.compile(r"""(?:\bfrom|^\s*import)\s+["']([^"']+)["']""", re.M)


def front_stage_copies() -> list[str]:
    stage = (ROOT / "platform/Dockerfile").read_text().split("\nFROM ", 1)[0]
    return [source.rstrip("/") for words in (line.split() for line in stage.splitlines())
            if words and words[0] == "COPY" for source in words[1:-1]]


def test_every_file_the_front_end_imports_from_outside_front_reaches_the_image_front_stage():
    front = ROOT / "front"
    copied = front_stage_copies()
    sources = [*(front / "src").rglob("*.ts"), *(front / "src").rglob("*.tsx"), *(front / "mock").rglob("*.ts"),
               front / "vite.config.ts"]
    missing = []
    for source in sources:
        for name in FRONT_IMPORT.findall(source.read_text()):
            alias = next((prefix for prefix in FRONT_ALIASES if name.startswith(prefix)), None)
            if alias:
                target = ROOT / FRONT_ALIASES[alias] / name[len(alias):]
            elif name.startswith("."):
                target = (source.parent / name).resolve()
            else:
                continue
            if target.is_relative_to(front):
                continue
            inside = target.relative_to(ROOT)
            if not any(inside == Path(path) or inside.is_relative_to(path) for path in copied):
                missing.append(f"{source.relative_to(ROOT)} imports {inside}")
    assert not missing, (
        f"the platform image builds front/ with only {copied}, so tsc and vite fail there on: {missing}")


def test_the_rebuild_checks_every_image_ci_publishes_for_the_platform_and_none_of_the_example_wargames():
    assert set(rebuild().IMAGES) == {entry["name"] for entry in matrix() if not entry["context"].startswith("apps/")}


def platform_vm_config():
    template = yaml.safe_load((ROOT / "deploy/openstack/platform.yaml").read_text())
    [server] = [r["properties"] for r in template["resources"].values()
                if r["type"] == "OS::Nova::Server"]
    return template, yaml.safe_load(server["user_data"]["str_replace"]["template"])


def test_the_platform_vm_pulls_and_never_builds():
    _, config = platform_vm_config()
    [unit] = [e for e in config["write_files"] if e["path"] == "/etc/systemd/system/cr-platform.service"]
    text = unit["content"] + "\n".join(" ".join(map(str, c)) for c in config["runcmd"])

    assert "build" not in re.sub(r"--no-build", "", text), text
    assert "compose.yaml pull" in text and "session.yaml" not in text, text


def test_the_platform_vm_runs_the_images_built_from_its_own_checkout():
    _, config = platform_vm_config()
    commands = [" ".join(map(str, c)) for c in config["runcmd"]]
    tagged = next(i for i, c in enumerate(commands) if "CR_IMAGE_TAG=" in c)
    started = next(i for i, c in enumerate(commands) if "cr-platform.service" in c)

    assert "git -C /opt/cr rev-parse HEAD" in commands[tagged]
    assert "/opt/cr/.env" in commands[tagged] and tagged < started
    assert not [c for c in commands if "RANGE_IMAGE_TAG" in c], "slot VMs boot from Glance images, not GHCR"


def test_the_platform_vm_fetches_its_geoip_database_before_starting():
    _, config = platform_vm_config()
    commands = [" ".join(map(str, c)) for c in config["runcmd"]]

    fetched = commands.index("python3 /opt/cr/bin/fetch-geoip")
    started = next(i for i, c in enumerate(commands) if "cr-platform.service" in c)
    assert fetched < started


def test_the_platform_vm_fetches_the_geoip_database_again_every_week_as_the_checkout_s_owner():
    _, config = platform_vm_config()
    written = {entry["path"]: entry["content"] for entry in config["write_files"]}
    commands = [" ".join(map(str, c)) for c in config["runcmd"]]
    service = written["/etc/systemd/system/cr-geoip.service"]
    timer = written["/etc/systemd/system/cr-geoip.timer"]

    assert "ExecStart=/usr/bin/python3 /opt/cr/bin/fetch-geoip" in service.splitlines()
    assert "User=ubuntu" in service.splitlines(), "the checkout and its ingest-geoip folder belong to ubuntu"
    assert {"OnCalendar=weekly", "Persistent=true"} <= set(timer.splitlines()), (
        "MaxMind's GeoLite licence asks a new release to replace the old within 30 days; a monthly run can be 31")
    assert "systemctl enable --now cr-geoip.timer" in commands


def fetch_geoip():
    loader = SourceFileLoader("fetch_geoip", str(ROOT / "bin/fetch-geoip"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def archived(payload: bytes) -> bytes:
    import io

    held = io.BytesIO()
    with tarfile.open(fileobj=held, mode="w:gz") as archive:
        member = tarfile.TarInfo("GeoLite2-City_20261128/GeoLite2-City.mmdb")
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))
    return held.getvalue()


def test_fetch_geoip_replaces_the_database_in_one_rename_and_skips_a_release_it_already_holds(tmp_path, monkeypatch):
    import hashlib

    module = fetch_geoip()
    tgz = archived(b"new release")
    monkeypatch.setattr(module, "HOME", tmp_path)
    monkeypatch.setattr(module, "manifest", lambda: [{"name": "GeoLite2-City.tgz", "url": "https://x/db.tgz",
                                                        "md5_hash": hashlib.md5(tgz).hexdigest()}])
    downloads = []
    monkeypatch.setattr(module, "downloaded", lambda url: downloads.append(url) or tgz)
    (tmp_path / "GeoLite2-City.mmdb").write_bytes(b"old release")

    assert module.main() == 0 and (tmp_path / "GeoLite2-City.mmdb").read_bytes() == b"new release"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["GeoLite2-City.mmdb", "GeoLite2-City.tgz.md5"], (
        "Elasticsearch reloads any *.mmdb it sees change in config/ingest-geoip, so a half-written file must never "
        "carry that name")
    assert module.main() == 0 and len(downloads) == 1, "the weekly run downloads only a release it does not hold"


def test_the_range_key_never_enters_the_user_data():
    template, config = platform_vm_config()

    assert not [name for name in template["parameters"]
                if "key" in name and name not in ("key_name", "keystone")]
    assert "PRIVATE KEY" not in yaml.safe_dump(config)


@pytest.mark.parametrize("changed, auth, which, said", [
    ({}, {"password": ""}, "/bin/openstack", "the entry fsl-range has no auth.password"),
    ({}, {"auth_url": "keystone:5000"}, "/bin/openstack", "auth_url must be an http"),
    ({"network__mgmt": "10.20.0.0/24"}, {}, "/bin/openstack", "overlaps"),
    ({}, {}, None, "openstack CLI"),
])
def test_the_rebuild_refuses_before_touching_the_cloud(tmp_path, monkeypatch, changed, auth, which, said):
    module = rebuild()
    monkeypatch.setattr(module.sys, "executable", str(tmp_path / "python"))

    with pytest.raises(module.Refused, match=said):
        module.load(written_cloud(tmp_path, **changed), clouds(tmp_path, **auth), lambda _: which)


def test_the_openstack_cli_and_the_stack_take_the_identity_from_the_clouds_yaml_entry(tmp_path):
    module = rebuild()

    cloud, environment = module.load(written_cloud(tmp_path), clouds(tmp_path), lambda _: "/bin/openstack")

    assert environment == {"OS_CLOUD": "fsl-range", "OS_CLIENT_CONFIG_FILE": str(tmp_path / "clouds.yaml")}
    assert cloud.signed_in.password == "secret" and cloud.signed_in.user_domain == "Default"
    parameters = module.stack_arguments(cloud)
    assert "flavor=m1.large" in parameters and "image=ubuntu-24.04" in parameters


def test_the_rebuild_refuses_while_an_image_cannot_be_pulled():
    module = rebuild()
    missing = {"bots": "ghcr.io/nekonic/cr-bots is not public, or was never pushed"}

    with pytest.raises(module.Refused, match="cr-bots is not public"):
        module.refuse_unless_published("abc", lambda name, tag: missing.get(name))
    module.refuse_unless_published("abc", lambda name, tag: None)


def test_the_rebuild_keeps_the_range_key_it_has_and_refuses_to_go_on_without_one(tmp_path):
    module = rebuild()
    key = tmp_path / "range-key"
    key.write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n")

    module.keep_range_key(key, None)

    assert key.read_text().startswith("-----BEGIN OPENSSH PRIVATE KEY-----")
    with pytest.raises(module.Refused, match="range's VMs refuse"):
        module.keep_range_key(tmp_path / "absent", None)


def test_the_rebuild_takes_the_range_key_from_the_running_platform_once(tmp_path):
    module = rebuild()

    class Old:
        def ssh(self, command):
            assert "/data/ssh/id_ed25519" in command
            return subprocess.CompletedProcess([], 0, b"-----BEGIN OPENSSH PRIVATE KEY-----\nx\n")

    key = tmp_path / "ssh" / "range-key"
    module.keep_range_key(key, Old())

    assert key.read_bytes().startswith(b"-----BEGIN OPENSSH PRIVATE KEY-----")
    assert key.stat().st_mode & 0o777 == 0o600


def test_the_rebuild_takes_the_jump_host_key_and_the_slot_host_keys_from_the_running_platform():
    module = rebuild()
    held = {"/data/jump/ssh_host_ed25519_key": b"-----BEGIN OPENSSH PRIVATE KEY-----\njump\n",
            "/data/jump/ssh_host_ed25519_key.pub": b"ssh-ed25519 AAAA cr-jump\n"}

    class Old:
        def ssh(self, command, check=True):
            assert not check
            path = command.split()[-1]
            return subprocess.CompletedProcess([], 0 if path in held else 1, held.get(path, b""))

    assert module.carried_files(Old()) == held, "a file the old platform does not have is left for the new one to make"
    assert module.carried_files(None) == {}


def test_the_new_platform_gets_the_carried_files_before_it_is_recreated_so_its_jump_host_key_stays(tmp_path):
    module = rebuild()
    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    platform = NewPlatform()
    carried = {"/data/jump/ssh_host_ed25519_key": b"jump key", "/data/ssh/known_hosts": b"10.0.0.5 ssh-ed25519 AAAA\n"}

    module.hand_over(platform, "secret", key, None, carried=carried)

    [jump] = [command for command in platform.ran if "/data/jump/ssh_host_ed25519_key" in command]
    [hosts] = [command for command in platform.ran if "/data/ssh/known_hosts" in command]
    assert "-u root cr-platform" in jump and platform.fed[jump] == b"jump key"
    assert "-u cr cr-platform" in hosts and platform.fed[hosts] == carried["/data/ssh/known_hosts"]
    recreate = next(index for index, command in enumerate(platform.ran) if "--force-recreate" in command)
    assert platform.ran.index(jump) < recreate and platform.ran.index(hosts) < recreate


def handed_over_with(module, tmp_path, carried):
    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    platform = NewPlatform()
    module.hand_over(platform, "secret", key, None, carried=carried)
    recreate = next(index for index, command in enumerate(platform.ran) if "--force-recreate" in command)
    return platform, recreate


def test_a_replace_carries_the_bots_claude_token_into_the_file_the_new_vm_made_and_starts_the_bots_again(
        tmp_path, capsys):
    module = rebuild()
    token = b"token-of-the-old-platform"

    class Old:
        def ssh(self, command, check=True):
            assert not check
            held = token if command == "sudo cat /opt/cr/claude-oauth-token" else b""
            return subprocess.CompletedProcess([], 0 if held else 1, held)

    carried = module.carried_files(Old())
    platform, recreate = handed_over_with(module, tmp_path, carried)

    assert carried == {"/opt/cr/claude-oauth-token": token}
    [written] = [command for command in platform.ran if "claude-oauth-token" in command]
    assert platform.fed[written] == token and token.decode() not in "".join(platform.ran) + capsys.readouterr().out, (
        "the token goes over ssh on stdin alone and is never printed")
    assert written == "sudo sh -c '[ -f /opt/cr/claude-oauth-token ] && cat > /opt/cr/claude-oauth-token'", (
        "the token goes into the file the new VM's cloud-init made for uid 10001, which keeps its owner and mode; "
        "nothing under /opt/cr is chowned or made again")
    assert platform.ran.index(written) < recreate and platform.ran[recreate].endswith("--force-recreate platform bots"), (
        "the bots' launcher reads the token only when it starts, and the new VM started it with the empty file")


def test_an_old_platform_with_an_empty_bots_token_carries_none_and_leaves_the_bots_as_they_are(tmp_path):
    module = rebuild()

    class Old:
        def ssh(self, command, check=True):
            return subprocess.CompletedProcess([], 0, b"\n" if "claude-oauth-token" in command else b"")

    carried = module.carried_files(Old())
    platform, recreate = handed_over_with(module, tmp_path, carried)

    assert carried == {}
    assert not [command for command in platform.ran if "claude-oauth-token" in command]
    assert platform.ran[recreate].endswith("--force-recreate platform")


def test_the_first_bring_up_makes_the_range_key_and_a_replace_still_refuses_without_one(tmp_path):
    module = rebuild()
    key = tmp_path / "ssh" / "range-key"
    ran = []

    def keygen(argv, stdin=None, check=True):
        ran.append(argv)
        Path(argv[argv.index("-f") + 1]).write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n")
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    module.keep_range_key(key, None, first=True, run=keygen)

    assert ran[0][:2] == ["ssh-keygen", "-q"] and "ed25519" in ran[0] and str(key) in ran[0]
    assert key.is_file()
    module.keep_range_key(key, None, first=True, run=keygen)
    assert len(ran) == 1, "an existing key is never replaced"
    with pytest.raises(module.Refused, match="range's VMs refuse"):
        module.keep_range_key(tmp_path / "absent", None, run=keygen)
    assert len(ran) == 1


def test_the_rebuild_says_what_ssh_answered_when_the_new_vm_never_takes_it(monkeypatch, tmp_path):
    module = rebuild()
    monkeypatch.setattr(module, "SSH_WAIT", -1)
    host = module.Host("ubuntu", "10.0.0.5", tmp_path / "known_hosts", tmp_path / "key")
    monkeypatch.setattr(module, "run", lambda argv, stdin=None, check=True: subprocess.CompletedProcess(
        argv, 255, b"", b"ubuntu@10.0.0.5: Permission denied (publickey)."))

    with pytest.raises(module.Refused, match="Permission denied"):
        host.wait()


def test_the_openstack_cli_beside_the_interpreter_is_found_before_the_path(monkeypatch, tmp_path):
    module = rebuild()
    python = tmp_path / "bin" / "python"
    python.parent.mkdir()
    python.write_text("")
    monkeypatch.setattr(module.sys, "executable", str(python))

    assert module.openstack_cli(lambda name: "/usr/bin/openstack") == "/usr/bin/openstack"
    (python.parent / "openstack").write_text("")
    assert module.openstack_cli(lambda name: "/usr/bin/openstack") == str(python.parent / "openstack")


class FloatingIps:
    def __init__(self, held):
        self.held, self.ran = held, []

    def __call__(self, argv, stdin=None, check=True):
        self.ran.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=self.held)


def test_the_reserved_floating_ip_is_found_by_its_address(tmp_path):
    module = rebuild()
    cloud, _ = module.load(written_cloud(tmp_path, network__address="10.10.10.21"), clouds(tmp_path),
                           lambda _: "/bin/openstack")
    cli = FloatingIps(b"fip-210\n")

    parameters = module.stack_arguments(cloud, cli)

    assert cli.ran == [["openstack", "floating", "ip", "list", "--floating-ip-address",
                        "10.10.10.21", "-f", "value", "-c", "ID"]]
    assert "floating_address=10.10.10.21" in parameters and "floating_ip_id=fip-210" in parameters


class Keypairs:
    def __init__(self, held=None):
        self.held = held
        self.ran = []

    def __call__(self, argv, stdin=None, check=True):
        self.ran.append(argv)
        if argv[:3] == ["openstack", "keypair", "list"]:
            listed = [{"Name": "fsl-claude", "Fingerprint": "x"}] if self.held else []
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(listed).encode())
        if argv[:3] == ["openstack", "keypair", "show"]:
            return subprocess.CompletedProcess(argv, 0, stdout=f"{self.held}\n".encode())
        return subprocess.CompletedProcess(argv, 0, stdout=b"")


def test_the_platform_vm_s_nova_keypair_is_imported_when_missing_and_never_overwritten(tmp_path):
    module = rebuild()
    key = tmp_path / "fsl_claude"
    (tmp_path / "fsl_claude.pub").write_text("ssh-ed25519 AAAAmine me@laptop\n")
    created = ["openstack", "keypair", "create", "--public-key", str(tmp_path / "fsl_claude.pub"), "fsl-claude"]

    missing = Keypairs()
    module.ensure_keypair("fsl-claude", key, missing)
    same = Keypairs(held="ssh-ed25519 AAAAmine Generated-by-Nova")
    module.ensure_keypair("fsl-claude", key, same)
    other = Keypairs(held="ssh-ed25519 AAAAtheirs Generated-by-Nova")
    with pytest.raises(module.Refused, match="fsl-claude .keys.key_name. holds another public key"):
        module.ensure_keypair("fsl-claude", key, other)

    assert missing.ran[-1] == created
    assert created not in same.ran and created not in other.ran, (
        "a keypair of that name is in use by whatever booted with it; replacing it would lock that out"
    )
    with pytest.raises(module.Refused, match="ssh-keygen -y -f"):
        module.ensure_keypair("fsl-claude", tmp_path / "no-such-key", missing)


def test_an_address_the_project_does_not_hold_stops_the_rebuild(tmp_path):
    module = rebuild()
    cloud, _ = module.load(written_cloud(tmp_path, network__address="10.10.10.21"), clouds(tmp_path),
                           lambda _: "/bin/openstack")

    with pytest.raises(module.Refused, match="holds no floating IP at"):
        module.stack_arguments(cloud, FloatingIps(b""))


class NewPlatform:
    def __init__(self):
        self.ran = []
        self.fed = {}

    def ssh(self, command, stdin=None, check=True):
        self.ran.append(command)
        self.fed[command] = stdin
        return subprocess.CompletedProcess([], 0, b"")

    def copy(self, source, destination):
        self.ran.append(f"copy {source} {destination}")

    def settings_fed(self):
        return next(stdin for command, stdin in self.fed.items() if "openstack.env.kept" in command)

    def password_fed(self):
        [fed] = [stdin for command, stdin in self.fed.items() if "openstack-password" in command]
        return fed


def restoring(ran):
    [restore] = [command for command in ran if "stop platform &&" in command]
    return restore


def test_the_row_counts_the_restore_writes_are_printed_so_the_operator_can_hold_them_against_the_backup(tmp_path, capsys):
    module = rebuild()
    store = tmp_path / "store-20261125T042248Z.pgdump"
    store.write_bytes(b"PGDMP archive")
    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")

    class Loading(NewPlatform):
        target = "ubuntu@203.0.113.7"

        def ssh(self, command, stdin=None, check=True):
            done = super().ssh(command, stdin, check)
            if "cr-postgres" in command:
                return subprocess.CompletedProcess([], 0, b"auth_user    7\n", b"rows training_round 5\n")
            return done

    module.hand_over(Loading(), "secret", key, store)

    printed = capsys.readouterr().out
    assert "auth_user    7" in printed and "rows training_round 5" in printed


def test_a_postgresql_archive_is_restored_by_bin_backup_s_own_restore_program(tmp_path):
    module = rebuild()
    store = tmp_path / "store-20261126T000000Z.pgdump"
    store.write_bytes(b"PGDMP")
    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    platform = NewPlatform()

    module.hand_over(platform, "secret", key, store)

    restore = restoring(platform.ran)
    assert restore.endswith(f"cat /opt/cr/backups/{store.name}; }} | sudo docker exec -i cr-postgres bash -s")
    assert shlex.quote(module.backup_module().RESTORE) in restore



def test_a_postgresql_store_with_no_probes_archive_beside_it_is_named_in_the_hand_over(tmp_path, capsys):
    module = rebuild()
    store = tmp_path / "store-20261201T000000+0900.pgdump"
    store.write_bytes(b"PGDMP")
    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    platform = NewPlatform()

    module.hand_over(platform, "secret", key, store)

    assert not [command for command in platform.ran if "probes.restoring" in command]
    printed = capsys.readouterr().out
    assert f"no probes-20261201T000000+0900.tar beside {store}, so /data/probes was left as it was" in printed, (
        f"the new VM got the store without the recordings its checked wargame versions need, and nothing said so:\n"
        f"{printed}")


def test_a_postgresql_backup_takes_the_probes_from_the_old_vm_over_ssh(monkeypatch, tmp_path):
    module = rebuild()
    old = module.Host("ubuntu", "203.0.113.7", tmp_path / "known_hosts", tmp_path / "id")
    given = []
    monkeypatch.setattr(module.subprocess, "run", lambda argv, env, **kw: given.append(env) or subprocess.CompletedProcess(
        argv, 0, stdout=f"{tmp_path}/store-20261210T090000+0900.pgdump\n", stderr=""))

    module.back_up(old)

    reached = shlex.split(given[0]["CR_PROBES_EXEC"])
    assert reached[0] == "ssh" and reached[-2] == old.target
    assert reached[-1] == module.PROBES_EXEC and "compose.yaml run --rm --no-deps" in module.PROBES_EXEC, (
        "bin/backup runs on the operator's host, where no cr-platform runs, and the old VM's platform is stopped")


def test_a_postgresql_backup_takes_the_keys_from_the_old_vm_over_ssh_as_root(monkeypatch, tmp_path):
    module = rebuild()
    old = module.Host("ubuntu", "203.0.113.7", tmp_path / "known_hosts", tmp_path / "id")
    given = []
    monkeypatch.setattr(module.subprocess, "run", lambda argv, env, **kw: given.append(env) or subprocess.CompletedProcess(
        argv, 0, stdout=f"{tmp_path}/store-20261210T090000+0900.pgdump\n", stderr=""))

    module.back_up(old)

    reached = shlex.split(given[0]["CR_KEYS_EXEC"])
    assert reached[0] == "ssh" and reached[-2] == old.target and reached[-1] == module.KEYS_EXEC
    assert module.KEYS_EXEC == module.PROBES_EXEC.replace("--user cr ", "--user root "), (
        "without it bin/backup would run docker compose on the operator's host; the jump host's key is root's")


def test_a_replace_carries_the_session_secret_so_signed_in_sessions_survive_it(tmp_path):
    module = rebuild()
    platform, recreate = handed_over_with(module, tmp_path, {"/data/secret-key": b"secret of the old platform"})

    assert ("/data/secret-key", "cr") in module.CARRIED_FILES
    [written] = [command for command in platform.ran if "/data/secret-key" in command]
    assert "-u cr cr-platform" in written and "umask 077" in written
    assert platform.fed[written] == b"secret of the old platform" and platform.ran.index(written) < recreate, (
        "the entrypoint keeps a /data/secret-key it finds, so the recreated platform signs with the old key")


def test_a_platform_made_where_none_stands_takes_the_jump_host_keys_and_the_session_secret_from_its_backup(
        monkeypatch, tmp_path):
    replacing = Replacing(rebuild(), monkeypatch, tmp_path, holds=False, status=None)
    newest = stamped_backup(replacing.backups, "store-20261219T040000+0900.pgdump", 4)
    data = tmp_path / "data"
    files = {"jump/ssh_host_ed25519_key": b"jump key", "jump/ssh_host_ed25519_key.pub": b"jump public key",
             "jump/authorized_keys": b"", "secret-key": b"session secret", "ssh/id_ed25519": b"range key",
             "ssh/known_hosts": b"10.0.0.5 ssh-ed25519 AAAA\n"}
    for name, held in files.items():
        (data / name).parent.mkdir(parents=True, exist_ok=True)
        (data / name).write_bytes(held)
    with tarfile.open(replacing.backups / "keys-20261219T040000+0900.tar", "w") as archive:
        for name in ("jump", "secret-key", "ssh"):
            archive.add(data / name, arcname=name)

    calls = replacing.run()

    assert calls[-1] == ("hand_over", newest)
    assert replacing.carried == {"/data/jump/ssh_host_ed25519_key": b"jump key",
                                 "/data/jump/ssh_host_ed25519_key.pub": b"jump public key",
                                 "/data/ssh/known_hosts": b"10.0.0.5 ssh-ed25519 AAAA\n",
                                 "/data/secret-key": b"session secret"}, (
        "a lost VM comes back with the jump host's key a learner's known_hosts holds and the secret that signs "
        "their sessions; the range key comes from keys.range")


def test_the_probes_archive_beside_the_store_is_restored_on_the_new_vm_after_the_store(tmp_path):
    module = rebuild()
    store = tmp_path / "store-20261210T090000+0900.pgdump"
    store.write_bytes(b"PGDMP")
    probes = tmp_path / "probes-20261210T090000+0900.tar"
    probes.write_bytes(b"tar")
    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    platform = NewPlatform()

    module.hand_over(platform, "secret", key, store)

    assert f"copy {probes} /opt/cr/backups/{probes.name}" in platform.ran
    [put] = [command for command in platform.ran if "probes.restoring" in command]
    assert put.endswith(f"cat /opt/cr/backups/{probes.name}; }} | {module.PROBES_EXEC}")
    assert shlex.quote(module.backup_module().PUT_PROBES.decode()) in put
    assert platform.ran.index(restoring(platform.ran)) < platform.ran.index(put) < len(platform.ran) - 1, (
        "the probes go in while the platform is stopped, before it starts again")


HEAD = "1" * 40
BASE = "2" * 40


def saved(tmp_path, name, *tags):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([{"Config": "blobs/sha256/x", "RepoTags": list(tags), "Layers": []}]))
    tarball = tmp_path / name
    with tarfile.open(tarball, "w") as archive:
        archive.add(manifest, arcname="manifest.json")
    return tarball


def test_a_sideloaded_image_is_not_looked_for_on_ghcr_and_the_others_are(tmp_path):
    module = rebuild()
    tarball = saved(tmp_path, "bots.tar", f"ghcr.io/nekonic/cr-bots:{HEAD}")
    asked = []

    tarballs = module.sideloaded([f"bots={tarball}"])
    module.refuse_unless_published(BASE, lambda name, tag: asked.append((name, tag)), sideloaded=tarballs)

    assert tarballs == {"bots": module.Tarball(tarball, HEAD)}
    assert asked == [(name, BASE) for name in module.IMAGES if name != "bots"]


@pytest.mark.parametrize("pair, said", [
    ("bots={missing}", "does not exist, so nothing was deleted"),
    ("opnsense={tarball}", "NAME one of"),
    ("bots", "NAME one of"),
    ("bots={wrong}", "holds no single ghcr.io/nekonic/cr-bots:<commit>"),
    ("bots={two}", "holds no single ghcr.io/nekonic/cr-bots:<commit>"),
    ("bots={unreadable}", "not a docker save tarball"),
])
def test_the_rebuild_refuses_a_sideload_it_cannot_run_before_deleting_anything(tmp_path, pair, said):
    module = rebuild()
    paths = {
        "missing": tmp_path / "absent.tar",
        "tarball": saved(tmp_path, "bots.tar", f"ghcr.io/nekonic/cr-bots:{HEAD}"),
        "wrong": saved(tmp_path, "platform.tar", f"ghcr.io/nekonic/cr-platform:{HEAD}",
                       "ghcr.io/nekonic/cr-bots:dev"),
        "two": saved(tmp_path, "both.tar", f"ghcr.io/nekonic/cr-bots:{HEAD}",
                     f"ghcr.io/nekonic/cr-bots:{BASE}"),
        "unreadable": tmp_path / "plain.tar",
    }
    paths["unreadable"].write_text("not a tar")

    with pytest.raises(module.Refused, match=said):
        module.sideloaded([pair.format(**paths)])


class ChangedContexts:
    def __init__(self, changed, broken=False):
        self.changed, self.broken, self.compared = changed, broken, []

    def __call__(self, argv, stdin=None, check=True):
        source, context = argv[argv.index("--") - 2], " ".join(argv[argv.index("--") + 1:])
        self.compared.append((source, context))
        code = 128 if self.broken else 1 if (source, context) in self.changed else 0
        return subprocess.CompletedProcess(argv, code, b"", b"")


def test_every_image_must_be_built_from_what_head_holds():
    module = rebuild()
    built = "3" * 40
    platform_sources = " ".join(module.build_contexts()["platform"])
    git = ChangedContexts({(BASE, platform_sources), (BASE, "bots openapi")})
    platform = {"platform": module.Tarball(Path("p.tar"), built)}

    with pytest.raises(module.Refused, match=rf"sideload them:\n  bots: bots openapi differs between {BASE} and HEAD$"):
        module.refuse_unless_unchanged(BASE, HEAD, platform, git)
    assert (built, platform_sources) in git.compared and (BASE, "bots openapi") in git.compared
    assert not [context for _, context in git.compared if context.startswith("apps/")]
    module.refuse_unless_unchanged(
        BASE, HEAD, {**platform, "bots": module.Tarball(Path("g.tar"), built)}, git)
    with pytest.raises(module.Refused, match=f"platform: {platform_sources} differs between {built} and HEAD"):
        module.refuse_unless_unchanged(BASE, HEAD, platform, ChangedContexts({(built, platform_sources)}))
    assert set(module.build_contexts()) == set(module.IMAGES)


def test_a_commit_missing_here_stops_the_sideload():
    module = rebuild()

    with pytest.raises(module.Refused, match="git fetch it first"):
        module.refuse_unless_unchanged(BASE, HEAD, {}, ChangedContexts(set(), broken=True))


def test_a_sideloaded_rebuild_checks_head_out_and_loads_only_the_named_images(tmp_path):
    module = rebuild()
    store = tmp_path / "store-20261201T000000Z.pgdump"
    store.write_bytes(b"")
    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    bundle = tmp_path / f"cr-{HEAD}.bundle"
    built = "3" * 40
    sideload = module.Sideload(HEAD, bundle, {"bots": module.Tarball(tmp_path / "bots.tar", built)})
    platform = NewPlatform()

    module.hand_over(platform, "secret", key, store, sideload)

    ran = platform.ran
    checkout = next(i for i, command in enumerate(ran) if f"checkout -q --detach {HEAD}" in command)
    assert f"fetch -q /tmp/{bundle.name} HEAD" in ran[checkout]
    [venv] = [command for command in ran if "cr-venv-checkout" in command]
    assert ran.index(venv) > checkout and "--no-block" in venv and module.VENV_COMMAND in venv.replace("'", ""), (
        "a sideload checkout can change uv.lock, and the sync must not hold up the hand-over"
    )
    [load] = [command for command in ran if "docker load" in command]
    assert f"/tmp/bots.tar" in load
    assert (f"docker tag ghcr.io/nekonic/cr-bots:{built} ghcr.io/nekonic/cr-bots:"
            "$(sed -n 's/^CR_IMAGE_TAG=//p' /opt/cr/.env)") in load
    restore = ran.index(restoring(ran))
    assert checkout < ran.index(load) < restore
    assert ran[-1] == "cd /opt/cr && sudo docker compose -f /opt/cr/compose.yaml up -d --force-recreate", (
        "HEAD's compose file may add services, so every service starts, not only the platform; and a file "
        "bind-mounted into a running container keeps the cloned commit's copy after the checkout, so the "
        "collector ran the old filebeat.yml until each service was recreated"
    )
    assert platform.password_fed() == b"secret"
    assert platform.settings_fed() == b"CR_SIDELOADED=bots\n", (
        "the VM keeps the names of the images it loaded from a tarball instead of GHCR's copy at the same tag"
    )


def test_the_restore_stops_every_service_that_holds_the_store_and_starts_them_again(tmp_path):
    module = rebuild()
    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    store = tmp_path / "store-20261124T003326Z.pgdump"
    store.write_bytes(b"PGDMP archive")
    platform = NewPlatform()

    module.hand_over(platform, "secret", key, store)

    restore = restoring(platform.ran)
    assert "compose.yaml stop platform &&" in restore, (
        "on 2026-11-24 the refill container (then cr-rebuild) kept a connection to the store the restore replaced; its lock "
        "made every write of the new platform wait")
    assert platform.ran[-1].endswith("up -d --force-recreate platform")


def test_without_a_sideload_the_rebuild_pulls_everything_and_restarts_only_the_platform_services(tmp_path):
    module = rebuild()
    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    platform = NewPlatform()

    module.hand_over(platform, "secret", key, None)

    assert not [command for command in platform.ran if "docker load" in command or "git " in command]
    assert platform.ran[-1].endswith("up -d --force-recreate platform"), (
        "the password file keeps its inode, so compose sees no change and would keep the platform that read it empty"
    )
    assert platform.settings_fed() == b""
    assert platform.password_fed() == b"secret"
    [written] = [command for command in platform.ran if "openstack-password" in command]
    assert "install -m 600 -o 10001 /dev/null /opt/cr/openstack-password" in written and "cat > /opt/cr/openstack-password" in written, (
        "the platform reads the file as cr (uid 10001), and nothing else may read it"
    )


class Probed:
    target = "ubuntu@203.0.113.7"

    def __init__(self, returncode=0, out=b"", err=b""):
        self.answer = subprocess.CompletedProcess([], returncode, out, err)

    def ssh(self, command, stdin=None, check=True):
        return self.answer


def test_a_vm_that_answers_with_nothing_holds_no_store_and_one_that_says_stored_does():
    module = rebuild()

    assert module.holds_store(Probed(0, b"")) is None
    assert module.holds_store(Probed(0, b"abc123\n")) == module.POSTGRES
    assert module.holds_store(Probed(0, b"abc123\npostgres\n")) == module.POSTGRES


@pytest.mark.parametrize("code, said", [(255, "Permission denied"), (3, "")])
def test_a_vm_that_cannot_be_asked_is_never_taken_to_hold_nothing(code, said):
    module = rebuild()

    with pytest.raises(module.Refused, match="cannot tell whether ubuntu@203.0.113.7 holds"):
        module.holds_store(Probed(code, b"", said.encode()))


@pytest.fixture
def probe(tmp_path):
    module = rebuild()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "sudo").write_text('#!/bin/sh\nexec "$@"\n')
    (bin_dir / "test").write_text('#!/bin/sh\n[ "$@" ]\n')
    for name in ("sudo", "test"):
        (bin_dir / name).chmod(0o755)
    postgres = tmp_path / "storedata"
    script = module.STORE_PROBE.replace(module.POSTGRES_DIRECTORY, str(postgres))

    def run(docker=None, pg=False):
        (bin_dir / "docker").unlink(missing_ok=True)
        if docker is not None:
            (bin_dir / "docker").write_text(f"#!/bin/sh\n{docker}\n")
            (bin_dir / "docker").chmod(0o755)
        if pg:
            postgres.mkdir(exist_ok=True)
        elif postgres.exists():
            postgres.rmdir()
        done = subprocess.run(["/bin/sh", "-c", script], env={"PATH": str(bin_dir)},
                              capture_output=True, text=True)
        return done.returncode, done.stdout.strip()

    return run


def test_the_store_probe_finds_nothing_only_where_docker_is_absent_or_never_ran_the_platform(probe):
    assert probe(docker=None) == (0, ""), "a VM whose cloud-init stopped before Docker has nothing to lose"
    assert probe(docker="exit 0") == (0, ""), "Docker with no platform container and no store file"


def test_the_store_probe_reports_a_running_platform_as_something_to_keep(probe):
    code, out = probe(docker="echo abc123")

    assert code == 0 and out


def test_the_store_probe_names_a_postgresql_store_so_it_is_dumped_not_copied(probe):
    code, out = probe(docker="echo abc123", pg=True)

    assert code == 0 and "postgres" in out.split()


def test_the_store_probe_cannot_tell_when_docker_does_not_answer(probe):
    code, out = probe(docker="exit 1")

    assert code == 3 and not out


class Unfinished(NewPlatform):
    def ssh(self, command, stdin=None, check=True):
        self.ran.append(command)
        return subprocess.CompletedProcess([], 1, b"", b"")


def test_a_vm_whose_first_boot_did_not_finish_stops_the_hand_over_and_says_how_to_make_it_again(tmp_path):
    module = rebuild()
    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    platform = Unfinished()
    platform.target = "ubuntu@203.0.113.7"

    with pytest.raises(module.Refused, match=r"first boot did not finish.*up --replace"):
        module.hand_over(platform, "secret", key, None)
    assert len(platform.ran) == 1


HANDED_OVER = "CR_OPENSTACK_USER=cr\nCR_OPENSTACK_PASSWORD=old\nCR_SIDELOADED=bots,platform\nCR_OPENSTACK_PLATFORM=srv\n"


def rewritten_settings(monkeypatch, tmp_path, sideload):
    module = rebuild()
    checkout = tmp_path / "cr"
    checkout.mkdir()
    settings = checkout / "openstack.env"
    settings.write_text(HANDED_OVER)
    settings.chmod(0o600)
    monkeypatch.setattr(module, "CHECKOUT", str(checkout))
    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    platform = NewPlatform()
    module.hand_over(platform, "secret", key, None, sideload)
    [rewrite] = [command for command in platform.ran if "openstack.env.kept" in command]
    subprocess.run(["/bin/sh", "-c", rewrite], input=platform.fed[rewrite], check=True)
    assert not (checkout / "openstack.env.kept").exists()
    assert stat.S_IMODE(settings.stat().st_mode) == 0o600
    return module, settings.read_text()


def test_a_second_hand_over_leaves_one_password_line_and_keeps_every_line_it_does_not_own(monkeypatch, tmp_path):
    _, settings = rewritten_settings(monkeypatch, tmp_path, None)

    assert settings == (
        "CR_OPENSTACK_USER=cr\nCR_SIDELOADED=bots,platform\nCR_OPENSTACK_PLATFORM=srv\n"
    ), (
        "plain up redoes the hand-over on a VM that was sideloaded and keeps the names of the images it loaded"
    )


def test_a_sideloading_hand_over_rewrites_the_sideloaded_line_too(monkeypatch, tmp_path):
    module = rebuild()
    sideload = module.Sideload(HEAD, tmp_path / "head.bundle",
                               {"bots": module.Tarball(tmp_path / "bots.tar", "3" * 40)})

    _, settings = rewritten_settings(monkeypatch, tmp_path, sideload)

    assert settings == "CR_OPENSTACK_USER=cr\nCR_OPENSTACK_PLATFORM=srv\nCR_SIDELOADED=bots\n", (
        "the password leaves the environment file for its own file"
    )


def test_the_range_key_is_written_into_a_platform_container_that_is_started_first(tmp_path):
    module = rebuild()
    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    platform = NewPlatform()

    module.hand_over(platform, "secret", key, None)

    started = next(i for i, command in enumerate(platform.ran) if "up -d platform >/dev/null" in command)
    written = next(i for i, command in enumerate(platform.ran) if "docker exec -i -u cr cr-platform" in command)
    assert started < written, (
        "a redone hand-over found the platform container stopped and docker exec refused the key "
        "with 'container ... is not running'"
    )


def test_a_platform_container_that_will_not_start_stops_the_hand_over_before_anything_is_written(tmp_path):
    module = rebuild()

    class Stopped(NewPlatform):
        target = "ubuntu@203.0.113.7"

        def ssh(self, command, stdin=None, check=True):
            self.ran.append(command)
            failing = "up -d platform >/dev/null" in command
            return subprocess.CompletedProcess([], 1 if failing else 0, b"", b"dependency failed" if failing else b"")

    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    platform = Stopped()

    with pytest.raises(module.Refused, match=r"cr-platform container on ubuntu@203.0.113.7 is not running.*dependency failed"):
        module.hand_over(platform, "secret", key, None)
    assert not [command for command in platform.ran
                if "docker exec" in command or "openstack.env" in command or "openstack-password" in command]


def test_the_password_that_marks_a_finished_hand_over_is_written_after_the_store_is_restored(tmp_path):
    module = rebuild()
    store = tmp_path / "store-20261201T000000Z.pgdump"
    store.write_bytes(b"")
    key = tmp_path / "range-key"
    key.write_bytes(b"-----BEGIN OPENSSH PRIVATE KEY-----\n")
    platform = NewPlatform()

    module.hand_over(platform, "secret", key, store)

    restore = platform.ran.index(restoring(platform.ran))
    marked = next(i for i, command in enumerate(platform.ran) if "openstack-password" in command)
    assert restore < marked < len(platform.ran) - 1, (
        "plain up takes a VM with the password line as handed over and restores nothing; a hand-over "
        "that broke before its store was in place must not leave that line behind"
    )


@pytest.mark.parametrize("code, done", [(0, True), (1, False)])
def test_the_hand_over_counts_as_done_only_when_the_password_file_holds_one(code, done):
    assert rebuild().hand_over_done(Probed(code)) is done


@pytest.mark.parametrize("code, said", [(255, "Connection timed out"), (2, "Permission denied")])
def test_a_hand_over_that_cannot_be_checked_is_never_redone(code, said):
    module = rebuild()

    with pytest.raises(module.Refused, match="cannot tell whether ubuntu@203.0.113.7 took its hand-over"):
        module.hand_over_done(Probed(code, b"", said.encode()))


def test_the_hand_over_check_reads_a_missing_or_empty_password_file_as_not_done(monkeypatch, tmp_path):
    module = rebuild()
    checkout = tmp_path / "cr"
    checkout.mkdir()
    monkeypatch.setattr(module, "CHECKOUT", str(checkout))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "sudo").write_text('#!/bin/sh\nexec "$@"\n')
    (bin_dir / "sudo").chmod(0o755)

    class Shell:
        target = "ubuntu@203.0.113.7"

        def ssh(self, command, stdin=None, check=True):
            return subprocess.run(["/bin/sh", "-c", command], env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
                                  capture_output=True)

    assert module.hand_over_done(Shell()) is False, "cloud-init has not made the password file yet"
    (checkout / "openstack-password").write_text("")
    assert module.hand_over_done(Shell()) is False, "cloud-init makes it empty; the hand-over fills it"
    (checkout / "openstack-password").write_text("secret")
    assert module.hand_over_done(Shell()) is True


def stamped_backup(directory, name, rows):
    directory.mkdir(exist_ok=True)
    path = directory / name
    path.write_bytes(b"PGDMP archive" if rows else b"not an archive")
    return path


def test_the_newest_backup_that_holds_rows_is_the_one_restored(monkeypatch, tmp_path):
    module = rebuild()
    backups = tmp_path / "backups"
    monkeypatch.setattr(module, "BACKUPS", backups)
    assert module.newest_backup() is None
    stamped_backup(backups, "store-20261001T000000Z.pgdump", 3)
    wanted = stamped_backup(backups, "store-20261002T000000Z.pgdump", 2)
    stamped_backup(backups, "store-20261003T000000Z.pgdump", 0)
    stamped_backup(backups, "store-before-the-move.pgdump", 5)
    (backups / "store-20261005T000000Z.pgdump").write_bytes(b"not a store")

    assert module.newest_backup() == wanted, (
        "an empty backup or one that is not a store is skipped, and a file named by hand is never "
        "picked, as bin/backup never removes it"
    )
    (backups / "store-20261006T000000Z.pgdump").write_bytes(b"PGDMP archive")
    (backups / "store-20261007T000000Z.pgdump").write_bytes(b"not an archive")
    assert module.newest_backup() == backups / "store-20261006T000000Z.pgdump", (
        "after the move to PostgreSQL the newest pg_dump archive wins over every older SQLite backup")


class Resumed:
    def __init__(self, module, monkeypatch, tmp_path, answers=False, done=False, holds=False, kept=None):
        self.module, self.calls = module, []
        self.backups = tmp_path / "backups"
        monkeypatch.setattr(module, "BACKUPS", self.backups)
        self.cloud, self.environment = module.load(
            written_cloud(tmp_path, keys__range=str(tmp_path / "range-key")), clouds(tmp_path), lambda _: "/bin/openstack")
        monkeypatch.setattr(module, "api_answers", lambda address: answers)
        monkeypatch.setattr(module.Host, "wait", lambda host: self.calls.append("ssh"))
        monkeypatch.setattr(module, "hand_over_done", lambda host: done)
        monkeypatch.setattr(module, "holds_store", lambda host: holds)
        monkeypatch.setattr(module, "start_platform", lambda host: self.calls.append("start"))
        monkeypatch.setattr(module, "keep_range_key",
                            lambda key, old, first=False, run=None: self.calls.append(("key", old is not None, first)))
        monkeypatch.setattr(module, "hand_over",
                            lambda host, password, key, store, sideload=None: self.calls.append(("hand_over", store)))
        monkeypatch.setattr(module, "wait_for_api", lambda address: self.calls.append("api"))
        monkeypatch.setattr(module, "carry_range_settings", lambda host, cloud: self.calls.append("range"))
        monkeypatch.setattr(module, "warm_role_images", lambda cloud: self.calls.append("warm"))
        monkeypatch.setattr(module, "back_up",
                            lambda host, keep=1, kind=module.POSTGRES: self.calls.append(("back_up", kind)) or kept)

    def resume(self, sideload=()):
        self.module.resume(self.cloud, self.environment, "203.0.113.7", list(sideload))
        return self.calls


def test_a_platform_that_answers_and_took_its_hand_over_is_left_alone(monkeypatch, tmp_path):
    assert Resumed(rebuild(), monkeypatch, tmp_path, answers=True, done=True).resume() == ["ssh", "warm", "range", "api"]


def test_a_platform_that_answers_without_its_password_line_gets_the_hand_over_again(monkeypatch, tmp_path):
    module = rebuild()
    kept = tmp_path / "backups/store-20261210T174543+0900.pgdump"
    kept.parent.mkdir()
    kept.write_bytes(b"PGDMP the store this VM holds")
    calls = Resumed(module, monkeypatch, tmp_path, answers=True, done=False, holds=module.POSTGRES, kept=kept).resume()

    assert calls == ["ssh", "start", ("key", True, False), ("back_up", "postgres"), ("hand_over", None), "warm",
                     "range", "api"], (
        "a container started before the password line went away still answers; the range build "
        "then fails, so the answer alone does not mean the hand-over was taken")


def test_a_stack_whose_platform_never_took_its_hand_over_gets_it_instead_of_a_twenty_minute_wait(
        monkeypatch, tmp_path):
    calls = Resumed(rebuild(), monkeypatch, tmp_path, done=False).resume()

    assert calls == ["ssh", ("key", False, True), ("hand_over", None), "warm", "range", "api"]


def test_a_platform_that_took_its_hand_over_and_is_still_booting_is_waited_for(monkeypatch, tmp_path):
    assert Resumed(rebuild(), monkeypatch, tmp_path, done=True).resume() == ["ssh", "warm", "range", "api"]


def test_a_hand_over_redone_on_a_vm_that_holds_a_store_takes_the_key_from_it(monkeypatch, tmp_path):
    module = rebuild()
    kept = tmp_path / "backups/store-20261210T174543+0900.pgdump"
    kept.parent.mkdir()
    kept.write_bytes(b"PGDMP the store this VM holds")
    calls = Resumed(module, monkeypatch, tmp_path, done=False, holds=module.POSTGRES, kept=kept).resume()

    assert calls == ["ssh", "start", ("key", True, False), ("back_up", "postgres"), ("hand_over", None), "warm",
                     "range", "api"], (
        "the store's container may be stopped; the key is taken from it with docker exec, and a store that "
        "holds rows stays where it is"
    )


def test_a_hand_over_redone_on_a_vm_whose_postgresql_store_holds_no_rows_restores_the_newest_backup(
        monkeypatch, tmp_path, capsys):
    module = rebuild()
    holds = module.holds_store(Probed(0, b"4f1c2d9e8a7b\npostgres\n"))
    resumed = Resumed(module, monkeypatch, tmp_path, done=False, holds=holds, kept=None)
    resumed.backups.mkdir()
    newest = resumed.backups / "store-20261210T174543+0900.pgdump"
    newest.write_bytes(b"PGDMP a store with rounds")

    calls = resumed.resume()

    assert calls == ["ssh", "start", ("key", True, False), ("back_up", "postgres"), ("hand_over", newest), "warm",
                     "range", "api"], (
        "a new VM's first boot ran compose up, so its PostgreSQL store exists and holds only what migrations make; "
        "the hand-over cut short left it there, and the backup taken before the replace is the only copy")
    assert f"restoring {newest}" in capsys.readouterr().out


def test_a_hand_over_redone_on_a_vm_that_holds_no_store_restores_the_newest_backup(monkeypatch, tmp_path, capsys):
    resumed = Resumed(rebuild(), monkeypatch, tmp_path, done=False, holds=False)
    newest = stamped_backup(resumed.backups, "store-20261019T033253Z.pgdump", 4)

    assert ("hand_over", newest) in resumed.resume()
    assert f"restoring {newest}" in capsys.readouterr().out


@pytest.mark.parametrize("done", [False, True], ids=["hand-over-redone", "hand-over-taken"])
def test_a_sideload_on_a_standing_vm_is_refused_before_anything_is_asked_of_it(monkeypatch, tmp_path, done):
    module = rebuild()
    resumed = Resumed(module, monkeypatch, tmp_path, answers=True, done=done)

    with pytest.raises(module.Refused, match="up --replace --sideload"):
        resumed.resume(["platform=x.tar"])
    assert resumed.calls == [], "a sideload applies only to a new VM; up without --replace would report success"


class PlatformShell:
    target = "ubuntu@203.0.113.7"

    def __init__(self):
        self.recreated = []

    def ssh(self, command, stdin=None, check=True):
        if "docker compose" in command:
            self.recreated.append(command)
            return subprocess.CompletedProcess([], 0, b"", b"")
        return subprocess.run(["/bin/sh", "-c", command], input=stdin, capture_output=True, check=check)


STANDING_SETTINGS = ("CR_OPENSTACK_USER=cr\nCR_OPENSTACK_MAX_RANGES={max_ranges}\n"
                     "CR_OPENSTACK_IMAGES={images}\nCR_OPENSTACK_FLAVORS={flavors}\nCR_OPENSTACK_PLATFORM=srv\n")
BAKED_FIRST = "kali=cr-kali-bake1 waf=cr-waf-bake1 infra=cr-infra-bake1"


def standing_settings(monkeypatch, tmp_path, images):
    module = rebuild()
    cloud, _ = module.load(written_cloud(tmp_path, compute__images=images), clouds(tmp_path), lambda _: "/bin/openstack")
    given = cloud.heat_parameters()
    checkout = tmp_path / "cr"
    checkout.mkdir()
    settings = checkout / "openstack.env"
    settings.write_text(STANDING_SETTINGS.format(**{**given, "images": BAKED_FIRST}))
    settings.chmod(0o600)
    monkeypatch.setattr(module, "CHECKOUT", str(checkout))
    return module, cloud, settings


def test_a_plain_up_carries_a_new_role_image_from_cloud_yaml_to_the_standing_platform(monkeypatch, tmp_path, capsys):
    images = {"kali": "cr-kali-bake1", "waf": "cr-waf-bake13", "infra": "cr-infra-bake1"}
    module, cloud, settings = standing_settings(monkeypatch, tmp_path, images)
    platform = PlatformShell()

    assert module.carry_range_settings(platform, cloud) is True

    lines = settings.read_text().splitlines()
    assert "CR_OPENSTACK_IMAGES=kali=cr-kali-bake1 waf=cr-waf-bake13 infra=cr-infra-bake1" in lines
    assert lines[0] == "CR_OPENSTACK_USER=cr" and "CR_OPENSTACK_PLATFORM=srv" in lines, "every other line is kept"
    assert sum(line.startswith("CR_OPENSTACK_IMAGES=") for line in lines) == 1
    assert stat.S_IMODE(settings.stat().st_mode) == 0o600 and not (settings.parent / "openstack.env.kept").exists()
    assert platform.recreated == [f"cd {module.CHECKOUT} && {module.standing_writers('up -d --force-recreate')}"]
    assert "waf=cr-waf-bake13" in capsys.readouterr().out


def test_a_plain_up_whose_cloud_yaml_matches_the_platform_recreates_nothing(monkeypatch, tmp_path):
    images = {"kali": "cr-kali-bake1", "waf": "cr-waf-bake1", "infra": "cr-infra-bake1"}
    module, cloud, settings = standing_settings(monkeypatch, tmp_path, images)
    before = settings.read_text()
    platform = PlatformShell()

    assert module.carry_range_settings(platform, cloud) is False
    assert settings.read_text() == before and platform.recreated == []


WARMED = {"kali": "cr-kali-bake7", "waf": "cr-waf-bake9", "infra": "cr-infra-bake4"}


class Nova:
    def __init__(self, polls, left=(), faults=None):
        self.ran, self.polls, self.left, self.faults, self.made = [], iter(polls), list(left), faults or {}, {}

    def __call__(self, argv, stdin=None, check=True):
        self.ran.append(argv)
        if argv[1:3] == ["server", "create"]:
            ident = f"id-{argv[-1]}"
            self.made[argv[-1].rsplit("-", 1)[1]] = ident
            return subprocess.CompletedProcess(argv, 0, f"{ident}\n".encode(), b"")
        if argv[1:3] == ["server", "list"]:
            if not self.made:
                rows = [{"ID": ident, "Name": name, "Status": "ACTIVE"} for ident, name in self.left]
            else:
                states = next(self.polls)
                rows = [{"ID": self.made[role], "Name": f"cr-warm-{role}", "Status": state}
                        for role, state in states.items()]
            return subprocess.CompletedProcess(argv, 0, json.dumps(rows).encode(), b"")
        if argv[1:3] == ["server", "show"]:
            return subprocess.CompletedProcess(argv, 0, self.faults.get(argv[3], "").encode(), b"")
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    def deletes(self):
        return [argv for argv in self.ran if argv[1:3] == ["server", "delete"]]


def warm_cloud(tmp_path, zone=""):
    module = rebuild()
    cloud, _ = module.load(written_cloud(tmp_path, compute__images=WARMED, compute__availability_zone=zone),
                           clouds(tmp_path), lambda _: "/bin/openstack")
    return module, cloud


class Ticking:
    def __init__(self, step=10.0):
        self.now, self.step, self.slept = 0.0, step, 0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.slept += 1
        self.now += self.step


def test_up_boots_a_server_from_each_role_image_and_deletes_them_once_each_is_active(tmp_path, capsys):
    module, cloud = warm_cloud(tmp_path)
    nova = Nova([{"kali": "BUILD", "waf": "ACTIVE", "infra": "BUILD"},
                 {"kali": "BUILD", "waf": "ACTIVE", "infra": "ACTIVE"},
                 {"kali": "ACTIVE", "waf": "ACTIVE", "infra": "ACTIVE"}])
    ticking = Ticking()

    module.warm_role_images(cloud, run=nova, sleep=ticking.sleep, clock=ticking.clock)

    creates = [argv for argv in nova.ran if argv[1:3] == ["server", "create"]]
    assert sorted(argv[-1] for argv in creates) == ["cr-warm-infra", "cr-warm-kali", "cr-warm-waf"]
    for argv in creates:
        role = argv[-1].rsplit("-", 1)[1]
        asked = " ".join(argv)
        assert f"--image {WARMED[role]} " in asked and f"--flavor {cloud.flavors[role]} " in asked
        assert "--nic none" in asked, "the server needs no network to put its image in the compute node's cache"
        assert f"--property cr_image={WARMED[role]}" in asked, "DELETE /leftovers/ removes one an interrupted up left"
        assert "--availability-zone" not in asked
    assert ticking.slept == 2
    assert nova.deletes() == [["openstack", "server", "delete", "--wait", *sorted(nova.made.values())]]
    assert nova.ran[-1] == nova.deletes()[0], "the servers go only once every image has booted"
    out = capsys.readouterr().out
    assert all(image in out for image in WARMED.values())


def test_a_named_availability_zone_is_where_the_role_images_boot(tmp_path):
    module, cloud = warm_cloud(tmp_path, zone="nova:com01")
    nova = Nova([{"kali": "ACTIVE", "waf": "ACTIVE", "infra": "ACTIVE"}])

    module.warm_role_images(cloud, run=nova, sleep=lambda seconds: None, clock=lambda: 0.0)

    creates = [" ".join(argv) for argv in nova.ran if argv[1:3] == ["server", "create"]]
    assert len(creates) == 3 and all("--availability-zone nova:com01 " in asked for asked in creates)


def test_a_role_image_whose_server_fails_stops_up_and_every_server_it_asked_for_is_deleted(tmp_path):
    module, cloud = warm_cloud(tmp_path)
    nova = Nova([{"kali": "BUILD", "waf": "ACTIVE", "infra": "BUILD"},
                 {"kali": "ERROR", "waf": "ACTIVE", "infra": "BUILD"}],
                faults={"id-cr-warm-kali": "{'code': 500, 'message': 'No valid host was found.'}"})

    with pytest.raises(module.Refused, match=r"cr-kali-bake7.*No valid host was found"):
        module.warm_role_images(cloud, run=nova, sleep=lambda seconds: None, clock=lambda: 0.0)

    assert nova.deletes() == [["openstack", "server", "delete", "--wait", *sorted(nova.made.values())]]


def test_a_role_image_still_booting_when_the_wait_runs_out_stops_up_and_its_servers_are_deleted(tmp_path):
    module, cloud = warm_cloud(tmp_path)
    nova = Nova(iter(lambda: {"kali": "BUILD", "waf": "ACTIVE", "infra": "ACTIVE"}, None))
    ticking = Ticking(step=module.WARM_WAIT / 3)

    with pytest.raises(module.Refused, match=r"cr-kali-bake7"):
        module.warm_role_images(cloud, run=nova, sleep=ticking.sleep, clock=ticking.clock)

    assert ticking.slept == 4
    assert nova.deletes() == [["openstack", "server", "delete", "--wait", *sorted(nova.made.values())]]


def test_servers_an_earlier_up_left_booting_its_images_are_deleted_before_any_is_asked_for(tmp_path):
    module, cloud = warm_cloud(tmp_path)
    nova = Nova([{"kali": "ACTIVE", "waf": "ACTIVE", "infra": "ACTIVE"}], left=[("old-1", "cr-warm-kali")])

    module.warm_role_images(cloud, run=nova, sleep=lambda seconds: None, clock=lambda: 0.0)

    first_create = next(index for index, argv in enumerate(nova.ran) if argv[1:3] == ["server", "create"])
    assert ["openstack", "server", "delete", "--wait", "old-1"] in nova.ran[:first_create]


class Replacing:
    def __init__(self, module, monkeypatch, tmp_path, holds, status="CREATE_COMPLETE", kept_rows=1,
                 address="203.0.113.7"):
        self.calls = []
        self.backups = tmp_path / "backups"
        monkeypatch.setattr(module, "BACKUPS", self.backups)
        self.cloud, self.environment = module.load(
            written_cloud(tmp_path, keys__range=str(tmp_path / "range-key")), clouds(tmp_path), lambda _: "/bin/openstack")
        monkeypatch.setattr(module, "commit_of", lambda repository, ref: "a" * 40)
        monkeypatch.setattr(module, "refuse_unless_published", lambda *args, **kwargs: None)
        monkeypatch.setattr(module, "ensure_keypair", lambda name, key_file: None)
        monkeypatch.setattr(module, "stack_status", lambda stack: status)
        monkeypatch.setattr(module, "refuse_if_held", lambda stack, run=None: None)
        monkeypatch.setattr(module, "address_of", lambda stack, run=None: address)
        monkeypatch.setattr(module, "holds_store", lambda old: holds)
        monkeypatch.setattr(module, "start_platform", lambda old: self.calls.append("start"))
        monkeypatch.setattr(module, "keep_range_key",
                            lambda key, old, first=False, run=None: self.calls.append(("key", old is not None, first)))

        def back_up(old, keep, kind=None):
            self.calls.append("back_up")
            self.kept = stamped_backup(self.backups, "store-20261020T120000Z.pgdump", kept_rows)
            return self.kept

        monkeypatch.setattr(module, "back_up", back_up)
        monkeypatch.setattr(module, "standing_name", lambda stack, run=None: stack)
        monkeypatch.setattr(module, "reserved_floating_ip", lambda address, run=None: "fip")
        monkeypatch.setattr(module, "stack_arguments", lambda cloud, run=None, floating=None: [])
        monkeypatch.setattr(module, "stop_writers", lambda host: None)
        monkeypatch.setattr(module, "create_beside",
                            lambda parameters, name, run=None: self.calls.append("replace_stack"))
        monkeypatch.setattr(module, "takeover_of", lambda old, new, floating, run=None: None)
        monkeypatch.setattr(module, "take_over", lambda moved, run=None: None)
        monkeypatch.setattr(module, "retire", lambda old, moved, run=None: None)
        monkeypatch.setattr(module.Host, "wait", lambda host: None)
        monkeypatch.setattr(module, "carried_files", lambda old: {"/data/ssh/known_hosts": b"kept"} if old else {})
        monkeypatch.setattr(module, "hand_over",
                            lambda host, password, key, store, sideload=None, carried=None:
                            self.calls.append(("hand_over", store)) or setattr(self, "carried", carried))
        monkeypatch.setattr(module, "wait_for_api", lambda address: None)
        monkeypatch.setattr(module, "warm_role_images", lambda cloud: self.calls.append("warm"))
        self.module = module

    def run(self):
        self.module.rebuild(self.cloud, self.environment)
        return self.calls


def test_replacing_a_platform_that_never_stored_anything_needs_no_backup(monkeypatch, tmp_path, capsys):
    calls = Replacing(rebuild(), monkeypatch, tmp_path, holds=False).run()

    assert calls == ["warm", ("key", False, True), "replace_stack", ("hand_over", None)], (
        "the new role images are in the compute node's cache before the old platform stops")
    assert "starts with an empty store" in capsys.readouterr().out


def test_replacing_a_platform_that_holds_a_store_still_backs_it_up_first(monkeypatch, tmp_path):
    replacing = Replacing(rebuild(), monkeypatch, tmp_path, holds=True)
    calls = replacing.run()

    assert calls == ["warm", "start", ("key", True, True), "back_up", "replace_stack", ("hand_over", replacing.kept)]
    assert replacing.carried == {"/data/ssh/known_hosts": b"kept"}, "the old platform's carried files reach the new one"


@pytest.mark.parametrize("status", ["CREATE_COMPLETE", "CREATE_FAILED", None],
                         ids=["vm-that-never-took-its-hand-over", "failed-stack", "no-stack-after-down"])
def test_a_platform_made_where_no_store_stands_gets_the_newest_backup(monkeypatch, tmp_path, capsys, status):
    replacing = Replacing(rebuild(), monkeypatch, tmp_path, holds=False, status=status)
    newest = stamped_backup(replacing.backups, "store-20261019T033253Z.pgdump", 4)

    calls = replacing.run()

    assert calls[-1] == ("hand_over", newest), (
        "up --replace backed the store up, the new VM's hand-over failed, and the advice is to run "
        "up --replace again: that VM holds no store, so the backup is the only copy and must be restored"
    )
    assert f"restoring {newest}" in capsys.readouterr().out


def test_a_replaced_vm_whose_store_is_empty_hands_on_the_older_backup_that_holds_rows(monkeypatch, tmp_path):
    replacing = Replacing(rebuild(), monkeypatch, tmp_path, holds=True, kept_rows=0)
    older = stamped_backup(replacing.backups, "store-20261019T033253Z.pgdump", 4)

    calls = replacing.run()

    assert calls[-1] == ("hand_over", older)


STOPPED_REPLACE = """
import os, sys, time
from pathlib import Path
import pytest
from tests.test_cloud_command import command
from tests.test_prebuilt_images import Replacing, rebuild

entry, marker, scratch = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
cloud = command() if entry == "cloud" else None
module = cloud.rebuild if cloud else rebuild()
patch = pytest.MonkeyPatch()
replacing = Replacing(module, patch, scratch, holds=True)


def noted(line):
    with marker.open("a") as written:
        written.write(line + "\\n")


def hand_over(*args, **kwargs):
    noted("handing over")
    for _ in range(1200):
        time.sleep(0.05)


patch.setattr(module, "hand_over", hand_over)
patch.setattr(module, "load", lambda args: (replacing.cloud, replacing.environment))
patch.setattr(module, "delete_stack", lambda stack, run=None: noted(f"deleted {stack}"))
if cloud:
    patch.setattr(module, "working_address", lambda stack: "203.0.113.7")
    patch.setattr(cloud, "before_a_replace", lambda: None)
    sys.exit(cloud.main(["up", "--replace"]))
sys.exit(module.main([]))
"""


def controlling_terminal():
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


@pytest.mark.parametrize("entry", ["platform-rebuild", "cloud"])
@pytest.mark.parametrize("stopped_by", ["SIGTERM", "hangup"])
def test_a_replace_stopped_by_sigterm_or_a_hung_up_terminal_still_gives_the_old_platform_its_place_back(
        tmp_path, entry, stopped_by):
    marker = tmp_path / "marker"
    marker.touch()
    master, terminal = os.openpty()
    child = subprocess.Popen([sys.executable, "-c", STOPPED_REPLACE, entry, str(marker), str(tmp_path)],
                             cwd=ROOT / "platform", stdin=terminal, stdout=terminal, stderr=terminal,
                             start_new_session=True, preexec_fn=controlling_terminal)
    os.close(terminal)
    try:
        deadline = time.monotonic() + 60
        while "handing over" not in marker.read_text() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        assert "handing over" in marker.read_text(), "the replace never reached the hand-over"
        if stopped_by == "SIGTERM":
            child.send_signal(signal.SIGTERM)
        else:
            os.close(master)
            master = None
        child.wait(timeout=60)
    finally:
        if child.poll() is None:
            child.kill()
        if master is not None:
            os.close(master)

    assert marker.read_text().splitlines() == ["handing over", "deleted cr-platform-b"], (
        f"a replace stopped during the hand-over (exit {child.returncode}) must give the old VM its address, "
        f"port and writers back and delete the half-made stack, or the next run finds both stacks standing")
    assert child.returncode == 1


def test_a_standing_stack_whose_address_cannot_be_read_is_never_deleted(monkeypatch, tmp_path):
    module = rebuild()
    replacing = Replacing(module, monkeypatch, tmp_path, holds=True, address=None)

    with pytest.raises(module.Refused, match="CREATE_COMPLETE but its address output cannot be read"):
        replacing.run()
    assert replacing.calls == []


HELD = "3" * 40
HELD_SETTINGS = f"CR_IMAGE_TAG={HELD}\nCR_PUBLIC_URL=\nCR_TRUSTED_PROXIES=192.0.2.10/32\nCR_BOT_RUNS_MAX=5\n"
HELD_TURNSTILE = "CR_TURNSTILE_SITE_KEY=held-site\nCR_TURNSTILE_SECRET=held-secret\n"


class StandingPlatform(NewPlatform):
    target = "ubuntu@203.0.113.7"

    def __init__(self, handed_over=True, turnstile_kept=False, failing=None, refused=SystemExit):
        super().__init__()
        self.handed_over = handed_over
        self.turnstile_kept = turnstile_kept
        self.failing, self.refused = failing, refused

    def wait(self):
        self.ran.append("wait")

    def ssh(self, command, stdin=None, check=True):
        super().ssh(command, stdin, check)
        if "rev-parse HEAD" in command:
            return subprocess.CompletedProcess([], 0, f"{HELD}\n{HELD_SETTINGS}".encode())
        if command.startswith("grep -E '^(CR_TURNSTILE") and "/opt/cr/openstack.env" in command:
            return subprocess.CompletedProcess([], 0, HELD_TURNSTILE.encode())
        if self.failing and self.failing in command:
            if check:
                raise self.refused("platform-rebuild: ssh exited 1: toomanyrequests")
            return subprocess.CompletedProcess([], 1, b"", b"toomanyrequests")
        handed = "openstack-password" not in command or self.handed_over
        kept = "grep -q '^CR_TURNSTILE" not in command or self.turnstile_kept
        return subprocess.CompletedProcess([], 0 if handed and kept else 1, b"")


def refreshing(monkeypatch, module, host, published=lambda name, tag: None):
    cloud = Namespace(repository="https://example.invalid/cr.git", ref="dev", key_file="~/.ssh/key", public_url="",
                      trusted_proxies=("192.0.2.10/32",), bot_runs=5)
    waited = []
    monkeypatch.setattr(module, "commit_of", lambda repository, ref: HEAD)
    monkeypatch.setattr(module, "published", published)
    monkeypatch.setattr(module, "Host", lambda *args: host)
    monkeypatch.setattr(module, "wait_for_api", waited.append)
    clock = iter([100.0, 142.0])
    return lambda: module.refresh(cloud, "203.0.113.7", clock=lambda: next(clock)), waited


def test_a_refresh_moves_the_checkout_to_the_ref_pulls_and_recreates_the_platform_keeping_owners_and_volumes(
        monkeypatch):
    module = rebuild()
    host = StandingPlatform()
    refresh, waited = refreshing(monkeypatch, module, host)

    elapsed = refresh()

    ran = host.ran
    checkout = next(i for i, command in enumerate(ran) if f"checkout -q --detach {HEAD}" in command)
    assert "fetch -q origin dev" in ran[checkout] and not ran[checkout].startswith("sudo")
    [tag] = [command for command in ran if "/opt/cr/.env.kept" in command]
    assert "-e '^CR_IMAGE_TAG='" in tag and "-e '^CR_TRUSTED_PROXIES='" in tag and "-e '^CR_BOT_RUNS_MAX='" in tag and not tag.startswith("sudo")
    assert host.fed[tag] == f"CR_IMAGE_TAG={HEAD}\nCR_PUBLIC_URL=\nCR_TRUSTED_PROXIES=192.0.2.10/32\nCR_BOT_RUNS_MAX=5\n".encode()
    assert ran[-1] == module.refresh_command()
    [pulled] = [i for i, command in enumerate(ran) if "docker pull" in command]
    assert pulled < checkout and f"ghcr.io/nekonic/cr-platform:{HEAD}" in ran[pulled] and \
        f"ghcr.io/nekonic/cr-bots:{HEAD}" in ran[pulled], "the ref's own images are pulled before the checkout moves"
    assert checkout < ran.index(tag) < ran.index(module.pull_command()) < len(ran) - 1
    assert "pull" not in ran[-1]
    assert "up -d --force-recreate --no-deps platform bots collector" in ran[-1], (
        "the platform's code and filebeat.yml are bind-mounted, so those services start again on the new checkout"
    )
    assert ran[-1].endswith("up -d --remove-orphans"), (
        "a refresh onto a checkout without the refill service left cr-refill running the old loop beside the platform")
    assert not [command for command in ran if re.search(r"chown|chmod|install -m|volume rm", command)]
    assert not re.search(r"\bdown\b|\s-v\b|--volumes|\brm\b", ran[-1])
    assert waited == ["203.0.113.7"] and elapsed == 42.0


def test_a_refresh_whose_compose_pull_fails_puts_the_checkout_and_its_settings_back(monkeypatch):
    module = rebuild()
    host = StandingPlatform(failing="pull --quiet", refused=module.Refused)
    refresh, waited = refreshing(monkeypatch, module, host)

    with pytest.raises(module.Refused, match="put back"):
        refresh()

    checkouts = [command for command in host.ran if "checkout -q --detach" in command]
    assert checkouts and HELD in checkouts[-1], (
        f"the pull failed, the containers run the old images, yet /opt/cr (bind-mounted as /app) would name "
        f"{HEAD[:12]}, and bin/facts reads that checkout as deployed: {checkouts}")
    rewrites = [command for command in host.ran if "/opt/cr/.env.kept" in command]
    assert host.fed[rewrites[-1]] == HELD_SETTINGS.encode()
    assert not [command for command in host.ran if "--force-recreate" in command] and waited == []


def test_a_refresh_whose_compose_pull_fails_puts_the_turnstile_lines_back(monkeypatch, tmp_path):
    module = rebuild()
    module.TURNSTILE = tmp_path / "turnstile.txt"
    module.TURNSTILE.write_text("site=new-site\nsecret=new-secret\n")
    host, fed = StandingPlatform(failing="pull --quiet", refused=module.Refused), []
    ssh = host.ssh
    host.ssh = lambda command, stdin=None, check=True: (
        fed.append(stdin) if "openstack.env.kept" in command else None, ssh(command, stdin, check))[1]
    refresh, _ = refreshing(monkeypatch, module, host)

    with pytest.raises(module.Refused, match="put back"):
        refresh()

    assert fed == [
        b"CR_TURNSTILE_SITE_KEY=new-site\nCR_TURNSTILE_SECRET=new-secret\n", HELD_TURNSTILE.encode()], (
        "the containers still run the old settings, and the new keys left in openstack.env would take effect at "
        "the next restart under the old commit")


def test_a_refresh_whose_images_cannot_be_pulled_changes_nothing_on_the_vm(monkeypatch):
    module = rebuild()
    host = StandingPlatform(failing="docker pull", refused=module.Refused)
    refresh, waited = refreshing(monkeypatch, module, host)

    with pytest.raises(module.Refused, match="left as it was"):
        refresh()

    assert not [command for command in host.ran if "checkout" in command or ".kept" in command or
                "compose" in command], host.ran
    assert waited == []


def test_a_refresh_that_cannot_read_the_commit_the_vm_holds_changes_nothing(monkeypatch):
    module = rebuild()

    class Unreadable(StandingPlatform):
        def ssh(self, command, stdin=None, check=True):
            if "rev-parse HEAD" in command:
                self.ran.append(command)
                return subprocess.CompletedProcess([], 0, b"fatal: not a git repository\n")
            return super().ssh(command, stdin, check)

    host = Unreadable()
    refresh, waited = refreshing(monkeypatch, module, host)

    with pytest.raises(module.Refused, match="cannot read the commit /opt/cr holds"):
        refresh()
    assert not [command for command in host.ran if "pull" in command or "checkout" in command] and waited == []


def test_a_refresh_refuses_before_touching_the_vm_while_an_image_of_the_ref_is_not_built():
    module = rebuild()
    host = StandingPlatform()
    monkeypatch = pytest.MonkeyPatch()
    try:
        refresh, _ = refreshing(monkeypatch, module, host,
                                published=lambda name, tag: "ghcr.io/nekonic/cr-bots:x is not published (404)")
        with pytest.raises(module.Refused, match="the platform was left as it was"):
            refresh()
    finally:
        monkeypatch.undo()
    assert host.ran == []


def test_a_refresh_refuses_a_vm_that_never_took_its_hand_over(monkeypatch):
    module = rebuild()
    host = StandingPlatform(handed_over=False)
    refresh, waited = refreshing(monkeypatch, module, host)

    with pytest.raises(module.Refused, match="never took its hand-over"):
        refresh()
    assert not [command for command in host.ran if "checkout" in command or "compose" in command]
    assert waited == []


def test_a_hand_over_writes_the_turnstile_keys_from_the_work_file_into_the_platform_settings(monkeypatch, tmp_path):
    keys = tmp_path / "turnstile.txt"
    keys.write_text("site=site-placeholder\nsecret=secret-placeholder\n")
    original = rebuild

    def with_keys():
        module = original()
        module.TURNSTILE = keys
        return module

    monkeypatch.setitem(globals(), "rebuild", with_keys)
    _, settings = rewritten_settings(monkeypatch, tmp_path, None)

    assert settings.endswith("CR_TURNSTILE_SITE_KEY=site-placeholder\nCR_TURNSTILE_SECRET=secret-placeholder\n")
    assert "CR_OPENSTACK_PASSWORD" not in settings


def test_turnstile_keys_written_with_spaces_around_them_are_read(tmp_path):
    module = rebuild()
    keys = tmp_path / "turnstile.txt"
    keys.write_text("site = site-placeholder\nsecret =secret-placeholder \n")

    assert module.turnstile_settings(keys) == (
        "CR_TURNSTILE_SITE_KEY=site-placeholder\nCR_TURNSTILE_SECRET=secret-placeholder\n"
    )


def test_a_refresh_without_the_key_file_never_erases_keys_the_platform_holds(monkeypatch, tmp_path):
    module = rebuild()
    module.TURNSTILE = tmp_path / "turnstile.txt"
    host = StandingPlatform(turnstile_kept=True)
    refresh, waited = refreshing(monkeypatch, module, host)

    with pytest.raises(module.Refused, match="would close public sign-up"):
        refresh()
    assert not [command for command in host.ran if "checkout" in command or ".kept" in command]
    assert waited == []


def test_a_refresh_without_keys_anywhere_says_turnstile_is_off(monkeypatch, tmp_path, capsys):
    module = rebuild()
    module.TURNSTILE = tmp_path / "turnstile.txt"
    host = StandingPlatform()
    refresh, _ = refreshing(monkeypatch, module, host)

    refresh()

    assert "Turnstile is off" in capsys.readouterr().out
    [rewrite] = [command for command in host.ran if "openstack.env.kept" in command]
    assert host.fed[rewrite] == b""


def test_a_hand_over_without_keys_says_turnstile_is_off(monkeypatch, tmp_path, capsys):
    rewritten_settings(monkeypatch, tmp_path, None)

    assert "Turnstile is off" in capsys.readouterr().out


@pytest.mark.parametrize("given", [None, "site=only-the-site-key\n", "secret=only-the-secret\n"])
def test_without_both_turnstile_keys_none_is_written_and_sign_up_stays_internal(tmp_path, given):
    module = rebuild()
    keys = tmp_path / "turnstile.txt"
    if given is not None:
        keys.write_text(given)

    assert module.turnstile_settings(keys) == ""


def test_a_refresh_rewrites_the_turnstile_lines_of_the_platform_settings(monkeypatch, tmp_path):
    module = rebuild()
    module.TURNSTILE = tmp_path / "turnstile.txt"
    module.TURNSTILE.write_text("site=site-placeholder\nsecret=secret-placeholder\n")
    host = StandingPlatform()
    refresh, _ = refreshing(monkeypatch, module, host)

    refresh()

    [rewrite] = [command for command in host.ran if "openstack.env.kept" in command]
    assert "-e '^CR_TURNSTILE_SITE_KEY=' -e '^CR_TURNSTILE_SECRET='" in rewrite and not rewrite.startswith("sudo")
    assert host.fed[rewrite] == b"CR_TURNSTILE_SITE_KEY=site-placeholder\nCR_TURNSTILE_SECRET=secret-placeholder\n"
    assert host.ran.index(rewrite) < len(host.ran) - 1


OPENSTACK = ROOT / "docs/OPENSTACK.md"


def openstack_section(number: str) -> str:
    text = OPENSTACK.read_text(encoding="utf-8")
    start = re.search(rf"\n#{{2,3}} {re.escape(number)} ", text).start() + 1
    following = re.search(r"\n#{2,4} ", text[start:])
    return " ".join(text[start:start + following.start()].split())


def numbered_step(section: str, step: int) -> str:
    return re.search(rf" {step}\. (.*?)(?: {step + 1}\. |$)", section)[1]


def test_openstack_names_the_images_the_rebuild_asks_ghcr_for():
    step = numbered_step(openstack_section("5.3"), 1)
    clause = re.search(r"refuses unless (.*?) (?:is|are) public on GHCR", step)[1]
    published = {entry["name"] for entry in matrix()}

    assert set(re.findall(r"`([^`]+)`", clause)) & published == set(rebuild().IMAGES), clause


def test_openstack_names_every_package_the_platform_vm_installs():
    _, config = platform_vm_config()
    [installing] = [" ".join(map(str, command)) for command in config["runcmd"] if "apt-get install" in str(command)]
    packages = re.search(r"apt-get install -y -q ([^&]+?) &&", installing)[1].split()
    said = numbered_step(openstack_section("5.1"), 1).lower()

    assert [package for package in packages if package.split(".")[0].split("-")[0] not in said] == []


def test_openstack_names_only_resources_the_platform_template_makes():
    template, _ = platform_vm_config()
    made = {resource["type"] for resource in template["resources"].values()}

    assert set(re.findall(r"`(OS::[\w:]+)`", openstack_section("5.1"))) - made == set()


def test_openstack_names_every_setting_and_service_a_refresh_rewrites():
    module = rebuild()
    said = re.search(r"`up --refresh` is the deploy of the review loop.*?prints the elapsed time",
                     openstack_section("5.2"))[0]
    rewritten = (*module.REFRESHED_SETTINGS, *module.TURNSTILE_NAMES.values(), *module.REFRESHED_SERVICES.split())

    assert [name for name in rewritten if f"`{name}`" not in said] == []


CARRIED_WORDS = {"max_ranges": r"`compute\.max_ranges`",
                 "images": r"role image|`compute\.images`", "flavors": r"(?<!platform )(?<!compute\.)\bflavors?\b"}


@pytest.mark.parametrize("section", ["5.2", "7."])
def test_openstack_never_sends_what_a_plain_up_carries_to_a_replace(section):
    said = openstack_section(section)
    replacing = [sentence for sentence in re.split(r"(?<=\.) (?=[A-Z`])|; ", said)
                 if re.search(r"(?:need|needs|finds every stack stale)\b.*`--replace`|`bin/cloud up --replace` finds", sentence)]

    assert set(CARRIED_WORDS) == set(rebuild().RANGE_SETTINGS.values())
    assert [(sentence, setting) for sentence in replacing for setting, words in CARRIED_WORDS.items()
            if re.search(words, sentence)] == []


def test_the_example_cloud_settings_name_every_port_the_platform_opens_to_the_allowed_networks():
    template, _ = platform_vm_config()
    [group] = [resource for resource in template["resources"].values() if resource["type"] == "OS::Neutron::SecurityGroup"]
    rules = [entry["repeat"] for entry in group["properties"]["rules"]["list_concat"] if "repeat" in entry]
    tcp = [port for rule in rules for port in rule["for_each"].get("<%port%>", [])]
    udp = [f"{rule['template']['port_range_min']}-{rule['template']['port_range_max']}" for rule in rules
           if rule["template"]["protocol"] == "udp"]
    [comment] = [line.split("#", 1)[1] for line in (ROOT / "deploy/openstack/cloud.example.yaml").read_text().splitlines()
                 if line.strip().startswith("allowed:")]

    assert tcp and udp
    assert [port for port in (*tcp, *udp) if not re.search(rf"\b{port}\b", comment)] == [], comment


@pytest.mark.parametrize("document", ["README.md", "docs/ARCHITECTURE.md"])
def test_a_document_giving_the_range_build_time_gives_the_measured_span_and_cites_openstack_6_1(document):
    measured = re.search(r"A build measured alone takes (\d+) min (\d+) s to (\d+) min (\d+) s", openstack_section("6.1"))
    [line] = [line for line in (ROOT / document).read_text(encoding="utf-8").splitlines()
              if "혼자" in line and re.search(r"\d+분 \d+초", line)]

    assert "{}분 {}초~{}분 {}초".format(*measured.groups()) in line and re.search(r"`docs/OPENSTACK\.md` §?6\.1\b", line), line


def test_the_cloudflare_dns_token_reaches_certbot_s_credentials_file_on_stdin_root_only_on_hand_over_and_refresh(
        monkeypatch, tmp_path):
    token = tmp_path / "cloudflare-dns-token"
    token.write_text(" dns-token-placeholder \n")
    module = rebuild()
    module.CLOUDFLARE_TOKEN = token
    host = StandingPlatform()
    refresh, _ = refreshing(monkeypatch, module, host)

    refresh()
    [written] = [command for command in host.ran if module.CLOUDFLARE_INI in command]
    secrets = tmp_path / "secrets"
    local = written.replace("sudo sh -c ", "sh -c ", 1).replace(str(Path(module.CLOUDFLARE_INI).parent), str(secrets))
    subprocess.run(["/bin/sh", "-c", local], input=host.fed[written], check=True)

    assert "dns-token-placeholder" not in " ".join(host.ran), "the token travels on stdin, never in a command line"
    assert (secrets / "cloudflare.ini").read_text() == "dns_cloudflare_api_token = dns-token-placeholder\n"
    assert stat.S_IMODE((secrets / "cloudflare.ini").stat().st_mode) == 0o600
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o700
    assert host.ran.index(written) < host.ran.index(module.refresh_command())


def test_a_platform_with_no_cloudflare_dns_token_says_certbot_cannot_take_the_range_certificate(monkeypatch, tmp_path,
                                                                                                capsys):
    module = rebuild()
    host = StandingPlatform()
    refresh, _ = refreshing(monkeypatch, module, host)

    refresh()

    assert "certbot on this platform cannot take or renew the range sites' certificate" in capsys.readouterr().out
    assert not [command for command in host.ran if module.CLOUDFLARE_INI in command]


def test_a_replace_carries_the_certificates_backed_up_beside_the_store_into_the_new_vm_s_letsencrypt(tmp_path,
                                                                                                    monkeypatch):
    module = rebuild()
    backups = tmp_path / "backups"
    backups.mkdir()
    store = backups / "store-20261211T090000+0900.pgdump"
    store.write_bytes(b"PGDMP")
    certificates = backups / "certificates-20261211T090000+0900.tar"
    certificates.write_bytes(b"tar")

    assert module.certificates_beside(store) == certificates
    command = module.restore_certificates_command(certificates)
    assert command.endswith(f"| {module.CERTIFICATES_EXEC}")
    assert f"{module.CHECKOUT}/backups/{certificates.name}" in command
    certificates.unlink()
    assert module.certificates_beside(store) is None

