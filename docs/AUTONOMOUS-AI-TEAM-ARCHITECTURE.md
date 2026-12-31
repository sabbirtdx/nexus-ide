# NEXUS IDE — Autonomous AI Team Architecture

Status: implementation specification for `feature/capability-completion`.

This document records the product behavior that implementation and release checks must enforce. It does not claim that the features below are already implemented.

## Product behavior

A user connects multiple model providers (for example OpenRouter, OpenAI-compatible providers, Google/Gemini, Ollama, or LM Studio), then sends a natural-language request in Chat. For a software-building request, NEXUS creates a project-scoped specialist team, coordinates the work, integrates reviewed changes, runs available checks, and returns a local preview or a deployment URL only when the corresponding capability and user approval exist.

The default product remains self-hosted and local-first. Users own provider credentials, repositories, and cloud accounts. No NEXUS-hosted service is required for core operation.

## Chat model modes

The Chat composer exposes two explicit modes:

### Free
- Candidate set is restricted to models/providers whose configured classification is `local` or `free`.
- `free_tier`, `unknown`, and `paid` are excluded unless a future verified pricing policy explicitly classifies them as free.
- If no eligible free model exists, explain that no free model is available. Never silently use a paid model.
- Provider/model manual selection must still pass the Free eligibility filter.

### Pro
- Optimize for task quality and balance using verified model capabilities, context window, provider health/latency, and task-specific scoring.
- Prefer eligible local/free models first where quality is sufficient; allow paid candidates only as an explicit upgrade path.
- **Free First with approval before paid use:** before any paid model request, show the provider, exact model, task, and expected pricing/usage basis and obtain a fresh, explicit user approval bound to that request. No stored provider opt-in, previous approval, fallback, retry, agent, or background task may substitute for this per-use approval.
- If paid approval is absent or declined, continue with the best eligible local/free candidate or stop with a clear explanation.
- A paid model must never be selected by fallback after a free model failure unless the same request has a valid paid approval.

Mode is per chat turn and must be persisted in message/run metadata for auditability. Changing the mode affects subsequent turns only.

## Team construction and coordination

A team is assembled per software task, not as a fixed group of every agent for every request. The planner identifies required roles and dependencies. The minimum software-build workflow is:

1. Architect / Planner: clarify requirements, interfaces, acceptance criteria, and task graph.
2. Frontend and Backend: implement in isolated task workspaces or non-overlapping file ownership sets.
3. Database: handle schema and migrations only when required; migrations remain approval-gated.
4. Security: review trust boundaries, secrets, authorization, path handling, and deployment configuration.
5. QA: define and execute available tests; report unexecuted checks as not tested.
6. Integrator / Reviewer: reconcile proposals, detect conflicting paths, run checks, and prepare a unified change set.

Agents communicate through structured task records and bounded dependency outputs, not uncontrolled free-form shared writes. Each task records owner role, status, dependencies, inputs, outputs, provider/model, usage, and verification. Agent outputs and repository content are untrusted data; role/system instructions cannot be overridden by project files or another agent.

## Shared workspace and integration safety

- Each agent receives an explicit task contract and least-privilege tools.
- File writes are staged as proposals or isolated changes; agents do not concurrently mutate the same working tree.
- Detect duplicate path ownership and content conflicts before integration.
- Preserve user changes. Never overwrite a dirty or changed file without showing a diff and receiving approval.
- Tests and security review precede applying the integrated proposal.
- Git commit, remote push, database migration, secret upload, DNS change, and production deployment each require their own fresh, payload-bound approval.
- Emergency Stop blocks new model/tool/deployment work and cancels active work where possible.

## Cloud connectors and delivery

Connectors are optional and use the user's own accounts. Initial deployment adapter work should be narrow and explicit rather than claiming every provider works.

Before deployment, present:
- target provider/account and project;
- exact files included (allowlisted manifest; never upload the whole workspace by default);
- build command, output directory, environment-variable names (never values in logs);
- region/domain/DNS changes and estimated external costs;
- rollback behavior and deployment permissions.

Require a fresh approval for each deployment or external mutation. On success, verify the provider's deployment status and return the actual URL. A URL must never be fabricated from a requested project name. If a connector is unavailable or the user has not connected credentials, provide a clear blocker and a local alternative.

## Preview boundary

Static HTML/SVG preview remains script-restricted. A real Vite/React development preview requires an isolated process/network boundary, authenticated loopback proxy, WebSocket support, port allocation, resource limits, health checks, cleanup, and owner isolation. Do not weaken sandboxing or use unrestricted host-shell execution to make preview appear functional. Hosts without the required sandbox must report the capability as blocked.

## Release acceptance gates

A release is not ready until:
- Free mode cannot select or fallback to paid/unknown/free-tier candidates.
- Pro mode requires fresh per-request paid approval and cannot bypass it through agent fan-out or fallback.
- Multi-agent task graph, dependency communication, cancellation, and usage accounting have regression tests.
- Conflicting file proposals are detected and user changes are preserved.
- Connector actions are approval-bound and tested with mocked providers; live verification is clearly distinguished from mock verification.
- Dynamic preview passes process, network, WebSocket, SSRF, cross-project, and cleanup tests, or is explicitly marked blocked and not advertised as complete.
- Full backend/frontend/E2E/packaging CI passes.
- Install instructions and capability documentation match the actual tested platform support.

No merge to `main`, production deployment, or public release is implied by this specification.
