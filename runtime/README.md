# NEXUS IDE Local Runtime

The runtime is the local application boundary between the browser workspace and future project, provider, orchestration, and agent modules.

## Current implementation

- FastAPI application with versioned API routes.
- Loopback-only default server binding.
- Host-header validation.
- Restricted CORS for the local Vite development origin.
- Health and runtime-status endpoints.
- SQLite migrations and persistent project/task records.
- Task creation, bounded listing, detail/event history, explicit approval, and cancellation.
- Task creation starts in `awaiting_approval`; approval only queues work. A separate Run locally action starts an in-process task using the local-only model router. If a project is selected, a bounded source snapshot (up to 12 files, 12 KiB each, 48 KiB total) is assembled through the workspace policy layer; environment, key, credential, token, and private-key-like files are excluded. File content is explicitly marked untrusted in the model prompt. Text responses and errors are persisted; cancellation cancels the in-flight async request; running tasks left by a runtime restart are marked failed on startup. Task execution does not write project files or run terminal commands.
- Loopback-only Ollama adapter: connection status, installed model discovery, and non-streaming local chat inference.
- Loopback-only OpenAI-compatible adapter for LM Studio / llama.cpp servers: model discovery and non-streaming chat completions.
- Unified local provider/model catalog and deterministic local-only routing. The router prefers Ollama by fixed priority unless a provider/model is explicitly requested. Approved task execution uses this router for local chat inference; task-type capability scoring is not implemented.
- AI code proposal workflow: a completed project-linked task can request structured proposals from the same installed local model. Proposals are bounded to 10 text files, path/type/secret-filtered, stored in SQLite as `pending`, and never written during generation. Each file requires a separate explicit approval and a separate Apply action. Apply uses the workspace write service and the original SHA-256 precondition; external file changes transition the proposal to `conflict`. The review UI shows a bounded line-by-line diff.

The runtime can execute explicitly approved prompts through installed local models and persist their text results. A separate code-proposal workflow can write files only after per-file user approval and a distinct Apply action. It is not yet a full autonomous coding agent: it does not execute terminal commands, delete files, or coordinate specialist agents.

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

By default, the SQLite database is stored at `~/.nexus-ide/nexus.sqlite3` and project workspaces are created under `~/.nexus-ide/workspaces`. Override these locations with `NEXUS_DATA_DIR` and `NEXUS_WORKSPACE_ROOT` before starting the runtime.

The API is intentionally bound to loopback. Do not expose it to a LAN or the public internet. Remote access requires a separately designed authenticated gateway and explicit security review.

## API

- `GET /api/v1/health`
- `GET /api/v1/runtime/status`
- `GET /api/v1/capabilities`
- `GET /api/v1/providers` (unified local provider catalog)
- `GET /api/v1/models` (unified installed local models)
- `POST /api/v1/models/route` (local-only model recommendation; never uses hosted fallback)
- `GET /api/v1/providers/ollama/status`
- `GET /api/v1/providers/ollama/models`
- `POST /api/v1/providers/ollama/chat`
- `GET /api/v1/providers/openai-compatible/status`
- `GET /api/v1/providers/openai-compatible/models`
- `POST /api/v1/providers/openai-compatible/chat`
- `GET /api/v1/projects`
- `POST /api/v1/projects`
- `GET /api/v1/projects/{project_id}`
- `GET /api/v1/projects/{project_id}/files`
- `GET /api/v1/projects/{project_id}/files/content?path=...`
- `PUT /api/v1/projects/{project_id}/files/content` (hash-guarded save)
- `GET /api/v1/tasks?limit=50`
- `POST /api/v1/tasks` (creates an approval-gated task)
- `GET /api/v1/tasks/{task_id}` (includes event history)
- `POST /api/v1/tasks/{task_id}/approve` (queues; does not execute)
- `POST /api/v1/tasks/{task_id}/execute` (starts approved local text inference)
- `POST /api/v1/tasks/{task_id}/cancel`
- `GET /api/v1/tasks/{task_id}/proposals`
- `POST /api/v1/tasks/{task_id}/proposals/generate` (local model only; stores pending proposals)
- `POST /api/v1/proposals/{proposal_id}/approve` (per-file approval; does not apply)
- `POST /api/v1/proposals/{proposal_id}/reject`
- `POST /api/v1/proposals/{proposal_id}/apply` (requires prior approval and original file hash match)

Interactive API documentation is available at `/docs` while the local runtime is running.

## Tests

```bash
pytest
```

Tests must be run in the target environment before any build or runtime claim is made.

- Unified local provider/model catalog and deterministic local-only model routing endpoints. Routing does not claim task-specific model capability scoring and never falls back to hosted providers.


## Orchestrator planning and approval

The local runtime exposes \`POST /api/v1/orchestrator/plan\`. Send a JSON body with \`prompt\` and optional local \`provider\` (\`ollama\` or \`openai_compatible\`), \`model\`, and \`project_id\`. The endpoint uses an installed local model, validates a dependency graph (1–12 nodes, allowlisted roles, unique IDs, valid dependencies, cycle rejection), and persists the plan, nodes, model metadata, project association, topological order, and audit events in SQLite.

API routes:
- \`POST /api/v1/orchestrator/plan\` — generate and persist a validated local-model plan.
- \`GET /api/v1/orchestrator/plans?limit=50\` — list recent plans (limit 1–100).
- \`GET /api/v1/orchestrator/plans/{plan_id}\` — read a plan and its audit events.
- \`POST /api/v1/orchestrator/plans/{plan_id}/approve\` — explicitly approve a plan; approval alone does not start execution.
- \`POST /api/v1/orchestrator/plans/{plan_id}/cancel\` — cancel a plan.
- \`POST /api/v1/orchestrator/plans/{plan_id}/execute\` — start a run for an approved plan using an installed local model.
- \`GET /api/v1/orchestrator/plans/{plan_id}/run\` — read the run for a plan.
- \`GET /api/v1/orchestrator/runs/{run_id}\` — read run status, node reports, and events.
- \`POST /api/v1/orchestrator/runs/{run_id}/cancel\` — cancel queued/running execution.
- \`POST /api/v1/orchestrator/runs/{run_id}/retry\` — retry unsuccessful nodes from a failed/cancelled run.

Migrations \`005_orchestrator_plans.sql\`, \`006_orchestrator_runs.sql\`, \`007_orchestrator_project_context.sql\`, and \`010_orchestrator_run_retries.sql\` store the plan lifecycle, specialist runs, optional project association, and retry attempt count.

## Specialist-agent execution

The scheduler launches up to two dependency-ready agents concurrently. A node starts only after all declared dependencies succeed. Downstream agents receive bounded dependency reports marked untrusted. If an agent fails, active siblings are cancelled, the failed node is marked failed, and queued dependents are blocked. User cancellation stops active inference. Runtime startup recovery marks interrupted runs failed.

Retry increments the attempt number and requeues only failed, blocked, or cancelled nodes; successful specialist reports are preserved. One run record is stored per plan, with retry attempts recorded on that run.

**Agent permission boundary:** agents only generate text reports using local inference. They do not have filesystem, terminal, browser, network, or tool access. They cannot edit or apply code. Code proposals are a separate review/approval workflow; terminal execution is separately approval-gated.

Latest CI run #290: 109 backend tests passed; frontend TypeScript check and production build passed. Real local-model concurrency testing and device-specific runtime validation remain outstanding.


## Project-aware plans

The planner request accepts optional `project_id`. The selected project is read through the existing workspace policy service and bounded source-context collector. Only approved text/source types are included; secret-like names and credential markers are excluded. Project files are explicitly treated as untrusted reference data. Specialist agents receive a bounded project snapshot and bounded dependency reports. Plans store the project association locally; deleting a project sets the plan's project reference to null.

Project context is read-only. It does not grant agents filesystem write, terminal, network, or tool permissions.


## Agent-run code proposals

Successful agent runs linked to a local project can generate proposals:
- `GET /api/v1/orchestrator/runs/{run_id}/proposals`
- `POST /api/v1/orchestrator/runs/{run_id}/proposals/generate`

Migration `008_agent_run_proposals.sql` allows a proposal to belong to exactly one completed task or successful agent run. Run-backed proposals reuse the existing safe path/type/credential validation, original-file snapshot, pending review, explicit approval, and SHA-256-guarded Apply workflow. They are displayed in the existing Proposal Review page at `/agents/runs/{run_id}/proposals`. No proposal is applied automatically.


## Guarded terminal commands

The local runtime exposes a project-scoped command workflow:
- `GET /api/v1/terminal/capabilities`
- `GET /api/v1/terminal/commands?project_id={project_id}`
- `POST /api/v1/projects/{project_id}/terminal/commands` with `{"command":"python -m pytest"}`
- `POST /api/v1/terminal/commands/{id}/approve`
- `POST /api/v1/terminal/commands/{id}/execute`
- `POST /api/v1/terminal/commands/{id}/cancel`

A command request is stored as pending and never runs on submission or approval alone. The executable name must be allowlisted; commands are parsed into argv and launched without a host shell. On Linux, execution requires Bubblewrap and util-linux `prlimit`. The sandbox mounts only the selected project persistently writable (plus disposable /tmp), mounts common system paths read-only, creates isolated /tmp, drops capabilities, unshares the network namespace, and receives bounded CPU time, file size, open descriptors, wall time, and captured output. Workspaces with hard-linked regular files are rejected by a bounded preflight scan (maximum 100,000 files). Cancellation kills the process group. Running executions are marked failed after runtime restart.

The Terminal UI is available at `/terminal`. Windows and Android/Termux are currently disabled, and the runtime never falls back to unrestricted host execution. CI run #294 installs Bubblewrap and util-linux and performs a real sandbox command: it verifies writes stay inside the selected project, host-only files/home are not visible, and outbound network access is unavailable. Adversarial security review and target-device validation remain required. Memory and process-count cgroup limits are not currently applied.

Latest CI run #294: 110 backend tests passed, including a real Bubblewrap integration test; frontend TypeScript check and production build passed. This proves the Linux CI environment only, not Windows or Android/Termux.


## Proposal-linked verification evidence

Terminal command creation accepts an optional `proposal_id`. The proposal must already be applied and belong to the selected project; otherwise the request is rejected. The terminal execution record preserves the proposal link, exact command argv, exit code, bounded output, timestamps, and events. Migration `011_terminal_proposal_evidence.sql` adds this relationship. Applied proposals in the Proposal Review page link to `/terminal?projectId=...&proposalId=...`.

The terminal command still requires separate approval and execution. A successful command is recorded as evidence that the command completed with exit code zero; it is not an automatic correctness certification.
