import threading
import time

from cr.changes import Changes
from cr.clock import Timers


def test_a_key_fires_once_at_the_time_it_was_last_armed_for_and_a_cancelled_one_never():
    now, fired = [1000.0], []
    timers = Timers(now=lambda: now[0])
    timers.arm("end", 1010.0, lambda: fired.append("first"))
    timers.arm("end", 1020.0, lambda: fired.append("second"))
    timers.arm("judge", 1015.0, lambda: fired.append("judge"))
    timers.cancel("judge")

    ran = []
    for now[0] in (1019.0, 1020.0, 2000.0):
        ran.append(timers.run_due())

    assert (ran, fired) == ([0, 1, 0], ["second"])
    assert timers.keys() == [] and timers.armed_at("end") is None


def test_a_started_clock_fires_passed_times_at_once_and_a_failing_work_stops_neither_the_next_nor_its_own_closing():
    done, closed = threading.Event(), threading.Semaphore(0)
    timers = Timers(after_each=closed.release)
    timers.arm("broken", timers.now() - 60, lambda: 1 / 0)
    timers.arm("late", timers.now() - 60, done.set)

    timers.start()

    assert done.wait(5)
    assert closed.acquire(timeout=5) and closed.acquire(timeout=5), "each work's database connections are closed"


def test_a_started_clock_wakes_for_a_key_armed_earlier_than_the_one_it_waits_for():
    done, timers = threading.Event(), Timers()
    timers.start()
    timers.arm("far", timers.now() + 3600, lambda: None)

    timers.arm("near", timers.now() + 0.05, done.set)

    assert done.wait(5) and timers.keys() == ["far"]


def test_a_wait_on_several_keys_wakes_on_any_of_them_from_another_thread():
    changes, keys = Changes(), ("allocation-7", "slot-3")
    seen = changes.seen_all(keys)
    threading.Timer(0.1, lambda: changes.tell("slot-3")).start()

    began = time.monotonic()

    assert changes.wait_any(keys, seen, 5.0) and time.monotonic() - began < 2.0
