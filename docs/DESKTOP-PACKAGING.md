# Desktop Packaging Evaluation

This document records the evaluation of native desktop packaging options for
NEXUS IDE. It does not claim that a native installer exists.

## Current artifact

The shipped packaging artifact is the portable Linux bundle:

- Contents: built `frontend/dist`, runtime source, plugins, launcher, and
  checksums.
- Requirements: Linux with Python 3.11+, network access on first run for
  pip installs, and a browser.
- Verified in CI by extracting the archive and smoke-testing health, SPA
  serving, and capabilities.
- See `docs/PORTABLE-BUNDLE.md` for details.

This artifact is relocatable source plus a prebuilt frontend, not a native
binary: it does not embed a Python interpreter or a native webview.

## Requirements for a native installer

A native desktop installer would need, at minimum:

- A desktop webview: WebKitGTK on Linux, WebView2 on Windows, WKWebView on
  macOS.
- A way to start the Python runtime, or an embedded Python runtime.
- Update and signing infrastructure for each target OS.
- OS-specific packaging formats (`.deb`, `.AppImage`, `.msi`, `.dmg`) and
  code signing/notarization for distributable binaries.
- A host with the required build toolchain; the current Termux/Android host
  cannot build Tauri toolchains (webkit2gtk/GTK).

## Option evaluation

| Option | Native installer | Embedded runtime/webview | Update | Security posture | Feasibility here |
|---|---|---|---|---|---|
| Portable Linux bundle | No | No | Manual | Runtime CSP and approval gates still apply | Verified in CI |
| Tauri 2 wrapper + external runtime sidecar | Yes | No unless a Python sidecar is bundled | Per-OS updater needed | Small webview, but Rust/webkit2gtk build requirements | Blocked on this host; possible on Linux CI with system webkit2gtk |
| Tauri 2 + bundled Python sidecar | Yes | Needs PyInstaller/Nuitka or equivalent | Per-OS updater needed | Smaller attack surface, but packaging Python and signing adds risk | Not evaluated as implemented |
| Electron | Yes | Node/Chromium bundled | electron-builder updater | Larger footprint and attack surface; still needs Python for the runtime | Possible in principle, not used |
| PWA / service worker | No | Bundled static frontend | Browser-managed | Best for web deployment only | Not applicable to current loopback runtime design |

## Recommendation

1. Keep the portable Linux bundle as the current release artifact.
2. Do not start Tauri or Electron work until the Python runtime
   distribution question is answered:
   - bundle the runtime with PyInstaller/Nuitka as a sidecar, or
   - require a system Python 3.11+ on the target OS.
3. If native wrappers are desired, evaluate Tauri 2 first: it has the
   smallest footprint and first-class Linux/macOS/Windows webview support.
   The likely design is a Tauri shell whose window loads the runtime-hosted
   SPA at `http://127.0.0.1:<runtime-port>`, with a sidecar that starts the
   existing FastAPI runtime. That design keeps the existing CSP, loopback
   boundary, token storage, and approval behavior unchanged.
4. Electron remains a fallback but produces larger installers and a larger
   attack surface.
5. Native installers remain **not implemented** and are listed in
   `GET /api/v1/capabilities` under `not_implemented`.

## Evidence status

- Portable Linux bundle: implemented and CI-smoke-tested.
- Tauri/Electron installers: not implemented; no native wrapper build has
  run.
- Two physical devices still unverified; native desktop window integration
  is not claimed.
