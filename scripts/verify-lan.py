#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class Abort(Exception):
    pass


class Response:
    def __init__(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body

    def json(self) -> Any:
        if not self.body:
            return None
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    def short(self) -> str:
        payload = self.json()
        detail = payload.get("detail") if isinstance(payload, dict) else None
        text = f"status={self.status}"
        if detail:
            text += f" detail={str(detail)[:160]}"
        return text


class Client:
    def __init__(self, base_url: str, timeout: float) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        headers: dict[str, str] | None = None,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
    ) -> Response:
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = None
        request_headers: dict[str, str] = {"Accept": "application/json"}
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        if token:
            request_headers["Authorization"] = f"Bearer {token}"
        if headers:
            request_headers.update(headers)
        request = urllib.request.Request(url, data=data, method=method, headers=request_headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return Response(
                    response.status,
                    {key.lower(): value for key, value in response.headers.items()},
                    response.read(),
                )
        except urllib.error.HTTPError as exc:
            return Response(
                exc.code,
                {key.lower(): value for key, value in exc.headers.items()},
                exc.read(),
            )
        except urllib.error.URLError as exc:
            raise RuntimeError(f"{method} {path} failed: {exc.reason}") from None


class Runner:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0

    def expect(self, name: str, condition: bool, detail: str = "") -> bool:
        if condition:
            self.passed += 1
            print(f"PASS {name}")
            return True
        self.failed += 1
        suffix = f" ({detail})" if detail else ""
        print(f"FAIL {name}{suffix}")
        return False

    def require(self, name: str, condition: bool, detail: str = "") -> None:
        if not self.expect(name, condition, detail):
            raise Abort(name)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify NEXUS IDE remote-access, RBAC, and ownership isolation over a LAN URL."
    )
    parser.add_argument("--base-url", required=True, help="Runtime URL as seen from this device, e.g. http://192.168.1.20:8765")
    parser.add_argument("--admin-token", default=os.getenv("NEXUS_ACCESS_TOKEN", ""), help="Admin token (or NEXUS_ACCESS_TOKEN)")
    parser.add_argument("--read-token", default=os.getenv("NEXUS_READ_TOKEN", ""), help="Optional read-only token (or NEXUS_READ_TOKEN)")
    parser.add_argument("--cors-origin", default="http://127.0.0.1:5173", help="Allowed CORS origin (empty string skips this check)")
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--skip-spa", action="store_true", help="Skip the no-token SPA shell check if the frontend is not built")
    parser.add_argument("--cleanup-users", action="store_true", help="Delete the temporary test accounts at the end")
    parser.add_argument("--keep-budgets", action="store_true", help="Leave the temporary project budgets in place")
    args = parser.parse_args()

    if not (args.base_url.startswith("http://") or args.base_url.startswith("https://")):
        print("--base-url must start with http:// or https://", file=sys.stderr)
        return 2
    if len(args.admin_token) < 16:
        print("Provide an admin token via NEXUS_ACCESS_TOKEN or --admin-token (min 16 chars).", file=sys.stderr)
        return 2

    client = Client(args.base_url, args.timeout)
    runner = Runner()
    admin = args.admin_token
    read = args.read_token
    created_users: list[str] = []
    created_budgets: list[str] = []
    cleanup_errors: list[str] = []

    try:
        response = client.request("GET", "/api/v1/health")
        runner.expect("health rejects unauthenticated remote requests", response.status == 401, response.short())

        response = client.request("GET", "/api/v1/auth/status")
        status_payload = response.json() if isinstance(response.json(), dict) else {}
        runner.expect("auth status is publicly readable", response.status == 200, response.short())
        runner.expect(
            "auth status advertises admin/editor/viewer roles",
            set(status_payload.get("roles", [])) == {"admin", "editor", "viewer"},
            str(status_payload.get("roles")),
        )

        if args.skip_spa:
            print("SKIP SPA shell check (--skip-spa)")
        else:
            spa = client.request("GET", "/")
            csp = spa.headers.get("content-security-policy", "")
            runner.expect(
                "SPA shell is reachable without a token and carries a CSP",
                spa.status == 200 and "default-src" in csp,
                spa.short(),
            )

        health = client.request("GET", "/api/v1/health", token=admin)
        runner.expect(
            "admin bearer token reaches health",
            health.status == 200 and (health.json() or {}).get("status") == "ok",
            health.short(),
        )
        runner.expect(
            "security headers are present on API responses",
            health.headers.get("x-content-type-options") == "nosniff",
            str(health.headers.get("x-content-type-options")),
        )

        alt_health = client.request("GET", "/api/v1/health", headers={"X-Nexus-Token": admin})
        runner.expect("X-Nexus-Token admin authentication works", alt_health.status == 200, alt_health.short())

        admin_me = client.request("GET", "/api/v1/auth/me", token=admin)
        admin_me_payload = admin_me.json() if isinstance(admin_me.json(), dict) else {}
        runner.expect(
            "admin token resolves to the admin role",
            admin_me.status == 200 and admin_me_payload.get("role") == "admin",
            admin_me.short(),
        )

        if read:
            read_health = client.request("GET", "/api/v1/health", token=read)
            runner.expect("read-only token can read health", read_health.status == 200, read_health.short())
            read_write = client.request(
                "POST",
                "/api/v1/projects",
                token=read,
                json_body={"name": "lan-read-token-should-not-exist"},
            )
            runner.expect("read-only token cannot create projects", read_write.status == 403, read_write.short())
        else:
            print("SKIP read-only token checks (set NEXUS_READ_TOKEN or --read-token)")

        evil = client.request(
            "OPTIONS",
            "/api/v1/health",
            headers={"Origin": "https://evil.invalid", "Access-Control-Request-Method": "GET"},
        )
        runner.expect(
            "CORS preflight rejects an unknown origin",
            evil.status == 400 and "access-control-allow-origin" not in evil.headers,
            evil.short(),
        )
        if args.cors_origin:
            good = client.request(
                "OPTIONS",
                "/api/v1/health",
                headers={"Origin": args.cors_origin, "Access-Control-Request-Method": "GET"},
            )
            runner.expect(
                "CORS preflight allows the configured origin",
                200 <= good.status < 300 and good.headers.get("access-control-allow-origin") == args.cors_origin,
                good.short(),
            )

        suffix = secrets.token_hex(4)
        password = "Lan-" + secrets.token_urlsafe(18)

        def create_account(label: str, role: str) -> tuple[str, dict[str, Any]]:
            username = f"lan_{label}_{suffix}"
            created = client.request(
                "POST",
                "/api/v1/auth/users",
                token=admin,
                json_body={"username": username, "password": password, "role": role, "display_name": f"LAN Check {label}"},
            )
            payload = created.json() if isinstance(created.json(), dict) else {}
            runner.require(
                f"admin creates {label} account",
                created.status == 201 and payload.get("role") == role and bool(payload.get("id")),
                created.short(),
            )
            created_users.append(payload["id"])
            return username, payload

        def login(label: str, username: str, role: str) -> tuple[str, dict[str, Any]]:
            result = client.request("POST", "/api/v1/auth/login", json_body={"username": username, "password": password})
            payload = result.json() if isinstance(result.json(), dict) else {}
            token = payload.get("token", "")
            user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
            runner.require(
                f"{label} login succeeds with the expected role",
                result.status == 200 and bool(token) and user.get("role") == role,
                result.short(),
            )
            return token, user

        username_a, user_a = create_account("editor_a", "editor")
        username_b, user_b = create_account("editor_b", "editor")
        username_v, user_v = create_account("viewer", "viewer")

        users_list = client.request("GET", "/api/v1/auth/users", token=admin)
        listed_ids = {item.get("id") for item in users_list.json()} if users_list.status == 200 and isinstance(users_list.json(), list) else set()
        runner.expect(
            "admin lists the created accounts",
            users_list.status == 200 and {user_a["id"], user_b["id"], user_v["id"]} <= listed_ids,
            users_list.short(),
        )

        bad_login = client.request(
            "POST",
            "/api/v1/auth/login",
            json_body={"username": username_a, "password": password + "-wrong"},
        )
        runner.expect("login rejects a wrong password", bad_login.status == 401, bad_login.short())

        token_a, _ = login("editor A", username_a, "editor")
        token_b, _ = login("editor B", username_b, "editor")
        token_v, _ = login("viewer", username_v, "viewer")

        me_a = client.request("GET", "/api/v1/auth/me", token=token_a)
        me_a_payload = me_a.json() if isinstance(me_a.json(), dict) else {}
        runner.expect(
            "editor session resolves to its account",
            me_a.status == 200 and me_a_payload.get("username") == username_a and me_a_payload.get("role") == "editor",
            me_a.short(),
        )

        for label, path, method, body in [
            ("user administration", "/api/v1/auth/users", "GET", None),
            ("MCP servers", "/api/v1/mcp/servers", "GET", None),
            ("backups", "/api/v1/backups", "GET", None),
            ("security center", "/api/v1/security/overview", "GET", None),
            ("GitHub connection requirements", "/api/v1/connections/github/requirements", "GET", None),
            ("router settings mutation", "/api/v1/router/settings", "PUT", {"blocked_providers": []}),
            ("marketplace installation", "/api/v1/marketplace/plugins/hello-mcp/install", "POST", {}),
            ("usage budget mutation", "/api/v1/usage/budgets", "PUT", {"scope": "project", "scope_id": "x", "limit_usd": 1.0}),
            ("tool permission mutation", "/api/v1/tools/permissions", "POST", {"subject_type": "agent_role", "subject_id": "architect", "tool_name": "workspace.read", "permission": "allow"}),
        ]:
            blocked = client.request(method, path, token=token_a, json_body=body)
            runner.expect(f"editor is blocked from {label}", blocked.status == 403, blocked.short())

        editor_conn = client.request("GET", "/api/v1/connections", token=token_a)
        editor_conn_payload = editor_conn.json() if isinstance(editor_conn.json(), dict) else {}
        editor_github = editor_conn_payload.get("github") if isinstance(editor_conn_payload.get("github"), dict) else {}
        runner.expect(
            "non-admin GitHub connection metadata is redacted",
            editor_conn.status == 200
            and editor_github.get("managed_by_admin") is True
            and editor_github.get("requirements") is None
            and editor_github.get("write_actions") == []
            and editor_github.get("key_hint") == ""
            and editor_github.get("connected") is False,
            editor_conn.short(),
        )

        admin_conn = client.request("GET", "/api/v1/connections", token=admin)
        admin_conn_payload = admin_conn.json() if isinstance(admin_conn.json(), dict) else {}
        admin_github = admin_conn_payload.get("github") if isinstance(admin_conn_payload.get("github"), dict) else {}
        runner.expect(
            "admin GitHub connection metadata remains available",
            admin_conn.status == 200
            and admin_github.get("managed_by_admin") is False
            and isinstance(admin_github.get("requirements"), dict),
            admin_conn.short(),
        )

        for label, path in [
            ("router settings", "/api/v1/router/settings"),
            ("marketplace catalog", "/api/v1/marketplace"),
            ("tools catalog", "/api/v1/tools"),
            ("usage budgets", "/api/v1/usage/budgets"),
            ("connections overview", "/api/v1/connections"),
        ]:
            readable = client.request("GET", path, token=token_a)
            runner.expect(f"editor can read {label}", readable.status == 200, readable.short())

        project_a_resp = client.request("POST", "/api/v1/projects", token=token_a, json_body={"name": f"LAN Check A {suffix}"})
        project_a = project_a_resp.json() if isinstance(project_a_resp.json(), dict) else {}
        runner.require(
            "editor A creates owned project A",
            project_a_resp.status == 201 and bool(project_a.get("id")) and project_a.get("owner_id") == user_a["id"],
            project_a_resp.short(),
        )
        project_b_resp = client.request("POST", "/api/v1/projects", token=token_b, json_body={"name": f"LAN Check B {suffix}"})
        project_b = project_b_resp.json() if isinstance(project_b_resp.json(), dict) else {}
        runner.require(
            "editor B creates owned project B",
            project_b_resp.status == 201 and bool(project_b.get("id")) and project_b.get("owner_id") == user_b["id"],
            project_b_resp.short(),
        )
        pid_a = project_a["id"]
        pid_b = project_b["id"]

        list_a = client.request("GET", "/api/v1/projects", token=token_a)
        ids_a = {item.get("id") for item in list_a.json()} if list_a.status == 200 and isinstance(list_a.json(), list) else set()
        list_b = client.request("GET", "/api/v1/projects", token=token_b)
        ids_b = {item.get("id") for item in list_b.json()} if list_b.status == 200 and isinstance(list_b.json(), list) else set()
        list_admin = client.request("GET", "/api/v1/projects", token=admin)
        ids_admin = {item.get("id") for item in list_admin.json()} if list_admin.status == 200 and isinstance(list_admin.json(), list) else set()
        runner.expect("project lists are owner-filtered", pid_a in ids_a and pid_b not in ids_a and pid_b in ids_b and pid_a not in ids_b, f"A={sorted(ids_a)} B={sorted(ids_b)}")
        runner.expect("admin project list is unscoped", {pid_a, pid_b} <= ids_admin, str(sorted(ids_admin)))

        owner_get = client.request("GET", f"/api/v1/projects/{pid_a}", token=token_a)
        foreign_get = client.request("GET", f"/api/v1/projects/{pid_a}", token=token_b)
        runner.expect("owner reads own project", owner_get.status == 200, owner_get.short())
        runner.expect("foreign project detail returns 404", foreign_get.status == 404, foreign_get.short())

        write_file = client.request(
            "PUT",
            f"/api/v1/projects/{pid_a}/files/content",
            token=token_a,
            json_body={"path": "lan-check.txt", "content": f"secret-{suffix}", "expected_sha256": None},
        )
        runner.expect("owner writes a workspace file", write_file.status == 200, write_file.short())
        runner.expect(
            "foreign workspace listing is denied",
            client.request("GET", f"/api/v1/projects/{pid_a}/files", token=token_b).status == 404,
        )
        runner.expect(
            "foreign workspace file read is denied",
            client.request("GET", f"/api/v1/projects/{pid_a}/files/content", token=token_b, params={"path": "lan-check.txt"}).status == 404,
        )
        runner.expect(
            "foreign workspace file write is denied",
            client.request(
                "PUT",
                f"/api/v1/projects/{pid_a}/files/content",
                token=token_b,
                json_body={"path": "lan-check.txt", "content": "tampered", "expected_sha256": None},
            ).status == 404,
        )
        own_file = client.request("GET", f"/api/v1/projects/{pid_a}/files/content", token=token_a, params={"path": "lan-check.txt"})
        runner.expect(
            "owner reads unchanged workspace file",
            own_file.status == 200 and (own_file.json() or {}).get("content") == f"secret-{suffix}",
            own_file.short(),
        )

        memory_resp = client.request(
            "POST",
            "/api/v1/memory",
            token=token_a,
            json_body={"project_id": pid_a, "title": "LAN note", "content": f"memory-{suffix}", "kind": "note"},
        )
        memory = memory_resp.json() if isinstance(memory_resp.json(), dict) else {}
        runner.require("owner creates project memory", memory_resp.status == 201 and bool(memory.get("id")), memory_resp.short())
        memory_id = memory["id"]
        runner.expect(
            "foreign memory list is denied",
            client.request("GET", "/api/v1/memory", token=token_b, params={"project_id": pid_a}).status == 404,
        )
        runner.expect(
            "foreign memory entry is denied",
            client.request("GET", f"/api/v1/memory/{memory_id}", token=token_b).status == 404,
        )
        own_memory = client.request("GET", f"/api/v1/memory/{memory_id}", token=token_a)
        runner.expect("owner reads own memory entry", own_memory.status == 200, own_memory.short())

        chat_resp = client.request("POST", "/api/v1/chats", token=token_a, json_body={"project_id": pid_a, "title": "LAN chat"})
        chat = chat_resp.json() if isinstance(chat_resp.json(), dict) else {}
        runner.require("owner creates a project chat", chat_resp.status == 201 and bool(chat.get("id")), chat_resp.short())
        chat_id = chat["id"]
        runner.expect("foreign chat detail returns 404", client.request("GET", f"/api/v1/chats/{chat_id}", token=token_b).status == 404)
        runner.expect(
            "foreign chat rename returns 404",
            client.request("PATCH", f"/api/v1/chats/{chat_id}", token=token_b, json_body={"title": "tampered"}).status == 404,
        )
        runner.expect(
            "foreign chat message send returns 404",
            client.request("POST", f"/api/v1/chats/{chat_id}/messages", token=token_b, json_body={"content": "tampered"}).status == 404,
        )
        foreign_delete = client.request("DELETE", f"/api/v1/chats/{chat_id}", token=token_b)
        runner.expect(
            "foreign chat deletion is a no-op",
            foreign_delete.status == 200 and (foreign_delete.json() or {}).get("deleted") is False,
            foreign_delete.short(),
        )

        workflow_resp = client.request(
            "POST",
            "/api/v1/workflows",
            token=token_a,
            json_body={
                "name": "LAN check workflow",
                "project_id": pid_a,
                "steps": [{"key": "check", "type": "condition", "rule": {"path": "context.flag", "operator": "equals", "value": "go"}}],
            },
        )
        workflow = workflow_resp.json() if isinstance(workflow_resp.json(), dict) else {}
        runner.require("owner creates a project workflow", workflow_resp.status == 201 and bool(workflow.get("id")), workflow_resp.short())
        workflow_id = workflow["id"]
        runner.expect("foreign workflow detail returns 404", client.request("GET", f"/api/v1/workflows/{workflow_id}", token=token_b).status == 404)
        workflow_list_b = client.request("GET", "/api/v1/workflows", token=token_b)
        workflow_ids_b = {item.get("id") for item in workflow_list_b.json()} if workflow_list_b.status == 200 and isinstance(workflow_list_b.json(), list) else set()
        runner.expect("workflow list is owner-filtered", workflow_id not in workflow_ids_b and workflow_id in {item.get("id") for item in (client.request("GET", "/api/v1/workflows", token=token_a).json() or [])}, str(sorted(workflow_ids_b)))
        runner.expect("foreign workflow delete returns 404", client.request("DELETE", f"/api/v1/workflows/{workflow_id}", token=token_b).status == 404)

        approval_resp = client.request(
            "POST",
            "/api/v1/approvals",
            token=token_a,
            json_body={"kind": "paid_usage", "subject_id": pid_a, "reason": "LAN check", "payload": {"estimate_usd": 0}},
        )
        approval = approval_resp.json() if isinstance(approval_resp.json(), dict) else {}
        runner.require("owner creates an approval request", approval_resp.status == 201 and bool(approval.get("id")), approval_resp.short())
        approval_id = approval["id"]
        runner.expect("foreign approval detail returns 404", client.request("GET", f"/api/v1/approvals/{approval_id}", token=token_b).status == 404)
        approvals_b = client.request("GET", "/api/v1/approvals", token=token_b)
        approval_ids_b = {item.get("id") for item in approvals_b.json()} if approvals_b.status == 200 and isinstance(approvals_b.json(), list) else set()
        runner.expect("approval list is owner-filtered", approval_id not in approval_ids_b, str(sorted(approval_ids_b)))

        for label, pid in (("A", pid_a), ("B", pid_b)):
            set_budget = client.request(
                "PUT",
                "/api/v1/usage/budgets",
                token=admin,
                json_body={"scope": "project", "scope_id": pid, "limit_usd": 1.0},
            )
            if set_budget.status == 200:
                created_budgets.append(pid)
            runner.expect(f"admin sets temporary project {label} budget", set_budget.status == 200, set_budget.short())

        budgets_a_resp = client.request("GET", "/api/v1/usage/budgets", token=token_a)
        budgets_b_resp = client.request("GET", "/api/v1/usage/budgets", token=token_b)
        budgets_admin_resp = client.request("GET", "/api/v1/usage/budgets", token=admin)
        budgets_a_ids = {item.get("scope_id") for item in (budgets_a_resp.json() or {}).get("budgets", [])}
        budgets_b_ids = {item.get("scope_id") for item in (budgets_b_resp.json() or {}).get("budgets", [])}
        budgets_admin_ids = {item.get("scope_id") for item in (budgets_admin_resp.json() or {}).get("budgets", [])}
        runner.expect("budget lists are owner-filtered", pid_a in budgets_a_ids and pid_b not in budgets_a_ids and pid_b in budgets_b_ids and pid_a not in budgets_b_ids)
        runner.expect("admin budget list includes both projects", {pid_a, pid_b} <= budgets_admin_ids)
        runner.expect("foreign usage summary returns 404", client.request("GET", "/api/v1/usage", token=token_b, params={"project_id": pid_a}).status == 404)
        runner.expect("owner usage summary is allowed", client.request("GET", "/api/v1/usage", token=token_a, params={"project_id": pid_a}).status == 200)
        runner.expect("foreign usage budget check returns 404", client.request("GET", "/api/v1/usage/check", token=token_b, params={"project_id": pid_a}).status == 404)

        viewer_create = client.request("POST", "/api/v1/projects", token=token_v, json_body={"name": "viewer-should-not-create"})
        runner.expect("viewer cannot create a project", viewer_create.status == 403, viewer_create.short())
        viewer_list = client.request("GET", "/api/v1/projects", token=token_v)
        viewer_ids = {item.get("id") for item in viewer_list.json()} if viewer_list.status == 200 and isinstance(viewer_list.json(), list) else set()
        runner.expect("viewer sees no other user's projects", viewer_list.status == 200 and pid_a not in viewer_ids and pid_b not in viewer_ids)
        runner.expect("viewer gets 404 for another user's project", client.request("GET", f"/api/v1/projects/{pid_a}", token=token_v).status == 404)
        runner.expect("viewer cannot access admin user list", client.request("GET", "/api/v1/auth/users", token=token_v).status == 403)

        revoke = client.request("POST", f"/api/v1/auth/users/{user_b['id']}/revoke-sessions", token=admin)
        runner.expect(
            "admin revokes editor B sessions",
            revoke.status == 200 and (revoke.json() or {}).get("revoked", 0) >= 1,
            revoke.short(),
        )
        revoked_me = client.request("GET", "/api/v1/auth/me", token=token_b)
        runner.expect("revoked editor session is rejected", revoked_me.status == 401, revoked_me.short())
        token_b, _ = login("re-login editor B", username_b, "editor")
        runner.expect("re-login session works after revocation", client.request("GET", "/api/v1/auth/me", token=token_b).status == 200)

    except Abort as exc:
        print(f"ABORTED after failed check: {exc}")
    except RuntimeError as exc:
        print(f"ERROR {exc}")
        runner.failed += 1
    finally:
        if created_budgets and not args.keep_budgets:
            for pid in created_budgets:
                try:
                    cleanup = client.request(
                        "DELETE",
                        "/api/v1/usage/budgets",
                        token=admin,
                        params={"scope": "project", "scope_id": pid},
                    )
                    if cleanup.status != 200:
                        cleanup_errors.append(f"budget {pid}: {cleanup.short()}")
                except RuntimeError as exc:
                    cleanup_errors.append(f"budget {pid}: {exc}")
        if args.cleanup_users:
            for user_id in created_users:
                try:
                    cleanup = client.request("DELETE", f"/api/v1/auth/users/{user_id}", token=admin)
                    if cleanup.status != 200:
                        cleanup_errors.append(f"user {user_id}: {cleanup.short()}")
                except RuntimeError as exc:
                    cleanup_errors.append(f"user {user_id}: {exc}")
        if cleanup_errors:
            print("CLEANUP WARNINGS: " + "; ".join(cleanup_errors))

    print(f"\nSummary: {runner.passed} checks passed, {runner.failed} failed")
    if runner.failed:
        return 1
    print("Remote LAN verification passed. Physical two-device testing must still be recorded separately.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
