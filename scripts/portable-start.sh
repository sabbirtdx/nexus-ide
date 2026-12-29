#!/usr/bin/env bash
# NEXUS IDE portable launcher: loopback-only single-port runtime + browser.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${NEXUS_PORT:-8765}"
HOST="${NEXUS_HOST:-127.0.0.1}"
BROWSER=1

usage() {
  echo "Usage: ./start.sh [--no-browser] [--port N] [--host HOST]"
  echo "Environment: NEXUS_DATA_DIR, NEXUS_WORKSPACE_ROOT, NEXUS_PORT, NEXUS_HOST"
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --no-browser) BROWSER=0; shift ;;
    --port) PORT="${2:?--port requires a value}"; shift 2 ;;
    --host) HOST="${2:?--host requires a value}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

export NEXUS_FRONTEND_DIST="$HERE/frontend/dist"
VENV="$HERE/runtime/.venv"

if [ ! -x "$VENV/bin/nexus-runtime" ]; then
  PYTHON="${PYTHON:-python3}"
  if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "ERROR: Python 3.11+ is required to create the portable runtime environment." >&2
    exit 1
  fi
  if ! "$PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
    VERSION="$("$PYTHON" --version 2>&1 || echo unavailable)"
    echo "ERROR: Python 3.11+ is required; found $VERSION." >&2
    exit 1
  fi
  echo "Preparing the portable runtime environment (first run only)..."
  "$PYTHON" -m venv "$VENV"
  "$VENV/bin/python" -m pip install --quiet --upgrade pip
  "$VENV/bin/python" -m pip install --quiet -e "$HERE/runtime"
fi

URL="http://$HOST:$PORT"
echo "Starting NEXUS IDE at $URL"
if [ "$BROWSER" = "1" ] && command -v xdg-open >/dev/null 2>&1; then
  (sleep 2; xdg-open "$URL" >/dev/null 2>&1 || true) &
fi

cd "$HERE/runtime"
exec "$VENV/bin/nexus-runtime" start --host "$HOST" --port "$PORT"
