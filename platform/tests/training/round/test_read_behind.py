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
    monkeypatch.setattr(reading, "SPEND_WAIT_SECONDS", 0)


def test_a_request_reads_the_logs_apart_once_per_round_and_does_not_wait_for_the_read(monkeypatch, settings):
    held_threads(monkeypatch, settings)
    read = []
    monkeypatch.setattr(reading, "read_apart", lambda key: read.append(key))
    request = SimpleNamespace(round=SimpleNamespace(pk=7, phase="running", allocation=SimpleNamespace(pk=3)), allocation=None)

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
    request = SimpleNamespace(round=SimpleNamespace(pk=8, phase="running", allocation=SimpleNamespace(pk=4)), allocation=None)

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
    request = SimpleNamespace(round=SimpleNamespace(pk=9, phase="running", allocation=SimpleNamespace(pk=5)), allocation=None)

    reading.catch_up(request)
    clock[0] += 10
    reading.catch_up(request)

    assert len(started_for(reading.spend_apart)) == 1
    reading._reading.discard((9, 5))


def test_a_request_answers_after_the_spend_it_started_so_a_deny_seen_moves_the_origin_in_that_answer(
        monkeypatch, settings):
    settings.READ_IN_BACKGROUND = True
    monkeypatch.setattr(reading, "_spending", set())
    monkeypatch.setattr(reading, "_spend_read_at", {})
    monkeypatch.setattr(reading, "read_apart", lambda key: reading._reading.discard(key))
    spent = []

    def spend_slowly(found):
        reading.time.sleep(0.3)
        spent.append(found.pk)

    def reload_slowly(found):
        reading.time.sleep(2.5)

    monkeypatch.setattr(reading.Round.objects, "select_related", lambda *names: SimpleNamespace(
        filter=lambda pk: SimpleNamespace(first=lambda: SimpleNamespace(pk=pk))))
    monkeypatch.setattr(reading.lifecycle, "spend_now", spend_slowly)
    monkeypatch.setattr(reading.lifecycle, "reload_now", reload_slowly)
    monkeypatch.setattr(reading.connection, "close", lambda: None)
    began = reading.time.monotonic()
    request = SimpleNamespace(round=SimpleNamespace(pk=11, phase="running", allocation=SimpleNamespace(pk=6)),
                              allocation=None)

    reading.catch_up(request)

    assert spent == [11] and reading.time.monotonic() - began < 2, (
        "review r33 A5: the attack console showed the denied origin for about 10 s after the 403 because the "
        "answer went out before the spend it had started")


def test_the_target_s_own_record_is_read_on_the_once_a_second_read_after_the_spend_without_holding_the_answer(
        monkeypatch, settings):
    done = []
    monkeypatch.setattr(reading.Round.objects, "select_related", lambda *names: SimpleNamespace(
        filter=lambda pk: SimpleNamespace(first=lambda: SimpleNamespace(pk=pk))))
    monkeypatch.setattr(reading.lifecycle, "spend_now", lambda found: done.append("spend"))
    monkeypatch.setattr(reading.lifecycle, "observe_now", lambda found: done.append(
        ("observe", reading._spent.get(found.pk) is None or reading._spent[found.pk].is_set())))
    monkeypatch.setattr(reading.lifecycle, "reload_now", lambda found: done.append("reload"))
    monkeypatch.setattr(reading.connection, "close", lambda: None)
    monkeypatch.setattr(reading, "_spending", {12})
    monkeypatch.setattr(reading, "_spent", {12: reading.threading.Event()})

    reading.spend_apart(12)

    assert done == ["spend", ("observe", True), "reload"], (
        "review r36 A2: corp round 1018 showed the fallen objective 10.9 s after the target recorded it, "
        "because the target was read only on the whole read, five seconds apart")


class HeldTimer:
    started: list = []

    def __init__(self, interval, function, args):
        self.interval, self.function, self.args, self.daemon = interval, function, args, False

    def start(self):
        HeldTimer.started.append(self)


def test_an_ended_round_is_judged_apart_when_its_delay_runs_out_not_on_the_next_page_read(monkeypatch, settings):
    from datetime import datetime, timedelta, timezone

    settings.READ_IN_BACKGROUND = False
    settings.JUDGE_AFTER_SECONDS = 30
    HeldTimer.started = []
    monkeypatch.setattr(reading.threading, "Timer", HeldTimer)
    monkeypatch.setattr(reading, "_judge_timed", set())
    monkeypatch.setattr(reading, "read_now", lambda found, held: None)
    now = datetime(2026, 12, 3, 7, 59, 34, tzinfo=timezone.utc)
    monkeypatch.setattr(reading.timezone, "now", lambda: now)
    ended = SimpleNamespace(pk=951, phase="ended", ended=now - timedelta(seconds=10), judged_at=None,
                            allocation=SimpleNamespace(pk=3))
    request = SimpleNamespace(round=ended, allocation=None)

    reading.catch_up(request)
    reading.catch_up(request)

    [timer] = HeldTimer.started
    assert (timer.interval, timer.function, timer.args, timer.daemon) == (20.0, reading.judge_apart, (951,), True), (
        "review r23 A3: the judge waited for a page read after the delay and ran inside it")
