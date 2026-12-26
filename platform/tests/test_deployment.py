import contextlib
import hashlib
import importlib.util
import io
import os
import re
import ssl
import subprocess
import sys
import tarfile
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from sandbox import edge
from tests.conftest import site_certificate

ROOT = Path(__file__).resolve().parents[2]
PLATFORM = ROOT / "platform"
PUBLIC = {"CR_PUBLIC_URL": "https://range.example.org/", "DJANGO_ALLOWED_HOSTS": "localhost"}
FIRST, SERVED = ["migrate --noinput", "set_up_elasticsearch"], {"sandbox.kibana", "waitress-serve"}


def django(program, **env):
    given = {**os.environ, "DJANGO_SETTINGS_MODULE": "cr.settings", **env}
    return subprocess.run([sys.executable, "-c", program], cwd=PLATFORM, capture_output=True, text=True,
                          env={name: value for name, value in given.items() if value is not None})


@pytest.mark.parametrize("env, name, value", [
    ({"DJANGO_DEBUG": ""}, "DEBUG", False),
    ({"DJANGO_ALLOWED_HOSTS": None, "CR_PUBLIC_URL": None}, "ALLOWED_HOSTS", ["localhost", "127.0.0.1", "[::1]"]),
    ({"CR_PUBLIC_URL": None}, "SECURE_PROXY_SSL_HEADER", None),
    (PUBLIC, "ALLOWED_HOSTS", ["localhost", "range.example.org"]),
    (PUBLIC, "CSRF_TRUSTED_ORIGINS", ["https://range.example.org"]),
    (PUBLIC, "SECURE_PROXY_SSL_HEADER", ("HTTP_X_FORWARDED_PROTO", "https")),
])
def test_the_platform_trusts_no_name_and_no_header_it_was_not_told_of(env, name, value):
    read = django(f"import cr.settings; print(repr(cr.settings.{name}))", **env)

    assert read.stdout.strip() == repr(value), read.stderr[-400:]


def test_a_cookie_set_over_tls_is_marked_secure_and_one_over_plain_http_is_not(client, db):
    over_tls = client.get("/api/auth/csrf/", headers={"X-Forwarded-Proto": "https"}, secure=True)
    plain = client.get("/api/auth/csrf/")

    assert over_tls.cookies["cr_csrf"]["secure"] is True
    assert not plain.cookies["cr_csrf"]["secure"], "the bots sign in over plain http inside the host"


def stubs(folder, **bodies):
    folder.mkdir(exist_ok=True)
    for name, body in bodies.items():
        (folder / name).write_text(f"#!/bin/sh\n{body}\n")
        (folder / name).chmod(0o755)
    return f"{folder}:/usr/bin:/bin"


def started(tmp_path, failing="none"):
    _, _, program = (PLATFORM / "entrypoint.sh").read_text().partition("exec gosu cr sh -c '")
    path = stubs(tmp_path / "bin", python=f"""case "$*" in
  *"import secrets"*) echo a-new-key;;
  *) echo "${{@#manage.py}}" | sed 's/^ *//; s/^-m //' >> {tmp_path}/ran; [ "$2" != {failing} ];;
esac""", **{"waitress-serve": f'echo waitress-serve >> {tmp_path}/ran; echo "$DJANGO_SECRET_KEY" > {tmp_path}/key'})
    done = subprocess.run(["sh", "-c", program.rpartition("'")[0].replace("/data/", f"{tmp_path}/")],
                          env={"PATH": path}, capture_output=True, text=True, timeout=30)
    ran = (tmp_path / "ran").read_text().splitlines()
    (tmp_path / "ran").unlink()
    return done, ran


@pytest.mark.parametrize("failing", ["none", "set_up_elasticsearch"])
def test_the_platform_serves_after_its_migrations_whether_or_not_elasticsearch_answers(tmp_path, failing):
    done, ran = started(tmp_path, failing)

    assert (done.returncode, ran[:2], set(ran[2:])) == (0, FIRST, SERVED), (
        "a judge due at the start reads the last alerts once, so Elasticsearch is set up first")


def test_a_platform_whose_migrations_fail_exits_so_docker_starts_it_again(tmp_path):
    done, ran = started(tmp_path, "migrate")

    assert done.returncode != 0 and ran == FIRST[:1]


def test_the_session_secret_is_made_once_kept_private_and_never_printed(tmp_path):
    first, _ = started(tmp_path)
    held = tmp_path / "secret-key"
    made = held.read_text()
    held.write_text("the key of the first start")
    second, _ = started(tmp_path)

    assert made == "a-new-key\n" and held.stat().st_mode & 0o077 == 0
    assert (tmp_path / "key").read_text() == "the key of the first start\n", "a new key signs everyone out"
    assert "key" not in first.stdout + first.stderr + second.stdout + second.stderr


def verified(held, host):
    server, client = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER), ssl.create_default_context(cadata=held.ca)
    server.load_cert_chain(held.folder / edge.CHAIN, held.folder / edge.KEY)
    client.verify_flags |= ssl.VERIFY_X509_STRICT
    to_client, to_server = ssl.MemoryBIO(), ssl.MemoryBIO()
    asking = client.wrap_bio(to_client, to_server, server_hostname=host)
    answering = server.wrap_bio(to_server, to_client, server_side=True)
    for side in (asking, answering, asking):
        with contextlib.suppress(ssl.SSLWantReadError):
            side.do_handshake()
    return asking.version() is not None


def test_the_platform_makes_the_sites_certificate_once_for_its_domain_and_replaces_one_its_ca_did_not_sign(tmp_path):
    folder = tmp_path / "range-tls"

    def started_with(domain):
        return SimpleNamespace(folder=folder, **vars(site_certificate(folder, domain)))

    first = started_with("range.example.org")
    assert verified(first, "w50.range.example.org")
    assert {path.name: path.stat().st_mode & 0o777 for path in folder.iterdir()} == dict.fromkeys(
        (edge.CA, edge.CHAIN, edge.KEY), 0o600), "the CA's own key is left nowhere"
    assert started_with("range.example.org").fingerprint == first.fingerprint
    moved = started_with("sites.example.org")
    assert verified(moved, "w1.sites.example.org") and moved.ca != first.ca
    (folder / edge.CA).unlink()
    assert started_with("sites.example.org").fingerprint != moved.fingerprint
    assert list(tmp_path.iterdir()) == [folder]
    with pytest.raises(subprocess.CalledProcessError):
        site_certificate(folder, "")


def test_tls_is_served_only_once_both_certificate_files_are_there(tmp_path):
    def lines():
        return subprocess.run(["sh", str(PLATFORM / "nginx-tls.sh")], env={"CR_TLS_DIR": str(tmp_path)},
                              capture_output=True, text=True, check=True).stdout.splitlines()

    (tmp_path / "fullchain.pem").write_text("a chain")
    assert lines() == []

    (tmp_path / "privkey.pem").write_text("its key")
    assert {"listen 443 ssl;", f"ssl_certificate_key {tmp_path}/privkey.pem;"} <= set(lines())


@pytest.mark.parametrize("trusted, code, sources, addresses", [
    ("192.0.2.10/32,198.51.100.0/24", 0, "set_real_ip_from 192.0.2.10/32;\nset_real_ip_from 198.51.100.0/24;\n",
     "192.0.2.10/32 1;\n198.51.100.0/24 1;\n"),
    ("", 0, "", ""),
    ("192.0.2.10;allow,all", 1, "", ""),
])
def test_a_client_address_is_taken_only_from_the_proxies_the_deploy_names(tmp_path, trusted, code, sources, addresses):
    ran = subprocess.run(["sh", str(PLATFORM / "nginx-proxies.sh"), str(tmp_path)], env={"CR_TRUSTED_PROXIES": trusted},
                         capture_output=True)

    assert (ran.returncode, (tmp_path / "nginx-trusted-proxies.conf").read_text(),
            (tmp_path / "nginx-trusted-proxy-addresses.conf").read_text()) == (code, sources, addresses)


def platform_vm():
    template = yaml.safe_load((ROOT / "deploy/openstack/platform.yaml").read_text())
    user_data = template["resources"]["server"]["properties"]["user_data"]["str_replace"]["template"]
    return yaml.safe_load(user_data.replace("%mtu%", "1500"))


def test_a_certificate_certbot_renewed_is_put_where_it_is_served_and_its_server_is_told(tmp_path):
    config = platform_vm()
    files = {entry["path"]: entry["content"] for entry in config["write_files"]}
    [hook] = re.findall(r"renew --quiet --deploy-hook (\S+)", files["/etc/systemd/system/cr-certbot.service"])
    renewed = tmp_path / "range.example.org"
    renewed.mkdir()
    for name in ("fullchain.pem", "privkey.pem"):
        (renewed / name).write_text(f"the new {name}")
    path = stubs(tmp_path / "bin", install='for word; do shift; case "$word" in -o) o=1;; *) '
                                           '[ -n "$o" ] && o= || set -- "$@" "$word";; esac; done; exec /usr/bin/install "$@"',
                 docker=f'case "$1" in volume) echo {tmp_path};; *) echo "$*" > {tmp_path}/told;; esac')

    subprocess.run(["sh", "-c", files[hook]], env={"PATH": path, "RENEWED_LINEAGE": str(renewed)}, check=True)

    held = tmp_path / "tls"
    assert {path.name: path.read_text() for path in held.iterdir()} == {
        "fullchain.pem": "the new fullchain.pem", "privkey.pem": "the new privkey.pem"}
    assert (held / "privkey.pem").stat().st_mode & 0o777 == 0o600
    assert "-s reload" in (tmp_path / "told").read_text()
    assert ["systemctl", "enable", "--now", "cr-certbot.timer"] in config["runcmd"]


def test_the_weekly_geoip_run_replaces_the_database_whole_and_fetches_only_a_release_it_does_not_hold(tmp_path):
    loader = SourceFileLoader("fetch_geoip", str(ROOT / "bin/fetch-geoip"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    held = io.BytesIO()
    with tarfile.open(fileobj=held, mode="w:gz") as archive:
        member = tarfile.TarInfo("GeoLite2-City_20261128/GeoLite2-City.mmdb")
        member.size = len(b"new release")
        archive.addfile(member, io.BytesIO(b"new release"))
    release, downloads = held.getvalue(), []
    module.HOME = tmp_path
    module.manifest = lambda: [{"name": "GeoLite2-City.tgz", "url": "https://x/db.tgz",
                                "md5_hash": hashlib.md5(release).hexdigest()}]
    module.downloaded = lambda url: downloads.append(url) or release[:-9] if not downloads else release
    (tmp_path / "GeoLite2-City.mmdb").write_bytes(b"old release")

    with pytest.raises(SystemExit, match="checksum mismatch"):
        module.main()
    assert (tmp_path / "GeoLite2-City.mmdb").read_bytes() == b"old release"

    module.main()
    module.downloaded = None
    module.main()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["GeoLite2-City.mmdb", "GeoLite2-City.tgz.md5"]
    assert (tmp_path / "GeoLite2-City.mmdb").read_bytes() == b"new release"
