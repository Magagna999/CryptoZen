#!/usr/bin/env bash
# CryptoScope AI launcher.
#   ./start.sh            production mode: builds the UI once, serves everything on http://localhost:8000
#   ./start.sh dev        development mode: hot-reload backend (8000) + Vite UI (http://localhost:5173)
#   ./start.sh --rebuild  force a fresh UI build, then run in production mode
#   ./start.sh --check    diagnose what is missing (Python, Node, port, branch, internet)
set -euo pipefail
trap 'echo; echo "Startup failed (see the messages above). Run ./start.sh --check to diagnose, and send me the output."' ERR
cd "$(dirname "$0")"
MODE="prod"; REBUILD=0; CHECK=0
for a in "$@"; do case "$a" in dev) MODE=dev;; prod) MODE=prod;; --rebuild) REBUILD=1;; --check) CHECK=1;; -h|--help) sed -n 2,7p "$0"; exit 0;; esac; done
HOST="${HOST:-127.0.0.1}"; PORT="${PORT:-8000}"

pick_python() {
  for c in python3.13 python3.12 python3.11 python3 python; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 15) else 1)' >/dev/null 2>&1; then echo "$c"; return 0; fi
  done
  return 1
}
PY_BIN="$(pick_python || true)"
install_hint() {
  if [ "$(uname)" = "Darwin" ]; then
    echo "  On a Mac:  /bin/bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)\"   (installs Homebrew, skip if you have it)"
    echo "             brew install python@3.12 node"
    echo "             then open a NEW Terminal window and run this script again."
  else
    echo "  Install Python 3.11-3.13 (https://www.python.org/downloads/) and Node.js 18+ (https://nodejs.org/)."
  fi
}

port_busy() { "${PY_BIN:-python3}" - "$HOST" "$PORT" <<'PY'
import socket, sys
s = socket.socket()
try:
    s.bind((sys.argv[1], int(sys.argv[2])))
except OSError:
    sys.exit(0)   # busy
sys.exit(1)       # free
PY
}

if [ "$CHECK" = 1 ]; then   # ./start.sh --check : what is missing on this computer?
  echo "== CryptoScope AI environment check =="
  if [ -n "$PY_BIN" ]; then echo "python  : $PY_BIN = $("$PY_BIN" --version 2>&1)"; else echo "python  : NONE FOUND in 3.11-3.14 (system python3 is $(python3 --version 2>&1 || echo missing)) -> see install hint below"; install_hint; fi
  echo "system  : $(uname -sm)"
  echo "node    : $(node --version 2>&1 || echo MISSING)   (need 18+)"
  echo "npm     : $(npm --version 2>&1 || echo MISSING)"
  echo "branch  : $(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo 'not a git checkout')   (code lives on claude/kind-dirac-p026fb unless merged)"
  echo "files   : $( [ -f backend/app/main.py ] && echo 'backend OK' || echo 'backend/app/main.py MISSING - wrong branch?' ), $( [ -f frontend/package.json ] && echo 'frontend OK' || echo 'frontend MISSING - wrong branch?' )"
  if [ -n "$PY_BIN" ] && port_busy; then echo "port $PORT: BUSY (run: PORT=8001 ./start.sh)"; else echo "port $PORT: free"; fi
  curl -s -m 8 -o /dev/null -w "polymarket API: HTTP %{http_code}\n" "https://gamma-api.polymarket.com/markets?limit=1" || echo "polymarket API: UNREACHABLE (check internet/VPN/firewall)"
  exit 0
fi

need() { command -v "$1" >/dev/null 2>&1 || { echo "ERROR: '$1' is required but not installed. $2"; exit 1; }; }
if [ -z "$PY_BIN" ]; then
  echo "ERROR: no suitable Python found (need 3.11 to 3.14; system python3 is: $(python3 --version 2>&1 || echo missing))."
  install_hint; exit 1
fi
command -v node >/dev/null 2>&1 || { echo "ERROR: Node.js 18+ is required but not installed."; install_hint; exit 1; }
echo "Using $PY_BIN ($("$PY_BIN" --version 2>&1)) and node $(node --version)"

[ -f backend/app/main.py ] && [ -f frontend/package.json ] || { echo "ERROR: project files not found. The code is on the branch 'claude/kind-dirac-p026fb' (main only has a README):  git checkout claude/kind-dirac-p026fb"; exit 1; }
if port_busy; then echo "ERROR: port $PORT is already in use by another program. Close it, or run:  PORT=8001 ./start.sh"; exit 1; fi

[ -f .env ] || { cp .env.example .env; echo "Created .env from .env.example"; }

echo "==> Backend dependencies"
[ -d backend/.venv ] || "$PY_BIN" -m venv backend/.venv
backend/.venv/bin/pip install -q --disable-pip-version-check -r backend/requirements.txt

echo "==> Frontend dependencies"
[ -d frontend/node_modules ] || (cd frontend && npm install --no-audit --no-fund)

cleanup() { [ -n "${VITE_PID:-}" ] && kill "$VITE_PID" 2>/dev/null || true; }
trap cleanup EXIT

open_browser() {
  (
    sleep 3; URL="$1"
    if [ "$(uname)" = "Darwin" ]; then
      # MetaMask has no Safari extension: prefer an installed Chromium/Firefox browser (override with BROWSER_APP="Brave Browser")
      for app in "${BROWSER_APP:-}" "Google Chrome" "Brave Browser" "Microsoft Edge" "Firefox"; do
        [ -n "$app" ] && [ -d "/Applications/$app.app" ] && { open -a "$app" "$URL"; exit 0; }
      done
      open "$URL"
    else
      (command -v xdg-open >/dev/null && xdg-open "$URL") || true
    fi
  ) >/dev/null 2>&1 &
}
# Mac: do not let the computer idle-sleep while the app runs (sleep stops the agent and the data recording)
if [ "$(uname)" = "Darwin" ] && command -v caffeinate >/dev/null 2>&1; then caffeinate -i -w $$ >/dev/null 2>&1 & fi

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
