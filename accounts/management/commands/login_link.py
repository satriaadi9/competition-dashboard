from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.urls import reverse

from accounts.models import User
from accounts.views import make_login_token


class Command(BaseCommand):
    help = "Print a one-time sign-in link, valid 10 minutes. For use before Google login is set up."

    def add_arguments(self, parser):
        parser.add_argument("email", nargs="?", default=settings.SUPERADMIN_EMAIL)

    def handle(self, email, **options):
        if not settings.LOCAL_LOGIN_LINKS:
            raise CommandError("LOCAL_LOGIN_LINKS is off in .env")
        user = User.objects.filter(email=email.lower(), is_active=True).first()
        if not user:
            raise CommandError(f"No active user {email}")
        self.stdout.write(settings.SITE_URL + reverse("local_login", args=[make_login_token(user)]))
