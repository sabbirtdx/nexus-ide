# NEXUS IDE — A–Z Master Product & Engineering Plan

**Founder:** Sabbir · **Tagline:** One prompt. A whole AI team.  
**Platforms:** PC + Android · **Runtime:** Full Local · **Status:** Incremental implementation; every shipped capability requires verification evidence.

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

## E — Technology proposal
- Frontend: React, TypeScript, Vite, React Router, CSS design tokens, Lucide icons.
- Runtime proposal: Python + FastAPI.
- Database: SQLite.
- Local model adapters: Ollama, llama.cpp server, LM Studio, OpenAI-compatible local endpoints.
- Tests: Vitest + Testing Library, Playwright, pytest.
- Desktop packaging: evaluate Tauri after runtime boundaries are stable.
- Android: browser/Termux compatibility first.
These are proposed choices, not existing implementations. Validate versions, licenses, and platform compatibility before adoption.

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

**Implemented foundation:** local project create/list/read, per-project UUID workspace directories, bounded directory listing, UTF-8 text preview, and user-approved file saves (1 MiB maximum). The workspace API rejects traversal, skips symlinks, hides `.env*` and selected dependency/cache directories, and uses SHA-256 preconditions plus atomic replacement for saves. AI-generated file proposals now use per-file approval and hash-guarded Apply; autonomous agent writes, file deletion, and terminal execution remain unimplemented.

## J — Orchestrator
Parse goal → inspect allowed project scope → plan → build dependency graph → estimate model/tool/budget needs → request protected approvals → execute → collect evidence → QA/review → final report. Persist every state transition with timestamp and actor. Retries are bounded and idempotency-aware.

## K — Task states
**Implemented foundation:** SQLite-backed task records and event history; bounded task listing; task detail; explicit approval; cancellation. New tasks start in `awaiting_approval`. Approval moves a task to `queued`; a separate Run locally action starts an in-process worker through the local-only model router. The worker persists text results/errors, supports async cancellation, and startup recovery marks interrupted running tasks failed. The New Task page can attach an existing project. Execution builds a bounded, secret-filtered source context using the workspace policy API and labels file content as untrusted before local inference. The frontend Task History displays results and polls active tasks. Task inference itself does not edit files or run terminal commands. A separate local-model proposal flow now generates structured, bounded file changes for completed project tasks; proposals are persisted as pending and require per-file approval plus a distinct Apply action. Apply uses the workspace SHA-256 precondition and records conflicts if the file changed. The review page shows a bounded line-by-line diff. Autonomous agent execution, terminal commands, and file deletion remain unimplemented.

Target lifecycle: `draft`, `planned`, `queued`, `running`, `waiting_approval`, `completed`, `failed`, `blocked`, `cancelled`. `not_tested` is an evidence state, never success.

## L — AI provider catalog
**Implemented foundation:** Ollama local adapter and OpenAI-compatible local adapter (LM Studio / llama.cpp) with loopback-only endpoint validation, connection status, bounded model discovery, and non-streaming chat inference with request timeouts and input/output bounds. The Models page switches between local providers, displays installed models, and sends direct inference tests. A unified local provider/model catalog and deterministic local-only model routing API are implemented; routing prefers Ollama by fixed priority unless a provider/model is explicitly requested. Approved text tasks use this router. It does not yet score task-specific capabilities or support coding tools.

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
Loopback binding by default; local session boundary; encrypted OS-backed secret storage where possible; redact secrets; strict CORS; CSRF protections as applicable; SSRF and path traversal defenses; symlink-aware path checks (POSIX writes use pinned directory descriptors and no-follow flags); command allowlists; sandbox/resource limits; prompt-injection defenses; explicit approval gates; audit trail; global emergency stop; dependency and disclosure process.

## R — Memory and knowledge
Project-scoped local memory, decisions, task summaries, incremental code index, source/line references, inspect/edit/export/delete controls. Exclude secrets and sensitive paths by default. Encrypted user-controlled backups.

## S — Usage and observability
Per-provider/model usage when available, local inference telemetry where available, per-task/project budget caps, rate/concurrency limits, estimates distinguished from actuals, correlation IDs, and secret-redacted diagnostics.

## T — Backup and recovery
Local versioned backup, integrity check, restore preview, conflict strategy. Include secrets only with explicit opt-in and encryption. No destructive restore without confirmation.

## U — Testing
Frontend: routes, themes, accessibility, responsive sizes, empty/error/offline states. Runtime: policy, state machine, router, adapters, proposal schema/path/secret validation, approval gates, stale-hash conflicts, symlink escape, path traversal, timeout, cancellation, recovery. E2E: create project → plan → approve → mocked execution → diff → evidence. Never call a paid API in tests unless explicitly configured.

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
PC OS minimum versions; desktop packaging; Android runtime feasibility; Python packaging; database migrations; per-OS sandbox; first local model; OS credential vault; backup encryption/retention; secure tunnel policy.

## Z — Current truth and first milestone
The repository foundation includes a React + TypeScript + Vite chat-first shell, separate routes, strict monochrome Light/Dark/System theme, responsive sidebar/drawer, Projects workspace, file explorer, and explicit hash-guarded save approval. The FastAPI runtime provides loopback-bound health/status, SQLite migrations, project registry, workspace APIs, and persistent approval-gated tasks. Local Ollama and OpenAI-compatible adapters, model discovery, deterministic local-only routing, and text inference are implemented. Completed project-linked tasks can generate structured local-model code proposals. Proposals are stored as pending, validated for path/type/credential risks, reviewed in a dedicated line-diff page, approved per file, and applied only through a separate user action with SHA-256 conflict checks. CI run #169 verified 60 backend tests and the frontend production build; the latest secret-filter regression test and documentation changes are awaiting the next CI run. Autonomous specialist agents, terminal execution, file deletion, task-graph orchestration, and Android real-device validation remain incomplete.


## Orchestrator milestone — read-only planning foundation

Implemented on `feat/frontend-foundation`:
- `POST /api/v1/orchestrator/plan` generates a bounded plan using an installed local model only.
- Planner output is validated as a dependency graph: 1–12 nodes, allowlisted specialist roles, unique safe IDs, valid dependencies, and cycle rejection.
- The response includes a topological execution order and explicit `read_only_plan`, `execution_enabled=false`, and `execution_started=false` markers.
- User prompt content is labelled untrusted in the planner prompt. The planner is instructed not to execute tools, edit files, run commands, or claim verification.
- Invalid model output is rejected. This section records the original read-only planner milestone; subsequent milestones below add persistence, specialist execution, and separate guarded terminal execution.

At this historical milestone, persistence and execution were not yet implemented. Current capabilities and remaining gaps are recorded in the later milestone sections; do not interpret this initial milestone snapshot as the current project status.


## Orchestrator persistence milestone

Added SQLite-backed plan persistence using migration `005_orchestrator_plans.sql`. Generated plans, bounded nodes, dependency lists, model metadata, topological order, and audit events are stored locally. Added plan list/detail endpoints and explicit approve/cancel transitions. At the time of this persistence milestone, approval only recorded consent and did not start agents. The later specialist-agent milestone adds a separate execution action; approval still never runs agents automatically.

The AI Agents page now submits a goal to the local planner and renders the validated dependency order. The current page shows the generated plan; persistent plan history endpoints are available but are not yet surfaced as a full history browser.

Latest verification: CI run #192 passed backend tests and frontend typecheck/production build for the read-only planner foundation. CI for the persistence milestone is tracked separately and must pass before calling it verified.


## Specialist-agent execution milestone

Implemented an approval-gated, dependency-aware local agent runner:
- A plan must first be approved; a separate Run agents action starts the run.
- One local model is selected for the run using the local-only router.
- Specialist nodes execute in validated topological order. Dependency reports are included as bounded, untrusted reference data for downstream agents.
- Each node report, status, error, provider/model, and run event is persisted in SQLite.
- A failed node marks remaining queued nodes blocked and fails the run.
- User cancellation stops the in-flight async inference and marks active/queued nodes cancelled.
- Runtime startup recovery marks interrupted queued/running agent runs failed.
- The frontend displays live run state, specialist reports, errors, cancellation, and execution event history.

**Current hard limits:** agents are report-only and have no filesystem, terminal, browser, network, or tool permissions. They cannot edit files or apply proposals. Up to two dependency-ready agents can run concurrently. One persisted run record exists per plan; retry increments its attempt and requeues only unsuccessful nodes while preserving successful reports. This is not full autonomous coding.

Latest CI run #216 passed backend tests and frontend typecheck/production build for the agent-run milestone.


## Project-aware agent context milestone

Plans may now be attached to an optional local project. The planner and specialist agents reuse the existing bounded workspace context collector, including text-file allowlists, sensitive-name and credential-marker filtering, file-count/byte limits, and untrusted-reference labelling. Project association is stored with the plan and becomes null if the project is removed. The AI Agents page includes an optional project selector.

Latest CI run #231 passed backend tests and frontend typecheck/production build for project-aware planning and agent context.


## Agent-run code proposal integration

Successful specialist-agent runs can now generate code proposals directly. Proposals are stored against the agent run (not represented as fake completed tasks), use the same path/type/secret validation and workspace snapshot checks as task proposals, and appear in the existing Proposal Review UI. Approval and Apply remain separate actions; Apply rechecks the original SHA-256 and records a conflict if the file changed. The new migration `008_agent_run_proposals.sql` preserves existing task proposals while adding run-backed proposal ownership.

Latest CI run #246 passed backend tests and frontend typecheck/production build for agent-run proposal generation and review.


## Guarded local terminal execution milestone

A project-scoped terminal request and review workflow is implemented:
- Commands are parsed into argv vectors and run without a host shell; executable names are allowlisted.
- Each request starts pending. Explicit approval and a separate Run action are required.
- Linux execution is fail-closed and requires both Bubblewrap and util-linux `prlimit`.
- Bubblewrap creates a fresh mount/PID/network/IPC/UTS namespace; only the selected project is persistently writable (with disposable /tmp), common system paths are read-only, HOME/TMP are isolated, and the sandbox has no network.
- CPU time (240 seconds), file size (64 MiB), open descriptors (128), wall time (300 seconds), and captured output (256 KiB) are bounded. Workspaces with hard-linked regular files are rejected to reduce host-file aliasing risk; the preflight scan is capped at 100,000 files.
- Cancellation kills the sandbox process group; interrupted running commands are marked failed on runtime startup.
- A separate Terminal page displays capability, exact command approval, status, output, and history.

Limitations: Windows and Android/Termux execution are deliberately disabled; no automatic fallback to a host shell exists. CI run #294 installed Bubblewrap and util-linux and passed a real isolated command test: the process wrote inside the selected project, could not see a host-only file or host home, and could not reach the network. Adversarial security review and validation on the target user device are still required. Memory and process-count cgroup limits are not yet configured.

Latest CI run #306: 111 backend tests passed, including real Bubblewrap isolation and proposal-linked verification checks; frontend TypeScript check and production build passed. The CI test is Linux-host evidence, not Windows or Android/Termux validation.


## Parallel specialist scheduling and retry milestone

Implemented with migration `010_orchestrator_run_retries.sql`:
- The scheduler launches up to two dependency-ready specialist agents concurrently.
- A node starts only after every declared dependency has succeeded.
- If one agent fails, active siblings are cancelled, the failed node is marked failed, and downstream/queued nodes are blocked.
- User cancellation stops the parent scheduler and all active specialist tasks.
- Failed or cancelled runs can be retried through `POST /api/v1/orchestrator/runs/{run_id}/retry`.
- Retry increments the persisted attempt number, requeues only failed/blocked/cancelled nodes, and preserves successful reports as dependency evidence.
- The AI Agents page shows the attempt number and exposes Retry unsuccessful agents.

Latest CI run #290 passed 109 backend tests and the frontend TypeScript check/production build. Real local-model concurrency and Windows/Android runtime validation remain outstanding.


## Proposal-linked QA evidence

Terminal command requests may optionally reference a code proposal. The backend accepts the link only when the proposal is already applied and belongs to the same project. The command remains pending until separately approved and run. The execution record stores the proposal reference, exact argv, exit code, bounded output, timestamps, and audit events. The Proposal Review page links applied proposals to the Terminal page, preselecting the project and proposal. A successful command is recorded as execution evidence; it does not automatically certify code correctness.
