from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from cr import config
from telemetry import elastic


class Command(BaseCommand):
    help = "Put the ingest pipeline and the retention policy that deletes old log indices into Elasticsearch."
    requires_system_checks = []

    def handle(self, **options):
        configured = config.build(source=settings.CR_SOURCE).elastic
        if not elastic.register_pipeline(configured):
            raise CommandError("Elasticsearch did not take the ingest pipeline")
        if not elastic.register_retention(configured):
            raise CommandError("Elasticsearch did not take the retention policy")
