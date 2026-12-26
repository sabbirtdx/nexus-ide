#!/usr/bin/env bash
# Start the NEXUS IDE local development environment (backend on 127.0.0.1:8765,
# frontend dev server on 127.0.0.1:5173 with HMR) on the local-only URLs.
# The frontend calls the runtime at the default origin (http://127.0.0.1:8765).
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNTIME_DIR="$ROOT/runtime"
FRONTEND_DIR="$ROOT/frontend"
LOG_DIR="${NEXUS_DEV_LOG_DIR:-$ROOT/.nexus-dev-logs}"
BACKEND_PID_FILE="$LOG_DIR/backend.pid"
FRONTEND_PID_FILE="$LOG_DIR/frontend.pid"

mkdir -p "$LOG_DIR"

if [ ! -x "$RUNTIME_DIR/.venv/bin/uvicorn" ]; then
  echo "ERROR: $RUNTIME_DIR/.venv/bin/uvicorn is missing. Install the backend first:" >&2
  echo "  cd runtime && python3 -m venv .venv && .venv/bin/pip install -e \".[dev]\"" >&2
  exit 1
fi
if [ ! -x "$FRONTEND_DIR/node_modules/vite/bin/vite.js" ] && [ ! -x "$FRONTEND_DIR/node_modules/.bin/vite" ]; then
  echo "ERROR: frontend dependencies are missing. Install them first:" >&2
  echo "  cd frontend && npm install" >&2
  exit 1
fi

start_backend() {
  (cd "$RUNTIME_DIR" && exec setsid nohup "$RUNTIME_DIR/.venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port 8765 \
    >"$LOG_DIR/backend.log" 2>&1 < /dev/null) &
  echo $! > "$BACKEND_PID_FILE"
}

start_frontend() {
  if command -v node >/dev/null 2>&1; then
    (cd "$FRONTEND_DIR" && exec setsid nohup node "$FRONTEND_DIR/node_modules/vite/bin/vite.js" --host 127.0.0.1 --port 5173 \
      >"$LOG_DIR/frontend.log" 2>&1 < /dev/null) &
  else
    (cd "$FRONTEND_DIR" && exec setsid nohup "$FRONTEND_DIR/node_modules/.bin/vite" --host 127.0.0.1 --port 5173 \
      >"$LOG_DIR/frontend.log" 2>&1 < /dev/null) &
  fi
  echo $! > "$FRONTEND_PID_FILE"
}

stop_pid_file() {
  local pid_file="$1"
  if [ -f "$pid_file" ]; then
    local pid
    pid="$(cat "$pid_file" 2>/dev/null || true)"
    if [ -n "$pid" ]; then
      kill -- "-$pid" 2>/dev/null || kill "$pid" 2>/dev/null || true
    fi
    rm -f "$pid_file"
  fi
}

if [ -f "$BACKEND_PID_FILE" ] || [ -f "$FRONTEND_PID_FILE" ]; then
  echo "Stopping previous local environment…"
  stop_pid_file "$BACKEND_PID_FILE"
  stop_pid_file "$FRONTEND_PID_FILE"
  sleep 1
fi

start_backend
start_frontend

echo "Waiting for the backend (http://127.0.0.1:8765/api/v1/health)…"
ready=0
for _ in $(seq 1 40); do
  if curl -fsS -m 2 http://127.0.0.1:8765/api/v1/health >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 0.5
done
if [ "$ready" != "1" ]; then
  echo "WARNING: backend did not become healthy in time. Check $LOG_DIR/backend.log" >&2
fi
echo "Waiting for the frontend dev server (http://127.0.0.1:5173/)…"
fready=0
for _ in $(seq 1 40); do
  if curl -fsS -m 2 -o /dev/null http://127.0.0.1:5173/ 2>/dev/null; then
    fready=1
    break
  fi
  sleep 0.5
done
if [ "$fready" != "1" ]; then
  echo "WARNING: frontend dev server did not answer in time. Check $LOG_DIR/frontend.log" >&2
fi

echo "NEXUS IDE local development environment started."
echo "  Backend:  http://127.0.0.1:8765  (API root: /api/v1, health: /api/v1/health)"
echo "  Frontend: http://127.0.0.1:5173  (HMR enabled)"
echo "Logs: $LOG_DIR/backend.log, $LOG_DIR/frontend.log"
echo "Stop with: bash scripts/stop-local.sh"
