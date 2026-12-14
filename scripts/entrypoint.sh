#!/bin/sh
# Starts the API inside its container: bring the database up to date, then serve.
set -e
python manage.py migrate --noinput
# One ASGI process serves the API and the team websockets. It logs each request's address without
# its query string, because a team member's token rides there.
exec daphne -b 0.0.0.0 -p 8000 --proxy-headers --access-log /dev/null config.asgi:application
