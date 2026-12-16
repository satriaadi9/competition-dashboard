from django.core.management.base import BaseCommand, CommandError

from imports.backup import BackupError, make_backup


class Command(BaseCommand):
    help = "Write a database backup to the backups folder."

    def handle(self, **options):
        try:
            self.stdout.write(f"Saved {make_backup()}")
        except BackupError as error:
            raise CommandError(error)
