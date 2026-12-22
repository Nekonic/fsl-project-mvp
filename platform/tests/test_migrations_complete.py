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
