#!/bin/sh
# Dump the database to ./backups and keep the last 14 days. Run from the repo folder on the server:
#   sh scripts/backup.sh
# Results in the dump are still sealed; teacher emails and password hashes are not, so treat it as private.
# This keeps the copies ON the server. Copying them somewhere else is not set up yet (docs/DEPLOY.md).
set -eu
cd "$(dirname "$0")/.."
mkdir -p backups && chmod 700 backups
# Read the two names from .env one line at a time. The file is not a shell script (MAIL_FROM has spaces and <>).
val() { grep -E "^$1=" .env | head -1 | cut -d= -f2-; }
user="$(val POSTGRES_USER)"; db="$(val POSTGRES_DB)"
out="backups/wyzcon-$(date -u +%Y-%m-%d-%H%M).sql.gz"
docker compose exec -T db pg_dump -U "${user:-wyzcon}" "${db:-wyzcon}" | gzip > "$out"
find backups -name 'wyzcon-*.sql.gz' -mtime +14 -delete
echo "wrote $out ($(du -h "$out" | cut -f1))"
