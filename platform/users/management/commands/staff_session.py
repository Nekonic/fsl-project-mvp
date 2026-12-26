from django.core.management.base import BaseCommand, CommandError

from cr import errors
from users import accounts


class Command(BaseCommand):
    help = "Print the key of an hour's session of a staff account, for bin/cloud on the platform VM."

    def handle(self, **options):
        try:
            self.stdout.write(accounts.staff_session())
        except errors.NotFound as none:
            raise CommandError("no active staff account that has set its own password") from none
