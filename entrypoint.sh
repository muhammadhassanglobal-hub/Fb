#!/usr/bin/env bash
set -e

if [ "${USE_XVFB_DISPLAY}" = "true" ]; then
  echo "[ENTRYPOINT] Starting Xvfb virtual display on :99..."
  Xvfb :99 -screen 0 1366x860x24 -ac +extension RANDR &
  sleep 1
fi

exec uvicorn backend.app.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8000}"
