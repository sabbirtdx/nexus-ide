"""External service connections: GitHub reads and approval-gated repository writes, plus an honest catalog of unimplemented integrations."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from urllib.parse import quote

import httpx

from app.approvals.service import ApprovalError, consume_approval
from app.auth.principal import can_view_secret_metadata
from app.core.audit import record_audit
from app.core.settings import get_setting, set_setting
from app.core.utils import redact_text, truncate, utc_now
from app.core.vault import delete_credential, get_credential, list_credentials, store_credential
from app.database.connection import get_connection
from app.providers.http import build_http_client

GITHUB_API = "https://api.github.com"
STATE_KEY = "connections.github"
DISCONNECT_KIND = "credential_delete"
WRITE_KIND = "github_write"
MAX_COMMIT_BYTES = 512_000
REPO_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
BRANCH_FORBIDDEN = ("..", "~", "^", ":", "?", "*", "[", "\\", "@{", "//")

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


class ConnectionValidationError(ConnectionError_):
    """Raised for invalid write-operation input before any network call."""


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
    privileged = can_view_secret_metadata()
    state = get_setting(STATE_KEY, {}) or {}
    catalog: list[dict[str, object]] = [
        {
            "id": "github",
            "name": "GitHub",
            "category": "Code hosting",
            "state": "IMPLEMENTED WITH APPROVAL-GATED WRITES",
            "summary": (
                "Token validation, account profile, repository listing, plus explicit approval-gated writes: "
                "create branch, commit a file, open a pull request. Nothing runs without a fresh approval."
            ),
            "requires_key": True,
            "connected": hint is not None if privileged else False,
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
    github_state: dict[str, object] = {
        "connected": hint is not None if privileged else False,
        "key_hint": (hint or "") if privileged else "",
        "last_test": state.get("last_test") if privileged else None,
        "requires_network": True,
        "read_only": False,
        "write_actions": ["create_branch", "commit_file", "create_pull_request"] if privileged else [],
        "requirements": github_requirements() if privileged else None,
        "managed_by_admin": not privileged,
    }
    return {
        "connections": catalog,
        "github": github_state,
        "notes": [
            "GitHub supports read browsing plus approval-gated repository writes (create branch, commit file, open pull request).",
            "Every write requires a fresh 'github_write' approval bound to the exact action payload; nothing pushes or commits automatically.",
            "Deploys and releases are intentionally not implemented.",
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


async def _github_request(
    token: str,
    method: str,
    path: str,
    *,
    json_body: dict[str, object] | None = None,
    params: dict[str, object] | None = None,
) -> tuple[int, object]:
    try:
        async with build_http_client(read_seconds=30.0) as client:
            response = await client.request(
                method,
                f"{GITHUB_API}{path}",
                headers=_github_headers(token),
                json=json_body,
                params=params,
            )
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
    if response.status_code == 422:
        message = ""
        try:
            payload = response.json()
            if isinstance(payload, dict):
                message = str(payload.get("message") or "")
                errors = payload.get("errors")
                if errors:
                    message = f"{message} {json.dumps(errors)[:200]}"
        except ValueError:
            pass
        raise ConnectionValidationError(
            f"GitHub rejected the request (422): {truncate(redact_text(message), 300) or 'validation failed'}"
        )
    if response.status_code >= 400:
        raise ConnectionError_(f"GitHub request failed with status {response.status_code}.")
    if response.status_code == 204 or not response.content:
        return response.status_code, {}
    try:
        payload = response.json()
    except ValueError as exc:
        raise ConnectionError_("GitHub returned a non-JSON response.") from exc
    return response.status_code, payload


async def _github_get(token: str, path: str, params: dict[str, object] | None = None) -> tuple[int, object]:
    return await _github_request(token, "GET", path, params=params)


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
    return {"repos": repos, "count": len(repos), "read_only": True, "note": "Repository listing is read-only. Writes go through the separate approval-gated branch, commit, and pull-request endpoints."}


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


def _require_github_token() -> str:
    token = get_credential("github", "integration")
    if not token:
        raise ConnectionError_("GitHub is not connected. Add a personal access token first.")
    return token


def _validate_repo(repo: str) -> str:
    cleaned = repo.strip()
    if not REPO_PATTERN.match(cleaned):
        raise ConnectionValidationError("Repository must be in owner/name form, for example octocat/hello-world.")
    return cleaned


def _validate_branch(name: str, *, label: str = "Branch") -> str:
    cleaned = name.strip()
    if not cleaned or len(cleaned) > 200:
        raise ConnectionValidationError(f"{label} must be between 1 and 200 characters.")
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise ConnectionValidationError(f"{label} must not contain whitespace or control characters.")
    for token in BRANCH_FORBIDDEN:
        if token in cleaned:
            raise ConnectionValidationError(f"{label} must not contain '{token}'.")
    if cleaned.startswith("/") or cleaned.endswith("/") or cleaned.startswith("-") or cleaned.endswith(".lock"):
        raise ConnectionValidationError(f"{label} has an invalid format.")
    return cleaned


def _validate_path(path: str) -> str:
    cleaned = path.strip()
    if not cleaned or len(cleaned) > 500:
        raise ConnectionValidationError("File path must be between 1 and 500 characters.")
    if cleaned.startswith("/") or "\x00" in cleaned:
        raise ConnectionValidationError("File path must be relative and must not contain NUL bytes.")
    if ".." in cleaned.split("/"):
        raise ConnectionValidationError("File path must not contain '..' segments.")
    return cleaned


def _consume_write_approval(action: str, repo: str, fields: dict[str, object], approval_id: str | None) -> dict[str, object]:
    payload: dict[str, object] = {"action": action, "repo": repo, **fields}
    if not approval_id:
        raise ConnectionApprovalRequiredError(
            "GitHub writes require explicit approval. Create an approval with kind 'github_write', "
            f"subject_id '{repo}', and payload {json.dumps(payload, sort_keys=True)}."
        )
    try:
        consume_approval(approval_id, WRITE_KIND, repo, payload)
    except ApprovalError as exc:
        raise ConnectionApprovalRequiredError(str(exc)) from exc
    return payload


def _audit_write(repo: str, action: str, detail: str) -> None:
    with get_connection() as connection:
        record_audit(connection, "connection.github.write", repo, f"action={action} {detail}")


async def github_create_branch(repo: str, branch: str, base: str, approval_id: str | None) -> dict[str, object]:
    token = _require_github_token()
    clean_repo = _validate_repo(repo)
    clean_branch = _validate_branch(branch)
    clean_base = _validate_branch(base, label="Base branch")
    _consume_write_approval("create_branch", clean_repo, {"branch": clean_branch, "base": clean_base}, approval_id)

    _, ref = await _github_request(token, "GET", f"/repos/{clean_repo}/git/ref/heads/{quote(clean_base, safe='/')}")
    if not isinstance(ref, dict) or not isinstance(ref.get("object"), dict) or not isinstance(ref["object"].get("sha"), str):
        raise ConnectionError_("GitHub returned an unexpected base-branch ref payload.")
    base_sha = ref["object"]["sha"]

    _, created = await _github_request(
        token,
        "POST",
        f"/repos/{clean_repo}/git/refs",
        json_body={"ref": f"refs/heads/{clean_branch}", "sha": base_sha},
    )
    _audit_write(clean_repo, "create_branch", f"branch={clean_branch} base={clean_base}")
    created_ref = created.get("ref") if isinstance(created, dict) else None
    return {
        "action": "create_branch",
        "repo": clean_repo,
        "branch": clean_branch,
        "base": clean_base,
        "sha": base_sha,
        "ref": created_ref or f"refs/heads/{clean_branch}",
    }


async def github_commit_file(
    repo: str,
    path: str,
    message: str,
    content: str,
    branch: str,
    *,
    sha: str | None = None,
    approval_id: str | None = None,
) -> dict[str, object]:
    token = _require_github_token()
    clean_repo = _validate_repo(repo)
    clean_path = _validate_path(path)
    clean_branch = _validate_branch(branch)
    clean_message = message.strip()
    if not clean_message or len(clean_message) > 1000:
        raise ConnectionValidationError("Commit message must be between 1 and 1000 characters.")
    raw = content.encode("utf-8")
    if len(raw) > MAX_COMMIT_BYTES:
        raise ConnectionValidationError(f"File content must be {MAX_COMMIT_BYTES} bytes or fewer.")
    content_digest = hashlib.sha256(raw).hexdigest()
    _consume_write_approval(
        "commit_file",
        clean_repo,
        {
            "path": clean_path,
            "branch": clean_branch,
            "message": clean_message,
            "content_sha256": content_digest,
            "sha": sha,
        },
        approval_id,
    )

    body: dict[str, object] = {
        "message": clean_message,
        "content": base64.b64encode(raw).decode("ascii"),
        "branch": clean_branch,
    }
    if sha:
        body["sha"] = sha
    _, result = await _github_request(
        token,
        "PUT",
        f"/repos/{clean_repo}/contents/{quote(clean_path, safe='/')}",
        json_body=body,
    )
    _audit_write(clean_repo, "commit_file", f"path={clean_path} branch={clean_branch} sha256={content_digest[:16]}")
    commit = result.get("commit") if isinstance(result, dict) and isinstance(result.get("commit"), dict) else {}
    file_meta = result.get("content") if isinstance(result, dict) and isinstance(result.get("content"), dict) else {}
    return {
        "action": "commit_file",
        "repo": clean_repo,
        "path": clean_path,
        "branch": clean_branch,
        "message": clean_message,
        "content_sha256": content_digest,
        "commit_sha": commit.get("sha"),
        "file_sha": file_meta.get("sha"),
        "html_url": commit.get("html_url"),
    }


async def github_create_pull_request(
    repo: str,
    title: str,
    head: str,
    base: str,
    body: str = "",
    approval_id: str | None = None,
) -> dict[str, object]:
    token = _require_github_token()
    clean_repo = _validate_repo(repo)
    clean_title = title.strip()
    if not clean_title or len(clean_title) > 200:
        raise ConnectionValidationError("Pull request title must be between 1 and 200 characters.")
    clean_head = _validate_branch(head, label="Head branch")
    clean_base = _validate_branch(base, label="Base branch")
    clean_body = body.strip()
    if len(clean_body) > 4000:
        raise ConnectionValidationError("Pull request body must be 4000 characters or fewer.")
    _consume_write_approval(
        "create_pull_request",
        clean_repo,
        {"title": clean_title, "head": clean_head, "base": clean_base, "body": clean_body},
        approval_id,
    )

    _, created = await _github_request(
        token,
        "POST",
        f"/repos/{clean_repo}/pulls",
        json_body={"title": clean_title, "head": clean_head, "base": clean_base, "body": clean_body},
    )
    _audit_write(clean_repo, "create_pull_request", f"title={truncate(clean_title, 80)} head={clean_head} base={clean_base}")
    if not isinstance(created, dict):
        raise ConnectionError_("GitHub returned an unexpected pull request payload.")
    return {
        "action": "create_pull_request",
        "repo": clean_repo,
        "number": created.get("number"),
        "html_url": created.get("html_url"),
        "state": created.get("state"),
        "head": clean_head,
        "base": clean_base,
    }
