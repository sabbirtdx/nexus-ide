# NEXUS IDE — Final Status & Live-Testing Instructions

Evidence recorded on the active branch `local-foundation` (2026-12-25–27). Every claim below is backed by reproducible tests or an explicit "not tested" note. The release-gate classification matrix is in `docs/RC-READINESS.md`.

## Evidence summary (this host: Android/Termux, Python 3.14, Node 24)

| Suite | Result | Command |
|---|---|---|
| Backend pytest | **188 passed + 8 skipped / 33 test modules** on this host; **196 passed** in Linux CI with real bubblewrap (run 52107020206) | `cd runtime && .venv/bin/python -m pytest -q` (CI sets `NEXUS_REQUIRE_BWRAP_TESTS=1`) |
| Frontend Vitest | **74 passed / 10 test files** | `cd frontend && node node_modules/vitest/vitest.mjs run` |
| TypeScript | clean | `cd frontend && node node_modules/typescript/bin/tsc -b` |
| Production build | clean | `cd frontend && node node_modules/vite/bin/vite.js build` (2283 modules) |
| Browser E2E (Playwright) | **26/26 passed in GitHub Actions run 52107020206** | CI `e2e` job (ubuntu-latest, Chromium, report/screenshots/traces uploaded as `playwright-artifacts`); not runnable on this host (`Unsupported platform: android`) |
| Real bubblewrap sandbox (Linux CI) | **8/8 bwrap tests passed inside the 196-test run in GitHub Actions run 52107020206** (requirement gate, status, scoped writes/host-path hiding, env clearing, network + PID isolation, 1 s timeout, plus **2 real interactive PTY tests**: TTY input/output + project-scoped write/host isolation, natural exit + SSE close event) | CI `runtime` job (`Prepare bubblewrap sandbox` + `NEXUS_REQUIRE_BWRAP_TESTS=1`) |
| Live LAN-IP remote verification (single host) | **79/79 checks passed** via `scripts/verify-lan.py` over `http://192.0.0.4:8788` on 2026-12-27 (tokens, roles/sessions, admin-only gates, redaction, owner-scoped projects/workspace/memory/chats/workflows/approvals/usage/budgets, CORS, SPA CSP, security headers); same script **79/79 in Linux CI run 52107020206**; earlier manual boundary run 22/22 — two physical devices still unverified | disposable remote-mode runtime + `scripts/verify-lan.py` (also run in CI `e2e` job) |
| Live GitHub read-only verification | **11/11 checks passed** against api.github.com (connect/profile, 5-repo listing, connection test, masked overview; token never echoed or logged) — writes remain mock-tested | temporary loopback runtime with `gh auth token` supplied via env only |
| Dependency / security audit | `npm audit` (prod + full) **0 vulnerabilities**; `pip-audit --local` **no known vulnerabilities**; tracked-secret scan clean | `docs/SECURITY-AUDIT.md` |

Route smoke tests render the top-level routes against a mocked API (jsdom); they are unit-level, not real-browser tests.

## Implemented (verified by tests, see the milestone commits)

1. **Browser preview (static, sandboxed):** `GET /api/v1/projects/{project_id}/files/preview/{file_path}`; text/image suffix maps; size/UTF-8 guards. The code workspace fetches previews with the runtime bearer token and renders HTML in a script-free blob iframe (`sandbox=""` + injected CSP) and SVG as a script-free blob image, so previews work for remote/token-only users; the API endpoint keeps its own strict CSP.
2. **Remote access (opt-in, token-guarded):** non-loopback binding requires `NEXUS_REMOTE_ACCESS=1` + `NEXUS_ACCESS_TOKEN` (min 16 chars); optional `NEXUS_READ_TOKEN` (GET/HEAD only); direct loopback peers exempt; loopback requests carrying proxy forwarding headers are never auto-trusted (treated as remote when enabled, `401` fail-closed when not), and `NEXUS_DISABLE_LOOPBACK_BYPASS=1` forces bearer auth on all loopback requests; IPv4-mapped loopback peers recognized; constant-time token compare; frontend attaches the token to JSON, SSE, health, projects, and preview requests. See `docs/REMOTE-ACCESS.md`.
3. **Interactive terminal:** one-shot sandboxed commands (approval-gated) plus approval-gated interactive PTY sessions (`terminal_interactive` kind; SSE `output`/`closed` events with 15 s pings; input ≤ 4000 chars, output ≤ 200 KB, idle 600 s, absolute 3600 s, max 4 sessions; shutdown cleanup). One-shot and real interactive PTY execution are verified with real bubblewrap in Linux CI run 52107020206: the 6 one-shot sandbox tests plus 2 real PTY tests (TTY input/output, project-scoped writes, `/etc/passwd`/`/root` hidden, host environment cleared, PID namespace, natural exit + SSE `closed` event, explicit close). The sandbox also binds `/usr`, `/bin`, `/sbin`, `/lib*` read-only plus `/etc/ld.so.cache` so dynamically linked tools run inside.
4. **Plugin marketplace (local catalog):** `GET /api/v1/marketplace` scans `plugin.json` manifests (default `<repo>/plugins`, override `NEXUS_PLUGIN_DIR`); install consumes a single-use `plugin_install` approval (payload `{plugin_id, version}`); installs register MCP declarations as **disabled** servers (connect/tool calls keep `mcp_connect`/`mcp_tool_call` approvals); declared tool permissions are requests that must be granted per subject (agent role or project) via the tool permission broker with `scope: {plugin: id}`; enable/disable/uninstall; invalid manifests are reported under `issues` and cannot be installed.
5. Editor (tabs, syntax highlight, find/replace, line numbers), chat SSE streaming, agent roles, orchestrator waves/retries, proposals with approval-gated apply, approvals lifecycle, memory/code index, workflows, backups (incl. optional AES-256-GCM), MCP (stdio + HTTP, SSRF-guarded), GitHub (reads + approval-gated writes), tools permission broker, security center (audit redaction, diagnostics, global emergency stop), rate limiting + security headers, DB integrity (migrations 001–008), startup crash recovery, local user accounts/bearer sessions/RBAC, single-port SPA hosting from the runtime, and live loopback integration tests (real loopback HTTP stubs and a real MCP stdio subprocess).
6. **DNS-pinned outbound HTTP:** `PinnedNetworkTransport` in `runtime/app/providers/http.py` is the default transport for provider, MCP, and GitHub clients. It resolves the hostname at request time, validates every returned address with the SSRF policy, connects only to validated IP literals (with fallback across validated addresses), and preserves the original hostname for the `Host` header and TLS SNI/certificate verification, closing the DNS rebinding window. Covered by 11 tests in `runtime/tests/test_dns_pinning.py`, including a real TLS handshake against a loopback HTTPS server with hostname verification and a certificate-for-another-host rejection.
7. **Per-owner resource isolation (multi-user):** request principals propagate via a `ContextVar` (`runtime/app/auth/principal.py`), and migration `008_ownership.sql` adds indexed `owner_id` columns to chats, workflows, and approvals while backfilling linked rows from projects, proposals, workflow runs, and task runs. Projects and workspace routes, chats/messages/streams, memory, workflow definitions/schedules/runs, approvals, proposals, terminal runs/sessions (internal watchdog/shutdown cleanup bypasses scope only internally), orchestrator/agent runs, and usage summaries/budget lists are owner-scoped; foreign IDs return 404/not-found. Admin-only middleware covers users, GitHub, MCP, backups, and security for every method, and mutations for providers, marketplace, router settings, tool permissions, and usage budgets; non-admin provider key hints and GitHub connection metadata are redacted (`managed_by_admin: true`, no requirements/write actions). Covered by 8 tests in `runtime/tests/test_resource_ownership.py`: cross-user isolation for projects/workspace/memory, chats/messages/streams, workflow definitions/runs, approvals/proposals, terminal/orchestrator records; admin-only surfaces and redaction; usage/budget scoping and global configuration gates; and raw-SQL migration/backfill verification.

## Honest limits on this host

- **Terminal sandbox (bubblewrap) is `BLOCKED ON THIS HOST` on Termux/Android, but one-shot and interactive PTY sandboxed execution are verified with real bubblewrap in Linux CI.** The kernel here rejects user namespaces (`CLONE_NEWUSER` EINVAL) and no `bwrap` is installed, so one-shot and interactive terminal features report `BLOCKED ON THIS HOST` and never fall back to a host shell. In GitHub Actions run 52107020206 (ubuntu-latest, `/usr/bin/bwrap`, `NEXUS_REQUIRE_BWRAP_TESTS=1`), all 8 sandbox tests passed: the 6 one-shot tests (probe/status availability, project-scoped writes with `/etc/passwd` and `/root` hidden and `/usr` read-only, cleared host environment with `HOME` at the project root, denied network (`ENETUNREACH`) plus PID-namespace isolation (host pytest PID invisible), and 1 s timeout termination) plus 2 real interactive PTY tests (a real PTY shell confirmed by `test -t 0`, bounded input/output, project-scoped file write, `/etc/passwd` and `/root` hidden, host secret cleared, `TERM=dumb`, PID namespace, natural `exit` with SSE `closed` event, and explicit close killing the session). The new PTY tests caught and fixed a Python 3.12 bug: `_UnixReadPipeTransport` has no `fileno()`, so interactive input failed until the write path used the retained PTY master fd. A silent skip fails CI via the requirement gate. On Termux, interactive session state-machine tests use a fake sandbox shell; the real bwrap PTY path is verified in Linux CI (manual run optional on a Linux host with `sudo apt install bubblewrap`).
- **Playwright browser tests pass in Linux CI but cannot run on this host.** `frontend/e2e/` (`shell.spec.ts`, `accounts.spec.ts`, `routes.spec.ts`, `workspace-flow.spec.ts`, `mobile.spec.ts` — 26 tests) plus `frontend/playwright.config.ts` (auto-starts the runtime on 127.0.0.1:8799 against a fresh temporary data/workspace dir, serving the built `frontend/dist` through single-port hosting) passed 26/26 in GitHub Actions run 52107020206 (job `Browser E2E (Playwright Chromium)`, ubuntu-latest; HTML report + traces uploaded as `playwright-artifacts`). Coverage includes every top-level route heading with no page errors, a real project creation → `/workspace?project=...` → New file → edit → Save → Preview workflow (asserting the preview iframe uses `sandbox=""` and a blob URL and renders the saved HTML), mobile drawer navigation at 390×844, plus the shell/theme and accounts/RBAC flows. This Termux/Android host still cannot run them: Playwright aborts with `Unsupported platform: android`. jsdom tests remain the local frontend coverage. Earlier runs found and fixed the runtime-hosted production build hardcoding `http://127.0.0.1:8765` (now same-origin `/api/v1`) and `MarketplacePage` crashing on a malformed catalog payload.
- **GitHub read-only is live-verified; other third-party calls are unverified on this host.** GitHub passed 11/11 live checks against api.github.com using a real token supplied only via environment: connect/profile (`sabbirtdx`), repository listing, connection test, and masked overview, with the token absent from all responses and server logs. GitHub write actions (branch/commit/PR) remain mock-tested only. Live model providers (Ollama, LM Studio, OpenAI-compatible, Anthropic, Gemini) and real remote MCP servers have no live third-party evidence here — this host has no `ollama`, `lmstudio`, `lms`, `docker`, or `mcp` binary and no provider keys/MCP endpoints were configured. Unit tests use mocked transports; `runtime/tests/test_live_loopback_integration.py` (5 tests) exercises real sockets and a real subprocess on loopback: the OpenAI-compatible adapter against a real 127.0.0.1 HTTP stub (models, connection test, non-streaming + SSE streaming chat, retry/model fallback, unreachable-server reporting), the shipped `plugins/hello-mcp/server.py` as a real MCP stdio subprocess, and an MCP HTTP JSON-RPC stub.
- **Remote access and local accounts/RBAC are opt-in; verified over a real LAN-IP socket on this host, not yet across two physical devices.** On 2026-12-27 a runtime bound to `0.0.0.0:8788` with remote mode and admin/read tokens was tested over `http://192.0.0.4:8788`: the manual boundary run passed 22/22 checks (SPA/CSP without token, `401` without token, admin/read tokens, read-only `POST` `403`, account creation, editor login + `/me` + project creation with admin-only mutations `403`, viewer `403` and foreign project `404`, session revocation `401`, CORS reject/allow, and loopback forwarded-header guard). The reusable `scripts/verify-lan.py` then passed **79/79** checks over a LAN-IP socket on this host and **79/79 in Linux CI run 52107020206** (the CI `e2e` job starts a remote-mode runtime on port 8798 and runs the script against the runner's LAN address with the built SPA): tokens/roles/sessions, read-only limits, admin-only gates for users/MCP/backups/security/GitHub/router/marketplace/usage budgets/tool permissions, provider/GitHub metadata redaction, owner-scoped project/workspace/memory/chat/workflow/approval/usage/budget isolation, foreign-resource `404`/no-op behavior, CORS, SPA CSP, security headers, and session revocation/re-login. Unit tests cover remote-mode loopback with forwarding headers, remote-disabled fail-closed behavior, `NEXUS_DISABLE_LOOPBACK_BYPASS=1`, and IPv4-mapped loopback. The resource ownership service layer behind those role gates is covered by the 8-test `runtime/tests/test_resource_ownership.py` suite. Preview loading no longer depends on iframe cookies/headers. Full guide and second-device commands: `docs/REMOTE-ACCESS.md`. Two physical devices remain unverified.
- **Not implemented (also listed in `GET /api/v1/capabilities` → `not_implemented`):** TLS tunnels/relays, full-disk encryption, automatic (unapproved) commit/push, auto-deploy to any cloud, full JavaScript/dev-server browser preview sandbox, native desktop installers/Tauri wrappers, untrusted extension runtime, computer use. A portable Linux source + prebuilt-frontend bundle is implemented and CI-smoke-tested (`docs/PORTABLE-BUNDLE.md`), and the security/reliability audit is in `docs/SECURITY-AUDIT.md`.

## Desktop packaging — status

- **Portable Linux bundle implemented and CI-smoke-tested** (`docs/PORTABLE-BUNDLE.md`): `scripts/build-portable-bundle.sh` creates `nexus-ide-portable-<sha>.tar.gz` containing the built `frontend/dist`, runtime source, plugins, `start.sh` launcher, desktop-entry template, and `SHA256SUMS`. The CI `package` job builds it and smoke-tests a clean extraction: first-run `python3 -m venv` + `pip install -e runtime`, start on `127.0.0.1:8795`, then checks `/api/v1/health`, the SPA `index.html`, the hashed JS asset, and `/api/v1/capabilities`; the archive is uploaded as the `nexus-ide-portable` artifact.
- **Not a native installer:** the target needs Python 3.11+ and first-run pip network access; no embedded interpreter or native webview is shipped. Tauri/Electron `.deb`/`.AppImage`/Windows/macOS installers are not built because this Termux/Android host cannot build Tauri toolchains (webkit2gtk/GTK). The option evaluation is recorded in `docs/DESKTOP-PACKAGING.md`; that remains an explicit follow-up for a Linux/macOS/Windows desktop build runner.

## Full-disk encryption — design status

- OS-level disk encryption (LUKS on Linux, FileVault on macOS, BitLocker on Windows) at rest is **not implemented** on this host.
- Existing at-rest encryption that is implemented: optional AES-256-GCM passphrase for local backups (min 10 characters), and an AES-256-GCM credential vault (key never returned by the API).

## Live-testing instructions

### 1. Unit suites (already green)

```bash
cd runtime && .venv/bin/python -m pytest -q          # 188 passed + 8 bwrap-skipped here (196/196 in Linux CI)
cd frontend && node node_modules/vitest/vitest.mjs run   # 74 passed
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

Providers are configured through the runtime API (`/api/v1/providers/*`), not env vars: update an `openai_compatible` or Ollama provider with a real base URL and model, discover/test it, then start a chat. Verify with `GET /api/v1/providers/{provider_id}` (configured models and last test status) or a chat message. Requires a running service (e.g. `ollama serve`) and network access to it. Step-by-step examples are in `docs/INTEGRATIONS.md`.

### 5. Live GitHub

Set a personal access token in the credential vault (Security Center → credentials), then use GitHub connection read features and approval-gated writes (create branch, commit file, open PR). Requires a real token and network access. Request examples and approval payloads are in `docs/INTEGRATIONS.md`.

### 6. Live MCP server

Add an MCP stdio server via `POST /api/v1/mcp/servers` (command + args, enabled, e.g. a real MCP server script), then approve `mcp_connect` from the UI (Tools & MCP). Tool calls still require `mcp_tool_call` approvals. Request examples are in `docs/INTEGRATIONS.md`.

### 7. Terminal sandbox on a supported Linux host

Install bubblewrap, restart the runtime, and check `GET /api/v1/capabilities` — the terminal capabilities should move from `BLOCKED ON THIS HOST` to `IMPLEMENTED AND VERIFIED` (the real one-shot and interactive PTY paths are already covered by Linux CI run 52107020206). Then exercise a command and an interactive session manually as an optional smoke check.

### 8. Plugin marketplace on any host

The default catalog is `<repo>/plugins` (contains `hello-mcp` and `code-reviewer`). Override with `NEXUS_PLUGIN_DIR`. Install via the UI (Marketplace page) or API: `POST /api/v1/marketplace/plugins/{plugin_id}/install` with `{"approval_id": "..."}`; create the approval via `POST /api/v1/approvals` with kind `plugin_install`, subject `plugin_id`, payload `{"plugin_id": ..., "version": ...}`.

### 9. Remote access (LAN / reverse proxy)

```bash
export NEXUS_REMOTE_ACCESS=1
export NEXUS_ACCESS_TOKEN="$(openssl rand -hex 24)"
export NEXUS_READ_TOKEN="$(openssl rand -hex 24)"     # optional, GET/HEAD only
export NEXUS_HOST=0.0.0.0
nexus-runtime start   # or: .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8765
```

Open `http://<LAN_IP>:8765` from the other device and paste the token in Settings → Remote access token (or create an editor/viewer account and sign in). A live LAN-IP verification on this single host passed 22/22 manual boundary checks and **79/79 checks via `scripts/verify-lan.py`** on 2026-12-27; the same script passed **79/79 in Linux CI run 52107020206**. From the second device (Python 3 standard library only, no install), copy the script and run:

```bash
export NEXUS_ACCESS_TOKEN='<same admin token as the runtime>'
export NEXUS_READ_TOKEN='<same read token as the runtime>'   # if configured
python3 scripts/verify-lan.py --base-url http://<LAN_IP>:8765 --cleanup-users
```

Run it against a disposable runtime (fresh `NEXUS_DATA_DIR` / `NEXUS_WORKSPACE_ROOT`) or expect temporary accounts and owner-scoped test resources; it exits non-zero on any failure and prints `Summary: 79 checks passed, 0 failed`. Two physical devices remain unverified. Loopback requests with forwarding headers are never auto-trusted, and `NEXUS_DISABLE_LOOPBACK_BYPASS=1` forces bearer auth even for direct loopback (recommended behind a same-host reverse proxy). No TLS is built in: use a VPN, SSH tunnel, or HTTPS proxy. Full guide: `docs/REMOTE-ACCESS.md`.

### 10. Playwright E2E (Linux desktop or CI runner with Chromium)

The repository ships 5 Playwright specs in `frontend/e2e` and `frontend/playwright.config.ts`. The config starts the real runtime on 127.0.0.1:8799 with a fresh temporary `NEXUS_DATA_DIR` / `NEXUS_WORKSPACE_ROOT` and serves the built `frontend/dist` through the runtime's single-port hosting. On a supported Linux host:

```bash
(cd runtime && python3 -m pip install -e ".[dev]")
cd frontend
npm install
npx playwright install chromium
npm run build
npm run test:e2e
```

`.github/workflows/ci.yml` runs this in the `e2e` job on `ubuntu-latest`, then runs `scripts/verify-lan.py` against a separate remote-mode runtime over the runner's LAN address (79/79 checks passed), and uploads `playwright-report/` + `test-results/` as `playwright-artifacts`. **Verified passing in GitHub Actions run 52107020206 (26/26 E2E tests + 79/79 LAN script checks).** Not runnable on this Termux/Android host (`Unsupported platform: android`).
