from types import SimpleNamespace

from training.round import reading


class HeldThread:
    started: list = []

    def __init__(self, target, args, daemon):
        self.target, self.args = target, args

    def start(self):
        HeldThread.started.append(self)


def started_for(target):
    return [thread for thread in HeldThread.started if thread.target is target]


def held_threads(monkeypatch, settings):
    settings.READ_IN_BACKGROUND = True
    HeldThread.started = []
    monkeypatch.setattr(reading.threading, "Thread", HeldThread)
    monkeypatch.setattr(reading, "_spending", set())
    monkeypatch.setattr(reading, "_spend_read_at", {})


def test_a_request_reads_the_logs_apart_once_per_round_and_does_not_wait_for_the_read(monkeypatch, settings):
    held_threads(monkeypatch, settings)
    read = []
    monkeypatch.setattr(reading, "read_apart", lambda key: read.append(key))
    request = SimpleNamespace(round=SimpleNamespace(pk=7, allocation=SimpleNamespace(pk=3)), allocation=None)

    reading.catch_up(request)
    reading.catch_up(request)

    [reader] = started_for(reading.read_apart)
    assert read == []
    reader.target(*reader.args)
    reading._reading.discard((7, 3))
    assert read == [(7, 3)]


def test_the_origins_are_spent_apart_from_the_whole_read_at_most_once_a_second(monkeypatch, settings):
    held_threads(monkeypatch, settings)
    spent = []
    monkeypatch.setattr(reading, "spend_apart", lambda round_id: spent.append(round_id))
    clock = [100.0]
    monkeypatch.setattr(reading.time, "monotonic", lambda: clock[0])
    request = SimpleNamespace(round=SimpleNamespace(pk=8, allocation=SimpleNamespace(pk=4)), allocation=None)

    reading.catch_up(request)
    [first] = started_for(reading.spend_apart)
    first.target(*first.args)
    reading._spending.discard(8)
    clock[0] += 0.5
    reading.catch_up(request)
    clock[0] += reading.SPEND_EVERY_SECONDS
    reading.catch_up(request)

    assert spent == [8] and len(started_for(reading.spend_apart)) == 2
    reading._reading.discard((8, 4))


def test_a_spend_still_running_is_not_started_again(monkeypatch, settings):
    held_threads(monkeypatch, settings)
    clock = [100.0]
    monkeypatch.setattr(reading.time, "monotonic", lambda: clock[0])
    request = SimpleNamespace(round=SimpleNamespace(pk=9, allocation=SimpleNamespace(pk=5)), allocation=None)

    reading.catch_up(request)
    clock[0] += 10
    reading.catch_up(request)

    assert len(started_for(reading.spend_apart)) == 1
    reading._reading.discard((9, 5))
