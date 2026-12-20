import re
from pathlib import Path

import pytest
from django.core.management import call_command


@pytest.mark.django_db
def test_every_model_change_has_its_migration(capsys, settings):
    settings.MIGRATION_MODULES = {}
    try:
        call_command("makemigrations", check=True, dry_run=True)
    except SystemExit:
        pytest.fail("a model changed without its migration; run manage.py makemigrations and commit it:\n"
                    + capsys.readouterr().out)


ROOT = Path(__file__).resolve().parents[2]
CURRENT_DOCUMENTS = ("README.md", "CLAUDE.md", "docs/ARCHITECTURE.md", "docs/OPENSTACK.md", "docs/THREAT-MODEL.md",
                     "docs/TROUBLESHOOTING.md", "docs/WARGAME-GUIDE.md")


@pytest.mark.parametrize("document", CURRENT_DOCUMENTS)
def test_every_migration_a_document_names_is_one_the_platform_holds(document):
    named = re.findall(r"`([a-z_]+)[./](\d{4}_[a-z0-9_]+)`", (ROOT / document).read_text(encoding="utf-8"))

    assert [f"{app}.{name}" for app, name in named
            if not (ROOT / "platform" / app / "migrations" / f"{name}.py").is_file()] == []
