import json
import pathlib

import yaml

from tests import composed

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _corp():
    return yaml.safe_load((ROOT / "wargames/w2/compose.yaml").read_text())["services"]


def test_corp_wp_and_db_stand_inside_the_estate_only_and_publish_nothing():
    services = composed.services()
    for name in ("corp-wp", "corp-db"):
        joined = services[name].get("networks") or []
        assert (joined if isinstance(joined, list) else sorted(joined)) == ["estate"], name
        assert not services[name].get("ports"), f"{name} is published past the WAF"


def test_corp_db_logs_every_committed_row_change():
    command = " ".join(_corp()["corp-db"].get("command") or [])
    assert "--binlog-format=ROW" in command
    assert "--log-bin" in command


def test_corp_db_commits_without_waiting_on_the_disk_so_a_registration_s_dozens_of_commits_stay_fast():
    command = _corp()["corp-db"].get("command") or []

    assert "--sync-binlog=0" in command
    assert "--innodb-flush-log-at-trx-commit=2" in command


def test_corp_keeps_no_persistent_volume_so_each_rebuild_is_clean():
    assert not _corp()["corp-db"].get("volumes"), (
        "corp-db declares a persistent volume; a binlog and seeded state would "
        "survive a rebuild and a prior session's change could be replayed"
    )
    assert not _corp()["corp-wp"].get("volumes"), (
        "a wp-content volume would shadow the plugins baked into the image"
    )


def test_corp_is_healthy_only_after_its_forms_and_pages_exist():
    entrypoint = (ROOT / "apps/corp/entrypoint.sh").read_text().splitlines()
    mark = "/tmp/cr-corp-ready"
    forms = next(i for i, line in enumerate(entrypoint) if "install_default_forms" in line)
    pages = next(i for i, line in enumerate(entrypoint) if "install_default_pages" in line)
    rbsm = next(i for i, line in enumerate(entrypoint) if "cr-rbsm-form.php" in line)
    touched = [i for i, line in enumerate(entrypoint) if line.startswith("touch ") and mark in line]
    cleared = [i for i, line in enumerate(entrypoint) if line.startswith("rm -f ") and mark in line]
    assert len(touched) == 1 and touched[0] > max(forms, pages, rbsm)
    assert len(cleared) == 1 and cleared[0] < forms
    test = _corp()["corp-wp"]["healthcheck"]["test"]
    assert f"test -f {mark}" in test[-1]
    assert "ultimate-member" in test[-1]
    assert not _corp()["corp-wp"].get("volumes")


def test_corp_installs_over_http_so_wordpress_s_own_check_reaches_port_80_and_the_register_form_stays_5():
    entrypoint = (ROOT / "apps/corp/entrypoint.sh").read_text()
    image = yaml.safe_load((ROOT / "wargames/w2/image/compose.yaml").read_text())["services"]["corp-wp"]
    document = json.loads((ROOT / "wargames/w2/wargame.json").read_text(encoding="utf-8"))["document"]
    registrations = [case["request"]["data"] for case in document["benign_requests"] + document["attack_requests"]
                     if case["request"].get("path") == "/register/" and case["request"].get("method") == "POST"]

    assert image["environment"]["CR_WP_URL"].startswith("https://")
    assert "${SITE_NAME:-localhost}:127.0.0.1" in image["extra_hosts"]
    assert 'INSTALL_URL="http://${CR_WP_URL#*://}"' in entrypoint
    assert 'CR_WP_URL="$INSTALL_URL" wp core install --allow-root' in entrypoint
    assert '--url="$INSTALL_URL"' in entrypoint
    assert "wp rewrite structure" not in entrypoint
    assert registrations and all(data["form_id"] == "5" for data in registrations)


def test_a_corp_restored_from_its_pristine_copy_gets_fresh_secret_keys_and_admin_hash():
    entrypoint = (ROOT / "apps/corp/entrypoint.sh").read_text().splitlines()
    removed = entrypoint.index("rm -f /var/www/html/wp-config.php")
    started = next(i for i, line in enumerate(entrypoint) if line.startswith("docker-entrypoint.sh "))
    rehashed = next(i for i, line in enumerate(entrypoint) if "wp user update admin --user_pass=" in line)
    touched = next(i for i, line in enumerate(entrypoint) if line.startswith("touch /tmp/cr-corp-ready"))
    assert removed < started, (
        "the image's entrypoint writes wp-config.php with new random keys and salts only when it is missing; "
        "a restored volume holds the build's file")
    assert rehashed < touched


def test_every_wargame_database_keeps_one_rollback_segment_from_its_first_start():
    for wargame, service in (("w1", "board-db"), ("w2", "corp-db")):
        compose = yaml.safe_load((ROOT / f"wargames/{wargame}/compose.yaml").read_text())
        assert "--innodb-rollback-segments=1" in compose["services"][service].get("command", []), service


def test_corp_links_and_redirects_to_the_host_it_was_asked_by_so_the_bare_address_stays_on_it():
    extra = _corp()["corp-wp"]["environment"]["WORDPRESS_CONFIG_EXTRA"]

    assert "define('WP_HOME', isset($$_SERVER['HTTP_HOST']) ? ((" in extra and ". $$_SERVER['HTTP_HOST'])" in extra
    assert "define('WP_SITEURL', WP_HOME);" in extra


def test_corp_links_over_https_when_the_waf_says_the_edge_took_the_request_over_tls():
    environment = _corp()["corp-wp"]["environment"]
    extra = environment["WORDPRESS_CONFIG_EXTRA"]

    assert "if (($$_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '') === 'https') { $$_SERVER['HTTPS'] = 'on'; }" in extra
    assert extra.index("HTTP_X_FORWARDED_PROTO") < extra.index("define('WP_HOME'")
    assert "(($$_SERVER['HTTPS'] ?? '') === 'on' ? 'https://' : 'http://')" in extra
    assert environment["CR_WP_URL"].startswith("https://")
