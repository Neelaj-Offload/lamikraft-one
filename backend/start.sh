#!/bin/sh
# Start one Lamikraft One backend process. LK_PROCESS=api (default) or worker.
# The API does not migrate on start unless LK_MIGRATE_ON_START=1: on Vercel a new API container must accept
# connections within ~25 s, and a migration plus a second server process pushed cold starts past that limit
# (2026-12-15). Run `lk db migrate` against the database before deploying a revision that adds a migration.
# Vercel ignores `command` for a service (it is honoured only for daemons), so this script is what the API runs there.
set -eu

case "${LK_PROCESS:-api}" in
  api)
    if [ "${LK_MIGRATE_ON_START:-0}" = "1" ]; then
      python -m app.cli db migrate
    fi
    exec python -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers \
      --forwarded-allow-ips "${LK_FORWARDED_ALLOW_IPS:-*}" --workers "${LK_API_WORKERS:-1}"
    ;;
  worker)
    exec python -m app.worker
    ;;
  *)
    echo "LK_PROCESS must be api or worker, got ${LK_PROCESS}" >&2
    exit 2
    ;;
esac
