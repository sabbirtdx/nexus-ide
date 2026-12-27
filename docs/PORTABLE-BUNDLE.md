# Portable Linux Bundle

`scripts/build-portable-bundle.sh` packages NEXUS IDE as a relocatable Linux
tarball (`dist-portable/nexus-ide-portable-<sha>.tar.gz`) instead of a native
installer. The same archive is built and smoke-tested by the `Portable Linux
bundle` CI job and uploaded as the `nexus-ide-portable` workflow artifact.

## Contents

- `frontend/dist/` — production single-page app built by Vite.
- `runtime/` — FastAPI runtime source (`pyproject.toml`, `app/`, migrations).
- `plugins/` — bundled local plugins (`hello-mcp`, `code-reviewer`).
- `start.sh` — portable launcher: creates `runtime/.venv` on first run, then
  starts the single-port runtime on `127.0.0.1:8765` and opens the browser.
- `nexus-ide.desktop` — desktop-entry template.
- `README-PORTABLE.md` — copy of this document.
- `SHA256SUMS` — checksums for every file in the archive.

## Usage

```bash
sha256sum -c nexus-ide-portable-*.tar.gz   # optional: verify downloaded archive
tar -xzf nexus-ide-portable-*.tar.gz
cd nexus-ide
./start.sh                                 # browser opens at http://127.0.0.1:8765
./start.sh --no-browser --port 8790        # headless / alternate port
```

Requirements on the target Linux machine: `python3` (3.11+), network access on
first run for `pip install` of FastAPI/Uvicorn/httpx/cryptography, and a
Chromium/Firefox browser. Later launches reuse `runtime/.venv` offline. State
is stored outside the bundle in `~/.nexus-ide` unless `NEXUS_DATA_DIR` and
`NEXUS_WORKSPACE_ROOT` are set, so replacing the extracted folder keeps data.

Remote access stays off by default and the launcher binds loopback only. For
LAN/reverse-proxy use see [REMOTE-ACCESS.md](REMOTE-ACCESS.md).

## Desktop shortcut

Keep the bundle folder at a stable path, edit `nexus-ide.desktop` so `Exec=`
points at the absolute path of `start.sh`, then copy it to
`~/.local/share/applications/`:

```ini
Exec=/opt/nexus-ide/start.sh
```

## Build and CI

```bash
(cd frontend && npm run build)
bash scripts/build-portable-bundle.sh
```

The `Portable Linux bundle` CI job builds the archive and smoke-tests it from a
clean extraction: it launches `./start.sh --no-browser --port 8795` against a
temporary `NEXUS_DATA_DIR`, waits for `/api/v1/health`, checks the served SPA
`index.html` and `/api/v1/capabilities`, then stops the process.

## Limits

- This is a portable source + prebuilt-frontend bundle, not a native binary:
  it does not embed a Python interpreter or native webview.
- Native Tauri/Electron installers (`.deb`, `.AppImage`, Windows, macOS) are
  not built here; the Termux/Android host cannot build Tauri toolchains. That
  remains an explicit follow-up for a Linux/macOS/Windows build runner; the
  option evaluation is recorded in `docs/DESKTOP-PACKAGING.md`.
- The CI smoke test checks loopback health, SPA serving, and API availability;
  it does not claim real-desktop window integration.
