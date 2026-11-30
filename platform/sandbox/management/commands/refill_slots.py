from django.conf import settings
from django.core.management.base import BaseCommand

from sandbox import service
from training.round import reading


class Command(BaseCommand):
    help = "Advance the slot refills the pool owes and read the rounds no request reads, in a loop."

    def add_arguments(self, parser):
        parser.add_argument("--every", type=float, default=settings.REFILL_EVERY_SECONDS)
        parser.add_argument("--rounds", type=int, default=None)

    def handle(self, every, rounds, **options):
        service.keep_refilling(every, rounds, also=reading.read_every_round)
