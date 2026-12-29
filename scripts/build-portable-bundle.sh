#!/usr/bin/env bash
# Build a portable Linux tarball: built frontend + runtime source + plugins +
# launcher/desktop entry. Requires frontend/dist to exist first.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="${1:-$ROOT/dist-portable}"
VERSION="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo dev)"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
APP="$STAGE/nexus-ide"

if [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  echo "ERROR: frontend/dist/index.html is missing. Build it first: (cd frontend && npm run build)" >&2
  exit 1
fi

mkdir -p "$APP/runtime" "$APP/frontend" "$APP/plugins"
cp -R "$ROOT/frontend/dist" "$APP/frontend/dist"
cp "$ROOT/runtime/pyproject.toml" "$ROOT/runtime/README.md" "$APP/runtime/"
cp -R "$ROOT/runtime/app" "$APP/runtime/app"
cp -R "$ROOT/plugins/." "$APP/plugins/"
cp "$ROOT/scripts/portable-start.sh" "$APP/start.sh"
cp "$ROOT/scripts/nexus-ide.desktop" "$APP/nexus-ide.desktop"
cp "$ROOT/docs/PORTABLE-BUNDLE.md" "$APP/README-PORTABLE.md"

chmod +x "$APP/start.sh"
find "$APP" \( -name "__pycache__" -o -name ".venv" -o -name "node_modules" \) -type d -prune -exec rm -rf {} +
find "$APP" -name "*.pyc" -delete

(
  cd "$APP"
  find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
)

mkdir -p "$OUT_DIR"
ARCHIVE="$OUT_DIR/nexus-ide-portable-$VERSION.tar.gz"
tar -czf "$ARCHIVE" -C "$STAGE" nexus-ide
echo "Built $ARCHIVE"
