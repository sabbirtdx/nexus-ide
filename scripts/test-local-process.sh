#!/usr/bin/env bash
# CI regression test for the local launcher PID/process-group safety contract.
set -euo pipefail
trap 'status=$?; printf "ERROR: launcher regression check failed at line %s: %s (exit %s)\\n" "$LINENO" "$BASH_COMMAND" "$status" >&2; exit "$status"' ERR
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
export NEXUS_DEV_LOG_DIR="$TMP/logs"
mkdir -p "$NEXUS_DEV_LOG_DIR"
cleanup() {
  for pid_file in "$NEXUS_DEV_LOG_DIR"/*.pid; do
    [ -f "$pid_file" ] || continue
    pid="$(head -n 1 "$pid_file" 2>/dev/null || true)"
    case "$pid" in ''|*[!0-9]*) continue;; esac
    kill -TERM -- "-$pid" 2>/dev/null || true
  done
  rm -rf "$TMP"
}
trap cleanup EXIT

process_start_token() {
  local pid="$1" stat rest
  stat="$(cat "/proc/$pid/stat")"
  rest="${stat##*) }"
  printf '%s\n' "$rest" | awk '{print $20}'
}

start_isolated_sleep() {
  local pid_file="$TMP/sleep-$RANDOM-$RANDOM.pid" launcher_pid child_pid
  rm -f "$pid_file"
  # setsid may fork when its caller is already a process-group leader. Record
  # the actual session leader PID from inside the child instead of trusting $!.
  setsid sh -c 'printf "%s\n" "$" > "$1"; exec sleep 60' sh "$pid_file" >/dev/null 2>&1 &
  launcher_pid=$!
  for _ in $(seq 1 40); do
    [ -s "$pid_file" ] && break
    sleep 0.025
  done
  if [ ! -s "$pid_file" ]; then
    kill "$launcher_pid" 2>/dev/null || true
    echo "Could not observe isolated sleep process identity." >&2
    return 1
  fi
  child_pid="$(cat "$pid_file")"
  case "$child_pid" in ''|*[!0-9]*) echo "Invalid isolated sleep PID." >&2; return 1;; esac
  [ -r "/proc/$child_pid/stat" ] || { echo "Isolated sleep process exited too early." >&2; return 1; }
  printf '%s\n' "$child_pid"
}

# A matching identity and PGID must be stopped as a process group.
pid="$(start_isolated_sleep)"
token="$(process_start_token "$pid")"
pgid="$(ps -o pgid= -p "$pid" | tr -d '[:space:]')"
test "$pgid" = "$pid"
printf '%s\n%s\n%s\n' "$pid" "$token" "$pgid" > "$NEXUS_DEV_LOG_DIR/backend.pid"
bash "$ROOT/scripts/stop-local.sh"
if kill -0 "$pid" 2>/dev/null; then
  state="$(ps -p "$pid" -o stat= | tr -d '[:space:]')"
  case "$state" in Z*) ;; *) echo "Verified process group was not stopped." >&2; exit 1;; esac
fi
wait "$pid" 2>/dev/null || true
test ! -e "$NEXUS_DEV_LOG_DIR/backend.pid"

# A mismatched process-start marker must never signal a live reused PID.
pid="$(start_isolated_sleep)"
token="$(process_start_token "$pid")"
pgid="$(ps -o pgid= -p "$pid" | tr -d '[:space:]')"
printf '%s\n%s\n%s\n' "$pid" "not-$token" "$pgid" > "$NEXUS_DEV_LOG_DIR/frontend.pid"
bash "$ROOT/scripts/stop-local.sh"
kill -0 "$pid"
test ! -e "$NEXUS_DEV_LOG_DIR/frontend.pid"
kill -TERM -- "-$pid" 2>/dev/null || true
wait "$pid" 2>/dev/null || true

echo "Local launcher PID/process-group safety tests passed."
