#!/usr/bin/env bash
# Stop the local NEXUS IDE development environment (backend + frontend dev server).
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="${NEXUS_DEV_LOG_DIR:-$ROOT/.nexus-dev-logs}"
for name in backend frontend; do
  if [ -f "$LOG_DIR/$name.pid" ]; then
    pid="$(cat "$LOG_DIR/$name.pid")"
    if [ -n "$pid" ]; then
      kill -- "-$pid" 2>/dev/null || kill "$pid" 2>/dev/null || true
    fi
  fi
done
rm -f "$LOG_DIR/backend.pid" "$LOG_DIR/frontend.pid"
echo "Stopped. Logs kept in $LOG_DIR (backend.log, frontend.log)."
