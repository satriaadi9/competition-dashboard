#!/bin/sh
set -e
python manage.py migrate --noinput
python manage.py ensure_superadmin
exec gunicorn config.wsgi --bind 0.0.0.0:8000 --workers 2 --timeout 120 --access-logfile - \
  --access-logformat '%(t)s %(m)s %(U)s %(s)s %(B)s %(M)sms'
