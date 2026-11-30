from types import SimpleNamespace

from domain.types import ENGINE_IDS, ENGINE_WAF
from training.defence import rules


class Recording:
    vendor = "postgresql"

    def __init__(self):
        self.said: list[tuple[str, list]] = []

    def cursor(self):
        recording = self

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *raised):
                return False

            def execute(self, sql, params):
                recording.said.append((sql.split("(")[0], list(params)))

        return Cursor()


def test_an_engine_is_held_across_processes_so_the_refill_reader_waits_for_an_apply(monkeypatch):
    database = Recording()
    monkeypatch.setattr(rules, "connection", database)
    found = SimpleNamespace(pk=759)

    with rules.engine_held(found, ENGINE_WAF):
        with rules.engine_held(found, ENGINE_WAF):
            database.said.append(("body", []))
    with rules.engine_held(found, ENGINE_IDS):
        pass

    waf, ids = rules.ENGINE_LOCKS[ENGINE_WAF], rules.ENGINE_LOCKS[ENGINE_IDS]
    assert waf != ids
    assert database.said == [
        ("SELECT pg_advisory_lock", [759, waf]), ("SELECT pg_advisory_lock", [759, waf]), ("body", []),
        ("SELECT pg_advisory_unlock", [759, waf]), ("SELECT pg_advisory_unlock", [759, waf]),
        ("SELECT pg_advisory_lock", [759, ids]), ("SELECT pg_advisory_unlock", [759, ids])]


def test_a_store_without_advisory_locks_holds_the_engine_in_this_process_only(monkeypatch):
    database = Recording()
    database.vendor = "sqlite"
    monkeypatch.setattr(rules, "connection", database)

    with rules.engine_held(SimpleNamespace(pk=1), ENGINE_WAF):
        pass

    assert database.said == []
