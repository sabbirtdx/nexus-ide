# NEXUS IDE — Product & Architecture Report

> **Document type:** Product & architecture report  
> **Status:** Design document with an implemented and tested local-first foundation (see §15)  
> **Repository:** https://github.com/sabbirtdx/nexus-ide

## 1. Executive summary

NEXUS IDE is envisioned as a free-first, open-source, terminal-first and local-first AI development platform. A user submits a goal in natural language. A central orchestrator decomposes the goal into tasks, selects eligible AI models, creates only the specialist agents needed, coordinates their work, runs validation, and presents a traceable result.

The platform is intended to provide a browser-based development workspace while keeping the core runtime and project data under the user's control.

This document describes intended behavior and design constraints. It is not an implementation specification for every internal API, nor evidence that any planned capability is already operational.

## 2. Product goals

1. Make coordinated multi-agent development accessible through a single task prompt.
2. Keep the core platform open-source and usable without a mandatory subscription.
3. Support local models and optional hosted model providers through a common adapter layer.
4. Keep project execution and data local by default.
5. Provide a responsive browser interface for mobile, tablet and desktop.
6. Make progress auditable through task states, logs, diffs and test evidence.
7. Require human approval for sensitive, destructive, paid or externally visible actions.

### Non-goals for the initial foundation

- Replacing an operating system or terminal.
- Guaranteeing that every model provider has a free or unlimited tier.
- Claiming every device can run large local models.
- Deploying to production without explicit user approval.
- Presenting planned capabilities as shipped features.

## 3. Primary user journey

1. The user installs and starts NEXUS from a terminal.
2. The runtime checks dependencies, initializes local storage and performs health checks.
3. If remote browser access is enabled, a tunnel adapter establishes a secure session and returns its actual URL.
4. The user opens the browser workspace and selects a project.
5. The user submits one goal in natural language.
6. The planner builds a dependency-aware task graph.
7. The model router selects providers according to capability, availability, policy and budget.
8. The agent factory activates only the roles required for the task.
9. Agents work in scoped, isolated workspaces and report structured results.
10. Review and QA stages inspect changes and run available checks.
11. NEXUS presents a final report with completed, failed, blocked and untested items.
12. Any protected action waits for explicit approval.

## 4. Logical architecture

~~~mermaid
flowchart TB
    U["User"] --> UI["Responsive Web IDE"]
    UI --> API["Local Authenticated API"]
    API --> ORCH["Orchestrator"]
    ORCH --> PLAN["Planner and Task Graph"]
    PLAN --> ROUTER["Policy-aware Model Router"]
    ROUTER --> PROVIDERS["Provider Adapters"]
    ORCH --> FACTORY["Dynamic Agent Factory"]
    FACTORY --> AGENTS["Specialist Agents"]
    AGENTS --> SANDBOX["Isolated Workspace Manager"]
    SANDBOX --> CHECKS["Tests, Builds and Review"]
    CHECKS --> EVIDENCE["Evidence and Activity Log"]
    API <--> DB["Local Database and Project Memory"]
    UI <--> TUNNEL["Optional Secure Tunnel"]
~~~

### Component responsibilities

| Component | Responsibility | Key design constraint |
|---|---|---|
| Web IDE | Projects, editor, terminal, preview, activity | Responsive and accessible |
| Local API | Authenticated application boundary | Validate every request |
| Orchestrator | Owns task lifecycle and coordination | Deterministic state transitions |
| Planner | Converts goals into dependency-aware tasks | Plans must be inspectable |
| Model router | Chooses eligible model/provider | Respect user policy, quota and budget |
| Agent factory | Activates specialist roles dynamically | Avoid unnecessary agents |
| Agent runtime | Executes scoped tasks | Least privilege and bounded tools |
| Workspace manager | Isolates project operations | Detect file conflicts |
| Memory engine | Stores project context and decisions | User-controlled retention |
| Evidence engine | Captures logs, diffs and test results | No fabricated success |
| Tunnel adapter | Optional remote browser access | Authenticated HTTPS only |

A modular monolith is the recommended starting point. Separate services should be introduced only when measured scale, isolation or reliability requirements justify them.

## 5. AI provider and routing design

### Provider categories

- **Hosted APIs:** OpenRouter, OpenAI, Anthropic, Google, DeepSeek, Groq and compatible endpoints.
- **Local inference:** Ollama and compatible runtimes, subject to operating-system and hardware support.

### Routing signals

The router should evaluate:

- Task type and required capabilities.
- Coding/reasoning quality and tool-call reliability.
- Context-window requirements.
- Provider health, latency and availability.
- Pricing, quota and free-tier eligibility.
- User allowlists, denylists and budget ceilings.

### Cost and quota safeguards

- External API charges are never implied to be free because NEXUS is open source.
- Paid providers remain disabled until the user configures and authorizes them.
- Enforce per-task and per-project budget limits.
- Respect provider rate limits and terms; never rotate keys to evade quotas.
- Record estimated and actual usage where provider data makes this possible.
- If no eligible provider is available, pause or request user direction instead of silently incurring cost.

## 6. Multi-agent execution model

Potential agent roles include Architect, Planner, Frontend, Backend, Database, Research, Security, QA, Reviewer and DevOps.

The orchestrator should:

1. Define a task contract with inputs, outputs and acceptance criteria.
2. Build dependencies before dispatching parallel work.
3. Grant each agent only the tools and files required.
4. Isolate workspaces or branches where practical.
5. Detect overlapping file changes before integration.
6. Require review for high-impact changes.
7. Preserve task-level logs and evidence.

Agent count should be dynamic. A small task should not spawn a large team simply because the platform supports it.

## 7. Workspace and user experience

The intended browser workspace includes:

- Project dashboard and recent work.
- File explorer and editor.
- Integrated terminal and command output.
- Preview panel.
- Diff and review interface.
- Agent/team activity.
- Task graph and execution history.
- Provider configuration and usage controls.
- Project memory and settings.

The mobile interface should prioritize touch-friendly navigation, collapsible panels, readable diffs, and an always-accessible stop control. Desktop layouts may expose more panels simultaneously.

## 8. Local runtime and remote access

The local runtime is intended to own orchestration, project metadata, agent coordination and workspace access. Optional remote access should be provided through a replaceable tunnel adapter.

### Required lifecycle

- Validate prerequisites.
- Initialize configuration and database.
- Start required runtime components.
- Run health checks.
- Establish an optional tunnel.
- Verify the returned URL and authentication path.
- Print the URL only after successful verification.
- Close child processes and tunnel sessions during shutdown.

Temporary tunnel URLs may expire or change. Persistent URLs may require a user-owned domain or relay. Remote access must never expose an unauthenticated shell or administrative endpoint.

## 9. Security model

### Trust boundaries

- Browser session to local API.
- Orchestrator to agent runtime.
- Agent runtime to filesystem and terminal.
- NEXUS to third-party model providers.
- NEXUS to developer-service integrations.
- Local runtime to optional tunnel provider.

### Minimum controls

- Encrypted secret storage where supported.
- Secret redaction in logs and UI.
- Least-privilege agent and connector permissions.
- Explicit approval gates for paid usage, destructive operations, production deployment, Git push and release.
- Auditable tool calls and state transitions.
- Workspace isolation and path validation.
- Prompt-injection defenses for untrusted repository files and tool output.
- Global stop/kill mechanism.
- Secure defaults for network binding and remote access.

Security controls must be tested; a checklist alone is not proof of security.

## 10. Platform strategy

Target environments are intended to include Linux, Windows, macOS, Android/Termux and mobile browsers. Support must be declared separately for the CLI, local runtime, local model execution, editor and tunnel features.

Android/Termux support requires real device testing for process lifecycle, filesystem permissions, background execution, memory pressure and networking. Large local models may be impractical on phones; hosted APIs remain optional alternatives, subject to user authorization and provider cost.

## 11. Developer-service integrations

Model providers and developer integrations are separate concepts.

Potential integrations include GitHub, Cloudflare, Firebase, Vercel, Netlify, Supabase, PostgreSQL-compatible services and custom REST APIs. Every connector should document:

- Supported operations.
- Authentication and permission scopes.
- Data accessed or changed.
- Approval requirements.
- Failure and retry behavior.
- Audit events.

Only implemented and tested operations should be advertised as supported.

## 12. Reliability and evidence policy

Every task should end in an explicit state such as Completed, Failed, Blocked, Cancelled or Not Tested.

A completion claim should be supported by appropriate evidence: changed files, command output, test results, review findings or deployment confirmation. A planned test is not a passing test. A command that was not run must be reported as Not Tested.

## 13. Suggested delivery phases

| Phase | Deliverable | Acceptance evidence |
|---|---|---|
| 0 | Product foundation, license, threat model | Apache-2.0 selected; threat model and foundation decisions documented |
| 1 | CLI and local runtime | Install/start/stop/doctor tests |
| 2 | Provider adapters and routing | Contract, quota and budget tests |
| 3 | Orchestrator, task graph and agent lifecycle | Traceable end-to-end task |
| 4 | Workspace isolation and browser IDE | File conflict and execution tests |
| 5 | Review, QA and evidence reporting | Reproducible validation report |
| 6 | Developer-service integrations | Scope and permission tests |
| 7 | Tunnel, platform hardening and release | Security and platform test matrix |

## 14. Decisions still required

- Apache License 2.0 selected and added at the repository root (`LICENSE`).
- Initial supported operating systems and minimum hardware.
- Initial database and task-queue choices.
- Initial sandbox/isolation mechanism.
- First supported model providers.
- First tunnel provider and authentication model.
- Data retention and backup defaults.
- Release and security disclosure process.

## 15. Current maturity statement

This repository is no longer documentation-only. Sections 1–14 describe the intended design; this section records what is actually implemented and verified.

### Implemented and verified (latest automated evidence: 2026-12-29, GitHub Actions run #511)

- **Backend test suite:** 245 pytest tests passed in Linux CI with real bubblewrap required (GitHub Actions run #511; Python 3.12). The earlier Termux baseline was 188 passed with 8 Linux-only bubblewrap tests skipped; that older count is historical, not the latest suite total. covering health/capabilities, projects, workspace files (hash-guarded writes, content and path search, directory creation, approval-gated delete/rename with stale-hash conflicts, sandboxed static preview with CSP/frame-header guards and traversal/extension rejection (the UI now loads previews with the runtime bearer token into a script-free blob iframe/image so remote users work)), remote access (token validation at startup, simulated remote-peer 401/403 enforcement, read-only role, direct loopback exemption, forwarded-header loopback guard with remote mode on/off, `NEXUS_DISABLE_LOOPBACK_BYPASS`, IPv4-mapped loopback, CLI host gating), providers/router/budgets, chats and SSE streaming, agent runs and proposals with approval-gated apply, autonomous orchestration (independent tasks executing in parallel waves with overlap assertions, bounded retries of retryable provider failures with `task_retry` events and honest failed-attempt records, immediate failure on non-retryable errors, `NEXUS_MAX_PARALLEL_TASKS` cap), approvals lifecycle, memory and code index, workflows (conditions, approval gates, commands, cancellation), terminal approval ordering, real bubblewrap execution on Linux CI (probe/status, project-scoped writes with host paths hidden and `/usr` read-only, cleared environment, denied network, PID-namespace isolation, timeout) and interactive session lifecycle (sandbox/approval gates, PTY input/close, SSE output streaming, input/output/session limits, global stop; plus 2 real bwrap PTY integration tests covering TTY input/output, project-scoped writes, host path/environment isolation, PID namespace, natural exit + SSE close event, and explicit close), marketplace (catalog scanning, invalid manifest reporting, approval-gated install with payload-bound plugin_install approval, enable/disable/uninstall, scoped per-subject tool permission grants, disabled MCP registration), backups (create/verify/restore/delete/settings), MCP stdio with a fake local server and MCP HTTP with mocked JSON-RPC transports (SSRF URL rejection included), GitHub connections plus approval-gated writes (create branch, commit file, open pull request) via mocked HTTP (plus a live read-only GitHub run: 11/11 checks against api.github.com), security center (audit redaction, diagnostics, global emergency stop, truthful capability/control states), SSRF guard (IPv4-mapped IPv6, IPv6 link-local, private-resolution hostnames) and request-time DNS pinning (validated IP literal connection with original Host/SNI preserved, real TLS hostname verification and mismatch rejection, rebinding rejections), per-IP rate limiting with 429/Retry-After and security headers, startup database integrity plus schema-version verification (corruption detected in tests), tools and permission overrides, local accounts/bearer sessions/RBAC and per-owner resource isolation (projects/workspace, chats/messages/streams, memory, workflows/schedules/runs, proposals, approvals, terminal runs/sessions, orchestrator/agent runs, usage summaries/budget lists; admin-only users/GitHub/MCP/backups/security and global configuration mutations; provider key-hint/GitHub metadata redaction; migration 008 backfill; 8 tests in `tests/test_resource_ownership.py`), single-port SPA hosting, live loopback integration (real 127.0.0.1 HTTP stub for the OpenAI-compatible adapter including streaming, fallback, and unreachable-server cases; the shipped `hello-mcp` stdio subprocess; and a loopback MCP HTTP JSON-RPC stub), live LAN-IP remote verification on a single host via `scripts/verify-lan.py` (79/79 checks over `http://192.0.0.4:8788`: tokens, roles/sessions, admin-only gates, redaction, owner-scoped projects/workspace/memory/chats/workflows/approvals/usage/budgets, CORS, SPA CSP, security headers; same script 79/79 in latest Linux CI run #511; earlier manual boundary run 22/22), and CLI commands.
- **Frontend test suite and production build:** 75 Vitest + Testing Library tests pass (`npm test`, covering formatting helpers, API request/error mapping, shared components, an App-level smoke test that renders the route smoke list (20 top-level routes, including the Marketplace route) plus the 404 page against a mocked API, syntax highlighting and find-match helpers, the multi-tab code editor — find/replace, undo/redo, keyboard shortcuts, highlight layer — workspace-page multi-tab draft preservation, the credential-loaded script-free blob HTML/SVG preview, and the Terminal page's interactive session flow — approval → open → streamed output → input → close, plus blocked-sandbox disablement — plus the Marketplace page (catalog display, plugin_install approval flow, enable/disable/uninstall, scoped permission grant/revoke) and the Settings accounts/roles section (create, re-role, disable, delete against a mocked API), and a malformed-catalog guard; `npm run build` passes (`tsc -b` + `vite build`, 2283 modules). Playwright Chromium E2E (26 tests: shell, accounts/RBAC, all 20 top-level routes, project→workspace→save→preview workflow, mobile drawer) passed in latest GitHub Actions run #511 on ubuntu-latest against the real runtime hosting the built SPA; artifacts (report, traces) were uploaded. The same `e2e` job also ran `scripts/verify-lan.py` over the runner's LAN address against a separate remote-mode runtime and passed 79/79 checks. The same run built and smoke-tested the portable Linux bundle (artifact `nexus-ide-portable`). 21 page components on separate routes with a strict monochrome Light/Dark/System theme.
- **Runtime:** loopback-only FastAPI service with SQLite migrations 001–008, `nexus-runtime` CLI (`init/start/status/stop/doctor/update/uninstall`), and a live `GET /api/v1/capabilities` matrix using the honest state vocabulary.
- **Startup crash recovery:** on every startup the runtime fails runs and workflow runs left `queued`/`running` by a hard crash (error: `Interrupted by a runtime restart before ...`), marks their non-final tasks/steps failed or skipped, expires pending workflow-gate approvals, and records `run.recovered`/`workflow.run.recovered` audit entries; workflow runs paused in `awaiting_approval` are deliberately left intact so the approval poller can resume them after a restart (covered by 3 tests).
- **Frontend↔backend contract audit:** all distinct API calls made by the frontend (paths, methods, and key payload field names for projects, chats, runs, router, providers, terminal, workflows, MCP, marketplace, connections, tools, usage, backups, and approvals) map to real backend routes and schemas.

### Implemented but unverified

- Live third-party model provider calls and real third-party MCP servers — tests use `httpx.MockTransport` and local fake/stub servers; this host has no Ollama/LM Studio instance, Docker, or remote MCP endpoint configured.
- Local model inference against a running Ollama/LM Studio server.
- GitHub write actions (create branch, commit file, open pull request) remain mock-tested; GitHub read-only calls were live-verified 11/11 against api.github.com (token never echoed or logged).

### Blocked on this host

- Sandboxed terminal execution: bubblewrap (`bwrap`) is not installed on this device and the kernel rejects user namespaces, and the runtime refuses to fall back to host execution — one-shot commands and interactive PTY sessions report `BLOCKED ON THIS HOST` here. One-shot and interactive PTY sandboxed execution are verified with real bubblewrap in Linux CI run 52107020206 (8 tests total: 6 one-shot + 2 real interactive PTY; PTY tests cover TTY input/output, project-scoped writes, host environment/path isolation, PID namespace, natural exit + SSE close, and explicit close). Only the fake-sandbox state-machine tests execute locally on Termux; a manual run on a supported Linux host with bubblewrap remains optional.

### Not implemented (and not claimed)

TLS tunnels/relays, full-disk encryption, automatic (unapproved) commit/push operations, auto-deploy to any cloud provider, full JavaScript/dev-server browser preview sandbox (a static sandboxed preview is implemented), native desktop installers/Tauri wrappers, computer use, untrusted extension runtime (a local plugin marketplace is implemented: catalog manifests, approval-gated install, disabled MCP registration, per-subject permission grants). A portable Linux source+bundle is built and smoke-tested in CI (`docs/PORTABLE-BUNDLE.md`). Remote access with bearer-token roles and per-owner resource isolation is implemented and was verified over a real LAN-IP socket on this host via `scripts/verify-lan.py` (79/79 checks on 2026-12-27; same script 79/79 in latest Linux CI run #511; earlier manual boundary run 22/22), with ownership scoping additionally covered by 8 backend tests, but remains unverified across two physical devices; see `docs/REMOTE-ACCESS.md`. GitHub read-only was live-verified 11/11 against api.github.com (writes mock-tested only); other external provider/MCP services were unavailable on this host. The security/reliability audit is in `docs/SECURITY-AUDIT.md`.

As implementation grows, each status should be updated only with verifiable code, reproducible tests and documented platform evidence.
