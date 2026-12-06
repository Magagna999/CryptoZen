#!/usr/bin/env bash
# CryptoScope AI launcher.
#   ./start.sh            production mode: builds the UI once, serves everything on http://localhost:8000
#   ./start.sh dev        development mode: hot-reload backend (8000) + Vite UI (http://localhost:5173)
#   ./start.sh --rebuild  force a fresh UI build, then run in production mode
set -euo pipefail
cd "$(dirname "$0")"
MODE="prod"; REBUILD=0
for a in "$@"; do case "$a" in dev) MODE=dev;; prod) MODE=prod;; --rebuild) REBUILD=1;; -h|--help) sed -n 2,6p "$0"; exit 0;; esac; done
HOST="${HOST:-127.0.0.1}"; PORT="${PORT:-8000}"

need() { command -v "$1" >/dev/null 2>&1 || { echo "ERROR: '$1' is required but not installed. $2"; exit 1; }; }
need python3 "Install Python 3.11+ from https://www.python.org/downloads/"
need node "Install Node.js 18+ from https://nodejs.org/"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' || { echo "ERROR: Python 3.11+ required"; exit 1; }

[ -f .env ] || { cp .env.example .env; echo "Created .env from .env.example"; }

echo "==> Backend dependencies"
[ -d backend/.venv ] || python3 -m venv backend/.venv
backend/.venv/bin/pip install -q --disable-pip-version-check -r backend/requirements.txt

echo "==> Frontend dependencies"
[ -d frontend/node_modules ] || (cd frontend && npm install --no-audit --no-fund)

cleanup() { [ -n "${VITE_PID:-}" ] && kill "$VITE_PID" 2>/dev/null || true; }
trap cleanup EXIT

open_browser() { (sleep 3; URL="$1"; (command -v xdg-open >/dev/null && xdg-open "$URL") || (command -v open >/dev/null && open "$URL") || true) >/dev/null 2>&1 & }

if [ "$MODE" = "dev" ]; then
  echo "==> Development mode:  UI http://localhost:5173   API http://$HOST:$PORT/docs"
  (cd frontend && npm run dev -- --host "$HOST") & VITE_PID=$!
  open_browser "http://localhost:5173"
  cd backend && exec .venv/bin/uvicorn app.main:app --host "$HOST" --port "$PORT" --reload
else
  if [ "$REBUILD" = 1 ] || [ ! -f frontend/dist/index.html ]; then
    echo "==> Building UI"; (cd frontend && npm run build)
  fi
  echo "==> CryptoScope AI running at http://localhost:$PORT   (Ctrl+C to stop)"
  open_browser "http://localhost:$PORT"
  cd backend && exec .venv/bin/uvicorn app.main:app --host "$HOST" --port "$PORT"
fi
