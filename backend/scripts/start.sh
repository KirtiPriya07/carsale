#!/bin/sh
# Release step + server. ONE worker on purpose: live sessions are held by the process that owns them (ADR-0036).
set -eu
cd "$(dirname "$0")/.."
alembic upgrade head
if [ "${SEED_ON_START:-false}" = "true" ]; then
  python scripts/seed.py ${SEED_ARGS:-}
fi
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8010}" --workers 1 --no-access-log \
  --proxy-headers --timeout-graceful-shutdown 20
