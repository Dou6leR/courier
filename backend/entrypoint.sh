#!/bin/sh
set -e

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  uv run --no-sync alembic upgrade head
fi

if [ "${UVICORN_RELOAD:-false}" = "true" ]; then
  exec uv run --no-sync uvicorn main:app \
    --host "${APP_CONFIG__RUN__HOST:-0.0.0.0}" \
    --port "${APP_CONFIG__RUN__PORT:-8000}" \
    --reload
fi

exec uv run --no-sync uvicorn main:app \
  --host "${APP_CONFIG__RUN__HOST:-0.0.0.0}" \
  --port "${APP_CONFIG__RUN__PORT:-8000}"
