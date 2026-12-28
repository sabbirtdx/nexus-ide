<div align="center">

<a href="https://www.youtube.com/@nusuaiofficial">
  <img src="assets/sabbir-premium-banner.svg" alt="NEXUS IDE — Sabbir, Founder and Developer" width="100%" />
</a>

# ◈ NEXUS IDE

### ONE PROMPT. A COLLABORATIVE AI DEVELOPMENT TEAM.

**A free-first · open-source · terminal-first · local-first AI development platform concept**

[![Status](https://img.shields.io/badge/STATUS-LOCAL%20FOUNDATION-8B5CF6?style=for-the-badge)](docs/PROJECT-REPORT.md)
[![License](https://img.shields.io/badge/LICENSE-Apache--2.0-22C55E?style=for-the-badge)](LICENSE)
[![Open Source](https://img.shields.io/badge/PHILOSOPHY-OPEN%20SOURCE-06B6D4?style=for-the-badge)](LICENSE)
[![Local First](https://img.shields.io/badge/APPROACH-LOCAL--FIRST-F97316?style=for-the-badge)](docs/PROJECT-REPORT.md)

[Master Plan](MASTER-PLAN.md) · [Project Report](docs/PROJECT-REPORT.md) · [Final Status & Live-Testing](docs/FINAL-STATUS.md) · [RC Readiness](docs/RC-READINESS.md) · [Integrations](docs/INTEGRATIONS.md) · [Desktop Packaging](docs/DESKTOP-PACKAGING.md) · [Termux Startup](docs/TERMUX-STARTUP.md) · [Frontend Starter](frontend/README.md) · [License](LICENSE) · [YouTube](https://www.youtube.com/@nusuaiofficial)

**Plan → Coordinate → Build → Test → Review → Improve**

</div>

---

> [!IMPORTANT]
> **Current status: implemented local-first foundation with test evidence.** This repository now contains a monochrome React workspace (21 page components on separate routes), a loopback-only FastAPI runtime with projects, workspace files, provider adapters, model router, usage budgets, chats, specialist agents, autonomous runs, proposals, approvals, memory, workflows, terminal, backups, MCP (stdio and HTTP transports), a local plugin marketplace, local user accounts with role-based access and per-owner resource isolation, DNS-pinned outbound HTTP (provider, MCP, GitHub), GitHub connections (reads + approval-gated writes), security center, and a local CLI. **188 backend tests pass + 8 real-bubblewrap tests skip on this host** (196/196 pass in Linux CI with bubblewrap, run 52107020206; `runtime/.venv/bin/python -m pytest -q`), **74 frontend tests pass** (`npm test`), and the **frontend production build passes** (`npm run build`) on this host (Android/Termux, Python 3.14, Node 24). Judge every capability against `GET /api/v1/capabilities` and the tests — the terminal sandbox — one-shot commands and interactive PTY sessions — is `BLOCKED ON THIS HOST` (no bubblewrap; one-shot and interactive PTY execution are verified with real bubblewrap in Linux CI, run 52107020206), GitHub read-only integration passed live checks against api.github.com (11/11: connect/profile, repository listing, connection test, masked overview; token never echoed or logged) while GitHub write actions remain mock-tested only, and live third-party model provider/MCP calls are unverified on this host (no Ollama/LM Studio/remote MCP service; unit tests use mocked transports and real loopback stubs drive the OpenAI-compatible adapter, the shipped `hello-mcp` stdio server as a real subprocess, and an MCP HTTP JSON-RPC stub), local user accounts/RBAC and per-owner resource isolation (projects, workspace, chats/messages/streams, memory, workflows, proposals, approvals, terminal/orchestrator/agent runs, usage summaries and budgets) are implemented and tested, with admin-only users/MCP/backups/security/GitHub and global configuration mutations, redacted provider key hints/GitHub metadata, and migration 008 backfilling legacy ownership (remote boundary/RBAC/isolation checks verified over a real LAN-IP socket on this host with `scripts/verify-lan.py`, 79/79, and in Linux CI run 52107020206; two physical devices still unverified), Playwright browser E2E passes in Linux CI (**26 tests**: shell/navigation, accounts/RBAC, every top-level route, project→workspace→save→preview workflow, and mobile drawer; GitHub Actions run 52107020206; not runnable on this host), and cloud deploys, native desktop installers/Tauri wrappers, and an untrusted plugin/extension runtime are **not implemented** (a **portable Linux bundle** is built and smoke-tested in CI as the `nexus-ide-portable` artifact — see `docs/PORTABLE-BUNDLE.md`; a local plugin marketplace is implemented: catalog manifests only, approval-gated install, MCP registrations kept disabled, per-subject permission grants). Opt-in remote access (non-loopback binding guarded by `NEXUS_REMOTE_ACCESS` + `NEXUS_ACCESS_TOKEN`, with an optional read-only `NEXUS_READ_TOKEN`) is implemented and tested, including reverse-proxy loopback-bypass hardening and real LAN-IP runs via `scripts/verify-lan.py` (79/79 locally and in CI run 52107020206); two physical devices are still unverified and no TLS tunnel is included (see `docs/REMOTE-ACCESS.md`). A sandboxed static browser preview (HTML/SVG/CSS/images, fetched with runtime credentials and rendered in a script-free blob iframe with an injected CSP so remote bearers work) is implemented and tested; a full JavaScript/dev-server browser runtime preview is not. Standalone diff viewer, project import, and editor line numbers are implemented. When a built frontend bundle exists (`frontend/dist`), the runtime also hosts the whole website on a single port (`http://127.0.0.1:8765`) with SPA fallback and a strict CSP, so no Vite dev server is needed for production-style use.

## 🚀 Run NEXUS IDE locally

NEXUS IDE runs as a local web interface connected to its Python runtime. The development server binds to **127.0.0.1**; it is not a public hosted service.

### Android (Termux)

Use a current Termux build and run these commands:

```bash
pkg update -y
pkg install -y git python nodejs-lts curl util-linux procps coreutils gawk sed clang rust openssl libffi
git clone https://github.com/sabbirtdx/NEXUS-IDE.git
cd NEXUS-IDE
python -m venv runtime/.venv
runtime/.venv/bin/pip install -e runtime
cd frontend && npm ci && cd ..
bash scripts/start-local.sh
```

Open **http://127.0.0.1:5173/** in the phone browser. Keep Termux running while using NEXUS IDE. To stop both development services:

```bash
bash scripts/stop-local.sh
```

The startup script requires `setsid`, a `ps` implementation supporting process-group listing, and `curl`; the packages above provide these utilities in Termux. Python dependencies may need native build tools on Android. If installation fails, preserve the exact pip error rather than bypassing dependency checks.

### Linux / macOS

Install Python 3.11+, Node.js 22.12+, npm, curl, and the platform's process utilities (`setsid` and `ps` with process-group support), then run:

```bash
git clone https://github.com/sabbirtdx/NEXUS-IDE.git
cd NEXUS-IDE
python3 -m venv runtime/.venv
runtime/.venv/bin/pip install -e runtime
(cd frontend && npm ci)
bash scripts/start-local.sh
```

Open **http://127.0.0.1:5173/**. Stop with `bash scripts/stop-local.sh`.

**Host limitation:** the sandboxed terminal needs bubblewrap and suitable Linux user namespaces. It may report `BLOCKED ON THIS HOST` on Android/Termux and on unsupported Linux configurations. NEXUS does not fall back to an unrestricted host shell.

See [Termux startup notes](docs/TERMUX-STARTUP.md) for troubleshooting and platform limitations.

---

## ✦ What is NEXUS IDE?

NEXUS IDE is a proposed AI-powered development environment designed around one simple idea: describe the outcome you want, and a coordinated AI team helps plan, implement, test, and review the work.

The long-term vision is a terminal-first, local-first platform with a responsive browser workspace. Users should be able to connect eligible hosted or local models, inspect every meaningful action, and retain control over their code, credentials, budget, and deployments.

## ◈ The intended workflow

```mermaid
flowchart TD
    A["Start NEXUS from terminal"] --> B["Local runtime and health checks"]
    B --> C["Open responsive workspace"]
    C --> D["Describe the task"]
    D --> E["Planner creates task graph"]
    E --> F["Policy-aware model router"]
    F --> G["Specialist AI agents"]
    G --> H["Scoped project workspaces"]
    H --> I["Tests, review and evidence"]
    I --> J["User reviews and approves"]
    J --> K["Final report"]
```

## ✧ Design principles

| Principle | What it means |
|---|---|
| 🆓 **Free-first** | Core software should not require a mandatory subscription. Paid provider usage stays opt-in. |
| 🌐 **Open source** | Architecture, source, decisions, and contribution process should be transparent. |
| 🏠 **Local-first** | Core orchestration and project data should run on infrastructure controlled by the user. |
| 🔌 **Provider-neutral** | Hosted APIs and compatible local models can be connected through adapters. |
| 🧾 **Evidence-based** | Completed, failed, blocked, and untested work must be reported distinctly. |
| 🛡️ **Human-controlled** | Sensitive, destructive, paid, and externally visible actions require policy checks and approval. |
| 📱 **Responsive** | The planned workspace should adapt to phones, tablets, and desktop screens. |

## ✦ Implementation status map

Verified on this host by the pytest suite and the frontend build (2026-12-25–26). Runtime states are also served live by `GET /api/v1/capabilities`.

| Area | Status |
|---|---|
| Terminal runtime | `nexus-runtime init/start/status/stop/doctor/update/uninstall` CLI; loopback-only binding refused otherwise; health/status/capability endpoints |
| Browser workspace | 21 page components: chat (new/search/history), projects + project workspace, code workspace, diff viewer, agents, workflows, terminal, marketplace, tasks, models, router, connections, tools, usage, memory, security, settings, help |
| Code editor | Multi-tab editing with per-tab drafts, syntax highlighting (JS/TS, Python, JSON, CSS, HTML, shell, SQL, YAML, Markdown), find/replace with match navigation, undo/redo, Ctrl+F/H/S/Z shortcuts, SHA-256-guarded saves |
| AI orchestration | Deterministic planner waves, dependency-aware parallel execution (bounded by `NEXUS_MAX_PARALLEL_TASKS`), bounded retries of transient provider failures, persisted events, cancellation, run memory, honest failure reporting |
| Model router | Local-first deterministic scoring, allow/deny lists, paid opt-in gating, budgets blocking calls before limits |
| Specialist agents | Ten roles executed through the router with strict JSON contracts; proposals only — no automatic file writes |
| Model providers | Nine provider specs (OpenAI-compatible, Ollama, Anthropic, Gemini, …) with test/discover; **live third-party calls unverified** |
| Project memory | FTS5 memory entries, code index status/search/reindex, export, per-project deletion |
| Execution | Scoped workspaces, SHA-256 guarded saves, approval-gated delete/rename; sandboxed terminal execution (one-shot commands and approval-gated interactive PTY sessions with SSE streaming) requires bubblewrap — **blocked on this host; one-shot + interactive PTY verified with real bubblewrap in Linux CI** |
| Integrations | GitHub connect/test/repos/disconnect plus approval-gated writes (create branch, commit file, open pull request; **mocked in tests**), MCP servers (stdio and HTTP transports) with per-call approvals; HTTP MCP **mock-verified only, no live server exercised** |
| Marketplace | Local plugin catalog (`plugins/` manifests), approval-gated install (`plugin_install`), enable/disable/uninstall, disabled MCP server registration, scoped tool-permission grants — no remote registry, no plugin code execution |
| Governance | Single-use payload-bound approvals, redacted audit log/export, global emergency stop, usage budgets, encrypted credential vault |

**Not implemented** (listed in `not_implemented`): TLS tunnels/relays, full-disk encryption, automatic (unapproved) git commit/push, auto-deploy to any cloud, full JavaScript/dev-server browser preview sandbox (a static sandboxed preview is implemented as `browser_preview_static`), native desktop installers/Tauri wrappers, computer use, untrusted extension runtime (a local plugin marketplace is implemented). **Implemented and verified:** remote access with bearer-token roles and per-owner resource isolation (tests + live LAN-IP checks with `scripts/verify-lan.py`, 79/79 locally and in CI, `docs/REMOTE-ACCESS.md`), GitHub read-only connection (live 11/11; writes mock-tested), and a portable Linux bundle built/smoke-tested in CI (`docs/PORTABLE-BUNDLE.md`). The security/reliability audit is recorded in `docs/SECURITY-AUDIT.md`.

## 🧠 Model and agent strategy

The proposed model router should select an eligible model based on task type, reasoning and coding capability, tool support, context size, latency, reliability, provider quotas, and user-defined budget.

Specialist agents should be created only when a task needs them. Each agent should receive a clear task contract, scoped permissions, relevant project context, and an isolated work area. An integration stage should detect conflicting changes before they are combined.

**No fake progress:** if a test was not run, report `Not Tested`. If a command fails, preserve the failure. Never invent a successful build, deployment, or completed task.

> Third-party model APIs may have their own pricing, quotas, terms, and data policies. Open-source NEXUS software does not make those services free or unlimited.

## 🏗️ Proposed architecture

| Component | Responsibility |
|---|---|
| Web client | Responsive project workspace |
| Local API | Authenticated application boundary |
| Orchestrator | Task lifecycle and coordination |
| Planner | Dependency-aware task graph |
| Model adapters | Hosted and local model communication |
| Agent runtime | Specialist execution and collaboration |
| Workspace manager | Scoped files and command execution |
| Memory engine | Searchable project context |
| Policy layer | Permissions, budgets, approvals, audit events |
| Tunnel adapter | Optional remote browser access |

For the detailed architecture, constraints, user journey, roadmap, and security requirements, read the **[NEXUS IDE Project & Architecture Report](docs/PROJECT-REPORT.md)**.

## 🔐 Security commitments

- Never commit API keys, passwords, tokens, or private user data.
- Protect credentials at rest where supported and mask them in logs.
- Apply least-privilege permissions to agents and integrations.
- Keep meaningful tool and workspace actions auditable.
- Require approval for destructive operations and production deployments.
- Gate paid usage behind explicit user policy and budget limits.
- Provide a global stop mechanism for running work.
- Treat repository files and tool output as untrusted input.
- Keep the runtime on loopback by default; remote exposure requires an explicit token-guarded opt-in.

## 🗺️ Roadmap

| Phase | Focus | Required evidence |
|---|---|---|
| 0 | Repository foundation, documentation, license, threat model | Reviewed project foundation |
| 1 | CLI, local runtime, health checks, responsive shell | Reproducible install/start/stop tests |
| 2 | Provider adapters and budget-aware routing | Provider contract and routing tests |
| 3 | Planner, task graph, agent lifecycle, memory | Traceable multi-agent workflow |
| 4 | Workspace isolation, editor, terminal, preview | Execution and file-conflict tests |
| 5 | Independent review and validation reports | Reproducible test evidence |
| 6 | GitHub and infrastructure connectors | Permission and integration tests |
| 7 | Secure remote access and platform hardening | Security-reviewed release |

## 📁 Repository structure

```text
nexus-ide/
├── assets/
├── docs/
│   ├── PROJECT-REPORT.md
│   ├── INTEGRATIONS.md
│   ├── DESKTOP-PACKAGING.md
│   ├── FINAL-STATUS.md
│   ├── RC-READINESS.md
│   ├── PORTABLE-BUNDLE.md
│   ├── REMOTE-ACCESS.md
│   └── SECURITY-AUDIT.md
├── frontend/
│   └── src/
│       ├── components/
│       ├── hooks/
│       ├── lib/
│       ├── pages/            # 21 page components (one route each)
│       └── services/
├── runtime/
│   ├── app/
│   │   ├── agents/  approvals/  api/  backups/  chats/  connections/
│   │   ├── marketplace/  mcp/  memory/  orchestrator/  projects/  proposals/
│   │   ├── providers/  router/  security/  terminal/  tools/
│   │   ├── usage/  workflows/  workspace/
│   │   ├── cli.py  main.py
│   │   ├── core/            # config, audit, settings, utils
│   │   └── database/        # SQLite + migrations 001–008
│   └── tests/               # 33 test modules, 196 tests (8 real-bwrap tests skip without userns)
├── scripts/                 # start/stop, portable bundle, verify-lan.py (79 remote checks)
├── .github/workflows/
├── LICENSE
├── MASTER-PLAN.md
└── README.md
```

## 📌 Current repository status

Evidence recorded on Android/Termux (Python 3.14.10, Node 24) on 2026-12-25–27.

| Item | Status |
|---|---|
| Product vision and README | Documented |
| Architecture report | Documented |
| Integration usage guide (providers, GitHub, MCP) | Documented in `docs/INTEGRATIONS.md` (live GitHub read verified; other live integrations unverified) |
| Branding assets | Added |
| Apache License 2.0 | Added |
| Monochrome frontend (21 pages, Light/Dark/System) | Implemented; **74 Vitest unit tests pass** (`npm test`); `npm run build` passes (tsc + vite, 2283 modules) |
| FastAPI runtime (providers, router, chats, agents, runs, proposals, approvals, memory, workflows, terminal, backups, MCP, marketplace, connections, security, usage, tools) | Implemented; `GET /api/v1/capabilities` reports honest states |
| SQLite migrations 001–008 + FTS5 memory | Implemented; applied exactly once on startup; migration 008 adds ownership columns/indexes and backfills chats, workflows, and approvals from linked records |
| Startup crash recovery (stale runs/workflows) | Implemented; runs left `queued`/`running` by a killed process are failed on the next startup with an honest `runtime restart` error, pending workflow-gate approvals expire, and `awaiting_approval` workflow runs stay resumable — covered by tests |
| Frontend tests (Vitest + Testing Library, incl. route smoke tests) | **74 passed** (`npm test`) |
| Backend test suite | **188 passed + 8 skipped / 33 test modules** on Termux (Linux-only real-bubblewrap tests); **196 passed** in Linux CI with bubblewrap, run 52107020206 (`runtime/.venv/bin/python -m pytest -q`) |
| Browser E2E (Playwright, Chromium) | **26/26 passed in GitHub Actions run 52107020206** (shell/navigation, accounts/RBAC, all 20 top-level routes, project→workspace→save→preview workflow, mobile drawer; report + traces uploaded as `playwright-artifacts`); not runnable on this Termux/Android host (`Unsupported platform: android`) |
| Portable Linux bundle | Built and smoke-tested in CI run 52107020206 (clean extraction → first-run venv install → health/SPA/asset/capabilities); artifact `nexus-ide-portable` (`docs/PORTABLE-BUNDLE.md`) |
| Desktop packaging evaluation | Documented in `docs/DESKTOP-PACKAGING.md` (portable bundle verified; Tauri/Electron native installers not implemented) |
| Terminal sandbox execution (one-shot + interactive sessions) | `BLOCKED ON THIS HOST` on Termux — no bubblewrap/userns; one-shot and interactive PTY execution are verified with real bubblewrap in Linux CI (8 bwrap tests inside the 196-test run, run 52107020206: 6 one-shot + 2 real PTY); API refuses host fallback by design |
| Plugin marketplace (local catalog) | Implemented and tested against temporary catalogs; no remote registry, no third-party plugins installed from real sources |
| GitHub read-only API | **Live-verified 11/11** with a real token (connect/profile, repo list, connection test, masked overview, no token echo/log leak); GitHub write actions remain mock-tested only |
| Live third-party model providers / remote MCP | Unverified on this host (no Ollama/LM Studio/remote MCP service) — unit tests use mocked transports; real loopback integration tests cover the OpenAI-compatible adapter over a real 127.0.0.1 HTTP stub, the shipped `hello-mcp` stdio subprocess, and an MCP HTTP JSON-RPC stub |
| Remote access tokens + local user accounts (admin/editor/viewer, sessions, per-owner resource isolation) | Implemented; mocked-peer tests + `scripts/verify-lan.py` **79/79** over a LAN-IP socket on this host and **79/79 in Linux CI run 52107020206** (also runs in the e2e job) + earlier manual boundary run 22/22 + reverse-proxy loopback guard + 8 ownership/security tests (projects, workspace, memory, chats/messages/streams, workflows/runs, approvals/proposals, terminal/orchestrator/agent runs, admin-only surfaces and redaction, usage/budget scoping, migration 008 backfill); two physical devices still unverified |
| TLS tunnels, cloud deploys, native desktop installers | Not implemented (listed in `not_implemented`); portable Linux bundle implemented and CI-smoke-tested; native installer evaluation in `docs/DESKTOP-PACKAGING.md` |

## 🤝 Contributions

The project has a working local-first foundation with passing tests. Substantial proposals should include the problem, intended behavior, security implications, platform constraints, and a way to verify the result. Run `runtime/.venv/bin/python -m pytest -q`, `npm test`, and `npm run build` before proposing a change, and keep capability claims honest in `GET /api/v1/capabilities`.

## 📜 License

NEXUS IDE is licensed under the **Apache License 2.0**. See [LICENSE](LICENSE) for the complete terms.

Copyright © 2026 Sabbir. The license applies to the work covered by its notices; it does not grant rights to third-party trademarks or materials.

---

<div align="center">

### ◈ NEXUS IDE

**One prompt. A coordinated development team.**

Designed with purpose by **SABBIR** · Founder & Developer

[YouTube Channel](https://www.youtube.com/@nusuaiofficial) · [GitHub Repository](https://github.com/sabbirtdx/nexus-ide)

<sub>Made with care for open, user-controlled software development.</sub>

</div>
