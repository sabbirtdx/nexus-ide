# NEXUS IDE — A–Z Master Product & Engineering Plan

**Founder:** Sabbir · **Tagline:** One prompt. A whole AI team.  
**Platforms:** PC + Android · **Runtime:** Full Local · **Status:** Local-first foundation implemented; latest full CI run #511 passed 245 backend tests, 75 frontend tests, 26 Playwright E2E tests, 79 remote-boundary checks, the production build, one-command setup smoke, and portable Linux bundle smoke. Earlier Termux baseline: 188 passed + 8 Linux-only bubblewrap tests skipped; current post-audit changes still need physical-device verification; capabilities are still judged per `GET /api/v1/capabilities`.

> This is the project's planning source of truth. A planned capability is not shipped functionality until implementation and tests provide evidence.

## A — Product vision
A free-first, open-source, terminal-first AI development environment. A user describes a goal; NEXUS plans it, routes eligible work to models, coordinates specialist agents, executes in scoped workspaces, validates changes, and reports evidence.

## B — Non-negotiable principles
- Local-first core runtime and project data.
- Free-first, not “everything is free”; paid API usage is opt-in.
- Human approval for destructive, paid, external, Git write, release, and production actions.
- No fake progress or unverified success claims.
- Separate pages, not one giant dashboard.
- Responsive PC, tablet, and Android UI.
- Least privilege, auditability, recoverability.
- Preserve user work; no silent overwrite, reset, stash, migration, or deletion.

## C — Target platforms
**PC:** Windows, Linux, macOS. Build the full local runtime here first.  
**Android:** Android browser + Termux compatibility. Validate process lifecycle, storage, memory, networking, and battery constraints on real devices. Do not promise desktop parity before tests.

## D — Full-local architecture
```text
Device
├── React + TypeScript Web UI
├── Local Runtime API
│   ├── Auth/session boundary
│   ├── Orchestrator + task graph
│   ├── Model router + provider adapters
│   ├── Agent lifecycle manager
│   ├── Tool permission broker
│   └── Evidence/event service
└── Local data
    ├── SQLite
    ├── Projects + isolated workspaces
    ├── Memory/indexes
    ├── Encrypted credential vault
    ├── Logs + backups
    └── Optional external connections
```
No mandatory cloud backend, cloud database, or cloud project storage. Hosted AI APIs remain optional; inference requires internet and sends only approved/minimized context.

## E — Technology
- Frontend: React, TypeScript, Vite, React Router, CSS design tokens, Lucide icons. **Adopted and building.**
- Runtime: Python + FastAPI. **Adopted.**
- Database: SQLite (migrations 001–008, FTS5 memory). **Adopted.**
- Local model adapters: Ollama and OpenAI-compatible local endpoints. **Implemented; live local inference not yet exercised on this host.**
- Tests: pytest for the runtime (**245 passing in latest Linux CI with real bubblewrap; earlier Termux baseline was 188 passing + 8 Linux-only bwrap tests skipped**) and Vitest + Testing Library for the frontend (**75 passing**, `npm test`), plus `tsc -b` + `vite build` production build. Playwright browser E2E specs live in `frontend/e2e` (26 tests: shell, accounts/RBAC, all 20 top-level routes, workspace authoring/preview flow, mobile drawer; wired into the GitHub Actions `e2e` job on ubuntu-latest) and passed 26/26 in latest GitHub Actions run #511; they cannot run on this Termux/Android host (`Unsupported platform: android`). The same `e2e` job runs `scripts/verify-lan.py` against a separate remote-mode runtime over the runner's LAN address and passed 79/79 checks in latest full CI run #511. Runtime CI also exercises real bubblewrap interactive PTY sessions (2 tests in `test_terminal_bwrap_integration.py` covering PTY input/output isolation, project-scoped writes, natural exit + SSE close, and explicit close) alongside the 6 one-shot sandbox tests.
- Desktop packaging: evaluate Tauri after runtime boundaries are stable. The option evaluation is recorded in `docs/DESKTOP-PACKAGING.md`; native installers remain **Not implemented**.
- Android: browser/Termux compatibility first. **An earlier Termux baseline was exercised; latest post-audit code and real-device lifecycle testing still need physical-device verification.**

## F — Information architecture (each is a separate route)
**Workspace:** New Chat, Search Chats, Chat History.  
**Development:** Projects, AI Agents, Workflows, Code Workspace, Terminal.  
**AI Ecosystem:** AI APIs & Models, Connections, Tools & MCP Servers, Model Router.  
**Management:** Task History, Usage & Budget, Memory & Knowledge, Security Center.  
**Preferences:** Settings, Help & Documentation.

Sidebar: persistent/collapsible on desktop, adaptive on tablet, drawer on mobile. Show active route, focus, loading, empty, offline, and error states.

## G — Chat-first experience
Opening screen is New Chat. Prompt composer, project selector, and later attachment/tool controls. Submission waits for a real runtime response. Show plan, assumptions, permissions, agent activity, diffs, logs, and test evidence. Stop must cancel actual work, not just animate the UI.

## H — Theme and visual system (strict monochrome)
Modes: Light, Dark, System. The product interface uses a strict monochrome palette only: white, black, and neutral grays. Light mode uses white surfaces with black text; dark mode uses black surfaces with white text. Blue, navy, purple, violet, green, pink, red, orange, RGB effects, colorful gradients, and custom accent colors are prohibited in the product UI. CSS variables define backgrounds, surfaces, text, borders, muted states, focus, and monochrome status indicators. Persist the theme locally and follow OS changes in System mode. Use purposeful grayscale motion, an animated active sidebar indicator, collapsible desktop navigation, a touch-friendly mobile drawer, visible focus, WCAG AA contrast, and reduced-motion support.

## I — Projects and workspace
Create/open/import local projects; validate paths; file tree, editor, terminal, preview, diff viewer. Agent work must be isolated. Detect conflicts and show diffs. Never silently overwrite user changes. Index large repositories incrementally and cancellably.

**Implemented foundation:** local project create/list/read, per-project UUID workspace directories, bounded directory listing, UTF-8 text preview, hash-guarded user saves (1 MiB maximum), approval-gated delete/rename, SHA-256 conflict preconditions, and atomic replacement. The workspace API rejects traversal, skips symlinks, hides `.env*` and selected dependency/cache directories. Agent file changes arrive only as reviewable proposals; nothing is written without an approved `proposal_apply` approval.

## J — Orchestrator
Parse goal → inspect allowed project scope → plan → build dependency graph → estimate model/tool/budget needs → request protected approvals → execute → collect evidence → QA/review → final report. Persist every state transition with timestamp and actor. Retries are bounded and idempotency-aware.

## K — Task states
`draft`, `planned`, `queued`, `running`, `waiting_approval`, `completed`, `failed`, `blocked`, `cancelled`. `not_tested` is an evidence state, never success. Global stop and per-task cancellation are required.

## L — AI provider catalog
Potential providers: OpenRouter, OpenAI, Google AI, Anthropic, DeepSeek, Groq, Hugging Face, Ollama, Mistral, Cohere, Together AI, Cerebras, Fireworks, SambaNova, NVIDIA NIM, Replicate, Novita, Cloudflare Workers AI, AI21, Perplexity API, Amazon Bedrock, Azure AI, and custom compatible endpoints. Catalog presence does not mean supported or connected.

## M — Model router
Route by task capability, context window, tool support, latency, health, quota, budget, locality policy, and allow/deny lists. Classify Local / Free / Free Tier / Paid / Unknown. Never call paid APIs without opt-in; never bypass quotas. Prefer local models when capable. Show actual usage when available.

## N — Specialist agents
Potential roles: Architect, Planner, Frontend, Backend, Database, Research, Security, QA, Reviewer, DevOps. Spawn only what the task needs. Each gets a task contract, scoped paths, tools, model policy, budget, timeout, and output schema. Isolate parallel changes; review conflicts before merge.

## O — Tools and MCP
Filesystem, Git, Browser, Search, Database, API testing, Terminal, Code execution, Docs, Image processing, Cloud tools, MCP, custom tools. Each requires a manifest, schema, permissions, sandbox/network boundaries, timeout, secret rules, audit events, and revoke controls. Tool output is untrusted data, not policy.

## P — Developer connections
Potential: GitHub/GitLab/Bitbucket; Cloudflare/Vercel/Netlify/AWS; Firebase/Supabase/Appwrite; PostgreSQL/MongoDB/MySQL/Neon/Redis; S3/R2; Linear/Jira/Trello; Slack/Discord/Telegram; Sentry/Grafana/Datadog; Make/n8n/Zapier; Figma; npm/PyPI/Docker Hub; REST/Webhooks/SSH. Start read-only. Explain scopes. Require approval for write, commit, push, PR, deploy, migration, DNS, billing, and production operations.

## Q — Security
Loopback binding by default; local session boundary; encrypted OS-backed secret storage where possible; redact secrets; strict CORS; CSRF protections as applicable; SSRF and path traversal defenses; symlink-aware path checks; command allowlists; sandbox/resource limits; prompt-injection defenses; explicit approval gates; audit trail; global emergency stop; dependency and disclosure process.

## R — Memory and knowledge
Project-scoped local memory, decisions, task summaries, incremental code index, source/line references, inspect/edit/export/delete controls. Exclude secrets and sensitive paths by default. Encrypted user-controlled backups.

## S — Usage and observability
Per-provider/model usage when available, local inference telemetry where available, per-task/project budget caps, rate/concurrency limits, estimates distinguished from actuals, correlation IDs, and secret-redacted diagnostics.

## T — Backup and recovery
Local versioned backup, integrity check, restore preview, conflict strategy. Include secrets only with explicit opt-in and encryption. No destructive restore without confirmation.

## U — Testing
Frontend: routes, themes, accessibility, responsive sizes, empty/error/offline states. Runtime: policy, state machine, router, adapters, permissions, sandbox escape, path traversal, timeout, cancellation, recovery. E2E: create project → plan → approve → mocked execution → diff → evidence. Never call a paid API in tests unless explicitly configured.

## V — Release gates
Reproducible build, dependency/license scan, security review, platform matrix, backup/restore test, documented limitations, evidence report. Unrun tests are `Not Tested`.

## W — Roadmap
0. Blueprint + threat model.  
1. Frontend shell, routes, responsive UI, themes.  
2. Local runtime start/stop/status and health checks.  
3. SQLite persistence, settings, project registry.  
4. Project workspace, editor, diff, safe terminal.  
5. Local model adapters and credential vault.  
6. Policy-aware model router and budgets.  
7. Orchestrator, task graph, cancellation.  
8. Agent lifecycle and isolated workspaces.  
9. QA, review, evidence reports.  
10. Tool/MCP permission broker and sandbox.  
11. Read-only integrations, then approved writes.  
12. Android real-device compatibility.  
13. PC packaging and updates.  
14. Hardening and release.

## X — Definition of done
Code exists; behavior is real; tests are written and run; errors/offline states work; permissions/data flows are documented; accessibility/responsive behavior is checked; evidence is recorded; docs match shipped behavior.

## Y — Open decisions
PC OS minimum versions; native desktop installers/Tauri wrappers (portable Linux bundle already delivered); Android runtime feasibility; Python packaging; database migrations; per-OS sandbox; first local model; OS credential vault; backup encryption/retention; secure tunnel policy.

## Z — Current truth and first milestone
**Verified 2026-12-25–26 on Android/Termux (Python 3.14, Node 24):** the repository contains a complete local-first foundation, not just a blueprint.

- **Runtime:** loopback-only FastAPI app with projects, workspace files (SHA-256 guarded writes, approval-gated delete/rename), nine provider specifications, deterministic model router with paid opt-in and budgets, persistent SSE chats, ten specialist agent roles, autonomous multi-agent runs with proposals (nothing auto-written), single-use payload-bound approvals, FTS5 memory + code index, reusable workflows (agent/condition/gate/command steps), approval-gated terminal execution (one-shot commands and interactive SSE-streamed sessions), local backups with verification and approval-gated restore, MCP servers (stdio and HTTP transports) with per-call approvals, GitHub connections (reads + approval-gated branch/commit/PR writes), Security Center (audit, diagnostics, global emergency stop), usage accounting, tool manifests with per-role permission overrides, and a local plugin marketplace (catalog manifests, approval-gated install, scoped permission grants), local accounts/bearer sessions/RBAC with per-owner isolation for projects/workspace, chats/messages/streams, memory, workflows, proposals, approvals, terminal/orchestrator/agent runs, and usage/budgets (admin-only users/GitHub/MCP/backups/security and global configuration mutations; redacted provider/GitHub metadata), and a `nexus-runtime` CLI (`init/start/status/stop/doctor/update/uninstall`, refuses non-loopback binding). SQLite migrations 001–008 (008 adds ownership columns/indexes and backfills chats, workflows, and approvals). Startup crash recovery fails runs/workflows left `queued`/`running` by a killed process (with audit entries) while `awaiting_approval` workflow runs remain resumable.
- **Frontend:** strict monochrome React workspace, Light/Dark/System themes, 21 separate page components on their own routes (chat ×3, projects, code workspace, diff, terminal, marketplace, agents, workflows, tasks, models, router, connections, tools, usage, memory, security, settings, help), responsive desktop/tablet/mobile navigation.
- **Evidence (latest full CI run #511):** 245 pytest tests pass in Linux CI with real bubblewrap (the earlier Termux baseline was 188 pass + 8 Linux-only bwrap tests skipped; includes 2 real interactive PTY tests); 75 frontend tests pass; 26 Playwright browser E2E tests pass; 79 LAN-boundary checks pass; setup smoke, production build and portable Linux bundle smoke pass; `GET /api/v1/capabilities` serves honest per-capability states.
- **Honest limits:** terminal sandbox execution (one-shot commands and interactive sessions) is `BLOCKED ON THIS HOST` (bubblewrap absent; no host fallback by design), while one-shot and interactive PTY sandboxed execution are verified with real bubblewrap in Linux CI (run 52107020206); GitHub read-only integration was live-verified 11/11 against api.github.com (writes still mock-tested), while live third-party model provider and remote MCP calls are unverified (no Ollama/LM Studio/remote MCP service here; unit tests use mocked transports and loopback integration tests cover the OpenAI-compatible adapter over a real 127.0.0.1 HTTP stub, the shipped `hello-mcp` stdio subprocess, and an MCP HTTP JSON-RPC stub); TLS tunnels/relays, full-disk encryption, automatic (unapproved) commit/push, cloud deploys, full JavaScript/dev-server browser preview, native desktop installers/Tauri wrappers, computer use, and untrusted extension runtime are not implemented and listed as such (a static sandboxed HTML/SVG preview, token-guarded remote access with local accounts/RBAC and per-owner resource isolation for projects/workspace, chats/messages/streams, memory, workflows/runs, proposals, approvals, terminal/orchestrator/agent runs, and usage/budgets, single-port SPA hosting, portable Linux bundle + CI smoke test, Playwright E2E specs + CI job, and a local plugin marketplace are implemented; remote/LAN multi-user access was verified over a real LAN-IP socket on this host with `scripts/verify-lan.py` (79/79 checks; same 79/79 in latest full CI run #511) plus an earlier 22/22 manual boundary run, but not across two physical devices).

The first milestone (front-end foundation + local runtime + evidence) is met. The next milestone is real-device validation: install bubblewrap to unblock the terminal, connect a real local model (Ollama) end-to-end, and exercise a live GitHub token — each to be recorded as verified only after it actually runs.
