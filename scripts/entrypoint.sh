#!/bin/sh
# Starts the API inside its container: bring the database up to date, then serve.
set -e
python manage.py migrate --noinput
exec gunicorn config.wsgi:application \
  --bind 0.0.0.0:8000 \
  --workers "${WEB_WORKERS:-2}" \
  --timeout 30 \
  --access-logfile -
