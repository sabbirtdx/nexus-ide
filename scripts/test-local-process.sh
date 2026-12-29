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
  local child_pid=""
  # -f forces setsid to fork; discover the actual sleep session leader by
  # its unique argv and verify that its PID is also its process-group ID.
  setsid -f sleep 60001 >/dev/null 2>&1 &
  for _ in $(seq 1 40); do
    child_pid="$(ps -eo pid=,pgid=,args= | awk '$1 == $2 && $3 ~ /(^|\/)sleep$/ && $4 == "60001" { print $1; exit }')"
    [ -n "$child_pid" ] && break
    sleep 0.025
  done
  case "$child_pid" in ''|*[!0-9]*) echo "Could not observe isolated sleep session leader." >&2; return 1;; esac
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
