from django.core.management.base import BaseCommand

from sandbox import service


class Command(BaseCommand):
    help = "Hand the site certificate the platform holds to the edge of every ready range that does not hold it yet."

    def handle(self, **options):
        handed = service.hand_out_certificate()
        self.stdout.write(f"handed the site certificate to slots: {', '.join(map(str, handed)) or 'none'}")
