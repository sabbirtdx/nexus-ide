"""External service connections: GitHub (read-only) and an honest catalog of unimplemented integrations."""

from __future__ import annotations

import httpx

from app.approvals.service import ApprovalError, consume_approval
from app.core.audit import record_audit
from app.core.settings import get_setting, set_setting
from app.core.utils import redact_text, truncate, utc_now
from app.core.vault import delete_credential, get_credential, list_credentials, store_credential
from app.database.connection import get_connection
from app.providers.http import build_http_client

GITHUB_API = "https://api.github.com"
STATE_KEY = "connections.github"
DISCONNECT_KIND = "credential_delete"

UNIMPLEMENTED_CONNECTIONS: list[dict[str, str]] = [
    {"id": "gitlab", "name": "GitLab", "category": "Code hosting", "summary": "Repository browsing and merge requests are not implemented."},
    {"id": "bitbucket", "name": "Bitbucket", "category": "Code hosting", "summary": "Repository browsing is not implemented."},
    {"id": "vercel", "name": "Vercel", "category": "Deployment", "summary": "Deployments are disabled: this runtime never deploys, pushes, or releases."},
    {"id": "netlify", "name": "Netlify", "category": "Deployment", "summary": "Deployments are disabled: this runtime never deploys, pushes, or releases."},
    {"id": "cloudflare", "name": "Cloudflare", "category": "Cloud", "summary": "DNS, Workers, and Pages management are not implemented."},
    {"id": "supabase", "name": "Supabase", "category": "Backend platform", "summary": "Project and database management are not implemented."},
    {"id": "firebase", "name": "Firebase", "category": "Backend platform", "summary": "Project, auth, and hosting management are not implemented."},
    {"id": "railway", "name": "Railway", "category": "Deployment", "summary": "Deployments are disabled and not implemented."},
    {"id": "docker", "name": "Docker", "category": "Containers", "summary": "Container daemon control is not implemented; sandboxed commands use bubblewrap when available."},
    {"id": "ssh_sftp", "name": "SSH / SFTP", "category": "Remote servers", "summary": "Remote shell and file transfer are not implemented."},
    {"id": "slack", "name": "Slack", "category": "Communication", "summary": "Messaging integrations are not implemented."},
    {"id": "google_drive", "name": "Google Drive", "category": "Storage", "summary": "File storage integrations are not implemented."},
]


class ConnectionError_(Exception):
    """Raised for connection configuration or provider failures."""


class ConnectionApprovalRequiredError(ConnectionError_):
    """Raised when a destructive connection action lacks approval."""


def _github_hint() -> str | None:
    for credential in list_credentials():
        if credential["kind"] == "integration" and credential["name"] == "github":
            return credential.get("key_hint") or ""
    return None


def github_requirements() -> dict[str, object]:
    return {"kind": DISCONNECT_KIND, "subject_id": "github", "payload": {"integration": "github"}}


def connections_overview() -> dict[str, object]:
    hint = _github_hint()
    state = get_setting(STATE_KEY, {}) or {}
    catalog: list[dict[str, object]] = [
        {
            "id": "github",
            "name": "GitHub",
            "category": "Code hosting",
            "state": "IMPLEMENTED READ-ONLY",
            "summary": "Token validation, account profile, and repository listing. No push, PR, issue, or file writes are implemented.",
            "requires_key": True,
            "connected": hint is not None,
        },
        {
            "id": "local_workspace",
            "name": "Local workspace",
            "category": "Built in",
            "state": "IMPLEMENTED",
            "summary": "Project folders under the workspace root with allowlisted read/write and approval-gated deletes/renames.",
            "requires_key": False,
            "connected": True,
        },
    ]
    for item in UNIMPLEMENTED_CONNECTIONS:
        catalog.append({**item, "state": "NOT IMPLEMENTED", "requires_key": True, "connected": False})
    return {
        "connections": catalog,
        "github": {
            "connected": hint is not None,
            "key_hint": hint or "",
            "last_test": state.get("last_test"),
            "requires_network": True,
            "read_only": True,
            "requirements": github_requirements(),
        },
        "notes": [
            "Only GitHub is implemented, and only for read-only account and repository listing.",
            "Remote push, deploy, and release actions are intentionally not implemented.",
            "No credentials are ever returned by the API; only a masked key hint is shown.",
        ],
    }


def _github_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "nexus-ide-local",
        "X-GitHub-Api-Version": "2022-11-28",
    }


async def _github_get(token: str, path: str, params: dict[str, object] | None = None) -> tuple[int, object]:
    try:
        async with build_http_client(read_seconds=20.0) as client:
            response = await client.get(f"{GITHUB_API}{path}", headers=_github_headers(token), params=params)
    except httpx.HTTPError as exc:
        raise ConnectionError_(f"Could not reach GitHub: {redact_text(str(exc))[:200]}") from exc
    if response.status_code == 401:
        raise ConnectionError_("GitHub rejected the token (401 Unauthorized).")
    if response.status_code == 403:
        remaining = response.headers.get("x-ratelimit-remaining")
        detail = " (rate limit reached)" if remaining == "0" else ""
        raise ConnectionError_(f"GitHub denied the request (403 Forbidden){detail}.")
    if response.status_code == 404:
        raise ConnectionError_("GitHub returned 404 Not Found for this request.")
    if response.status_code >= 400:
        raise ConnectionError_(f"GitHub request failed with status {response.status_code}.")
    try:
        payload = response.json()
    except ValueError as exc:
        raise ConnectionError_("GitHub returned a non-JSON response.") from exc
    return response.status_code, payload


def _profile_from_payload(payload: object) -> dict[str, object]:
    if not isinstance(payload, dict):
        raise ConnectionError_("GitHub returned an unexpected profile payload.")
    login = payload.get("login")
    if not isinstance(login, str) or not login:
        raise ConnectionError_("GitHub response did not include an account login.")
    return {
        "login": login,
        "name": payload.get("name") if isinstance(payload.get("name"), str) else "",
        "html_url": payload.get("html_url") if isinstance(payload.get("html_url"), str) else "",
        "public_repos": payload.get("public_repos") if isinstance(payload.get("public_repos"), int) else None,
    }


def _record_test(result: dict[str, object]) -> dict[str, object]:
    set_setting(STATE_KEY, {"last_test": result})
    return result


async def test_github() -> dict[str, object]:
    token = get_credential("github", "integration")
    if not token:
        raise ConnectionError_("GitHub is not connected. Add a personal access token first.")
    status, payload = await _github_get(token, "/user")
    profile = _profile_from_payload(payload)
    result = {"ok": True, "status": status, "tested_at": utc_now(), **profile}
    _record_test(result)
    return result


async def connect_github(token: str) -> dict[str, object]:
    cleaned = token.strip()
    if not cleaned or len(cleaned) > 500 or any(ch.isspace() for ch in cleaned):
        raise ConnectionError_("Provide a valid GitHub personal access token (single line, no spaces).")
    status, payload = await _github_get(cleaned, "/user")
    profile = _profile_from_payload(payload)
    stored = store_credential("github", "integration", cleaned)
    result = {"ok": True, "status": status, "tested_at": utc_now(), **profile}
    _record_test(result)
    with get_connection() as connection:
        record_audit(connection, "connection.github.connect", "github", f"login={profile['login']} key_hint={stored.get('key_hint', '')}")
    return {**result, "connected": True, "key_hint": stored.get("key_hint", "")}


async def list_github_repos(limit: int = 30) -> dict[str, object]:
    token = get_credential("github", "integration")
    if not token:
        raise ConnectionError_("GitHub is not connected. Add a personal access token first.")
    per_page = max(1, min(int(limit), 50))
    _, payload = await _github_get(token, "/user/repos", {"per_page": per_page, "sort": "updated", "affiliation": "owner,collaborator,organization_member"})
    if not isinstance(payload, list):
        raise ConnectionError_("GitHub returned an unexpected repository payload.")
    repos: list[dict[str, object]] = []
    for item in payload[:per_page]:
        if not isinstance(item, dict):
            continue
        repos.append(
            {
                "full_name": item.get("full_name", ""),
                "description": truncate(str(item.get("description") or ""), 200),
                "private": bool(item.get("private")),
                "html_url": item.get("html_url", ""),
                "default_branch": item.get("default_branch", ""),
                "updated_at": item.get("updated_at", ""),
            }
        )
    return {"repos": repos, "count": len(repos), "read_only": True, "note": "Repository listing is read-only. NEXUS IDE does not clone, push, or modify GitHub repositories."}


def disconnect_github(approval_id: str | None) -> dict[str, object]:
    payload = {"integration": "github"}
    if not approval_id:
        raise ConnectionApprovalRequiredError(
            "Disconnecting GitHub deletes its stored token. Create an approval with kind 'credential_delete', "
            "subject_id 'github', and payload {\"integration\": \"github\"}."
        )
    try:
        consume_approval(approval_id, DISCONNECT_KIND, "github", payload)
    except ApprovalError as exc:
        raise ConnectionApprovalRequiredError(str(exc)) from exc
    removed = delete_credential("github", "integration")
    set_setting(STATE_KEY, {})
    with get_connection() as connection:
        record_audit(connection, "connection.github.disconnect", "github", f"credential_removed={removed}")
    return {"disconnected": True, "credential_removed": removed}
