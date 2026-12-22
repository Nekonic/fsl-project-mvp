import importlib.util
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest
from django.apps import apps
from django.db import connection

@pytest.mark.django_db
def test_bin_backup_counts_the_round_records_in_tables_the_store_has():
    loader = SourceFileLoader("backup", str(Path(__file__).resolve().parents[3] / "bin/backup"))
    backup = importlib.util.module_from_spec(importlib.util.spec_from_loader("backup", loader))
    loader.exec_module(backup)
    counted = {table for _, table in backup.TABLES}

    assert counted <= set(connection.introspection.table_names())
    assert {apps.get_model(label)._meta.db_table for label in (
        "training.Allocation", "training.Round", "training.Player", "training.Action", "telemetry.Detection",
        "scoring.ObjectiveLoss", "telemetry.Event")} <= counted
