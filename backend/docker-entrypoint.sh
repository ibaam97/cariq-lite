#!/bin/sh
set -eu

cd /app
/app/.venv/bin/alembic upgrade head

if [ "$#" -gt 0 ]; then
    exec "$@"
fi

exec /app/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2
