"""Local plugin marketplace: manifest catalog, approval-gated install, permission grants.

Trust model: the marketplace only scans a local directory of plugin.json manifests.
Plugins never execute code through the marketplace itself — an install may register
a disabled MCP server (whose connect and tool calls keep their own approvals) and
may declare requested tool permissions that a human grants explicitly through the
existing tool permission broker. There is no remote registry and no untrusted
extension runtime.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any

from app.approvals.service import ApprovalError, consume_approval
from app.core.audit import record_audit
from app.core.utils import json_dumps, json_loads, utc_now
from app.database.connection import get_connection
from app.mcp.service import (
    McpError,
    McpNotFoundError,
    _validate_command,
    _validate_url,
    create_server,
    update_server,
)
from app.tools.service import (
    PermissionError_,
    TOOL_MANIFESTS,
    list_tool_permissions,
    revoke_tool_permission,
    set_tool_permission,
)

PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+([-+][A-Za-z0-9.-]+)?$")
MAX_PERMISSIONS = 10
INSTALL_KIND = "plugin_install"
KNOWN_TOOLS = frozenset(tool["id"] for tool in TOOL_MANIFESTS)


class PluginError(Exception):
    """Base marketplace error (HTTP 400)."""


class PluginNotFoundError(PluginError):
    """Plugin id is unknown or not installed (HTTP 404)."""


class PluginConflictError(PluginError):
    """Plugin is already installed (HTTP 409)."""


class PluginApprovalRequiredError(PluginError):
    """A matching approved plugin_install approval is required (HTTP 403)."""


def plugin_dir() -> Path:
    raw = os.getenv("NEXUS_PLUGIN_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path(__file__).resolve().parents[3] / "plugins"


def install_payload(manifest: dict[str, Any]) -> dict[str, Any]:
    # Bind approval to every validated manifest field, not only the semantic
    # version. A local manifest can be edited without changing its version.
    canonical_manifest = {
        key: value for key, value in manifest.items() if key != "_source_path"
    }
    fingerprint = hashlib.sha256(json_dumps(canonical_manifest).encode("utf-8")).hexdigest()
    return {
        "plugin_id": manifest["id"],
        "version": manifest["version"],
        "manifest_sha256": fingerprint,
    }


def _validate_permissions(raw: Any) -> list[dict[str, str]]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_PERMISSIONS:
        raise PluginError(f"permissions must be a list of at most {MAX_PERMISSIONS} entries.")
    seen: set[str] = set()
    clean: list[dict[str, str]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise PluginError("Each permission entry must be an object.")
        tool_name = str(entry.get("tool_name", "")).strip()
        permission = str(entry.get("permission", "")).strip()
        if tool_name not in KNOWN_TOOLS and not tool_name.startswith("mcp:"):
            raise PluginError(f"Unknown tool in permissions: {tool_name or '(missing)'}.")
        if permission not in {"allow", "deny"}:
            raise PluginError("Permission must be 'allow' or 'deny'.")
        if tool_name in seen:
            continue
        seen.add(tool_name)
        clean.append({"tool_name": tool_name, "permission": permission})
    return clean


def _validate_mcp_block(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise PluginError("mcp must be an object.")
    name = " ".join(str(raw.get("name", "")).split())[:80]
    if not name:
        raise PluginError("The mcp block requires a name.")
    transport = str(raw.get("transport", "")).strip()
    if transport == "stdio":
        command, args = _validate_command(str(raw.get("command", "")), raw.get("args") or [])
        return {"name": name, "transport": "stdio", "command": command, "args": list(args), "url": ""}
    if transport == "http":
        url = _validate_url(str(raw.get("url", "")))
        return {"name": name, "transport": "http", "command": "", "args": [], "url": url}
    raise PluginError("mcp.transport must be 'stdio' or 'http'.")


def validate_manifest(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise PluginError("A plugin manifest must be a JSON object.")
    plugin_id = str(raw.get("id", "")).strip()
    if not PLUGIN_ID_RE.match(plugin_id):
        raise PluginError("id must match ^[a-z0-9][a-z0-9-]{1,40}$.")
    name = " ".join(str(raw.get("name", "")).split())[:80]
    if not name:
        raise PluginError("name is required.")
    version = str(raw.get("version", "")).strip()
    if not VERSION_RE.match(version):
        raise PluginError("version must look like MAJOR.MINOR.PATCH.")
    description = str(raw.get("description", ""))[:500]
    author = str(raw.get("author", ""))[:80]
    permissions = _validate_permissions(raw.get("permissions"))
    mcp = _validate_mcp_block(raw.get("mcp"))
    manifest: dict[str, Any] = {
        "id": plugin_id,
        "name": name,
        "version": version,
        "description": description,
        "author": author,
        "permissions": permissions,
        "mcp": mcp,
    }
    return manifest


def _read_manifest(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PluginError(f"Cannot read manifest: {exc}.") from exc
    raw = json_loads(text, None)
    if raw is None:
        raise PluginError("Manifest is not valid JSON.")
    return validate_manifest(raw)


def _manifest_paths(root: Path) -> list[Path]:
    paths = list(root.glob("*.json")) + list(root.glob("*/plugin.json"))
    return sorted(set(paths), key=lambda p: str(p))


def _installed_index() -> dict[str, dict[str, Any]]:
    with get_connection() as connection:
        rows = connection.execute("SELECT * FROM plugins ORDER BY installed_at").fetchall()
    return {row["id"]: _row_to_plugin(row) for row in rows}


def _row_to_plugin(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "version": row["version"],
        "description": row["description"],
        "author": row["author"],
        "source_path": row["source_path"],
        "manifest": json_loads(row["manifest_json"], {}),
        "mcp_server_id": row["mcp_server_id"],
        "status": row["status"],
        "installed_at": row["installed_at"],
        "updated_at": row["updated_at"],
    }


def scan_catalog() -> dict[str, Any]:
    root = plugin_dir()
    installed = _installed_index()
    catalog: list[dict[str, Any]] = []
    issues: list[dict[str, str]] = []
    if root.is_dir():
        for path in _manifest_paths(root):
            relative = str(path.relative_to(root))
            try:
                manifest = _read_manifest(path)
            except PluginError as exc:
                issues.append({"source": relative, "error": str(exc)})
                continue
            record = installed.get(manifest["id"])
            catalog.append(
                {
                    **manifest,
                    "source": relative,
                    "installed": record is not None,
                    "status": record["status"] if record else "available",
                    "mcp_server_id": record["mcp_server_id"] if record else None,
                    "approval_payload": install_payload(manifest),
                }
            )
    catalog.sort(key=lambda item: item["id"])
    return {
        "plugin_dir": str(root),
        "catalog": catalog,
        "issues": issues,
        "installed_count": len(installed),
        "trust_note": (
            "Local catalog only: no remote registry. Installing never executes plugin code; "
            "an MCP declaration is registered disabled and still requires mcp_connect/mcp_tool_call "
            "approvals, and tool permissions are granted explicitly per subject."
        ),
    }


def _find_manifest(plugin_id: str) -> dict[str, Any]:
    root = plugin_dir()
    if not root.is_dir() or not PLUGIN_ID_RE.match(plugin_id):
        raise PluginNotFoundError(f"Plugin '{plugin_id}' is not in the local catalog.")
    for path in _manifest_paths(root):
        try:
            manifest = _read_manifest(path)
        except PluginError:
            continue
        if manifest["id"] == plugin_id:
            manifest["_source_path"] = str(path)
            return manifest
    raise PluginNotFoundError(f"Plugin '{plugin_id}' is not in the local catalog.")


def get_installed(plugin_id: str) -> dict[str, Any]:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM plugins WHERE id = ?", (plugin_id,)).fetchone()
    if row is None:
        raise PluginNotFoundError(f"Plugin '{plugin_id}' is not installed.")
    return _row_to_plugin(row)


def install_plugin(plugin_id: str, approval_id: str | None) -> dict[str, Any]:
    manifest = _find_manifest(plugin_id)
    with get_connection() as connection:
        existing = connection.execute("SELECT id FROM plugins WHERE id = ?", (plugin_id,)).fetchone()
    if existing is not None:
        raise PluginConflictError(f"Plugin '{plugin_id}' is already installed.")
    try:
        consume_approval(approval_id, INSTALL_KIND, plugin_id, install_payload(manifest))
    except ApprovalError as exc:
        raise PluginApprovalRequiredError(
            f"{exc} Required approval: kind={INSTALL_KIND}, subject_id={plugin_id}, "
            f"payload={json_dumps(install_payload(manifest))}."
        ) from exc

    mcp = manifest.get("mcp")
    mcp_server_id: str | None = None
    if mcp:
        command, args = mcp["command"], list(mcp["args"])
        if command and not Path(command).is_absolute():
            source_dir = Path(manifest["_source_path"]).resolve().parent
            candidate = (source_dir / command).resolve()
            if candidate.exists():
                command = str(candidate)
        resolved_args: list[str] = []
        for arg in args:
            candidate_path = (Path(manifest["_source_path"]).resolve().parent / arg).resolve()
            if not Path(arg).is_absolute() and candidate_path.exists():
                resolved_args.append(str(candidate_path))
            else:
                resolved_args.append(arg)
        try:
            server = create_server(
                mcp["name"],
                mcp["transport"],
                command=command,
                args=resolved_args,
                url=mcp.get("url", ""),
                enabled=False,
            )
        except McpError as exc:
            raise PluginError(f"Could not register the plugin's MCP server: {exc}") from exc
        mcp_server_id = server["id"]

    now = utc_now()
    source_path = str(Path(manifest.pop("_source_path")).resolve())
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO plugins (id, name, version, description, author, source_path, manifest_json, mcp_server_id, status, installed_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'installed', ?, ?)
            """,
            (
                manifest["id"],
                manifest["name"],
                manifest["version"],
                manifest["description"],
                manifest["author"],
                source_path,
                json_dumps(manifest),
                mcp_server_id,
                now,
                now,
            ),
        )
        record_audit(
            connection,
            "plugin.install",
            manifest["id"],
            f"v{manifest['version']} mcp_server={mcp_server_id or 'none'}",
        )
    return get_installed(manifest["id"])


def set_plugin_enabled(plugin_id: str, enabled: bool) -> dict[str, Any]:
    record = get_installed(plugin_id)
    status = "installed" if enabled else "disabled"
    if record["mcp_server_id"]:
        try:
            update_server(record["mcp_server_id"], {"enabled": enabled})
        except McpNotFoundError:
            pass
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            "UPDATE plugins SET status = ?, updated_at = ? WHERE id = ?",
            (status, now, plugin_id),
        )
        record_audit(connection, "plugin.enable" if enabled else "plugin.disable", plugin_id, f"status={status}")
    return get_installed(plugin_id)


def uninstall_plugin(plugin_id: str) -> dict[str, Any]:
    record = get_installed(plugin_id)
    mcp_preserved = False
    if record["mcp_server_id"]:
        try:
            update_server(record["mcp_server_id"], {"enabled": False})
            mcp_preserved = True
        except McpNotFoundError:
            mcp_preserved = False
    with get_connection() as connection:
        connection.execute("DELETE FROM plugins WHERE id = ?", (plugin_id,))
        record_audit(
            connection,
            "plugin.uninstall",
            plugin_id,
            f"mcp_server_preserved={record['mcp_server_id'] or 'none'}",
        )
    return {
        "uninstalled": True,
        "plugin_id": plugin_id,
        "mcp_server_id": record["mcp_server_id"],
        "mcp_server_preserved": mcp_preserved,
        "note": "The linked MCP server record is kept (disabled) so server configuration is not silently destroyed.",
    }


def plugin_permission_report(plugin_id: str) -> dict[str, Any]:
    record = get_installed(plugin_id)
    requested = [dict(entry) for entry in record["manifest"].get("permissions", [])]
    grants = [
        grant
        for grant in list_tool_permissions()["permissions"]
        if grant["active"] and (grant.get("scope") or {}).get("plugin") == plugin_id
    ]
    for entry in requested:
        entry["grants"] = [
            {"subject_type": grant["subject_type"], "subject_id": grant["subject_id"], "permission": grant["permission"]}
            for grant in grants
            if grant["tool_name"] == entry["tool_name"] and grant["permission"] == entry["permission"]
        ]
    return {
        "plugin_id": plugin_id,
        "requested": requested,
        "grants": grants,
        "note": "Grants are subject-scoped (agent role or project), enforced by the tool permission broker, and attributed to this plugin via scope.",
    }


def grant_plugin_permission(
    plugin_id: str,
    subject_type: str,
    subject_id: str,
    tool_name: str,
    permission: str,
) -> dict[str, Any]:
    get_installed(plugin_id)
    try:
        return set_tool_permission(subject_type, subject_id, tool_name, permission, scope={"plugin": plugin_id})
    except PermissionError_ as exc:
        raise PluginError(str(exc)) from exc


def revoke_plugin_permission(plugin_id: str, permission_id: str) -> bool:
    get_installed(plugin_id)
    match = next(
        (grant for grant in list_tool_permissions()["permissions"] if grant["id"] == permission_id),
        None,
    )
    if match is None:
        raise PluginNotFoundError(f"Permission '{permission_id}' was not found.")
    if (match.get("scope") or {}).get("plugin") != plugin_id:
        raise PluginError(f"Permission '{permission_id}' does not belong to plugin '{plugin_id}'.")
    return revoke_tool_permission(permission_id)
