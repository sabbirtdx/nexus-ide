# NEXUS IDE — Final Status & Live-Testing Instructions

Evidence recorded on the active branch `local-foundation` (2026-12-25–26). Every claim below is backed by reproducible tests or an explicit "not tested" note.

## Evidence summary (this host: Android/Termux, Python 3.14, Node 24)

| Suite | Result | Command |
|---|---|---|
| Backend pytest | **160 passed / 29 test modules** | `cd runtime && .venv/bin/python -m pytest -q` |
| Frontend Vitest | **73 passed / 10 test files** | `cd frontend && node node_modules/vitest/vitest.mjs run` |
| TypeScript | clean | `cd frontend && node node_modules/typescript/bin/tsc -b` |
| Production build | clean | `cd frontend && node node_modules/vite/bin/vite.js build` (2283 modules) |
| Browser E2E (Playwright) | **4/4 passed in GitHub Actions run 52069945154** | CI `e2e` job (ubuntu-latest, Chromium, report/screenshots/traces uploaded as `playwright-artifacts`); not runnable on this host (`Unsupported platform: android`) |

Route smoke tests render the top-level routes against a mocked API (jsdom); they are unit-level, not real-browser tests.

## Implemented (verified by tests, see the milestone commits)

1. **Browser preview (static, sandboxed):** `GET /api/v1/projects/{id}/files/preview/{path}`; script-free iframe with strict CSP; text/image suffix maps; size/UTF-8 guards.
2. **Remote access (opt-in, token-guarded):** non-loopback binding requires `NEXUS_REMOTE_ACCESS=1` + `NEXUS_ACCESS_TOKEN` (min 16 chars); optional `NEXUS_READ_TOKEN` (GET/HEAD only); loopback peers exempt; constant-time token compare; frontend attaches the token to JSON and SSE requests.
3. **Interactive terminal:** one-shot sandboxed commands (approval-gated) plus approval-gated interactive PTY sessions (`terminal_interactive` kind; SSE `output`/`closed` events with 15 s pings; input ≤ 4000 chars, output ≤ 200 KB, idle 600 s, absolute 3600 s, max 4 sessions; shutdown cleanup).
4. **Plugin marketplace (local catalog):** `GET /api/v1/marketplace` scans `plugin.json` manifests (default `<repo>/plugins`, override `NEXUS_PLUGIN_DIR`); install consumes a single-use `plugin_install` approval (payload `{plugin_id, version}`); installs register MCP declarations as **disabled** servers (connect/tool calls keep `mcp_connect`/`mcp_tool_call` approvals); declared tool permissions are requests that must be granted per subject (agent role or project) via the tool permission broker with `scope: {plugin: id}`; enable/disable/uninstall; invalid manifests are reported under `issues` and cannot be installed.
5. Editor (tabs, syntax highlight, find/replace, line numbers), chat SSE streaming, agent roles, orchestrator waves/retries, proposals with approval-gated apply, approvals lifecycle, memory/code index, workflows, backups (incl. optional AES-256-GCM), MCP (stdio + HTTP, SSRF-guarded), GitHub (reads + approval-gated writes), tools permission broker, security center (audit redaction, diagnostics, global emergency stop), rate limiting + security headers, DB integrity (migrations 001–007), startup crash recovery, local user accounts/bearer sessions/RBAC/project ownership isolation, single-port SPA hosting from the runtime, and live loopback integration tests (real loopback HTTP stubs and a real MCP stdio subprocess).

## Honest limits on this host

- **Terminal sandbox (bubblewrap) is `BLOCKED ON THIS HOST`.** The kernel rejects user namespaces (`CLONE_NEWUSER` EINVAL) and no `bwrap` is installed, so one-shot sandbox execution and interactive sessions report `BLOCKED ON THIS HOST`. They are implemented and covered by automated tests against a fake sandboxed shell (see `runtime/tests/test_terminal_interactive.py`, `runtime/tests/test_workspace_preview.py` pattern). On a supported Linux host: `sudo apt install bubblewrap` (Debian/Ubuntu) or `sudo dnf install bubblewrap` (Fedora); the capability matrix then flips to `IMPLEMENTED BUT UNVERIFIED` (real PTY path still needs manual verification there).
- **Playwright browser tests pass in Linux CI but cannot run on this host.** `frontend/e2e/shell.spec.ts` and `frontend/e2e/accounts.spec.ts` (4 tests) plus `frontend/playwright.config.ts` (auto-starts the runtime on 127.0.0.1:8799 with a fresh temporary data/workspace dir, serving the built `frontend/dist` through single-port hosting) passed 4/4 in GitHub Actions run 52069945154 (job `Browser E2E (Playwright Chromium)`, ubuntu-latest, 43 s; HTML report + traces uploaded as `playwright-artifacts`). This Termux/Android host still cannot run them: Playwright aborts with `Unsupported platform: android`. jsdom route smoke tests remain the local frontend coverage. Two genuine bugs were found and fixed through this CI run: the runtime-hosted production build hardcoded `http://127.0.0.1:8765` (now same-origin `/api/v1`, with bearer headers on project/health fetches), and `MarketplacePage` crashed on a malformed catalog payload.
- **Live third-party calls are unverified.** Provider adapters (Ollama, OpenAI-compatible, Anthropic, Gemini), GitHub API, and real remote MCP servers have no live third-party test evidence. Unit tests use mocked transports; `runtime/tests/test_live_loopback_integration.py` (5 tests) additionally exercises real sockets and a real subprocess on loopback: the OpenAI-compatible adapter against a real 127.0.0.1 HTTP stub (models, connection test, non-streaming + SSE streaming chat, retry/model fallback, unreachable-server reporting), the shipped `plugins/hello-mcp/server.py` as a real MCP stdio subprocess, and an MCP HTTP JSON-RPC stub.
- **Remote access and local accounts/RBAC are opt-in and tested with simulated remote peers; unverified across two real devices.** Sessions, role gates, and project ownership isolation are covered in `runtime/tests/test_accounts_rbac.py`; use across two real devices remains unverified.
- **Not implemented (also listed in `GET /api/v1/capabilities` → `not_implemented`):** TLS tunnels/relays, full-disk encryption, automatic (unapproved) commit/push, auto-deploy to any cloud, full JavaScript/dev-server browser preview sandbox, desktop packaging/installers, untrusted extension runtime, computer use.

## Desktop packaging — evaluation

- The product is a loopback FastAPI runtime that serves the built Vite frontend (`runtime` + `frontend/`); there is no desktop wrapper.
- Tauri is the leading candidate for a native wrapper, but it requires a Linux desktop host with webkit2gtk/gtk and is not feasible on this Termux/Android host. **Not implemented** on this host; design constraints would be: runtime must stay loopback-first (or behind the existing token-gated remote access), the frontend bundle served from the runtime, and the `nexus-runtime` CLI remaining the lifecycle entry point.
- Linux desktop targets (Debian/Ubuntu/Fedora) could later host a `.deb`/AppImage; not yet attempted.

## Full-disk encryption — design status

- OS-level disk encryption (LUKS on Linux, FileVault on macOS, BitLocker on Windows) at rest is **not implemented** on this host.
- Existing at-rest encryption that is implemented: optional AES-256-GCM passphrase for local backups (min 10 characters), and an AES-256-GCM credential vault (key never returned by the API).

## Live-testing instructions

### 1. Unit suites (already green)

```bash
cd runtime && .venv/bin/python -m pytest -q          # 160 passed
cd frontend && node node_modules/vitest/vitest.mjs run   # 73 passed
cd frontend && node node_modules/typescript/bin/tsc -b
cd frontend && node node_modules/vite/bin/vite.js build
```

### 2. Start the runtime

```bash
cd runtime
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765
# or: .venv/bin/nexus-runtime init && .venv/bin/nexus-runtime start
```

Data: `~/.nexus-ide/nexus.sqlite3`; workspaces under `~/.nexus-ide/workspaces` (override with `NEXUS_DATA_DIR` / `NEXUS_WORKSPACE_ROOT`).

### 3. Point the frontend at the runtime

```bash
cd frontend
VITE_NEXUS_RUNTIME_ORIGIN=http://127.0.0.1:8765 node node_modules/vite/bin/vite.js build
node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5173
```

### 4. Live third-party provider (Ollama / LM Studio / OpenAI-compatible)

Providers are configured through the runtime API (`/api/v1/providers/*`), not env vars: create an `openai_compatible` or Ollama provider with a real base URL and model, then start a chat. Verify with `GET /api/v1/models` or a chat message. Requires a running service (e.g. `ollama serve`) and network access to it.

### 5. Live GitHub

Set a personal access token in the credential vault (Security Center → credentials), then use GitHub connection read features and approval-gated writes (create branch, commit file, open PR). Requires a real token and network access.

### 6. Live MCP server

Add an MCP stdio server via `POST /api/v1/mcp/servers` (command + args, e.g. a real MCP server script), then approve `mcp_connect` from the UI (Tools & MCP). Tool calls still require `mcp_tool_call` approvals.

### 7. Terminal sandbox on a supported Linux host

Install bubblewrap, restart the runtime, and check `GET /api/v1/capabilities` — the terminal capabilities should move from `BLOCKED ON THIS HOST` to `IMPLEMENTED BUT UNVERIFIED`. Then exercise a command and an interactive session manually.

### 8. Plugin marketplace on any host

The default catalog is `<repo>/plugins` (contains `hello-mcp` and `code-reviewer`). Override with `NEXUS_PLUGIN_DIR`. Install via the UI (Marketplace page) or API: `POST /api/v1/marketplace/plugins/{id}/install` with `{"approval_id": "..."}`; create the approval via `POST /api/v1/approvals` with kind `plugin_install`, subject `plugin_id`, payload `{"plugin_id": ..., "version": ...}`.

### 9. Remote access (two real devices)

```bash
NEXUS_REMOTE_ACCESS=1
NEXUS_ACCESS_TOKEN=$(openssl rand -hex 24)
NEXUS_READ_TOKEN=$(openssl rand -hex 24)
NEXUS_HOST=0.0.0.0
```

Set `NEXUS_REMOTE_ACCESS=1`, `NEXUS_ACCESS_TOKEN=$(openssl rand -hex 24)`, `NEXUS_READ_TOKEN=$(openssl rand -hex 24)` (optional), `NEXUS_HOST=0.0.0.0`, then start; a peer sends `Authorization: Bearer <admin token>`.

### 10. Playwright E2E (Linux desktop or CI runner with Chromium)

The repository ships 4 Playwright specs in `frontend/e2e` and `frontend/playwright.config.ts`. The config starts the real runtime on 127.0.0.1:8799 with a fresh temporary `NEXUS_DATA_DIR` / `NEXUS_WORKSPACE_ROOT` and serves the built `frontend/dist` through the runtime's single-port hosting. On a supported Linux host:

```bash
(cd runtime && python3 -m pip install -e ".[dev]")
cd frontend
npm install
npx playwright install chromium
npm run build
npm run test:e2e
```

`.github/workflows/ci.yml` runs this in the `e2e` job on `ubuntu-latest` and uploads `playwright-report/` + `test-results/` as `playwright-artifacts`. **Verified passing in GitHub Actions run 52069945154 (4/4 tests).** Not runnable on this Termux/Android host (`Unsupported platform: android`).
