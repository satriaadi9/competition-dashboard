import os
import subprocess
from pathlib import Path

from django.conf import settings
from django.utils import timezone

KEEP = 30


class BackupError(Exception):
    pass


def make_backup():
    """Write a compressed copy of the whole database and return its path."""
    db = settings.DATABASES["default"]
    folder = Path(settings.BACKUP_DIR)
    path = folder / f"competition-{timezone.localtime():%Y%m%d-%H%M%S}.dump"
    command = ["pg_dump", "-Fc", "--no-owner", "-h", db["HOST"], "-p", str(db["PORT"]), "-U", db["USER"],
               "-f", str(path), db["NAME"]]  # fmt: skip
    try:
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            command, check=True, capture_output=True, text=True, timeout=300,
            env={**os.environ, "PGPASSWORD": db["PASSWORD"]},
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError) as error:
        path.unlink(missing_ok=True)
        raise BackupError(getattr(error, "stderr", "") or str(error)) from error
    path.chmod(0o600)  # student data: readable by the app's own user only
    for old in sorted(folder.glob("competition-*.dump"))[:-KEEP]:
        old.unlink(missing_ok=True)
    return path
