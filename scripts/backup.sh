#!/bin/sh
# Save a copy of the whole database to backups/
set -e
cd "$(dirname "$0")/.."
docker compose exec -T web python manage.py backup
