import threading

from cr.clock import Timers


class Ticking:
    def __init__(self, at: float = 1000.0):
        self.at = at

    def __call__(self) -> float:
        return self.at


def test_an_armed_work_fires_once_at_its_time_and_not_before():
    now, fired = Ticking(), []
    timers = Timers(now=now)
    timers.arm("end", 1010.0, lambda: fired.append("end"))

    now.at = 1009.0
    early = timers.run_due()
    now.at = 1010.0
    on_time = timers.run_due()
    again = timers.run_due()

    assert (early, on_time, again, fired) == (0, 1, 0, ["end"])
    assert timers.armed_at("end") is None


def test_arming_a_key_again_replaces_its_time_and_its_work():
    now, fired = Ticking(), []
    timers = Timers(now=now)
    timers.arm("end", 1010.0, lambda: fired.append("first"))
    timers.arm("end", 1020.0, lambda: fired.append("second"))

    now.at = 1015.0
    timers.run_due()
    assert fired == [] and timers.armed_at("end") == 1020.0
    now.at = 1020.0
    timers.run_due()

    assert fired == ["second"]


def test_a_cancelled_key_never_fires():
    now, fired = Ticking(), []
    timers = Timers(now=now)
    timers.arm("end", 1010.0, lambda: fired.append("end"))
    timers.arm("judge", 1010.0, lambda: fired.append("judge"))

    timers.cancel("end")
    now.at = 2000.0
    timers.run_due()

    assert fired == ["judge"] and timers.keys() == []


def test_a_failing_work_does_not_stop_the_others_due_with_it():
    now, fired = Ticking(), []
    timers = Timers(now=now)
    timers.arm("broken", 1001.0, lambda: 1 / 0)
    timers.arm("judge", 1002.0, lambda: fired.append("judge"))

    now.at = 1005.0

    assert timers.run_due() == 2 and fired == ["judge"]


def test_a_started_clock_fires_a_time_already_passed_at_once_and_closes_after_each_work():
    done, closed = threading.Event(), []
    timers = Timers(after_each=lambda: closed.append(threading.current_thread().name))
    timers.start()

    timers.arm("late", timers.now() - 60, done.set)

    assert done.wait(5), "a time already passed waited instead of firing at once"
    for _ in range(50):
        if closed:
            break
        threading.Event().wait(0.02)
    assert closed == ["cr-timer-work"]


def test_a_started_clock_wakes_for_a_key_armed_earlier_than_the_one_it_waits_for():
    done = threading.Event()
    timers = Timers()
    timers.start()
    timers.arm("far", timers.now() + 3600, lambda: None)

    timers.arm("near", timers.now() + 0.05, done.set)

    assert done.wait(5)
    assert timers.keys() == ["far"]
