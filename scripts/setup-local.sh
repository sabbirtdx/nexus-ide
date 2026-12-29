#!/usr/bin/env bash
# Install NEXUS IDE's local runtime/frontend dependencies, then start both services.
# Safe to rerun: existing virtualenv and npm dependencies are reused/updated in place.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

fail() {
  printf 'ERROR: %s\n' "$1" >&2
  exit 1
}

PYTHON_BIN=""
if command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python)"
else
  fail "Python 3.11+ is required. Install Python, then rerun this script."
fi

command -v node >/dev/null 2>&1 || fail "Node.js 22.12+ is required. Install Node.js, then rerun this script."
command -v npm >/dev/null 2>&1 || fail "npm is required. Install npm with Node.js, then rerun this script."
command -v curl >/dev/null 2>&1 || fail "curl is required."
command -v setsid >/dev/null 2>&1 || fail "setsid is required (Termux: pkg install util-linux; Debian/Ubuntu: apt install util-linux)."
command -v ps >/dev/null 2>&1 || fail "ps is required."
ps -eo pgid=,stat= >/dev/null 2>&1 || fail "ps must support process-group listing (Termux: install procps)."
command -v awk >/dev/null 2>&1 || fail "awk is required."
command -v sed >/dev/null 2>&1 || fail "sed is required."
command -v seq >/dev/null 2>&1 || fail "seq is required."

"$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else "Python 3.11+ is required.")'
node -e 'const [major,minor]=process.versions.node.split(".").map(Number); if (major < 22 || (major === 22 && minor < 12)) { console.error("Node.js 22.12+ is required."); process.exit(1); }'

if [ ! -d "$ROOT/runtime/.venv" ]; then
  echo "Creating the local Python environment…"
  "$PYTHON_BIN" -m venv "$ROOT/runtime/.venv"
fi

echo "Installing/updating the NEXUS Python runtime…"
"$ROOT/runtime/.venv/bin/python" -m pip install -e "$ROOT/runtime"

echo "Installing frontend dependencies from the lockfile…"
(
  cd "$ROOT/frontend"
  npm ci --no-audit --no-fund
)

echo "Starting NEXUS IDE…"
exec bash "$ROOT/scripts/start-local.sh"
