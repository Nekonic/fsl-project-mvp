from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from sandbox import service
from training.content import checks
from training.round import allocation, reading


def chores() -> None:
    close_old_connections()
    allocation.take_over_closes()
    allocation.close_failed_builds()
    checks.settle()
    reading.read_every_round()


class Command(BaseCommand):
    help = "Advance the slot refills, close allocations whose range did not build, fail checks that stopped and read the rounds no request reads, in a loop."

    def add_arguments(self, parser):
        parser.add_argument("--every", type=float, default=settings.REFILL_EVERY_SECONDS)
        parser.add_argument("--rounds", type=int, default=None)

    def handle(self, every, rounds, **options):
        service.keep_refilling(every, rounds, also=chores)
