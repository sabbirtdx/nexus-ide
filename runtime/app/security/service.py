"""Security center: global emergency stop, audit log access, and safe diagnostics."""

from __future__ import annotations

import os
import platform
import shutil
import sqlite3
import stat
import sys
from typing import Any

from app.backups.service import backup_status
from app.chats.service import cancel_all_chat_streams
from app.core.audit import record_audit
from app.core.config import settings
from app.core.settings import get_setting, set_setting
from app.core.utils import redact_text, truncate, utc_now
from app.core.vault import list_credentials
from app.database.connection import get_connection, get_data_dir, get_database_path, migration_versions
from app.orchestrator.service import active_run_ids, cancel_all_runs
from app.terminal.service import detect_sandbox, terminate_active_terminals
from app.workflows.service import active_workflow_run_ids, cancel_all_workflow_runs

STOP_KEY = "system.global_stop"
STOP_META_KEY = "system.global_stop_meta"


def is_global_stop() -> bool:
    return bool(get_setting(STOP_KEY, False))


def _counts() -> dict[str, Any]:
    with get_connection() as connection:
        pending_approvals = connection.execute("SELECT COUNT(*) AS count FROM approvals WHERE status = 'pending'").fetchone()["count"]
        pending_proposals = connection.execute("SELECT COUNT(*) AS count FROM proposals WHERE status = 'pending'").fetchone()["count"]
        audit_entries = connection.execute("SELECT COUNT(*) AS count FROM audit_logs").fetchone()["count"]
        failed_runs = connection.execute(
            "SELECT COUNT(*) AS count FROM task_runs WHERE status = 'failed' AND created_at >= datetime('now', '-7 days')"
        ).fetchone()["count"]
        failed_workflows = connection.execute(
            "SELECT COUNT(*) AS count FROM workflow_runs WHERE status = 'failed' AND created_at >= datetime('now', '-7 days')"
        ).fetchone()["count"]
        enabled_providers = connection.execute("SELECT COUNT(*) AS count FROM provider_configs WHERE enabled = 1").fetchone()["count"]
    return {
        "pending_approvals": pending_approvals,
        "pending_proposals": pending_proposals,
        "audit_entries": audit_entries,
        "failed_runs_last_7d": failed_runs,
        "failed_workflow_runs_last_7d": failed_workflows,
        "enabled_providers": enabled_providers,
    }


def _controls() -> list[dict[str, Any]]:
    sandbox = detect_sandbox()
    return [
        {
            "id": "approvals",
            "name": "Approval gating",
            "state": "IMPLEMENTED AND VERIFIED",
            "detail": "Applying proposals, deleting/renaming files, restoring or deleting backups, running terminal commands, MCP connections/tool calls, local Git commits and remote pushes, and credential deletion all require a single-use approval whose kind, subject, and payload must match exactly.",
        },
        {
            "id": "credential_vault",
            "name": "Encrypted credential vault",
            "state": "IMPLEMENTED",
            "detail": "API keys and tokens are encrypted at rest with AES-256-GCM. The API only ever returns masked hints. The vault key file is stored with owner-only permissions.",
        },
        {
            "id": "secret_redaction",
            "name": "Secret redaction",
            "state": "IMPLEMENTED",
            "detail": "Known secret values and common key/token patterns are redacted from audit details, error messages, and saved agent output.",
        },
        {
            "id": "terminal_sandbox",
            "name": "Terminal sandbox (bubblewrap)",
            "state": "AVAILABLE ON THIS HOST" if sandbox["available"] else "BLOCKED ON THIS HOST",
            "detail": sandbox["available"]
                and "bubblewrap probe succeeded. Commands are isolated with unshared namespaces, no network, read-only runtime/system prefixes, and write access limited to the project workspace. Commands still require explicit approval. Real bubblewrap integration tests run on Linux CI."
                or sandbox["reason"],
        },
        {
            "id": "network_policy",
            "name": "Provider network policy",
            "state": "IMPLEMENTED",
            "detail": "Custom remote endpoints must use HTTPS without embedded credentials. Link-local and cloud-metadata addresses (including IPv4-mapped IPv6) are rejected, and non-local hostnames that resolve to private, loopback, or reserved addresses are refused. Every provider, MCP, and GitHub HTTP request resolves and validates the hostname again at connection time, connects only to a validated IP literal from that answer, and preserves the original hostname for the Host header and TLS SNI/certificate verification, closing the DNS rebinding window. Local/LAN providers may use HTTP only on local/private targets.",
        },
        {
            "id": "emergency_stop",
            "name": "Global emergency stop",
            "state": "IMPLEMENTED",
            "detail": "Stops active agent runs, workflow runs, chat streams, one-shot sandboxed terminal processes, interactive PTY sessions, and OpenCode ACP sessions; blocks new execution and model calls until explicitly resumed.",
        },
        {
            "id": "audit_log",
            "name": "Local audit log",
            "state": "IMPLEMENTED",
            "detail": "Sensitive operations are recorded in a local SQLite audit table with automatic redaction. Export is available from this Center.",
        },
        {
            "id": "backups",
            "name": "Backup verification and encryption",
            "state": "IMPLEMENTED",
            "detail": "Backups support SHA-256 checksum checks, SQLite integrity verification, optional AES-GCM passphrase encryption, retention limits, and approval-gated restore with a pre-restore safety backup.",
        },
        {
            "id": "loopback_binding",
            "name": "Local-only runtime binding",
            "state": "IMPLEMENTED",
            "detail": "The runtime binds loopback by default and refuses non-loopback hosts unless NEXUS_REMOTE_ACCESS=1 and a strong NEXUS_ACCESS_TOKEN are configured. CORS is limited to local origins and trusted hosts are enforced; reverse-proxied loopback peers are not auto-trusted.",
        },
        {
            "id": "disk_encryption",
            "name": "Full data-at-rest encryption",
            "state": "NOT IMPLEMENTED",
            "detail": "Only vault credentials are encrypted. The main SQLite database, chat history, memory, and workspace files rely on device storage encryption.",
        },
        {
            "id": "multi_user_rbac",
            "name": "Multi-user accounts and RBAC",
            "state": "IMPLEMENTED AND VERIFIED",
            "detail": "Local accounts with scrypt-hashed passwords and opaque session tokens (stored only as SHA-256 digests), admin/editor/viewer roles, admin-only user management plus GitHub/MCP/backups/security endpoints and global configuration mutations, and per-owner resource scoping for projects/workspace, chats/messages/streams, memory, workflows/runs, proposals, approvals, terminal/orchestrator/agent runs, and usage/budgets (non-owners receive 404/not-found; legacy unowned rows remain admin/local-only). Provider key hints and GitHub connection metadata are redacted for non-admin sessions. Loopback remains the trusted local operator. Covered by automated tests including cross-user isolation and live LAN-IP role/session checks; sign in from Settings → Accounts.",
        },
        {
            "id": "remote_access",
            "name": "Authenticated remote access",
            "state": "IMPLEMENTED AND VERIFIED",
            "detail": "Opt-in non-loopback binding (NEXUS_REMOTE_ACCESS=1 + NEXUS_ACCESS_TOKEN, min 16 chars) with constant-time bearer-token enforcement for remote peers; NEXUS_READ_TOKEN is GET/HEAD-only and user sessions also work. Direct loopback without forwarding headers stays trusted; any Forwarded/X-Forwarded-*/X-Real-IP header on a loopback peer requires authentication, and NEXUS_DISABLE_LOOPBACK_BYPASS=1 removes the bypass. Verified by automated proxy/loopback tests, a 79/79 live LAN-IP check via scripts/verify-lan.py, and the same script over a runner LAN address in Linux CI; two physical devices remain untested. No TLS tunnel/relay is included — use a firewall, VPN, or HTTPS reverse proxy.",
        },
    ]


def _active_opencode_sessions() -> list[str]:
    try:
        from app.opencode_acp.service import active_session_ids
    except Exception:
        return []
    return active_session_ids()


def get_security_overview() -> dict[str, Any]:
    stop_active = is_global_stop()
    meta = get_setting(STOP_META_KEY, {}) or {}
    return {
        "global_stop": {
            "active": stop_active,
            "reason": meta.get("reason", "") if stop_active else "",
            "set_at": meta.get("set_at") if stop_active else None,
            "cleared_at": meta.get("cleared_at"),
        },
        "active": {
            "agent_runs": active_run_ids(),
            "workflow_runs": active_workflow_run_ids(),
            "opencode_sessions": _active_opencode_sessions(),
        },
        "counts": _counts(),
        "controls": _controls(),
        "notes": [
            "Only capabilities marked IMPLEMENTED or IMPLEMENTED AND VERIFIED are active.",
            "Blocked and not-implemented controls are listed so gaps are visible rather than hidden.",
        ],
    }


def list_audit_logs(
    *,
    action: str | None = None,
    limit: int = 200,
    before_id: int | None = None,
) -> list[dict[str, Any]]:
    limit = max(1, min(limit, 5000))
    clauses: list[str] = []
    params: list[Any] = []
    if action:
        clauses.append("action LIKE ? ESCAPE '\\'")
        escaped = action.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params.append(f"%{escaped}%")
    if before_id is not None:
        clauses.append("id < ?")
        params.append(before_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    with get_connection() as connection:
        rows = connection.execute(
            f"SELECT id, actor, action, target, detail, created_at FROM audit_logs {where} ORDER BY id DESC LIMIT ?",
            params,
        ).fetchall()
    return [
        {
            "id": row["id"],
            "actor": row["actor"],
            "action": row["action"],
            "target": row["target"],
            "detail": row["detail"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def get_diagnostics() -> dict[str, Any]:
    data_dir = get_data_dir()
    database_path = get_database_path()
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": ok, "detail": detail})

    writable = False
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        probe = data_dir / f".nexus-write-probe-{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        writable = True
    except OSError as exc:
        add("data_dir_writable", False, f"Data directory is not writable: {exc}")
    if writable:
        add("data_dir_writable", True, "Data directory is writable.")

    if os.name == "nt":
        add("local_data_permissions", True, "Windows file access is governed by the current user profile ACL.")
    else:
        try:
            data_mode = stat.S_IMODE(data_dir.stat().st_mode)
            database_mode = stat.S_IMODE(database_path.stat().st_mode)
            private = (data_mode & 0o077) == 0 and (database_mode & 0o077) == 0
            add(
                "local_data_permissions",
                private,
                f"Data directory mode {data_mode:04o}; database mode {database_mode:04o}; expected 0700/0600.",
            )
        except OSError as exc:
            add("local_data_permissions", False, f"Could not verify private data permissions: {exc}")

    sqlite_version = sqlite3.sqlite_version
    fts5 = False
    db_integrity = "unknown"
    try:
        with get_connection() as connection:
            row = connection.execute("PRAGMA quick_check").fetchone()
            db_integrity = str(row[0]) if row else "unknown"
            try:
                connection.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.fts_probe USING fts5(x)")
                fts5 = True
                connection.execute("DROP TABLE temp.fts_probe")
            except sqlite3.OperationalError:
                fts5 = False
    except sqlite3.Error as exc:
        db_integrity = f"error: {exc}"
    add("database_integrity", db_integrity == "ok", f"SQLite {sqlite_version}; quick_check: {truncate(db_integrity, 200)}")

    try:
        with get_connection() as connection:
            applied_row = connection.execute(
                "SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations"
            ).fetchone()
            applied_version = int(applied_row["version"]) if applied_row else 0
    except sqlite3.Error as exc:
        applied_version = -1
        add("schema_version", False, f"Could not read schema_migrations: {exc}")
    else:
        versions = migration_versions()
        latest_version = versions[-1] if versions else 0
        add(
            "schema_version",
            applied_version == latest_version,
            f"Applied schema version {applied_version}; latest migration is {latest_version}.",
        )

    add("sqlite_fts5", fts5, "FTS5 full-text indexing is available." if fts5 else "FTS5 is unavailable; memory/code search falls back to LIKE for memory and returns no code hits.")

    vault_key_path = data_dir / "vault.key"
    vault_exists = vault_key_path.exists()
    vault_mode_ok = True
    if vault_exists:
        try:
            vault_mode_ok = (vault_key_path.stat().st_mode & 0o077) == 0
        except OSError:
            vault_mode_ok = False
    add("vault_key", vault_exists and vault_mode_ok, "Vault key exists with owner-only permissions." if vault_exists and vault_mode_ok else ("Vault key exists but permissions are broader than 0600." if vault_exists else "Vault key is created on first credential save."))

    sandbox = detect_sandbox()
    add("terminal_sandbox", bool(sandbox["available"]), sandbox["reason"] if not sandbox["available"] else f"{sandbox['tool']} probe succeeded.")

    disk = shutil.disk_usage(str(data_dir))
    free_mb = disk.free // (1024 * 1024)
    add("storage", free_mb >= 50, f"{free_mb} MB free.")

    credentials = list_credentials()
    with get_connection() as connection:
        projects = connection.execute("SELECT COUNT(*) AS count FROM projects").fetchone()["count"]
        provider_enabled = connection.execute("SELECT COUNT(*) AS count FROM provider_configs WHERE enabled = 1").fetchone()["count"]
        db_size = database_path.stat().st_size if database_path.exists() else 0

    return {
        "generated_at": utc_now(),
        "runtime": {
            "app_version": settings.version,
            "python": sys.version.split()[0],
            "platform": sys.platform,
            "machine": platform.machine(),
        },
        "paths": {
            "data_dir": str(data_dir),
            "database": str(database_path),
            "database_bytes": db_size,
        },
        "checks": checks,
        "summary": {
            "projects": projects,
            "enabled_providers": provider_enabled,
            "stored_credentials": len(credentials),
            "sandbox_available": bool(sandbox["available"]),
            "global_stop": is_global_stop(),
        },
    }


async def trigger_global_stop(reason: str = "") -> dict[str, Any]:
    clean_reason = truncate(" ".join(reason.split()), 300) or "Manual emergency stop from Security Center."
    set_setting(STOP_KEY, True)
    set_setting(STOP_META_KEY, {"reason": clean_reason, "set_at": utc_now()})
    with get_connection() as connection:
        record_audit(connection, "security.stop_all", "runtime", clean_reason)
    chat_cancelled = cancel_all_chat_streams()
    terminal_stopped = terminate_active_terminals()
    # Import lazily to avoid the security <-> interactive terminal import cycle.
    from app.terminal.interactive import close_all_sessions
    interactive_stopped = await close_all_sessions(reason="emergency_stop")
    workflow_cancelled = await cancel_all_workflow_runs()
    from app.opencode_acp.service import cancel_all_opencode_sessions
    opencode_stopped = await cancel_all_opencode_sessions(reason="emergency_stop")
    run_cancelled = await cancel_all_runs()
    return {
        "stopped": {
            "agent_runs": run_cancelled,
            "opencode_sessions": opencode_stopped,
            "workflow_runs": workflow_cancelled,
            "chat_streams": chat_cancelled,
            "terminal_processes": terminal_stopped,
            "interactive_sessions": interactive_stopped,
        },
        "overview": get_security_overview(),
    }


def clear_global_stop() -> dict[str, Any]:
    previously_active = is_global_stop()
    meta = get_setting(STOP_META_KEY, {}) or {}
    set_setting(STOP_KEY, False)
    meta["cleared_at"] = utc_now()
    set_setting(STOP_META_KEY, meta)
    with get_connection() as connection:
        record_audit(connection, "security.stop_all.clear", "runtime", f"previously_active={previously_active}")
    return get_security_overview()


async def runtime_capabilities_snapshot() -> dict[str, Any]:
    sandbox = detect_sandbox()
    backup = backup_status()
    with get_connection() as connection:
        providers_enabled = connection.execute("SELECT COUNT(*) AS count FROM provider_configs WHERE enabled = 1").fetchone()["count"]
    return {
        "providers_enabled": providers_enabled,
        "sandbox_available": bool(sandbox["available"]),
        "sandbox_reason": sandbox["reason"],
        "terminal_supported": bool(sandbox["available"]),
        "backup_auto_enabled": backup["settings"]["auto_enabled"],
        "global_stop": is_global_stop(),
        "secret_redaction": True,
        "backup_free_bytes": backup["disk"]["free_bytes"],
    }
