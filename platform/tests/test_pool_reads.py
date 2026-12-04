import threading

from sandbox import pool
from sandbox import service


class SlowRange:
    slots = 2

    def __init__(self):
        self.reads = 0
        self.release = threading.Event()

    def ensure_fabric(self):
        return None

    def in_slot(self, number):
        return type("Slot", (), {"wargame": "board"})()

    def plan_slots(self, numbers=None):
        self.reads += 1
        self.release.wait(5)
        return [pool.Plan(slot=number, wargame="board") for number in (1, 2)]


def test_reads_of_the_pool_made_while_one_is_running_share_its_answer(monkeypatch):
    slow = SlowRange()
    monkeypatch.setattr(service, "cloud_range", lambda: slow)
    answers = []
    readers = [threading.Thread(target=lambda: answers.append(service.pool_standing())) for _ in range(3)]
    for reader in readers:
        reader.start()
    while not slow.reads:
        threading.Event().wait(0.01)
    threading.Event().wait(0.2)
    slow.release.set()
    for reader in readers:
        reader.join(5)

    assert slow.reads == 1, ("review r37 A7: two reads of the staff range page's pool at once each took 28 s, "
                             "every OpenStack list and SSH check made twice")
    assert len(answers) == 3 and answers[0] == answers[1] == answers[2]
    slow.release.set()
    service.pool_standing()
    assert slow.reads == 2, "a read that starts after the shared one ended reads the cloud again"
