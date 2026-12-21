import os
import pathlib
import subprocess
import sys


from cr import strings
from tests import composed

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
DOCKERFILE = ROOT / "platform/Dockerfile"
ENTRYPOINT = ROOT / "platform/entrypoint.sh"

def setting(name, **env):
    given = {**os.environ, "DJANGO_SETTINGS_MODULE": "cr.settings", **env}
    done = subprocess.run(
        [sys.executable, "-c",
         f"import cr.settings as s; print(repr(s.{name}))"],
        cwd=ROOT / "platform", capture_output=True, text=True,
        env={key: value for key, value in given.items() if value is not None},
    )
    assert done.returncode == 0, done.stderr[-400:]
    return eval(done.stdout.strip())

def test_debug_is_off_unless_someone_asks_for_it():
    assert setting("DEBUG", DJANGO_DEBUG="") is False, (
        "DEBUG defaulted on, so a stack brought up without the lab's compose "
        "file serves tracebacks to whoever asks"
    )

def test_unless_told_otherwise_it_answers_only_to_the_names_of_this_machine():
    hosts = setting("ALLOWED_HOSTS", DJANGO_ALLOWED_HOSTS=None)

    assert hosts == ["localhost", "127.0.0.1", "[::1]"], (
        f"{hosts}: any Host was accepted, so a page on another name re-resolved "
        f"to 127.0.0.1 passes as the platform's own origin"
    )

def test_serving_without_a_secret_is_refused_when_debug_is_off():
    done = subprocess.run(
        [sys.executable, "-c", "import cr.wsgi"],
        cwd=ROOT / "platform", capture_output=True, text=True,
        env={**os.environ, "DJANGO_DEBUG": "", "DJANGO_SECRET_KEY": "",
             "DJANGO_SETTINGS_MODULE": "cr.settings"},
    )

    assert done.returncode != 0, "it would have served with a shipped secret key"
    assert "SECRET_KEY" in done.stderr

def test_the_platform_serves_as_a_non_root_user():
    steps = ENTRYPOINT.read_text()

    assert "gosu cr" in steps and "waitress-serve" in steps, steps
    assert steps.index("gosu cr") < steps.index("waitress-serve"), (
        "serving as root makes a bug in the platform a root shell in its container; "
        "it drops to cr before waitress"
    )
    assert "USER root" not in DOCKERFILE.read_text()

def test_the_platform_image_carries_no_docker_client_and_joins_no_socket_group():
    assert "docker.sock" not in ENTRYPOINT.read_text() and "docker" not in DOCKERFILE.read_text().lower()

def test_the_platform_compose_service_does_not_turn_debug_on():
    environment = composed.services()["platform"]["environment"]

    assert "DJANGO_DEBUG" not in environment, (
        "a wrong path on the learner's own origin printed the URL routes, and a 500 would print settings"
    )

def test_a_secret_key_is_generated_into_the_data_volume_only_when_none_is_given():
    steps = ENTRYPOINT.read_text()

    assert '[ -z "${DJANGO_SECRET_KEY:-}" ]' in steps and "[ -s /data/secret-key ] ||" in steps, (
        "a key already given or already generated is never replaced"
    )
    assert "umask 077" in steps and steps.index("secret-key") < steps.index("waitress-serve")
    assert "echo" not in steps.split("secret-key", 1)[1].split("waitress-serve", 1)[0], "the key is never printed"



def test_the_image_carries_the_server_string_table_where_cr_strings_reads_it():
    lines = [line.split() for line in DOCKERFILE.read_text().splitlines()]
    workdir = [words[1] for words in lines if words and words[0] == "WORKDIR"][-1]
    read_at = pathlib.PurePosixPath(workdir, "cr", "strings.py").parents[2] / "strings" / strings.TABLE

    assert ["COPY", f"strings/{strings.TABLE}", str(read_at)] in lines, (
        f"cr.strings reads {read_at} in the image, and the Dockerfile does not put the table there")


def test_a_public_https_address_is_an_allowed_host_and_a_trusted_csrf_origin():
    public = {"CR_PUBLIC_URL": "https://range.example.org/", "DJANGO_ALLOWED_HOSTS": "localhost"}

    assert setting("ALLOWED_HOSTS", **public) == ["localhost", "range.example.org"]
    assert setting("CSRF_TRUSTED_ORIGINS", **public) == ["https://range.example.org"]
    assert setting("SECURE_PROXY_SSL_HEADER", **public) == ("HTTP_X_FORWARDED_PROTO", "https")


def test_without_a_public_address_plain_http_stays_as_it_was():
    assert setting("CSRF_TRUSTED_ORIGINS", CR_PUBLIC_URL=None) == []
    assert setting("SECURE_PROXY_SSL_HEADER", CR_PUBLIC_URL=None) is None
    assert "SESSION_COOKIE_SECURE" not in (ROOT / "platform/cr/settings.py").read_text(), (
        "the bots and the internal console reach the platform over plain http on 8000; a cookie marked "
        "secure for every request is never sent back there"
    )


def test_every_cookie_set_over_tls_is_marked_secure_and_one_over_plain_http_is_not(client, db):
    over_tls = client.get("/api/auth/csrf/", headers={"X-Forwarded-Proto": "https"}, secure=True)
    plain = client.get("/api/auth/csrf/")

    assert over_tls.cookies["cr_csrf"]["secure"] is True
    assert not plain.cookies["cr_csrf"]["secure"]


def test_the_platform_vm_refuses_root_and_x11_over_ssh_from_its_first_boot():
    template = (ROOT / "deploy/openstack/platform.yaml").read_text()

    assert "PermitRootLogin no" in template and "X11Forwarding no" in template
    assert "/etc/ssh/sshd_config.d/10-cr-platform.conf" in template


def test_the_platform_vm_renews_its_certificate_twice_a_day_and_reloads_nginx_after():
    template = (ROOT / "deploy/openstack/platform.yaml").read_text()

    assert "OnCalendar=*-*-* 00,12:00:00" in template
    assert "certbot renew --quiet --deploy-hook /usr/local/sbin/cr-tls-install" in template
    assert "nginx -c /app/nginx.conf -s reload" in template
    assert "[systemctl, enable, --now, cr-certbot.timer]" in template
    assert "chown" not in template.split("/usr/local/sbin/cr-tls-install", 1)[1].split("- path:", 1)[0]


def test_the_platform_vm_takes_the_range_sites_wildcard_by_dns_and_hands_it_to_the_ranges_once_renewed():
    template = (ROOT / "deploy/openstack/platform.yaml").read_text()
    issue = template.split("/usr/local/sbin/cr-range-certificate", 1)[1].split("- path:", 1)[0]
    install = template.split("/usr/local/sbin/cr-tls-install", 1)[1].split("- path:", 1)[0]
    platform = composed.services()["platform"]

    assert "python3-certbot-dns-cloudflare" in template
    assert "--dns-cloudflare --dns-cloudflare-credentials /root/.secrets/cloudflare.ini" in issue
    assert '--cert-name range-sites -d "*.$domain"' in issue and "--deploy-hook /usr/local/sbin/cr-tls-install" in issue
    assert '[ "$(basename "$RENEWED_LINEAGE")" = range-sites ]' in install
    assert 'install -m 0600 -o 10001 "$RENEWED_LINEAGE/privkey.pem"' in install and "chown" not in install
    from cr.config import RANGE_TLS
    assert '"$data/range-tls"' in install and RANGE_TLS == "/data/range-tls"
    assert "platformdata:/data" in platform["volumes"]
    assert "docker exec -w /app cr-platform gosu cr python manage.py hand_out_certificate" in install, (
        "with no refill loop, nothing handed a renewed certificate to a range already standing")
    assert (ROOT / "platform/sandbox/management/commands/hand_out_certificate.py").is_file()


def tls_lines(tmp_path, *files):
    for name in files:
        (tmp_path / name).write_text("placeholder")
    done = subprocess.run(["sh", str(ROOT / "platform/nginx-tls.sh")], env={"CR_TLS_DIR": str(tmp_path)},
                          capture_output=True, text=True, check=True)
    return done.stdout


def test_tls_is_served_only_once_both_certificate_files_are_there(tmp_path):
    assert tls_lines(tmp_path) == ""
    assert tls_lines(tmp_path, "fullchain.pem") == ""

    served = tls_lines(tmp_path, "fullchain.pem", "privkey.pem").splitlines()

    assert "listen 443 ssl;" in served and "http2 on;" in served
    assert "ssl_protocols TLSv1.2 TLSv1.3;" in served and "ssl_session_tickets off;" in served
    assert f"ssl_certificate_key {tmp_path}/privkey.pem;" in served


def proxy_files(tmp_path, trusted):
    done = subprocess.run(["sh", str(ROOT / "platform/nginx-proxies.sh"), str(tmp_path)],
                          env={"CR_TRUSTED_PROXIES": trusted}, capture_output=True, text=True)
    written = [(tmp_path / name).read_text() if (tmp_path / name).exists() else None
               for name in ("nginx-trusted-proxies.conf", "nginx-trusted-proxy-addresses.conf")]
    return done.returncode, *written


def test_each_trusted_proxy_becomes_a_realip_source_and_a_trusted_address(tmp_path):
    assert proxy_files(tmp_path, "192.0.2.10/32,198.51.100.0/24") == (
        0, "set_real_ip_from 192.0.2.10/32;\nset_real_ip_from 198.51.100.0/24;\n", "192.0.2.10/32 1;\n198.51.100.0/24 1;\n")


def test_with_no_trusted_proxy_every_header_from_outside_is_ignored(tmp_path):
    assert proxy_files(tmp_path, "") == (0, "", "")


def test_a_trusted_proxy_that_could_carry_an_nginx_directive_stops_the_start(tmp_path):
    assert proxy_files(tmp_path, "192.0.2.10; allow all")[0] != 0


def served_as_cr(tmp_path, failing=None):
    steps = ENTRYPOINT.read_text()
    head = "exec gosu cr sh -c '"
    assert steps.count(head) == 1
    program = steps.split(head, 1)[1].rsplit("'", 1)[0]
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    ran = tmp_path / "ran"
    (stubs / "python").write_text(
        f'#!/bin/sh\necho "python $*" >> {ran}\n[ "$1 $2" = "manage.py {failing}" ] && exit 1\nexit 0\n')
    (stubs / "waitress-serve").write_text(f'#!/bin/sh\necho waitress-serve >> {ran}\n')
    for stub in stubs.iterdir():
        stub.chmod(0o755)
    done = subprocess.run(["sh", "-c", program], env={"PATH": f"{stubs}:/usr/bin:/bin", "DJANGO_SECRET_KEY": "given"},
                          capture_output=True, text=True, timeout=30)
    return done.returncode, ran.read_text().splitlines() if ran.exists() else []


def test_a_platform_whose_migrate_fails_exits_before_it_serves_or_starts_a_second_process(tmp_path):
    code, ran = served_as_cr(tmp_path, failing="migrate")

    assert code != 0, "an exit is what the restart policy sees, so the platform starts again until the store answers"
    assert ran == ["python manage.py migrate --noinput"], (
        "the startup sweep and vpn_relay read the store once at start; begun before it answered, they never try again")


SERVED = ["python -m sandbox.kibana", "python manage.py migrate --noinput",
          "python manage.py set_up_elasticsearch", "python manage.py vpn_relay", "waitress-serve"]


def test_a_platform_whose_elasticsearch_set_up_gives_up_serves_after_it(tmp_path):
    code, ran = served_as_cr(tmp_path, failing="set_up_elasticsearch")

    assert code == 0 and sorted(ran) == SERVED, (
        "an Elasticsearch that does not answer, or refuses a set-up call, leaves sign-in and every page that does "
        "not read it working, as before the restart policy; ending the container would restart it in a loop")
    assert ran[:2] == ["python manage.py migrate --noinput", "python manage.py set_up_elasticsearch"], (
        "after a Docker restart the daemon starts every container at once, with no depends_on order, and a judge "
        "due at start reads the round's last alerts once: the sweep waits until Elasticsearch takes the pipeline")


def test_a_platform_whose_migrate_and_elasticsearch_set_up_pass_starts_its_second_processes_and_serves(tmp_path):
    code, ran = served_as_cr(tmp_path)

    assert code == 0
    assert sorted(ran) == SERVED
    assert ran[:2] == ["python manage.py migrate --noinput", "python manage.py set_up_elasticsearch"]


def test_the_entrypoint_writes_the_trusted_proxies_before_nginx_checks_its_config():
    steps = ENTRYPOINT.read_text()

    assert steps.index("nginx-proxies.sh /tmp") < steps.index("nginx -t")
    assert "--trusted-proxy=127.0.0.1 " in steps and "--clear-untrusted-proxy-headers" in steps, (
        "Django takes the address and scheme only from the platform's own nginx, which set them")


def test_the_bot_runs_at_once_reach_the_platform_from_cloud_yaml_on_a_rebuild_and_a_refresh():
    template = (ROOT / "deploy/openstack/platform.yaml").read_text()

    assert "CR_BOT_RUNS_MAX=%bot_runs%" in template
    assert composed.services()["bots"]["environment"]["CR_BOT_RUNS_MAX"] == "${CR_BOT_RUNS_MAX:-2}"
    assert composed.services()["platform"]["environment"]["CR_BOT_RUNS_MAX"] == "${CR_BOT_RUNS_MAX:-2}"
    assert "CR_BOT_RUNS_MAX={cloud.bot_runs}" in (ROOT / "bin/platform-rebuild").read_text()


def test_the_trusted_proxies_reach_the_platform_from_cloud_yaml_on_a_rebuild_and_a_refresh():
    template = (ROOT / "deploy/openstack/platform.yaml").read_text()

    assert "CR_TRUSTED_PROXIES=%trusted_proxies%" in template
    assert composed.services()["platform"]["environment"]["CR_TRUSTED_PROXIES"] == "${CR_TRUSTED_PROXIES:-}"
    assert "CR_TRUSTED_PROXIES=" in (ROOT / "bin/platform-rebuild").read_text()
