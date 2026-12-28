#!/usr/bin/env bash
# Stop only process groups whose PID, start identity, and PGID match our record.
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="${NEXUS_DEV_LOG_DIR:-$ROOT/.nexus-dev-logs}"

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

mkdir -p "$LOG_DIR"
stop_pid_file "$LOG_DIR/backend.pid" || exit 1
stop_pid_file "$LOG_DIR/frontend.pid" || exit 1
echo "Stopped. Logs kept in $LOG_DIR (backend.log, frontend.log)."
