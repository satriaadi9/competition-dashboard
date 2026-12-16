#!/bin/sh
# Replace the database with a backup: scripts/restore.sh backups/competition-....dump
set -e
cd "$(dirname "$0")/.."
file="$1"
[ -f "$file" ] || { echo "Usage: scripts/restore.sh backups/<file>.dump"; exit 1; }
if [ "$2" != "--yes" ]; then
  printf "This replaces everything in the dashboard with %s. Type yes to continue: " "$file"
  read -r answer
  [ "$answer" = "yes" ] || { echo "Stopped. Nothing was changed."; exit 1; }
fi
docker compose up -d --wait db
# Check the file before touching the database.
docker compose exec -T db pg_restore --list < "$file" > /dev/null
docker compose stop web
docker compose exec -T db dropdb -U competition --force --if-exists competition
docker compose exec -T db createdb -U competition competition
docker compose exec -T db pg_restore -U competition -d competition --no-owner --exit-on-error < "$file"
docker compose up -d web
echo "Restored $file"
