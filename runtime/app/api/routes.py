"""Runtime health, status, and capability endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Request

from app.core.config import settings

router = APIRouter(prefix="/api/v1")
API_VERSION = "2026.12-local"


def _capability_matrix() -> list[dict[str, Any]]:
    from app.terminal.service import detect_sandbox

    sandbox = detect_sandbox()
    return [
        {"id": "health_check", "name": "Health check", "state": "IMPLEMENTED AND VERIFIED", "group": "Runtime", "detail": "GET /api/v1/health reports liveness and version."},
        {"id": "runtime_status", "name": "Runtime status", "state": "IMPLEMENTED AND VERIFIED", "group": "Runtime", "detail": "Local loopback runtime status with uptime."},
        {"id": "crash_recovery", "name": "Startup crash recovery", "state": "IMPLEMENTED AND VERIFIED", "group": "Runtime", "detail": "Runs and workflow runs left queued/running by a killed process are failed on the next startup with an audit entry and honest runtime-restart error; pending workflow-gate approvals expire; workflow runs paused awaiting approval stay resumable after restart. Covered by tests."},
        {"id": "loopback_binding", "name": "Loopback-only binding", "state": "IMPLEMENTED", "group": "Security", "detail": "The runtime refuses non-loopback host binding unless the operator explicitly opts in with NEXUS_REMOTE_ACCESS=1 and a strong NEXUS_ACCESS_TOKEN (see remote_access)."},
        {"id": "remote_access", "name": "Remote access with token roles", "state": "IMPLEMENTED AND VERIFIED", "group": "Security", "detail": "Opt-in non-loopback binding requires NEXUS_REMOTE_ACCESS=1 and NEXUS_ACCESS_TOKEN (min 16 chars; CLI --host enforces the same rule). Non-loopback peers need an admin bearer token or NEXUS_READ_TOKEN (GET/HEAD only; 403 on mutations), or a user session token. Loopback is auto-trusted only for direct connections without Forwarded/X-Forwarded-*/X-Real-IP headers; proxied loopback requests must authenticate, and NEXUS_DISABLE_LOOPBACK_BYPASS=1 disables the loopback bypass entirely. Tokens are compared in constant time and never logged or returned. Verified by 4 automated proxy/loopback tests, 79/79 checks via scripts/verify-lan.py from the host LAN IP (192.0.0.4:8788), and the same script over a runner LAN address in Linux CI, covering SPA, tokens, roles, sessions, revocation, admin gates, redaction, owner-scoped resources, CORS, and proxy rejection; two physical devices are still unverified. No TLS tunnel/relay is included (use a firewall, VPN, or HTTPS reverse proxy)." },
        {"id": "multi_user_accounts", "name": "User accounts, sessions, and RBAC", "state": "IMPLEMENTED AND VERIFIED", "group": "Security", "detail": "Local accounts with three roles (admin, editor, viewer), scrypt password hashing, opaque bearer session tokens stored only as SHA-256 digests with a fixed TTL (NEXUS_SESSION_TTL_HOURS, default 12h, max 168h), login/logout, and admin-only user management (create, update role/display name/password/disabled, delete, revoke sessions; last enabled admin protected; password change or disable revokes sessions). In remote-access mode non-loopback peers may authenticate with a session token in addition to service tokens; viewer is GET/HEAD only, editor is blocked from user management, provider/credential config, backups, MCP, GitHub connections, security/audit, and emergency stop, admin can do everything. Non-admin sessions only see and access resources they own — projects, workspace files, chats/messages/streams, project memory and code index, workflows/runs, proposals, approvals, terminal runs/sessions, orchestrator runs/tasks, and agent runs (foreign resources answer 404, lists are filtered, and derive access through project ownership). Legacy unowned rows remain admin/local-only. Admin-only surfaces include users, MCP, backups, security/audit, GitHub connection management, and global configuration mutations (provider config, marketplace installs/permissions, router settings, tool permission overrides, usage budgets); provider key hints and GitHub connection metadata are redacted for non-admin sessions, and usage summaries/budget lists are scoped to the user's projects. Loopback stays the trusted local operator (zero-setup local-first UX). Covered by automated tests including cross-user ownership isolation; sign in from Settings → Accounts. Cross-device verification is still pending." },
        {"id": "sqlite_migrations", "name": "SQLite migrations", "state": "IMPLEMENTED", "group": "Runtime", "detail": "Ordered SQL migrations with FTS5 tables, applied exactly once."},
        {"id": "projects", "name": "Project management", "state": "IMPLEMENTED", "group": "Workspace", "detail": "Create, list, and read local projects with workspace folders."},
        {"id": "workspace", "name": "Workspace file operations", "state": "IMPLEMENTED AND VERIFIED", "group": "Workspace", "detail": "List, read, write with SHA-256 preconditions, search, create directories, directory import (POST /files/import), two-file diff (GET /files/diff), and approval-gated delete/rename — all covered by automated tests. The browser editor keeps multiple open files in tabs with per-tab drafts, basic syntax highlighting (JS/TS, Python, JSON, CSS, HTML, shell, SQL, YAML, Markdown), find/replace with match navigation, undo/redo, and line numbers."},
        {"id": "local_git_inspection", "name": "Local Git inspection", "state": "IMPLEMENTED AND VERIFIED", "group": "Workspace", "detail": "Project-scoped read-only Git status, local branch listing, and staged/unstaged diffs through /api/v1/git. Commands use argument arrays with no shell, project ownership checks, timeouts, bounded output, disabled external diff/textconv/fsmonitor, and secret/config/build-path exclusions. Project Workspace and specialist agents use the same bounded read-only inspection tools."},
        {"id": "local_git_commit", "name": "Approval-bound local Git commit", "state": "IMPLEMENTED AND VERIFIED", "group": "Workspace", "detail": "A user can preview staged changes, request a single-use git_write approval bound to project, branch, HEAD, index digest, staged diff digest, paths, and commit message, then create a local commit from the approved Git tree with a compare-and-swap branch update. Secret/config paths are rejected, the global emergency stop blocks commits, and the index is refreshed only if its snapshot remains unchanged. No remote push, force push, or deployment is performed."},
        {"id": "local_git_push", "name": "Approval-bound Git remote push", "state": "IMPLEMENTED AND VERIFIED", "group": "Workspace", "detail": "Remote push is a separate one-time git_write approval bound to the selected remote URL fingerprint, current branch, exact local HEAD SHA, and explicit branch-to-same-branch refspec. Only credential-free HTTPS URLs on GitHub, GitLab, and Bitbucket are supported; repository-local credential helpers and hooks are disabled, only user-global credential helpers may run, tags and force updates are disabled, and the emergency stop blocks push. CI verifies the approval and command boundary with a mocked transport; live credentials and a real third-party remote have not been tested."},
        {"id": "terminal_interactive_shell", "name": "Interactive shell sessions (streaming)", "state": "BLOCKED ON THIS HOST" if not sandbox["available"] else "IMPLEMENTED AND VERIFIED", "group": "Automation", "detail": "Approval-gated interactive PTY shell sessions inside bubblewrap (kind terminal_interactive, payload {project_id}): SSE output streaming with keep-alives, bounded input (4000 chars) and output (200 KB), idle timeout (600s), absolute timeout (3600s), max 4 concurrent sessions, audit entries on start/close, and shutdown cleanup. Session lifecycle, streaming, input, limits, and approval gates are covered by automated tests against a fake shell, and the real bwrap PTY path is verified in Linux CI where user namespaces are available (PTY input/output, project-scoped writes, host path/environment isolation, natural exit, SSE close event, and explicit close). There is no host-shell fallback by design."},
        {"id": "browser_preview_static", "name": "Browser preview (static, sandboxed)", "state": "IMPLEMENTED AND VERIFIED", "group": "Workspace", "detail": "GET /api/v1/projects/{id}/files/preview/{path} serves workspace HTML/CSS/JS/SVG/images for inline preview. The browser fetches previews with the runtime bearer header, injects a restrictive meta CSP into HTML, and renders it in a script-free iframe with sandbox=\"\" from a blob: URL; SVG previews render through <img> from a blob: URL. The SPA CSP allows frame-src 'self' blob:. JavaScript execution and dev-server previews are NOT provided — those remain listed as browser_preview_sandbox. Covered by automated tests and Playwright E2E." },
        {"id": "providers", "name": "AI provider connections", "state": "IMPLEMENTED BUT UNVERIFIED", "group": "AI", "detail": "Nine provider specifications with OpenAI-compatible, Ollama, Anthropic, and Gemini adapters. Unit tests use mocked HTTP transports; live loopback integration tests additionally drive the real OpenAI-compatible adapter over a real 127.0.0.1 HTTP socket (model discovery, connection test, non-streaming and SSE streaming chat, retry + model fallback, and honest error reporting for an unreachable server). Real Ollama/LM Studio/hosted provider services still require your own local service or keys and have not been exercised by the developer."},
        {"id": "credential_vault", "name": "Encrypted credential vault", "state": "IMPLEMENTED AND VERIFIED", "group": "Security", "detail": "AES-256-GCM at-rest storage; keys are never returned by the API, only masked hints."},
        {"id": "model_router", "name": "Model router", "state": "IMPLEMENTED AND VERIFIED", "group": "AI", "detail": "Deterministic scoring by task type, capabilities, allow/deny rules, budgets, paid opt-in, and local/free preference. Automatic fallback to the next eligible provider/model on retryable failures (never for manual selections). No hidden LLM routing."},
        {"id": "usage_budgets", "name": "Usage accounting and budgets", "state": "IMPLEMENTED AND VERIFIED", "group": "AI", "detail": "Token/cost events, estimated-cost flags, and global/project/task budgets that block calls before they exceed limits."},
        {"id": "chats", "name": "Persistent streaming chats", "state": "IMPLEMENTED AND VERIFIED", "group": "AI", "detail": "Searchable chat history, SSE streaming through the router, stop generation, regeneration, and chat-to-run handoff."},
        {"id": "agents", "name": "Specialist AI agents", "state": "IMPLEMENTED AND VERIFIED", "group": "AI", "detail": "Ten specialist roles execute through the routed model runtime with strict JSON contracts, persisted runs, and redacted outputs. On the capability-completion branch, agents can make at most four permission-checked read-only tool calls per run across workspace files, project memory, and local Git status/branches/diffs. File changes remain user-reviewed proposals; no autonomous terminal, MCP, Git write, or deployment actions. Provider execution is mocked in tests."},
        {"id": "opencode_acp", "name": "OpenCode ACP local coding agent", "state": "IMPLEMENTED BUT UNVERIFIED", "group": "AI", "detail": "Bounded stdio ACP client for the host OpenCode CLI with initialize/auth diagnostics, approval-bound sessions (paid_usage), incremental events/SSE stream, cancellation, timeouts, global-stop cleanup, isolated disposable workspace copy, fail-closed permission handling, and reviewable proposal creation. OpenCode shell/network/external-directory actions are denied; project changes still require proposal_apply approval. Executable protocol diagnostics are covered by fake-ACP tests and were live-checked against the installed OpenCode CLI (initialize/session/new, auth ready, configured model reported); authenticated model execution remains unverified until an approved session completes, and no host shell fallback exists."},
        {"id": "orchestrator", "name": "Autonomous multi-agent runs", "state": "IMPLEMENTED AND VERIFIED", "group": "AI", "detail": "Deterministic planner waves, dependency-aware wave execution (independent tasks run concurrently, capped by NEXUS_MAX_PARALLEL_TASKS), bounded retries of retryable provider failures (up to 3 attempts), persisted task events, cancellation, proposals, run memory, and reports. Mocked in tests only."},
        {"id": "proposals", "name": "Reviewable change proposals", "state": "IMPLEMENTED AND VERIFIED", "group": "Workspace", "detail": "Agent file changes are stored as proposals with unified diff preview, base-hash conflict detection, and approval-gated apply. Nothing is auto-written."},
        {"id": "approvals", "name": "Explicit approval system", "state": "IMPLEMENTED AND VERIFIED", "group": "Security", "detail": "Single-use approvals bound to kind, subject, and exact payload for destructive, paid, terminal, MCP, credential, local Git commit, remote push, workflow, and restore actions."},
        {"id": "memory", "name": "Project memory and code index", "state": "IMPLEMENTED AND VERIFIED", "group": "Knowledge", "detail": "FTS5 project memory with notes/reports/decisions, incremental codebase indexing, search, export, and per-project deletion."},
        {"id": "workflows", "name": "Reusable workflows", "state": "IMPLEMENTED AND VERIFIED", "group": "Automation", "detail": "Agent, condition, approval-gate, and command steps with persisted state, interval schedules, pause/resume on approvals, cancellation, and honest limitation notes."},
        {"id": "terminal", "name": "Sandboxed terminal", "state": "IMPLEMENTED AND VERIFIED" if sandbox["available"] else "BLOCKED ON THIS HOST", "group": "Automation", "detail": sandbox["available"] and "Bubblewrap isolation with project-only writes, no network, timeouts, output limits, and approval gating." or sandbox["reason"]},
        {"id": "backups", "name": "Local backups and restore", "state": "IMPLEMENTED AND VERIFIED", "group": "Data", "detail": "Consistent SQLite + workspace archives, optional AES-GCM passphrase encryption, checksum/integrity verification, automatic backups with retention, and approval-gated scoped restore with a pre-restore safety backup."},
        {"id": "tools", "name": "Tool manifests and permissions", "state": "IMPLEMENTED AND VERIFIED", "group": "Automation", "detail": "Per-role and per-project allow/deny overrides; workspace, memory, and local Git read tools (git.status, git.branches, git.diff) are permission-checked; builders may only propose file changes. Terminal and MCP are not exposed to the autonomous agent tool loop."},
        {"id": "mcp_stdio", "name": "MCP local stdio servers", "state": "IMPLEMENTED BUT UNVERIFIED", "group": "Tools", "detail": "Configure local stdio MCP servers, approve discovery, inspect tools, and approve individual tool calls over newline JSON-RPC. Verified against a mock MCP server in tests and against the shipped plugins/hello-mcp server spawned as a real stdio subprocess over loopback (initialize, tools/list, approval-gated tools/call); real third-party MCP servers are untested."},
        {"id": "mcp_http", "name": "MCP remote HTTP transport", "state": "IMPLEMENTED BUT UNVERIFIED", "group": "Tools", "detail": "Streamable HTTP JSON-RPC transport (initialize, tools/list, tools/call over POSTs) with SSRF-guarded URLs (HTTPS required off-loopback, link-local and metadata blocked) and the same mcp_connect/mcp_tool_call approval gates as stdio. Verified with mocked HTTP transports and against a real loopback HTTP JSON-RPC stub server (initialize, tools/list, approval-gated tools/call); no third-party MCP HTTP server has been exercised."},
        {"id": "plugin_marketplace", "name": "Plugin marketplace (local catalog)", "state": "IMPLEMENTED BUT UNVERIFIED", "group": "Tools", "detail": "Local directory catalog of plugin.json manifests (NEXUS_PLUGIN_DIR, default <repo>/plugins) with approval-gated install (kind plugin_install, payload {plugin_id, version}), enable/disable, and uninstall. Installing never executes plugin code: an mcp declaration registers a DISABLED MCP server whose connect/tool calls keep their own approvals, and declared tool permissions are granted explicitly per subject through the existing tool permission broker with scope attribution to the plugin. There is no remote registry, no network install source, and no arbitrary plugin code execution (see untrusted_extension_runtime). Covered by automated tests against temporary catalogs; no third-party plugins have been installed from real sources."},
        {"id": "github_connection", "name": "GitHub connection (read + approval-gated writes)", "state": "IMPLEMENTED AND VERIFIED", "group": "Connections", "detail": "Personal access token validation, profile, and repository listing, plus explicit approval-gated writes: create branch, commit a file, open a pull request (each bound to a single-use 'github_write' approval with exact payload). Live read-only checks against api.github.com passed 11/11 (connect profile, repo listing, connection test, masked overview; token never echoed or logged). GitHub write actions remain mock-tested only." },
        {"id": "security_center", "name": "Security Center and audit log", "state": "IMPLEMENTED AND VERIFIED", "group": "Security", "detail": "Control inventory, diagnostics, redacted audit log with export, and global emergency stop for agents, workflows, chats, and terminals."},
        {"id": "rate_limiting_and_headers", "name": "Rate limiting and security headers", "state": "IMPLEMENTED AND VERIFIED", "group": "Security", "detail": "Per-client sliding-window rate limiting (NEXUS_RATE_LIMIT_PER_MINUTE, default 600/min, health probes exempt) returning 429 with Retry-After, plus nosniff, deny-frame, no-referrer, COOP/CORP/permissions headers and a strict Content-Security-Policy on API responses."},
        {"id": "web_ui_hosting", "name": "Single-port website hosting", "state": "IMPLEMENTED AND VERIFIED", "group": "Runtime", "detail": "When a built Vite bundle exists (frontend/dist, override NEXUS_FRONTEND_DIST) the runtime serves it at the root URL with SPA fallback for client-side routes, content-hashed asset caching, a strict same-origin CSP on the HTML shell, dotfile/traversal rejection, and JSON 404s for missing assets. Static GET/HEAD requests stay reachable in remote-access mode (browser navigation cannot attach bearer headers) while every /api call still requires a valid token. The Vite dev server with HMR remains the development flow. Covered by automated tests."},
        {"id": "portable_linux_bundle", "name": "Portable Linux bundle", "state": "IMPLEMENTED AND VERIFIED", "group": "Runtime", "detail": "scripts/build-portable-bundle.sh packages the built frontend, runtime source, plugins, launcher (start.sh), desktop-entry template, and SHA256SUMS into nexus-ide-portable-<sha>.tar.gz. CI builds the archive, smoke-tests a clean extraction (first-run venv install, /api/v1/health, SPA shell and JS asset, /api/v1/capabilities), and uploads it as the nexus-ide-portable artifact. It is not a native installer: the target needs Python 3.11+ and network access on first run for pip install; Windows/macOS/Tauri installers are not built." },
        {"id": "cli", "name": "Local CLI", "state": "IMPLEMENTED", "group": "Runtime", "detail": "nexus-runtime start/status/stop/doctor/init/update/uninstall commands; uninstall preserves data unless explicitly purged."},
    ]


NOT_IMPLEMENTED = [
    "tls_tunnels_and_relay",
    "full_disk_encryption",
    "automatic_git_commits",
    "auto_deploy_github_vercel_netlify_cloudflare_supabase_firebase",
    "browser_preview_sandbox",
    "desktop_packaging_installer",
    "autonomous_agent_write_execution_and_terminal_tools",
    "computer_use",
    "untrusted_extension_runtime",
]


@router.get("/health", tags=["system"])
async def health() -> dict[str, str]:
    """Return a lightweight liveness response."""
    return {
        "status": "ok",
        "service": "nexus-ide-runtime",
        "version": settings.version,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/runtime/status", tags=["runtime"])
async def runtime_status(request: Request) -> dict[str, Any]:
    """Return the runtime process status without exposing local secrets."""
    started_at = getattr(request.app.state, "started_at", None)
    uptime_seconds = None
    if started_at is not None:
        import time

        uptime_seconds = round(max(0.0, time.monotonic() - started_at), 3)

    recovered = getattr(request.app.state, "recovered", None) or {"runs": 0, "workflow_runs": 0}
    integrity = getattr(request.app.state, "integrity", None)

    return {
        "status": "running",
        "mode": "local",
        "host": settings.host,
        "port": settings.port,
        "version": settings.version,
        "uptime_seconds": uptime_seconds,
        "recovered": recovered,
        "integrity": integrity,
    }


@router.get("/capabilities", tags=["system"])
async def capabilities() -> dict[str, Any]:
    """Truthful capability matrix with implemented, unverified, blocked, and missing features."""
    matrix = _capability_matrix()
    blocked = [item["id"] for item in matrix if item["state"] == "BLOCKED ON THIS HOST"]
    implemented = [item["id"] for item in matrix if item["state"] != "BLOCKED ON THIS HOST"]
    return {
        "api_version": API_VERSION,
        "version": settings.version,
        "implemented": implemented,
        "blocked": blocked,
        "not_implemented": NOT_IMPLEMENTED,
        "capabilities": matrix,
        "legacy_lists_note": "The `implemented` list names every capability that exists in code; inspect each item's `state` for verification level and `blocked` items for host limitations.",
    }
