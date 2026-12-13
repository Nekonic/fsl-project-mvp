import threading
import time

from cr.changes import Changes


def test_a_tell_counts_each_key_it_names_and_leaves_the_others():
    changes = Changes()

    changes.tell("slot-1", "range")
    changes.tell("range")

    assert (changes.seen("slot-1"), changes.seen("range"), changes.seen("slot-2")) == (1, 2, 0)
    assert changes.seen_all(("slot-1", "slot-2")) == (1, 0)


def test_a_wait_returns_at_once_when_a_key_changed_since_it_was_seen():
    changes = Changes()
    seen = changes.seen("slot-1")
    changes.tell("slot-1")

    began = time.monotonic()

    assert changes.wait("slot-1", seen, 5.0) is True and time.monotonic() - began < 1.0


def test_a_wait_on_several_keys_wakes_on_any_of_them_from_another_thread():
    changes = Changes()
    keys = ("allocation-7", "slot-3")
    seen = changes.seen_all(keys)
    threading.Timer(0.1, lambda: changes.tell("slot-3")).start()

    began = time.monotonic()

    assert changes.wait_any(keys, seen, 5.0) is True and time.monotonic() - began < 2.0


def test_a_wait_with_no_change_ends_after_its_time_and_says_so():
    changes = Changes()
    changes.tell("slot-9")

    assert changes.wait_any(("slot-1",), changes.seen_all(("slot-1",)), 0.05) is False


def test_forgetting_a_key_drops_its_count():
    changes = Changes()
    changes.tell("round-4")

    changes.forget(["round-4"])

    assert changes.seen("round-4") == 0
