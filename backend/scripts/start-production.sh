#!/bin/sh
# Start inside the container: prepare the data folder, give up root, update the database, serve.
set -e
if [ "$(id -u)" = 0 ]; then
  mkdir -p "$UPLOAD_DIR" "$BACKUP_DIR"
  chown 10001:10001 "$UPLOAD_DIR" "$BACKUP_DIR"          # a mounted disk belongs to root at first
  exec setpriv --reuid=10001 --regid=10001 --clear-groups --no-new-privs sh "$0"
fi
alembic upgrade head
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips='*' --timeout-graceful-shutdown 30
