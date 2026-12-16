from django.conf import settings
from django.core.management.base import BaseCommand

from accounts.models import User


class Command(BaseCommand):
    help = "Create the first superadmin from SUPERADMIN_EMAIL when none exists."

    def handle(self, **options):
        if User.objects.filter(role=User.Role.SUPERADMIN, is_active=True).exists():
            return
        if not settings.SUPERADMIN_EMAIL:
            self.stderr.write("SUPERADMIN_EMAIL is empty, so nobody can sign in yet.")
            return
        User.objects.update_or_create(
            email=settings.SUPERADMIN_EMAIL, defaults={"role": User.Role.SUPERADMIN, "is_active": True}
        )
        self.stdout.write(f"Superadmin ready: {settings.SUPERADMIN_EMAIL}")
