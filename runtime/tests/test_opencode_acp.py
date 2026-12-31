from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.utils import new_id, utc_now
from app.database.connection import get_connection
from app.opencode_acp.isolation import cleanup_session_dir, prepare_workspace
from app.opencode_acp.service import recover_stale_opencode_sessions

from .conftest import approve, create_project, wait_for_json

FAKE_ACP_SCRIPT = r'''
import json
import os
import sys
import time
from pathlib import Path


def send(obj):
    try:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except (BrokenPipeError, OSError):
        raise SystemExit(0)


marker = os.environ.get("FAKE_ACP_MARKER")
if marker:
    try:
        Path(marker).write_text(os.environ.get("OPENCODE_CONFIG_CONTENT", ""), encoding="utf-8")
    except OSError:
        pass

if "--version" in sys.argv[1:]:
    print("1.99.0-fake")
    raise SystemExit(0)

AUTH_REQUIRED = os.environ.get("FAKE_ACP_AUTH_REQUIRED") == "1"
CWD = Path.cwd()
ESCAPE_PATH = Path(os.environ.get("FAKE_ACP_ESCAPE_PATH") or (CWD.parent / "escaped.txt"))
SESSION_ID = "fake-session-1"
AUTH_METHODS = [
    {"id": "fake-login", "name": "Fake login", "description": "Run the fake login command."}
]
OPTIONS = [
    {"optionId": "allow-once", "name": "Allow once", "kind": "allow_once"},
    {"optionId": "reject-once", "name": "Reject once", "kind": "reject_once"},
]

prompt_request_id = None
prompt_mode = None
pending_permission = None
permission_counter = 1000


def emit_update(update):
    send({
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {"sessionId": SESSION_ID, "update": update},
    })


def chunk(text):
    emit_update({
        "sessionUpdate": "agent_message_chunk",
        "content": {"type": "text", "text": text},
    })


def finish_prompt(result=None):
    global prompt_request_id, pending_permission, prompt_mode
    if prompt_request_id is not None:
        send({
            "jsonrpc": "2.0",
            "id": prompt_request_id,
            "result": result or {
                "stopReason": "end_turn",
                "usage": {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15},
            },
        })
    prompt_request_id = None
    pending_permission = None
    prompt_mode = None


def request_permission(mode, tool, request_id):
    global pending_permission, permission_counter
    permission_counter += 1
    pending_permission = {
        "id": permission_counter,
        "prompt_id": request_id,
        "mode": mode,
    }
    send({
        "jsonrpc": "2.0",
        "id": permission_counter,
        "method": "session/request_permission",
        "params": {
            "sessionId": SESSION_ID,
            "toolCall": tool,
            "options": OPTIONS,
        },
    })


def complete_permission(allowed):
    if not allowed:
        chunk("Permission denied.")
        finish_prompt()
        return
    if prompt_mode == "edit":
        (CWD / "README.md").write_text("updated by fake opencode\n", encoding="utf-8")
        (CWD / "src").mkdir(parents=True, exist_ok=True)
        (CWD / "src" / "new.txt").write_text("new file\n", encoding="utf-8")
        old_file = CWD / "old.txt"
        if old_file.exists():
            old_file.unlink()
        (CWD / ".env").write_text("SECRET=should-not-leak\n", encoding="utf-8")
        (CWD / "binary.bin").write_bytes(b"\x00\x01\x02")
        try:
            os.symlink("/etc/hosts", str(CWD / "leak.txt"))
        except OSError:
            pass
        chunk("Finished editing.")
        finish_prompt()
        return
    if prompt_mode == "conflict":
        (CWD / "README.md").write_text("conflicting OpenCode edit\n", encoding="utf-8")
        chunk("Edited README.")
        time.sleep(1.2)
        finish_prompt()
        return
    if prompt_mode == "outside":
        ESCAPE_PATH.write_text("escaped\n", encoding="utf-8")
        chunk("Outside write executed.")
        finish_prompt()
        return
    chunk("Action allowed.")
    finish_prompt()


def handle_permission_response(message):
    global pending_permission
    if pending_permission is None or message.get("id") != pending_permission["id"]:
        return
    outcome = (message.get("result") or {}).get("outcome") or {}
    selected = outcome.get("optionId") if outcome.get("outcome") == "selected" else ""
    allowed = isinstance(selected, str) and selected.startswith("allow")
    pending_permission = None
    complete_permission(allowed)


def handle_prompt(message):
    global prompt_request_id, prompt_mode
    prompt_request_id = message.get("id")
    params = message.get("params") or {}
    blocks = params.get("prompt") or []
    text = "".join(block.get("text", "") for block in blocks if isinstance(block, dict))
    if "slow" in text:
        prompt_mode = "slow"
        chunk("working slowly")
        return
    if "conflict" in text:
        prompt_mode = "conflict"
        readme = str(CWD / "README.md")
        tool = {
            "toolCallId": "tool-conflict",
            "title": "Edit README.md",
            "kind": "edit",
            "status": "in_progress",
            "locations": [{"path": readme}],
            "rawInput": {"filePath": readme},
        }
        emit_update({"sessionUpdate": "tool_call", **tool})
        request_permission("conflict", tool, prompt_request_id)
        return
    if "outside" in text:
        prompt_mode = "outside"
        outside = str(ESCAPE_PATH)
        tool = {
            "toolCallId": "tool-outside",
            "title": "Edit outside file",
            "kind": "edit",
            "status": "in_progress",
            "locations": [{"path": outside}],
            "rawInput": {"filePath": outside},
        }
        emit_update({"sessionUpdate": "tool_call", **tool})
        request_permission("outside", tool, prompt_request_id)
        return
    if "execute" in text:
        prompt_mode = "execute"
        tool = {
            "toolCallId": "tool-execute",
            "title": "Run shell command",
            "kind": "execute",
            "status": "in_progress",
            "rawInput": {"command": "echo nope"},
        }
        emit_update({"sessionUpdate": "tool_call", **tool})
        request_permission("execute", tool, prompt_request_id)
        return
    if "noop" in text:
        prompt_mode = "noop"
        chunk("No changes.")
        finish_prompt()
        return
    prompt_mode = "edit"
    paths = [str(CWD / "README.md"), str(CWD / "src" / "new.txt"), str(CWD / "old.txt")]
    tool = {
        "toolCallId": "tool-edit",
        "title": "Edit project files",
        "kind": "edit",
        "status": "in_progress",
        "locations": [{"path": path} for path in paths],
        "rawInput": {"filePath": paths[0]},
    }
    emit_update({"sessionUpdate": "tool_call", **tool})
    request_permission("edit", tool, prompt_request_id)


for raw_line in sys.stdin:
    raw_line = raw_line.strip()
    if not raw_line:
        continue
    try:
        message = json.loads(raw_line)
    except ValueError:
        continue
    if not isinstance(message, dict):
        continue
    method = message.get("method")
    message_id = message.get("id")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    if method == "initialize":
        send({
            "jsonrpc": "2.0",
            "id": message_id,
            "result": {
                "protocolVersion": 1,
                "agentInfo": {"name": "Fake OpenCode", "version": "1.99.0"},
                "authMethods": AUTH_METHODS,
            },
        })
    elif method == "session/new":
        if AUTH_REQUIRED:
            send({
                "jsonrpc": "2.0",
                "id": message_id,
                "error": {
                    "code": -32000,
                    "message": "Authentication required",
                    "data": {"authMethods": AUTH_METHODS},
                },
            })
        else:
            send({
                "jsonrpc": "2.0",
                "id": message_id,
                "result": {
                    "sessionId": SESSION_ID,
                    "configOptions": [
                        {
                            "category": "model",
                            "id": "model",
                            "name": "Model",
                            "type": "select",
                            "currentValue": "fake/model",
                            "options": [],
                        }
                    ],
                },
            })
    elif method == "session/prompt":
        handle_prompt(message)
    elif method == "session/cancel":
        if prompt_mode == "slow" and prompt_request_id is not None:
            finish_prompt({"stopReason": "cancelled"})
        elif pending_permission is not None:
            finish_prompt({"stopReason": "cancelled"})
    elif method is None and message_id is not None:
        handle_permission_response(message)
'''


def _install_fake_opencode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    auth_required: bool = False,
) -> dict[str, Path]:
    script = tmp_path / "fake_opencode.py"
    script.write_text(f"#!{sys.executable}\n" + FAKE_ACP_SCRIPT, encoding="utf-8")
    script.chmod(0o755)
    marker = tmp_path / "opencode-config-marker.json"
    escape = tmp_path / "escaped-outside-workspace.txt"
    monkeypatch.setenv("NEXUS_OPENCODE_BIN", str(script))
    monkeypatch.setenv("FAKE_ACP_MARKER", str(marker))
    monkeypatch.setenv("FAKE_ACP_ESCAPE_PATH", str(escape))
    if auth_required:
        monkeypatch.setenv("FAKE_ACP_AUTH_REQUIRED", "1")
    else:
        monkeypatch.delenv("FAKE_ACP_AUTH_REQUIRED", raising=False)
    return {"script": script, "marker": marker, "escape": escape}


def _start_session(
    client: TestClient,
    project_id: str,
    prompt: str,
    *,
    timeout_seconds: int | None = None,
) -> tuple[dict, dict]:
    requirements = client.post(
        "/api/v1/opencode/sessions/approval-requirements",
        json={"project_id": project_id, "prompt": prompt},
    )
    assert requirements.status_code == 200, requirements.text
    requirement = requirements.json()
    approval_id = approve(
        client,
        requirement["kind"],
        requirement["subject_id"],
        requirement["payload"],
        note="approve fake OpenCode session",
    )
    body: dict = {
        "project_id": project_id,
        "prompt": prompt,
        "approval_id": approval_id,
    }
    if timeout_seconds is not None:
        body["timeout_seconds"] = timeout_seconds
    created = client.post("/api/v1/opencode/sessions", json=body)
    assert created.status_code == 200, created.text
    return created.json(), requirement


def _wait_terminal(client: TestClient, session_id: str, timeout: float = 20.0) -> dict:
    return wait_for_json(
        client,
        f"/api/v1/opencode/sessions/{session_id}",
        lambda body: body["status"] in {"completed", "failed", "cancelled"} and body["finalized"],
        timeout=timeout,
    )


def test_status_and_diagnose_verify_fake_acp_and_strict_config(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _install_fake_opencode(tmp_path, monkeypatch)

    status = client.get("/api/v1/opencode/status")
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["available"] is True
    assert body["supported"] is True
    assert body["version"] == "1.99.0-fake"
    assert body["protocol_version"] == 1
    assert body["approval_required"] is True
    assert body["approval_kind"] == "paid_usage"
    assert body["capabilities"]["host_shell_execution"] is False
    assert body["capabilities"]["file_write_execution"] is False
    assert body["capabilities"]["isolated_workspace_copy"] is True
    assert body["capabilities"]["proposal_mapping"] is True

    config = json.loads(paths["marker"].read_text(encoding="utf-8"))
    assert config["permission"]["bash"] == "deny"
    assert config["permission"]["webfetch"] == "deny"
    assert config["permission"]["websearch"] == "deny"
    assert config["permission"]["external_directory"] == "deny"
    assert config["permission"]["task"] == "deny"
    assert config["permission"]["question"] == "deny"
    assert config["permission"]["skill"] == "deny"
    assert config["permission"]["read"]["*.env"] == "deny"
    assert config["share"] == "disabled"
    assert config["autoupdate"] is False
    assert config["mcp"] == {}

    diagnosed = client.post("/api/v1/opencode/diagnose")
    assert diagnosed.status_code == 200, diagnosed.text
    result = diagnosed.json()
    assert result["ok"] is True
    assert result["available"] is True
    assert result["protocol_ok"] is True
    assert result["session_created"] is True
    assert result["auth_status"] == "ready"
    assert result["auth_required"] is False
    assert result["model"] == "fake/model"
    assert result["agent_name"] == "Fake OpenCode"
    assert result["auth_methods"][0]["id"] == "fake-login"
    assert "does not call the model" in result["summary"]

    monkeypatch.setenv("FAKE_ACP_AUTH_REQUIRED", "1")
    auth_diagnosed = client.post("/api/v1/opencode/diagnose")
    assert auth_diagnosed.status_code == 200, auth_diagnosed.text
    auth_result = auth_diagnosed.json()
    assert auth_result["ok"] is False
    assert auth_result["protocol_ok"] is True
    assert auth_result["session_created"] is False
    assert auth_result["auth_status"] == "required"
    assert auth_result["auth_required"] is True
    assert auth_result["auth_methods"][0]["id"] == "fake-login"
    assert "opencode auth login" in auth_result["error"]


def test_status_and_diagnose_report_missing_executable(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NEXUS_OPENCODE_BIN", str(tmp_path / "missing-opencode"))

    status = client.get("/api/v1/opencode/status")
    assert status.status_code == 200
    body = status.json()
    assert body["available"] is False
    assert body["status"] == "unavailable"
    assert "NEXUS_OPENCODE_BIN" in body["reason"]

    diagnosed = client.post("/api/v1/opencode/diagnose")
    assert diagnosed.status_code == 200
    result = diagnosed.json()
    assert result["ok"] is False
    assert result["available"] is False
    assert result["protocol_ok"] is False
    assert result["auth_status"] == "unknown"
    assert "NEXUS_OPENCODE_BIN" in result["error"]


def test_isolated_copy_excludes_secrets_dependencies_symlinks_and_sets_modes(
    client: TestClient, tmp_path: Path
) -> None:
    project = create_project(client, "OpenCode Isolation")
    root = tmp_path / "workspaces" / project["id"]
    (root / "src").mkdir(parents=True)
    (root / "README.md").write_text("original\n", encoding="utf-8")
    (root / "src" / "app.py").write_text("print('keep')\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=topsecret\n", encoding="utf-8")
    (root / ".env.local").write_text("SECRET=local\n", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (root / "node_modules" / "pkg").mkdir(parents=True)
    (root / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1;\n", encoding="utf-8")
    (root / ".opencode").mkdir()
    (root / ".opencode" / "config.json").write_text("{}", encoding="utf-8")
    (root / "opencode.json").write_text("{}", encoding="utf-8")
    (root / ".ssh").mkdir()
    (root / ".ssh" / "id_rsa").write_text("private key", encoding="utf-8")
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("outside", encoding="utf-8")
    try:
        (root / "linked.txt").symlink_to(outside)
        symlink_created = True
    except OSError:
        symlink_created = False

    prepared = prepare_workspace(project["id"], "isolation-test-session")
    try:
        copied = sorted(
            path.relative_to(prepared.workspace_dir).as_posix()
            for path in prepared.workspace_dir.rglob("*")
            if path.is_file() or path.is_symlink()
        )
        assert copied == ["README.md", "src/app.py"]
        assert set(prepared.base_hashes) == {"README.md", "src/app.py"}
        if symlink_created:
            assert not (prepared.workspace_dir / "linked.txt").exists()
        if os.name != "nt":
            assert stat.S_IMODE(prepared.session_dir.stat().st_mode) == 0o700
            assert stat.S_IMODE(prepared.workspace_dir.stat().st_mode) == 0o700
            assert stat.S_IMODE((prepared.workspace_dir / "README.md").stat().st_mode) == 0o600
            assert stat.S_IMODE((prepared.workspace_dir / "src").stat().st_mode) == 0o700
    finally:
        cleanup_session_dir(prepared.session_dir)
    assert not prepared.session_dir.exists()


def test_approval_bound_session_creates_reviewable_proposals_and_run_record(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_opencode(tmp_path, monkeypatch)
    project = create_project(client, "OpenCode Proposal")
    project_id = project["id"]
    root = tmp_path / "workspaces" / project_id
    (root / "src").mkdir(parents=True)
    (root / "README.md").write_text("original\n", encoding="utf-8")
    (root / "old.txt").write_text("delete me\n", encoding="utf-8")
    (root / "src" / "keep.txt").write_text("keep\n", encoding="utf-8")
    (root / ".env").write_text("PROJECT_SECRET=topsecret\n", encoding="utf-8")

    prompt = "Update the docs"
    requirements = client.post(
        "/api/v1/opencode/sessions/approval-requirements",
        json={"project_id": project_id, "prompt": prompt},
    )
    assert requirements.status_code == 200, requirements.text
    requirement = requirements.json()
    assert requirement["kind"] == "paid_usage"
    assert requirement["subject_id"] == project_id
    assert requirement["payload"]["provider_id"] == "opencode-acp"
    assert requirement["payload"]["task_type"] == "opencode_session"
    assert requirement["payload"]["prompt_sha256"] == hashlib.sha256(prompt.encode()).hexdigest()
    assert requirement["payload"]["pricing"]["prompt_per_million_usd"] is None
    assert "third-party charges" in requirement["reason"]
    assert any("cannot verify its pricing" in item for item in requirement["disclosures"])

    missing = client.post(
        "/api/v1/opencode/sessions",
        json={"project_id": project_id, "prompt": prompt},
    )
    assert missing.status_code == 403
    assert "paid_usage" in missing.json()["detail"]

    pending = client.post(
        "/api/v1/approvals",
        json={
            "kind": requirement["kind"],
            "subject_id": project_id,
            "payload": requirement["payload"],
            "reason": "test pending",
        },
    )
    assert pending.status_code == 201, pending.text
    approval_id = pending.json()["id"]
    still_pending = client.post(
        "/api/v1/opencode/sessions",
        json={"project_id": project_id, "prompt": prompt, "approval_id": approval_id},
    )
    assert still_pending.status_code == 403
    assert "pending" in still_pending.json()["detail"].lower()
    decided = client.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={"approved": True, "note": "approved"},
    )
    assert decided.status_code == 200, decided.text

    wrong_payload = deepcopy(requirement["payload"])
    wrong_payload["prompt_sha256"] = "0" * 64
    wrong_id = approve(
        client, requirement["kind"], project_id, wrong_payload, note="wrong prompt"
    )
    mismatch = client.post(
        "/api/v1/opencode/sessions",
        json={"project_id": project_id, "prompt": prompt, "approval_id": wrong_id},
    )
    assert mismatch.status_code == 403
    assert "no longer matches" in mismatch.json()["detail"].lower()
    assert client.get(f"/api/v1/approvals/{wrong_id}").json()["status"] == "approved"

    created = client.post(
        "/api/v1/opencode/sessions",
        json={"project_id": project_id, "prompt": prompt, "approval_id": approval_id},
    )
    assert created.status_code == 200, created.text
    session = created.json()
    session_id = session["id"]
    assert session["active"] is True
    assert session["project_id"] == project_id
    assert session["isolated_workspace_copy"] is True
    assert client.get(f"/api/v1/approvals/{approval_id}").json()["status"] == "consumed"

    replay = client.post(
        "/api/v1/opencode/sessions",
        json={"project_id": project_id, "prompt": prompt, "approval_id": approval_id},
    )
    assert replay.status_code == 403

    detail = _wait_terminal(client, session_id)
    assert detail["status"] == "completed", detail
    assert detail["active"] is False
    assert detail["model"] == "fake/model"
    assert detail["protocol_version"] == 1
    assert detail["agent_name"] == "Fake OpenCode"
    assert "Finished editing." in detail["answer"]
    assert detail["stop_reason"] == "end_turn"
    assert detail["usage"] == {"inputTokens": 10, "outputTokens": 5, "totalTokens": 15}
    assert detail["conflicts"] == []
    assert len(detail["proposals"]) == 1
    skipped_paths = {item["path"] for item in detail["skipped"]}
    assert "binary.bin" in skipped_paths
    assert ".env" not in skipped_paths
    assert "leak.txt" not in skipped_paths

    permission_events = [event for event in detail["events"] if event["type"] == "permission"]
    assert len(permission_events) == 1
    permission = permission_events[0]
    assert permission["decision"] == "allowed"
    assert permission["kind"] == "edit"
    assert set(permission["paths"]) == {"README.md", "old.txt", "src/new.txt"}
    event_types = {event["type"] for event in detail["events"]}
    assert {"status", "session_ready", "tool_call", "permission", "message", "finished"} <= event_types

    proposal_id = detail["proposals"][0]["id"]
    proposal = client.get(f"/api/v1/proposals/{proposal_id}")
    assert proposal.status_code == 200, proposal.text
    proposal_body = proposal.json()
    assert proposal_body["status"] == "pending"
    assert proposal_body["title"] == "OpenCode: Update the docs"
    changes = {item["path"]: item for item in proposal_body["changes"]}
    assert set(changes) == {"README.md", "old.txt", "src/new.txt"}
    assert changes["README.md"]["action"] == "write"
    assert changes["README.md"]["content"] == "updated by fake opencode\n"
    assert changes["README.md"]["base_sha256"] == hashlib.sha256(b"original\n").hexdigest()
    assert changes["old.txt"]["action"] == "delete"
    assert changes["old.txt"]["content"] == ""
    assert changes["old.txt"]["base_sha256"] == hashlib.sha256(b"delete me\n").hexdigest()
    assert changes["src/new.txt"]["action"] == "write"
    assert changes["src/new.txt"]["content"] == "new file\n"
    assert changes["src/new.txt"]["base_sha256"] is None

    assert (root / "README.md").read_text(encoding="utf-8") == "original\n"
    assert (root / "old.txt").exists()
    assert not (root / "src" / "new.txt").exists()
    assert not (root / "binary.bin").exists()

    run = client.get(f"/api/v1/agents/runs/{session['agent_run_id']}")
    assert run.status_code == 200, run.text
    run_body = run.json()
    assert run_body["role"] == "opencode"
    assert run_body["provider_id"] == "opencode-acp"
    assert run_body["model"] == "fake/model"
    assert run_body["status"] == "completed"
    assert run_body["project_id"] == project_id
    assert run_body["contract"]["source"] == "opencode_acp"
    assert run_body["contract"]["isolation"]["shell_access"] == "denied"
    assert run_body["contract"]["prompt_sha256"] == requirement["payload"]["prompt_sha256"]
    assert run_body["output"]["proposals"] == detail["proposals"]
    assert run_body["output"]["permission_model"]["file_edits"] == "isolated_copy_only"

    stream = client.get(f"/api/v1/opencode/sessions/{session_id}/stream")
    assert stream.status_code == 200
    assert "text/event-stream" in stream.headers["content-type"]
    assert '"type": "event"' in stream.text
    assert '"type": "complete"' in stream.text

    after = client.get(
        f"/api/v1/opencode/sessions/{session_id}",
        params={"after_id": detail["last_event_id"]},
    )
    assert after.status_code == 200
    assert after.json()["events"] == []
    listed = client.get("/api/v1/opencode/sessions", params={"project_id": project_id})
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [session_id]

    session_dir = tmp_path / "data" / "opencode-sessions" / session_id
    assert not session_dir.exists()


def test_permission_policy_denies_outside_workspace_and_execute_tools(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _install_fake_opencode(tmp_path, monkeypatch)
    project = create_project(client, "OpenCode Permissions")
    project_id = project["id"]
    root = tmp_path / "workspaces" / project_id
    (root / "README.md").write_text("original\n", encoding="utf-8")

    outside_session, _ = _start_session(client, project_id, "Try an outside edit")
    outside_detail = _wait_terminal(client, outside_session["id"])
    assert outside_detail["status"] == "completed", outside_detail
    assert "Permission denied." in outside_detail["answer"]
    assert outside_detail["proposals"] == []
    assert not paths["escape"].exists()
    outside_permission = next(
        event for event in outside_detail["events"] if event["type"] == "permission"
    )
    assert outside_permission["decision"] == "denied"
    assert "outside" in outside_permission["reason"].lower()
    assert "<outside isolated workspace>" in outside_permission["paths"]

    execute_session, _ = _start_session(client, project_id, "Try to execute a shell command")
    execute_detail = _wait_terminal(client, execute_session["id"])
    assert execute_detail["status"] == "completed", execute_detail
    assert "Permission denied." in execute_detail["answer"]
    assert execute_detail["proposals"] == []
    execute_permission = next(
        event for event in execute_detail["events"] if event["type"] == "permission"
    )
    assert execute_permission["decision"] == "denied"
    assert execute_permission["kind"] == "execute"
    assert "not permitted" in execute_permission["reason"].lower()
    assert (root / "README.md").read_text(encoding="utf-8") == "original\n"


def test_cancel_session_enforces_active_limit_and_cleans_copy(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_opencode(tmp_path, monkeypatch)
    project = create_project(client, "OpenCode Cancel")
    project_id = project["id"]
    (tmp_path / "workspaces" / project_id / "README.md").write_text("original\n", encoding="utf-8")

    first, _ = _start_session(client, project_id, "slow first task")
    second, _ = _start_session(client, project_id, "slow second task")
    for session_id in (first["id"], second["id"]):
        running = wait_for_json(
            client,
            f"/api/v1/opencode/sessions/{session_id}",
            lambda body: "working slowly" in body["answer"],
            timeout=10,
        )
        assert running["active"] is True

    requirements = client.post(
        "/api/v1/opencode/sessions/approval-requirements",
        json={"project_id": project_id, "prompt": "slow third task"},
    ).json()
    extra_approval = approve(
        client, requirements["kind"], project_id, requirements["payload"], note="extra"
    )
    overflow = client.post(
        "/api/v1/opencode/sessions",
        json={
            "project_id": project_id,
            "prompt": "slow third task",
            "approval_id": extra_approval,
        },
    )
    assert overflow.status_code == 409
    assert "At most 2" in overflow.json()["detail"]
    assert client.get(f"/api/v1/approvals/{extra_approval}").json()["status"] == "approved"

    cancelled = client.post(f"/api/v1/opencode/sessions/{first['id']}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    cancel_body = cancelled.json()
    assert cancel_body["status"] == "cancelled"
    assert cancel_body["active"] is False
    assert cancel_body["finalized"] is True
    assert "Cancelled by user" in cancel_body["cancel_reason"]
    assert not (tmp_path / "data" / "opencode-sessions" / first["id"]).exists()

    second_cancelled = client.post(f"/api/v1/opencode/sessions/{second['id']}/cancel")
    assert second_cancelled.status_code == 200, second_cancelled.text
    assert second_cancelled.json()["status"] == "cancelled"
    assert client.get("/api/v1/opencode/status").json()["active_sessions"] == 0
    assert (tmp_path / "workspaces" / project_id / "README.md").read_text(encoding="utf-8") == "original\n"


def test_emergency_stop_cancels_opencode_sessions_and_blocks_new_ones(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_opencode(tmp_path, monkeypatch)
    project = create_project(client, "OpenCode Stop")
    project_id = project["id"]
    (tmp_path / "workspaces" / project_id / "README.md").write_text("original\n", encoding="utf-8")

    session, _ = _start_session(client, project_id, "slow emergency stop task")
    wait_for_json(
        client,
        f"/api/v1/opencode/sessions/{session['id']}",
        lambda body: "working slowly" in body["answer"],
        timeout=10,
    )
    overview = client.get("/api/v1/security/overview").json()
    assert session["id"] in overview["active"]["opencode_sessions"]

    stopped = client.post("/api/v1/security/stop-all", json={"reason": "opencode drill"})
    assert stopped.status_code == 200, stopped.text
    stop_body = stopped.json()
    assert stop_body["stopped"]["opencode_sessions"] == 1
    assert stop_body["overview"]["global_stop"]["active"] is True
    assert stop_body["overview"]["active"]["opencode_sessions"] == []

    detail = wait_for_json(
        client,
        f"/api/v1/opencode/sessions/{session['id']}",
        lambda body: body["status"] == "cancelled" and body["finalized"],
        timeout=10,
    )
    assert detail["cancel_reason"] == "Cancelled by global emergency stop."
    assert detail["proposals"] == []

    blocked = client.post(
        "/api/v1/opencode/sessions",
        json={"project_id": project_id, "prompt": "should be blocked"},
    )
    assert blocked.status_code == 400
    assert "global emergency stop" in blocked.json()["detail"].lower()

    assert client.post("/api/v1/security/resume-all").status_code == 200
    assert client.get("/api/v1/security/overview").json()["active"]["opencode_sessions"] == []


def test_session_timeout_fails_and_does_not_propose_changes(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_opencode(tmp_path, monkeypatch)
    project = create_project(client, "OpenCode Timeout")
    project_id = project["id"]
    (tmp_path / "workspaces" / project_id / "README.md").write_text("original\n", encoding="utf-8")

    session, _ = _start_session(
        client, project_id, "slow timeout task", timeout_seconds=1
    )
    detail = _wait_terminal(client, session["id"], timeout=12)
    assert detail["status"] == "failed", detail
    assert "session/prompt" in detail["error"]
    assert "within 1s" in detail["error"]
    assert detail["proposals"] == []
    assert detail["finalized"] is True
    assert detail["finished_at"] is not None
    finished = next(event for event in detail["events"] if event["type"] == "finished")
    assert finished["status"] == "failed"
    assert not (tmp_path / "data" / "opencode-sessions" / session["id"]).exists()
    assert (tmp_path / "workspaces" / project_id / "README.md").read_text(encoding="utf-8") == "original\n"


def test_conflicting_project_edit_blocks_proposal_and_preserves_user_change(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_opencode(tmp_path, monkeypatch)
    project = create_project(client, "OpenCode Conflict")
    project_id = project["id"]
    root = tmp_path / "workspaces" / project_id
    (root / "README.md").write_text("original\n", encoding="utf-8")

    session, _ = _start_session(client, project_id, "conflict edit task")
    wait_for_json(
        client,
        f"/api/v1/opencode/sessions/{session['id']}",
        lambda body: "Edited README." in body["answer"] and body["active"] is True,
        timeout=10,
    )
    (root / "README.md").write_text("user changed while agent ran\n", encoding="utf-8")

    detail = _wait_terminal(client, session["id"])
    assert detail["status"] == "completed", detail
    assert detail["proposals"] == []
    assert len(detail["conflicts"]) == 1
    assert detail["conflicts"][0]["path"] == "README.md"
    assert "changed while" in detail["conflicts"][0]["reason"]
    assert "no proposal was created" in detail["notice"].lower()
    assert (root / "README.md").read_text(encoding="utf-8") == "user changed while agent ran\n"


def test_session_validation_errors(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_opencode(tmp_path, monkeypatch)
    project = create_project(client, "OpenCode Validation")
    project_id = project["id"]

    unknown_project = client.post(
        "/api/v1/opencode/sessions/approval-requirements",
        json={"project_id": "00000000-0000-4000-8000-000000000000", "prompt": "hello"},
    )
    assert unknown_project.status_code == 404

    blank = client.post(
        "/api/v1/opencode/sessions/approval-requirements",
        json={"project_id": project_id, "prompt": "   "},
    )
    assert blank.status_code == 400

    requirements = client.post(
        "/api/v1/opencode/sessions/approval-requirements",
        json={"project_id": project_id, "prompt": "noop task"},
    ).json()
    approval_id = approve(
        client, requirements["kind"], project_id, requirements["payload"], note="noop"
    )
    bad_timeout = client.post(
        "/api/v1/opencode/sessions",
        json={
            "project_id": project_id,
            "prompt": "noop task",
            "approval_id": approval_id,
            "timeout_seconds": 0,
        },
    )
    assert bad_timeout.status_code == 422

    missing_session = client.get("/api/v1/opencode/sessions/00000000-0000-4000-8000-000000000000")
    assert missing_session.status_code == 404
    missing_stream = client.get("/api/v1/opencode/sessions/00000000-0000-4000-8000-000000000000/stream")
    assert missing_stream.status_code == 404
    missing_cancel = client.post("/api/v1/opencode/sessions/00000000-0000-4000-8000-000000000000/cancel")
    assert missing_cancel.status_code == 404


def test_stale_opencode_recovery_fails_run_and_cleans_leftover_directories(
    client: TestClient, tmp_path: Path
) -> None:
    project = create_project(client, "OpenCode Recovery")
    run_id = new_id()
    now = utc_now()
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO agent_runs (
                id, run_id, task_id, workflow_run_id, project_id, role, provider_id, model,
                status, contract_json, output_json, error, created_at, started_at, finished_at
            ) VALUES (?, NULL, NULL, NULL, ?, 'opencode', 'opencode-acp', 'fake/model',
                      'running', '{}', '{}', '', ?, ?, NULL)
            """,
            (run_id, project["id"], now, now),
        )

    data_dir = tmp_path / "data"
    stale_session = data_dir / "opencode-sessions" / "stale-session"
    stale_session.mkdir(parents=True)
    (stale_session / "workspace").mkdir()
    stale_diag = data_dir / "opencode-diagnostics" / "stale-diagnostic"
    stale_diag.mkdir(parents=True)

    assert recover_stale_opencode_sessions() == 1
    assert not stale_session.exists()
    assert not stale_diag.exists()

    run = client.get(f"/api/v1/agents/runs/{run_id}")
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["status"] == "failed"
    assert "Interrupted by a runtime restart" in body["error"]
    assert body["finished_at"] is not None
