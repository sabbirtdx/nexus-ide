#!/usr/bin/env bash
# Start the NEXUS IDE local development environment on loopback only.
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUNTIME_DIR="$ROOT/runtime"
FRONTEND_DIR="$ROOT/frontend"
LOG_DIR="${NEXUS_DEV_LOG_DIR:-$ROOT/.nexus-dev-logs}"
BACKEND_PID_FILE="$LOG_DIR/backend.pid"
FRONTEND_PID_FILE="$LOG_DIR/frontend.pid"

mkdir -p "$LOG_DIR"
chmod 700 "$LOG_DIR" 2>/dev/null || true

process_start_token() {
  local pid="$1" stat rest token
  if [ -r "/proc/$pid/stat" ]; then
    stat="$(cat "/proc/$pid/stat" 2>/dev/null || true)"
    rest="${stat##*) }"
    token="$(printf '%s\n' "$rest" | awk '{print $20}')"
    [ -n "$token" ] && { printf '%s' "$token"; return 0; }
  fi
  token="$(ps -p "$pid" -o lstart= 2>/dev/null | sed 's/^[[:space:]]*//')"
  [ -n "$token" ] && { printf '%s' "$token"; return 0; }
  return 1
}

process_group_id() {
  ps -o pgid= -p "$1" 2>/dev/null | tr -d '[:space:]'
}

process_is_running() {
  local pid="$1" stat rest state
  kill -0 "$pid" 2>/dev/null || return 1
  if [ -r "/proc/$pid/stat" ]; then
    stat="$(cat "/proc/$pid/stat" 2>/dev/null || true)"
    rest="${stat##*) }"
    state="${rest%% *}"
    [ "$state" != "Z" ] || return 1
  else
    state="$(ps -p "$pid" -o stat= 2>/dev/null | tr -d '[:space:]')"
    case "$state" in Z*) return 1;; esac
  fi
  return 0
}

stop_pid_file() {
  local pid_file="$1" pid expected_start expected_group actual_start actual_group
  [ -f "$pid_file" ] || return 0
  {
    IFS= read -r pid || true
    IFS= read -r expected_start || true
    IFS= read -r expected_group || true
  } < "$pid_file"
  case "$pid" in ''|*[!0-9]*) echo "ERROR: invalid PID metadata in $pid_file; inspect it manually." >&2; return 1;; esac
  if [ "$pid" -le 1 ] || [ -z "$expected_start" ] || [ -z "$expected_group" ]; then
    echo "ERROR: legacy or incomplete PID record at $pid_file cannot be safely signaled." >&2
    return 1
  fi
  if ! process_is_running "$pid"; then
    rm -f "$pid_file"
    return 0
  fi
  actual_start="$(process_start_token "$pid" 2>/dev/null || true)"
  actual_group="$(process_group_id "$pid")"
  if [ -z "$actual_start" ] || [ "$actual_start" != "$expected_start" ]; then
    echo "WARNING: PID identity changed for $pid; removing stale metadata without signaling." >&2
    rm -f "$pid_file"
    return 0
  fi
  if [ "$actual_group" != "$pid" ] || [ "$actual_group" != "$expected_group" ]; then
    echo "ERROR: process group identity mismatch for PID $pid; refusing to signal." >&2
    return 1
  fi
  kill -TERM -- "-$pid" 2>/dev/null || {
    echo "ERROR: could not signal verified process group $pid." >&2
    return 1
  }
  for _ in $(seq 1 40); do
    if ! process_is_running "$pid"; then
      rm -f "$pid_file"
      return 0
    fi
    actual_start="$(process_start_token "$pid" 2>/dev/null || true)"
    if [ "$actual_start" != "$expected_start" ]; then
      rm -f "$pid_file"
      return 0
    fi
    sleep 0.25
  done
  echo "ERROR: process group $pid did not stop within 10 seconds; no SIGKILL was sent." >&2
  return 1
}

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
if ! command -v setsid >/dev/null 2>&1; then
  echo "ERROR: setsid is required to isolate and safely stop the local process groups." >&2
  exit 1
fi

if [ -f "$BACKEND_PID_FILE" ] || [ -f "$FRONTEND_PID_FILE" ]; then
  echo "Stopping previous local environment…"
  stop_pid_file "$BACKEND_PID_FILE" || exit 1
  stop_pid_file "$FRONTEND_PID_FILE" || exit 1
fi

check_port() {
  python3 - "$1" <<'PY'
import socket, sys
sock = socket.socket()
try:
    sock.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    raise SystemExit(1)
finally:
    sock.close()
PY
}
for port in 8765 5173; do
  if ! check_port "$port"; then
    echo "ERROR: 127.0.0.1:$port is already in use; no service was started." >&2
    exit 1
  fi
done

start_service() {
  local name="$1" pid_file="$2" pid token group
  if [ "$name" = "backend" ]; then
    (cd "$RUNTIME_DIR" && exec setsid nohup "$RUNTIME_DIR/.venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port 8765 >"$LOG_DIR/backend.log" 2>&1 < /dev/null) &
  elif command -v node >/dev/null 2>&1; then
    (cd "$FRONTEND_DIR" && exec setsid nohup node "$FRONTEND_DIR/node_modules/vite/bin/vite.js" --host 127.0.0.1 --port 5173 >"$LOG_DIR/frontend.log" 2>&1 < /dev/null) &
  else
    (cd "$FRONTEND_DIR" && exec setsid nohup "$FRONTEND_DIR/node_modules/.bin/vite" --host 127.0.0.1 --port 5173 >"$LOG_DIR/frontend.log" 2>&1 < /dev/null) &
  fi
  pid=$!
  token=""
  group=""
  for _ in $(seq 1 20); do
    token="$(process_start_token "$pid" 2>/dev/null || true)"
    group="$(process_group_id "$pid")"
    [ -n "$token" ] && [ "$group" = "$pid" ] && break
    sleep 0.05
  done
  if [ -z "$token" ] || [ "$group" != "$pid" ]; then
    echo "ERROR: could not verify isolated process identity for $name (PID $pid)." >&2
    return 1
  fi
  printf '%s\n%s\n%s\n' "$pid" "$token" "$group" > "$pid_file.tmp"
  chmod 600 "$pid_file.tmp"
  mv "$pid_file.tmp" "$pid_file"
}

wait_ready() {
  local url="$1" output_flag="$2"
  for _ in $(seq 1 40); do
    if [ "$output_flag" = "body" ]; then
      curl -fsS -m 2 "$url" >/dev/null 2>&1 && return 0
    else
      curl -fsS -m 2 -o /dev/null "$url" >/dev/null 2>&1 && return 0
    fi
    sleep 0.5
  done
  return 1
}

cleanup_partial_start() {
  echo "Startup incomplete; stopping any service started by this script." >&2
  stop_pid_file "$FRONTEND_PID_FILE" || true
  stop_pid_file "$BACKEND_PID_FILE" || true
}

if ! start_service backend "$BACKEND_PID_FILE"; then
  cleanup_partial_start
  exit 1
fi
if ! start_service frontend "$FRONTEND_PID_FILE"; then
  cleanup_partial_start
  exit 1
fi

echo "Waiting for the backend (http://127.0.0.1:8765/api/v1/health)…"
if ! wait_ready "http://127.0.0.1:8765/api/v1/health" body; then
  echo "ERROR: backend did not become healthy. Check $LOG_DIR/backend.log" >&2
  cleanup_partial_start
  exit 1
fi
echo "Waiting for the frontend dev server (http://127.0.0.1:5173/)…"
if ! wait_ready "http://127.0.0.1:5173/" empty; then
  echo "ERROR: frontend dev server did not become ready. Check $LOG_DIR/frontend.log" >&2
  cleanup_partial_start
  exit 1
fi

echo "NEXUS IDE local development environment started."
echo "  Backend:  http://127.0.0.1:8765  (API root: /api/v1, health: /api/v1/health)"
echo "  Frontend: http://127.0.0.1:5173/  (HMR enabled)"
echo "Logs: $LOG_DIR/backend.log, $LOG_DIR/frontend.log"
echo "Stop with: bash scripts/stop-local.sh"
