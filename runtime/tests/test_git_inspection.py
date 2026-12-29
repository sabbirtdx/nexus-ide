from __future__ import annotations

import asyncio
import subprocess

from fastapi.testclient import TestClient

from app.workspace.service import project_workspace_root

from .conftest import approve, create_project


def _init_repo(project_id: str):
    root = project_workspace_root(project_id)
    subprocess.run(["git", "-C", str(root), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "NEXUS Test"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "nexus-test@example.invalid"], check=True)
    (root / "tracked.txt").write_text("first line\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "tracked.txt"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-m", "initial"], check=True, capture_output=True)
    return root


def test_local_git_status_branches_and_diff_are_read_only(client: TestClient) -> None:
    project = create_project(client, "Git inspection")
    root = _init_repo(project["id"])
    (root / "tracked.txt").write_text("first line\nchanged line\n", encoding="utf-8")
    (root / "untracked.txt").write_text("untracked content\n", encoding="utf-8")

    status = client.get(f"/api/v1/git/projects/{project['id']}/status")
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["branch"] == "main"
    assert body["change_count"] == 2
    assert {entry["path"] for entry in body["changes"]} == {"tracked.txt", "untracked.txt"}
    assert body["read_only"] is True
    assert body["writes_require_approval"] is True

    branches = client.get(f"/api/v1/git/projects/{project['id']}/branches")
    assert branches.status_code == 200, branches.text
    assert branches.json()["current"] == "main"
    assert "main" in branches.json()["branches"]

    diff = client.get(f"/api/v1/git/projects/{project['id']}/diff")
    assert diff.status_code == 200, diff.text
    assert "+changed line" in diff.json()["diff"]
    assert "untracked content" not in diff.json()["diff"]

    after = (root / "tracked.txt").read_text(encoding="utf-8")
    assert after == "first line\nchanged line\n"


def test_local_git_staged_diff_is_separate(client: TestClient) -> None:
    project = create_project(client, "Git staged diff")
    root = _init_repo(project["id"])
    (root / "tracked.txt").write_text("staged change\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "tracked.txt"], check=True)
    response = client.get(f"/api/v1/git/projects/{project['id']}/diff", params={"staged": "true"})
    assert response.status_code == 200, response.text
    assert "+staged change" in response.json()["diff"]


def test_local_git_rejects_missing_or_unsafe_repository(client: TestClient) -> None:
    project = create_project(client, "Not a git repository")
    missing = client.get(f"/api/v1/git/projects/{project['id']}/status")
    assert missing.status_code == 409

    root = project_workspace_root(project["id"])
    (root / ".git").symlink_to("/tmp")
    unsafe = client.get(f"/api/v1/git/projects/{project['id']}/status")
    assert unsafe.status_code == 409
    assert "symbolic" in unsafe.json()["detail"].lower()



def test_agent_git_read_tools_use_the_same_project_scoped_inspection(client: TestClient) -> None:
    from app.agents.tool_executor import execute_agent_tool

    project = create_project(client, "Agent Git inspection")
    root = _init_repo(project["id"])
    (root / "tracked.txt").write_text("agent-visible change\n", encoding="utf-8")

    status = asyncio.run(execute_agent_tool("frontend", project["id"], "git.status", {}))
    assert status["branch"] == "main"
    assert status["change_count"] == 1
    assert status["read_only"] is True

    diff = asyncio.run(execute_agent_tool("frontend", project["id"], "git.diff", {"staged": False}))
    assert "+agent-visible change" in diff["diff"]
    assert diff["read_only"] is True

    from app.tools.service import is_tool_allowed
    assert is_tool_allowed("agent_role", "frontend", "git.status") is True
    assert is_tool_allowed("agent_role", "frontend", "git.branches") is True
    assert is_tool_allowed("agent_role", "frontend", "git.diff") is True


def test_local_git_diff_excludes_secret_paths(client: TestClient) -> None:
    project = create_project(client, "Git secret exclusion")
    root = _init_repo(project["id"])
    (root / ".env").write_text("API_TOKEN=initial-secret\n", encoding="utf-8")
    (root / "private.pem").write_text("PRIVATE_KEY=initial-secret\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", ".env", "private.pem"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-m", "add local secrets"], check=True, capture_output=True)
    (root / ".env").write_text("API_TOKEN=changed-secret\n", encoding="utf-8")
    (root / "private.pem").write_text("PRIVATE_KEY=changed-secret\n", encoding="utf-8")

    response = client.get(f"/api/v1/git/projects/{project['id']}/diff")
    assert response.status_code == 200, response.text
    diff = response.json()["diff"]
    assert "initial-secret" not in diff
    assert "changed-secret" not in diff
    assert "PRIVATE_KEY" not in diff
    assert response.json()["files_included"] == 0


def test_capability_matrix_reports_local_git_and_bounded_agent_tools(client: TestClient) -> None:
    response = client.get("/api/v1/capabilities")
    assert response.status_code == 200, response.text
    body = response.json()
    by_id = {item["id"]: item for item in body["capabilities"]}
    assert by_id["local_git_inspection"]["state"] == "IMPLEMENTED AND VERIFIED"
    assert "read-only" in by_id["local_git_inspection"]["detail"]
    assert by_id["local_git_commit"]["state"] == "IMPLEMENTED AND VERIFIED"
    assert "single-use git_write approval" in by_id["local_git_commit"]["detail"]
    assert by_id["local_git_push"]["state"] == "IMPLEMENTED AND VERIFIED"
    assert "credential-free HTTPS" in by_id["local_git_push"]["detail"]
    assert "four" in by_id["agents"]["detail"]
    assert "git.status" in by_id["tools"]["detail"]
    assert "autonomous_agent_write_execution_and_terminal_tools" in body["not_implemented"]
    assert "automatic_git_commits" in body["not_implemented"]
    assert "git_remote_push_and_automatic_commits" not in body["not_implemented"]


def test_local_git_commit_is_bound_to_exact_approved_snapshot(client: TestClient) -> None:
    project = create_project(client, "Git commit approval")
    root = _init_repo(project["id"])
    (root / "tracked.txt").write_text("approved content\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "tracked.txt"], check=True)

    preview = client.post(
        f"/api/v1/git/projects/{project['id']}/commit/preview",
        json={"message": "Add approved content"},
    )
    assert preview.status_code == 200, preview.text
    snapshot = preview.json()
    assert snapshot["requires_approval"] is True
    assert snapshot["approval_kind"] == "git_write"
    assert snapshot["staged_paths"] == ["tracked.txt"]
    approval_id = approve(client, "git_write", project["id"], snapshot["approval_payload"])

    # Any staged/index change after approval invalidates the exact payload.
    (root / "tracked.txt").write_text("changed after approval\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "tracked.txt"], check=True)
    stale = client.post(
        f"/api/v1/git/projects/{project['id']}/commit",
        json={"message": "Add approved content", "approval_id": approval_id},
    )
    assert stale.status_code == 403
    assert "changed after approval" in stale.json()["detail"].lower()

    refreshed = client.post(
        f"/api/v1/git/projects/{project['id']}/commit/preview",
        json={"message": "Add reviewed content"},
    )
    assert refreshed.status_code == 200, refreshed.text
    fresh_approval = approve(client, "git_write", project["id"], refreshed.json()["approval_payload"])
    committed = client.post(
        f"/api/v1/git/projects/{project['id']}/commit",
        json={"message": "Add reviewed content", "approval_id": fresh_approval},
    )
    assert committed.status_code == 200, committed.text
    body = committed.json()
    assert body["committed"] is True
    assert body["pushed"] is False
    assert body["branch"] == "main"
    assert body["index_refreshed"] is True
    assert body["commit_sha"]
    message = subprocess.run(
        ["git", "-C", str(root), "log", "-1", "--format=%s"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    assert message == "Add reviewed content"
    status = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain"],
        check=True, capture_output=True, text=True,
    ).stdout
    assert status == ""


def test_local_git_commit_rejects_staged_secret_paths(client: TestClient) -> None:
    project = create_project(client, "Git secret commit")
    root = _init_repo(project["id"])
    (root / ".env").write_text("API_TOKEN=never-commit-this\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", ".env"], check=True)

    response = client.post(
        f"/api/v1/git/projects/{project['id']}/commit/preview",
        json={"message": "Attempt secret commit"},
    )
    assert response.status_code == 409
    assert "protected secret/config paths" in response.json()["detail"].lower()
    head = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    assert head


def test_local_git_commit_obeys_global_emergency_stop(client: TestClient) -> None:
    from app.core.settings import set_setting

    project = create_project(client, "Git emergency stop")
    root = _init_repo(project["id"])
    (root / "tracked.txt").write_text("stop test\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "tracked.txt"], check=True)
    preview = client.post(
        f"/api/v1/git/projects/{project['id']}/commit/preview",
        json={"message": "Must not commit during emergency stop"},
    )
    assert preview.status_code == 200, preview.text
    approval_id = approve(client, "git_write", project["id"], preview.json()["approval_payload"])
    head_before = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()

    set_setting("system.global_stop", True)
    try:
        response = client.post(
            f"/api/v1/git/projects/{project['id']}/commit",
            json={"message": "Must not commit during emergency stop", "approval_id": approval_id},
        )
        assert response.status_code == 409
        assert "emergency stop" in response.json()["detail"].lower()
    finally:
        set_setting("system.global_stop", False)

    head_after = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    assert head_after == head_before


def test_local_git_approval_commit_supports_first_commit(client: TestClient) -> None:
    project = create_project(client, "Git first commit")
    root = project_workspace_root(project["id"])
    subprocess.run(["git", "-C", str(root), "init", "-b", "main"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "NEXUS Test"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "nexus-test@example.invalid"], check=True)
    (root / "README.md").write_text("# First commit\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "README.md"], check=True)

    preview = client.post(
        f"/api/v1/git/projects/{project['id']}/commit/preview",
        json={"message": "Initial project commit"},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["head_sha"] == ""
    approval_id = approve(client, "git_write", project["id"], preview.json()["approval_payload"])
    committed = client.post(
        f"/api/v1/git/projects/{project['id']}/commit",
        json={"message": "Initial project commit", "approval_id": approval_id},
    )
    assert committed.status_code == 200, committed.text
    assert committed.json()["committed"] is True
    assert committed.json()["index_refreshed"] is True
    assert subprocess.run(
        ["git", "-C", str(root), "log", "-1", "--format=%s"],
        check=True, capture_output=True, text=True,
    ).stdout.strip() == "Initial project commit"


def test_git_push_requires_exact_approval_and_uses_non_force_branch_refspec(client: TestClient, monkeypatch) -> None:
    import app.git.service as git_service

    project = create_project(client, "Git remote push")
    root = _init_repo(project["id"])
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", "https://github.com/sabbirtdx/nexus-demo.git"],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(root), "config", "credential.helper", "!echo repository-helper-must-not-run"],
        check=True,
    )
    remotes = client.get(f"/api/v1/git/projects/{project['id']}/remotes")
    assert remotes.status_code == 200, remotes.text
    assert remotes.json()["remotes"][0]["push_supported"] is True
    preview = client.post(
        f"/api/v1/git/projects/{project['id']}/push/preview",
        json={"remote": "origin"},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["host"] == "github.com"
    assert body["force"] is False
    assert "remote_url_sha256" in body["approval_payload"]
    assert "https://github.com" not in str(body["approval_payload"])
    approval_id = approve(client, "git_write", project["id"], body["approval_payload"])

    original_git = git_service._git
    pushed_args: list[str] = []

    async def fake_git(project_id: str, *args: str, **kwargs):
        if "push" in args:
            pushed_args.extend(args)
            return b""
        return await original_git(project_id, *args, **kwargs)

    monkeypatch.setattr(git_service, "_git", fake_git)
    response = client.post(
        f"/api/v1/git/projects/{project['id']}/push",
        json={"remote": "origin", "approval_id": approval_id},
    )
    assert response.status_code == 200, response.text
    assert response.json()["pushed"] is True
    assert response.json()["force"] is False
    assert "refs/heads/main:refs/heads/main" in pushed_args
    assert "--force" not in pushed_args
    assert "--no-follow-tags" in pushed_args
    assert "--recurse-submodules=no" in pushed_args
    assert "credential.helper=" in pushed_args
    assert not any("repository-helper-must-not-run" in arg for arg in pushed_args)


def test_git_push_rejects_untrusted_or_credential_bearing_remote_urls(client: TestClient) -> None:
    project = create_project(client, "Unsafe Git remote")
    root = _init_repo(project["id"])
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", "https://user:token@github.com/sabbirtdx/demo.git"],
        check=True,
    )
    response = client.post(
        f"/api/v1/git/projects/{project['id']}/push/preview",
        json={"remote": "origin"},
    )
    assert response.status_code == 409
    assert "credential-free https" in response.json()["detail"].lower()


def test_git_push_rejects_non_allowlisted_host(client: TestClient) -> None:
    project = create_project(client, "Unlisted Git remote")
    root = _init_repo(project["id"])
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", "https://example.org/sabbirtdx/demo.git"],
        check=True,
    )
    response = client.post(
        f"/api/v1/git/projects/{project['id']}/push/preview",
        json={"remote": "origin"},
    )
    assert response.status_code == 409


def test_git_push_approval_is_invalidated_when_remote_changes(client: TestClient) -> None:
    project = create_project(client, "Git push snapshot")
    root = _init_repo(project["id"])
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", "https://github.com/sabbirtdx/first.git"],
        check=True,
    )
    preview = client.post(
        f"/api/v1/git/projects/{project['id']}/push/preview",
        json={"remote": "origin"},
    )
    assert preview.status_code == 200, preview.text
    approval_id = approve(client, "git_write", project["id"], preview.json()["approval_payload"])
    subprocess.run(
        ["git", "-C", str(root), "remote", "set-url", "origin", "https://github.com/sabbirtdx/second.git"],
        check=True,
    )
    response = client.post(
        f"/api/v1/git/projects/{project['id']}/push",
        json={"remote": "origin", "approval_id": approval_id},
    )
    assert response.status_code == 403
    assert "payload no longer matches" in response.json()["detail"].lower()


def test_git_push_obeys_global_emergency_stop(client: TestClient) -> None:
    from app.core.settings import set_setting

    project = create_project(client, "Git push emergency stop")
    root = _init_repo(project["id"])
    subprocess.run(
        ["git", "-C", str(root), "remote", "add", "origin", "https://github.com/sabbirtdx/stop-test.git"],
        check=True,
    )
    preview = client.post(
        f"/api/v1/git/projects/{project['id']}/push/preview",
        json={"remote": "origin"},
    )
    assert preview.status_code == 200, preview.text
    approval_id = approve(client, "git_write", project["id"], preview.json()["approval_payload"])
    set_setting("system.global_stop", True)
    try:
        response = client.post(
            f"/api/v1/git/projects/{project['id']}/push",
            json={"remote": "origin", "approval_id": approval_id},
        )
        assert response.status_code == 409
        assert "emergency stop" in response.json()["detail"].lower()
    finally:
        set_setting("system.global_stop", False)
