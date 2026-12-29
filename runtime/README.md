# NEXUS IDE Local Runtime

The runtime is the local application boundary between the browser workspace and the project, provider, orchestration, and agent modules.

## Current implementation

- FastAPI application with 22 routers / 115 API paths under `/api/v1` (including `/api/v1/auth/*` accounts, sessions, and user management).
- Loopback-only default server binding (non-loopback hosts are refused by the CLI).
- Host-header validation and restricted CORS for the local Vite development origin.
- SQLite persistence with ordered migrations 001–008 and FTS5 project memory.
- Projects and workspace files: bounded listing, UTF-8 preview, SHA-256 guarded writes, approval-gated delete/rename.
- AI provider connections (nine specs), deterministic local-first model router, paid opt-in gating, usage accounting and budgets.
- Persistent SSE chats, ten specialist agent roles, autonomous multi-agent runs with reviewable proposals (nothing is auto-written), single-use payload-bound approvals.
- Memory and code index, reusable workflows, approval-gated terminal execution (one-shot commands and interactive PTY sessions with SSE-streamed output), local backups with verification and restore, MCP servers (stdio and HTTP transports), GitHub read-only connections, Security Center (audit, diagnostics, global emergency stop), tool permission broker, and a local plugin marketplace (catalog manifests, approval-gated install, scoped tool permission grants).
- Local accounts and bearer sessions (`admin`/`editor`/`viewer`) with per-owner resource isolation for projects/workspace, chats/messages/streams, memory, workflows/schedules/runs, proposals, approvals, terminal runs/sessions, orchestrator/agent runs, and usage summaries/budgets; admin-only users/GitHub/MCP/backups/security endpoints and global configuration mutations; provider key hints and GitHub connection metadata redacted for non-admin sessions.
- `nexus-runtime` CLI: `init`, `start`, `status`, `stop`, `doctor`, `update`, `uninstall`.
- Honest capability matrix at `GET /api/v1/capabilities`.
- **Feature branch only (`feature/capability-completion`):** bounded autonomous agent tool-calling for workspace list/read/search and project-memory search; maximum four calls per agent run, per-role permission checks, project-owner checks, redacted/bounded results, audit events, and global emergency-stop enforcement. Writes remain proposals; terminal and MCP calls are not exposed to the agent loop.

**Encryption at rest:** the SQLite database is not encrypted; full-disk encryption (OS-level, e.g. LUKS) is not implemented on this host. Local backups can optionally be encrypted with an AES-256-GCM passphrase (min 10 characters) via the backup settings/create/verify/restore endpoints; secrets are excluded unless `include_secrets=true` on an encrypted backup. The credential vault stores API keys encrypted with a locally generated key (AES-256-GCM); keys are never returned by the API.

**Honest limits:** terminal sandbox execution (one-shot commands and interactive sessions) requires bubblewrap and is reported as `BLOCKED ON THIS HOST` where it is missing (no host fallback by design). Interactive sessions need a single-use `terminal_interactive` approval, cap input at 4000 characters and output at 200 KB, close after 10 minutes idle (3600 seconds absolute), and stream over SSE. On a supported Linux host, install the sandbox with the system package manager (Debian/Ubuntu: `sudo apt install bubblewrap`; Fedora: `sudo dnf install bubblewrap`); the kernel/user-namespace support it needs is a host requirement. Real bubblewrap one-shot execution is verified in Linux CI (earlier baseline CI run 52107020206: project-scoped writes, hidden host paths, read-only system dirs, cleared environment, denied network, PID-namespace isolation, timeout termination), and the real interactive PTY path is verified by 2 real bubblewrap integration tests in the same run (TTY input/output, project-scoped write, hidden host paths, cleared host environment, PID namespace, natural exit + SSE closed event, explicit close); outside the sandbox-enabled Linux CI the session state machine is covered with a fake shell. Real PTY tests caught and fixed a Python 3.12 write bug (`_UnixReadPipeTransport.fileno()` no longer exists; writes now use the retained PTY master fd). Live third-party provider and remote MCP calls are unverified (no Ollama/LM Studio/remote MCP service on this host); GitHub read-only calls were live-verified 11/11 against api.github.com (profile, repository listing, connection test, masked overview, no token echo/log leak) while GitHub writes remain mock-tested only. Unit tests use mocked transports, while live loopback integration tests additionally drive the real OpenAI-compatible adapter over a real 127.0.0.1 HTTP stub (discovery, connection test, non-streaming and SSE streaming chat, retries and model fallback, unreachable-server reporting), spawn the shipped `plugins/hello-mcp/server.py` as a real MCP stdio subprocess, and talk to a real loopback MCP HTTP JSON-RPC stub. A static sandboxed browser preview of workspace HTML/SVG files is implemented (script-free iframe with a strict Content-Security-Policy); a full JavaScript/dev-server preview, TLS tunnels, cloud deploys, native desktop installers/Tauri wrappers, and an untrusted extension runtime are not implemented (a portable Linux source+bundle with CI smoke test is available — see `docs/PORTABLE-BUNDLE.md`; a local plugin marketplace is implemented: it scans a local manifest directory, installs only with a single-use plugin_install approval, registers MCP declarations as disabled servers that still require mcp_connect/mcp_tool_call approvals, and scopes tool permission grants per plugin). See plugins/README.md. Remote access and local user accounts (admin/editor/viewer sessions, role enforcement, per-owner resource isolation for projects/workspace, chats/messages/streams, memory, workflows/schedules/runs, proposals, approvals, terminal runs/sessions, orchestrator/agent runs, and usage/budgets; admin-only users/GitHub/MCP/backups/security and global configuration mutations; provider key-hint and GitHub metadata redaction) are implemented and covered by tests, including the 8-test `tests/test_resource_ownership.py` suite (also covering migration 008 backfill and non-admin UI compatibility), `scripts/verify-lan.py` (79/79 checks over a LAN-IP socket on this host and 79/79 in Linux CI run 52107020206; earlier manual boundary run 22/22), and reverse-proxy loopback-bypass hardening; two physical devices remain unverified (see `docs/REMOTE-ACCESS.md`). Browser end-to-end tests (Playwright, 26 tests: shell, accounts/RBAC, route sweep, workspace authoring+preview flow, mobile drawer) are committed under `frontend/e2e` with `frontend/playwright.config.ts` and pass in the GitHub Actions `e2e` job on `ubuntu-latest` (run 52107020206); Playwright refuses to run on this Termux/Android host (`Unsupported platform: android`).

## Requirements

- Python 3.11 or newer
- pip

## Setup

From the repository root:

```bash
cd runtime
python -m venv .venv
```

Activate the environment:

Linux / macOS / Termux:

```bash
source .venv/bin/activate
```

Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

Install the runtime and development dependencies:

```bash
python -m pip install -e ".[dev]"
```

## Run

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8765
```

Or use the CLI (equivalent lifecycle):

```bash
nexus-runtime init
nexus-runtime start
nexus-runtime status
nexus-runtime doctor
nexus-runtime stop
```

By default, the SQLite database is stored at `~/.nexus-ide/nexus.sqlite3` and project workspaces are created under `~/.nexus-ide/workspaces`. Override these locations with `NEXUS_DATA_DIR` and `NEXUS_WORKSPACE_ROOT` before starting the runtime.

The API is bound to loopback by default. Do not expose it to a LAN or the public internet unless you deliberately opt in.

### Remote access (opt-in, token-guarded)

Remote exposure is disabled unless you explicitly enable it. To bind outside loopback:

```bash
export NEXUS_REMOTE_ACCESS=1
export NEXUS_ACCESS_TOKEN="$(openssl rand -hex 24)"   # min 16 characters, admin
export NEXUS_READ_TOKEN="$(openssl rand -hex 24)"     # optional, read-only
export NEXUS_HOST=0.0.0.0
nexus-runtime start
```

- Startup validation fails fast if remote access is enabled without a strong `NEXUS_ACCESS_TOKEN` (the CLI `--host` flag enforces the same rule).
- Non-loopback peers get `401` unless they present `Authorization: Bearer <NEXUS_ACCESS_TOKEN>` (or `X-Nexus-Token`). `NEXUS_READ_TOKEN` is accepted for `GET`/`HEAD` only; mutations return `403`. Direct loopback peers stay token-free so the local UI keeps working, and CORS preflights are exempt. Tokens are compared in constant time and never logged or returned by the API.
- Loopback requests that carry proxy forwarding headers (`Forwarded`, `X-Forwarded-For`, `X-Forwarded-Host`, `X-Forwarded-Proto`, `X-Real-IP`) are never auto-trusted: with remote mode enabled they must authenticate like remote peers, and with remote mode disabled they fail closed with `401`. Set `NEXUS_DISABLE_LOOPBACK_BYPASS=1` to require bearer auth even for direct loopback requests (recommended behind a same-host reverse proxy; the local browser then also needs the token saved).
- The frontend stores the token in browser localStorage (Settings → Remote access) and attaches it to every request; point the frontend at a remote runtime with `VITE_NEXUS_RUNTIME_ORIGIN`. Static previews are fetched with the token and rendered in a script-free blob sandbox, so previews work remotely.
- Reusable verification: export the same `NEXUS_ACCESS_TOKEN` / `NEXUS_READ_TOKEN` and run `python3 scripts/verify-lan.py --base-url http://<LAN_IP>:8765 --cleanup-users` from a second device (stdlib only; run against disposable data/workspace dirs). It passes 79 remote boundary, RBAC, admin-gate, redaction, ownership, usage/budget, CORS, and session checks; see `docs/REMOTE-ACCESS.md` for all options and the two-device checklist.
- **No TLS is terminated by the runtime.** Put it behind a firewall, VPN, or HTTPS reverse proxy; do not port-forward the raw HTTP port. A live LAN-IP socket verification on a single host passed 22/22 manual boundary checks and 79/79 checks via `scripts/verify-lan.py` (same 79/79 in Linux CI run 52107020206); a test across two physical devices has not been performed. See `docs/REMOTE-ACCESS.md`.
- Local user accounts (admin / editor / viewer) can be layered on top: sign in with `POST /api/v1/auth/login` to get a session token, then send it as a bearer token. Sessions are opaque, stored hashed, expire after `NEXUS_SESSION_TTL_HOURS` (default 12), and map to role rules; non-admin sessions only see projects they own. Anyone holding the admin token still has full control of the runtime and its data.

## Hosting the built frontend (single-port mode)

If `frontend/dist/index.html` exists (build with `cd frontend && npm run build`), the
runtime serves the whole website at `/` with SPA fallback for client-side routes,
immutable caching for `/assets/*`, `no-cache` for the HTML shell, and a strict
same-origin CSP. Override the bundle location with `NEXUS_FRONTEND_DIST`. Missing
assets and dotfiles return JSON `404` (never the HTML shell); `/api/*`, `/docs`, and
`/openapi.json` are never shadowed. In remote-access mode, static `GET`/`HEAD`
requests stay reachable without a bearer header (top-level navigation cannot send
one), while every API request still requires a valid token.

## API

Grouped route prefixes (see `/docs` for the interactive OpenAPI reference):

- `/api/v1/health`, `/api/v1/runtime/status`, `/api/v1/capabilities`
- `/api/v1/projects`, `/api/v1/projects/{project_id}/files` (workspace files)
- `/api/v1/providers`, `/api/v1/router`, `/api/v1/usage`, `/api/v1/chats`
- `/api/v1/agents`, `/api/v1/runs` + tasks, `/api/v1/proposals`, `/api/v1/approvals`
- `/api/v1/memory`, `/api/v1/workflows` + workflow runs, `/api/v1/terminal` (one-shot execute + interactive sessions `/terminal/sessions` with SSE `/stream` and `/input`)
- `/api/v1/backups`, `/api/v1/mcp`, `/api/v1/marketplace`, `/api/v1/connections`, `/api/v1/tools`
- `/api/v1/security`

## Tests

```bash
pytest
```

The `main` branch suite previously contained 196 tests (188 pass + 8 real-bubblewrap tests skip on hosts without user namespaces; all 196 passed in the earlier Linux CI baseline with `NEXUS_REQUIRE_BWRAP_TESTS=1`, run 52107020206) covering health/capabilities, workspace (hash-guarded writes, content and path search, directory creation, approval-gated delete/rename, sandboxed static preview with traversal/extension guards), remote access (startup token validation, simulated remote-peer 401/403 enforcement, direct loopback exemption, forwarded-header loopback guard with remote mode on/off, `NEXUS_DISABLE_LOOPBACK_BYPASS`, IPv4-mapped loopback peers, CLI host gating), providers/router/budgets, chats, runs and proposals, autonomous orchestration (dependency-aware parallel waves, bounded retries of transient provider failures, non-retryable fast-fail), approvals, memory, workflows, terminal (approval ordering, real bubblewrap one-shot execution — project-scoped writes, host-path hiding, env clearing, network/PID isolation, timeout — and interactive session lifecycle: sandbox/approval gates, blocked-host refusal, PTY input/close, SSE output streaming, session limits, global stop, plus 2 real bwrap PTY integration tests covering TTY execution, isolation, natural exit + SSE closed event, and explicit close), marketplace (catalog scanning, invalid manifest reporting, approval-gated install with payload-bound plugin_install approval, enable/disable/uninstall, scoped per-subject tool permission grants, disabled MCP registration), backups, MCP (stdio and HTTP), connections (GitHub reads live-verified against api.github.com; writes mocked), security (including rate limiting, security headers, SSRF guard for IPv4-mapped IPv6 and private-resolution hostnames plus request-time DNS-pinned transport (original Host/SNI preserved, validated-IP-only connections, TLS hostname verification), truthful capability/control states), database integrity and schema version checks, tools, startup crash recovery, local accounts/bearer sessions/RBAC with per-owner resource isolation (projects/workspace, chats/messages/streams, memory, workflows/schedules/runs, proposals, approvals, terminal runs/sessions, orchestrator/agent runs, usage summaries/budget lists, admin-only integration/configuration surfaces, redacted provider/GitHub metadata, and migration 008 backfill), single-port SPA hosting, live loopback integration (real 127.0.0.1 HTTP stub for the OpenAI-compatible adapter including streaming, fallback, and unreachable-server reporting; the shipped `plugins/hello-mcp/server.py` as a real MCP stdio subprocess; and a real loopback MCP HTTP JSON-RPC stub), and the CLI. Tests must be run in the target environment before any build or runtime claim is made.
