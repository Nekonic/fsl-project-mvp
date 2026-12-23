from django.core.management.base import BaseCommand, CommandError

from cr import errors
from training.content import scratch


class Command(BaseCommand):
    help = ("Remove a wargame that only staff accounts and bots played, whole: its versions, problems, "
            "allocations, rounds, round records, events and probes, so the next new wargame takes its number. "
            "A wargame a learner played, or one whose range is open, is kept and its rounds or ranges are named.")

    def add_arguments(self, parser):
        parser.add_argument("wargame", help="the wargame's number, such as w3")

    def handle(self, wargame, **options):
        try:
            counted = scratch.remove(wargame)
        except errors.NotFound as unknown:
            raise CommandError(f"no wargame {wargame} in the store") from unknown
        except errors.Conflict as kept:
            held = kept.params
            if "allocations" in held:
                raise CommandError(f"{wargame} is kept: return its open ranges and let its check end first: "
                                   + "; ".join(held["allocations"])) from kept
            raise CommandError(f"{wargame} is kept: a learner played these rounds: "
                               + "; ".join(held["rounds"])) from kept
        self.stdout.write(f"removed {wargame} (" + ", ".join(f"{name} {count}" for name, count in counted.items())
                          + f") and its probes folder; the next new wargame takes {wargame}")
