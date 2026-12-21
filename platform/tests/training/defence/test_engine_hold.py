import threading
from types import SimpleNamespace

from domain.types import ENGINE_IDS, ENGINE_WAF
from training.defence import rules


class Recording:
    vendor = "postgresql"

    def __init__(self):
        self.said: list[str] = []

    def cursor(self):
        recording = self

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *raised):
                return False

            def execute(self, sql, params=None):
                recording.said.append(sql)

        return Cursor()


def test_an_engine_is_held_within_the_process_and_asks_the_store_nothing(monkeypatch):
    database = Recording()
    monkeypatch.setattr(rules, "connection", database)
    found = SimpleNamespace(pk=759)
    order: list[str] = []

    def waf_apply_elsewhere():
        with rules.engine_held(found, ENGINE_WAF):
            order.append("the other apply")

    with rules.engine_held(found, ENGINE_WAF):
        with rules.engine_held(found, ENGINE_WAF):
            other = threading.Thread(target=waf_apply_elsewhere)
            other.start()
            other.join(0.2)
            with rules.engine_held(found, ENGINE_IDS):
                order.append("the IDS apply beside it")
            order.append("this apply")
    other.join(5)

    assert order == ["the IDS apply beside it", "this apply", "the other apply"], (
        "a round's engine is held once per thread, again by the thread that holds it, and the other engine is apart")
    assert database.said == [], (
        "user-orders #242 7b: the hold took a PostgreSQL advisory lock, but no second process applies rules")
