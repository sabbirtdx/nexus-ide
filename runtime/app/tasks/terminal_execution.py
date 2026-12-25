"""Approval-gated commands in a fail-closed Bubblewrap workspace sandbox."""
from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import stat
import signal
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from app.database.connection import get_connection
from app.projects.service import ProjectNotFoundError, get_project
from app.tasks.proposals import ProposalNotFoundError, get_proposal
from app.workspace.service import _project_root

MAX_COMMAND_CHARS = 4096
MAX_ARGUMENTS = 64
MAX_ARGUMENT_CHARS = 2048
MAX_OUTPUT_BYTES = 256 * 1024
MAX_RUNTIME_SECONDS = 300
_ALLOWED_EXECUTABLES = {
    "python", "python3", "pytest", "node", "npm", "npx", "pnpm", "yarn",
    "go", "cargo", "rustc", "javac", "java", "gradle",
}
_ACTIVE: dict[str, asyncio.Task[None]] = {}

class TerminalExecutionNotFoundError(Exception):
    pass

class TerminalExecutionStateError(Exception):
    pass

class InvalidTerminalCommandError(Exception):
    pass

class SandboxUnavailableError(Exception):
    pass

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()

def parse_command(command: str) -> list[str]:
    if not isinstance(command, str) or not command.strip() or len(command) > MAX_COMMAND_CHARS:
        raise InvalidTerminalCommandError("Enter a command between 1 and 4096 characters.")
    try:
        argv = shlex.split(command, posix=True)
    except ValueError as exc:
        raise InvalidTerminalCommandError("Command quoting is invalid.") from exc
    if not argv or len(argv) > MAX_ARGUMENTS:
        raise InvalidTerminalCommandError("Command must contain between 1 and 64 arguments.")
    if any(not item or len(item) > MAX_ARGUMENT_CHARS or "\x00" in item for item in argv):
        raise InvalidTerminalCommandError("Command arguments must be non-empty and at most 2048 characters.")
    executable_token = argv[0]
    if "/" in executable_token or "\\" in executable_token:
        relative_executable = PurePosixPath(executable_token)
        if (
            "\\" in executable_token
            or not executable_token.startswith("./")
            or relative_executable.is_absolute()
            or any(part in {"", ".", ".."} for part in relative_executable.parts)
        ):
            raise InvalidTerminalCommandError("Executable paths must be safe paths relative to the selected project.")
        executable = relative_executable.name.casefold()
    else:
        executable = executable_token.casefold()
    if executable not in _ALLOWED_EXECUTABLES:
        raise InvalidTerminalCommandError(
            "This command is not in the supported build/test tool allowlist. Shells and arbitrary executables are disabled."
        )
    return argv

def sandbox_capability() -> dict:
    if not sys.platform.startswith("linux"):
        return {"available": False, "sandbox": "bubblewrap", "reason": "The isolated command runner currently requires Linux with Bubblewrap. Windows and Android/Termux are not enabled."}
    executable = shutil.which("bwrap")
    prlimit = shutil.which("prlimit")
    if not executable or not prlimit:
        return {"available": False, "sandbox": "bubblewrap", "reason": "Bubblewrap (bwrap) and util-linux prlimit are both required. Execution remains disabled until both are available."}
    required = [Path("/usr"), Path("/etc")]
    missing = [str(path) for path in required if not path.is_dir()]
    if missing:
        return {"available": False, "sandbox": "bubblewrap", "reason": "Required read-only system directories are unavailable: " + ", ".join(missing)}
    return {"available": True, "sandbox": "bubblewrap", "reason": None}

def _assert_workspace_has_no_external_hardlinks(project_root: Path) -> None:
    """Reject hardlinks that could alias host files outside the writable bind mount."""
    scanned = 0

    def raise_walk_error(error: OSError) -> None:
        raise SandboxUnavailableError("The project workspace could not be fully inspected for filesystem aliases.") from error

    for directory, child_dirs, filenames in os.walk(project_root, topdown=True, followlinks=False, onerror=raise_walk_error):
        child_dirs[:] = [
            name for name in child_dirs
            if not (Path(directory) / name).is_symlink()
        ]
        for filename in filenames:
            target = Path(directory) / filename
            try:
                info = target.lstat()
            except OSError as exc:
                raise SandboxUnavailableError("The project workspace changed during its safety scan.") from exc
            scanned += 1
            if scanned > 100_000:
                raise SandboxUnavailableError("The project contains too many files for a bounded sandbox safety scan.")
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                raise SandboxUnavailableError(
                    "Execution is blocked because the project contains hard-linked files that may alias host files."
                )


def build_sandbox_argv(project_root: Path, argv: list[str]) -> list[str]:
    capability = sandbox_capability()
    if not capability["available"]:
        raise SandboxUnavailableError(capability["reason"])
    bwrap = shutil.which("bwrap")
    prlimit = shutil.which("prlimit")
    args = [
        prlimit, "--cpu=240:240", "--fsize=67108864:67108864", "--nofile=128:128", "--",
        bwrap, "--die-with-parent", "--new-session",
        "--unshare-user", "--unshare-pid", "--unshare-net",
        "--unshare-ipc", "--unshare-uts", "--cap-drop", "ALL",
        "--ro-bind", "/usr", "/usr",
        "--ro-bind", "/etc", "/etc",
    ]
    # Bind common executable/library locations read-only. No host home or data
    # directory is mounted; only the selected project is writable.
    for system_path in ("/bin", "/sbin", "/lib", "/lib64", "/opt"):
        if Path(system_path).exists():
            args.extend(["--ro-bind", system_path, system_path])
    args.extend([
        "--dev", "/dev", "--proc", "/proc",
        "--tmpfs", "/tmp", "--dir", "/workspace",
        "--bind", str(project_root), "/workspace",
        "--chdir", "/workspace",
        "--clearenv",
        "--setenv", "PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "--setenv", "HOME", "/tmp",
        "--setenv", "TMPDIR", "/tmp",
        "--setenv", "TMP", "/tmp",
        "--setenv", "TEMP", "/tmp",
        "--setenv", "CI", "1",
        "--setenv", "NO_COLOR", "1",
        "--setenv", "GIT_CONFIG_NOSYSTEM", "1",
        "--setenv", "GIT_CONFIG_GLOBAL", "/dev/null",
        "--",
        *argv,
    ])
    return args

def _record(row) -> dict:
    item = dict(row)
    item["command_argv"] = json.loads(item["command_argv"])
    return item

def create_execution(project_id: str, command: str, proposal_id: str | None = None) -> dict:
    get_project(project_id)
    if proposal_id is not None:
        try:
            proposal = get_proposal(proposal_id)
        except ProposalNotFoundError:
            raise
        if proposal["project_id"] != project_id:
            raise TerminalExecutionStateError("Verification proposal belongs to a different project.")
        if proposal["status"] != "applied":
            raise TerminalExecutionStateError("Only an applied code proposal can be linked as verification evidence.")
    argv = parse_command(command)
    execution_id, now = str(uuid.uuid4()), _now()
    with get_connection() as connection:
        connection.execute(
            """INSERT INTO terminal_executions
            (id, project_id, proposal_id, command_argv, display_command, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)""",
            (execution_id, project_id, proposal_id, json.dumps(argv), shlex.join(argv), now, now),
        )
        connection.execute(
            "INSERT INTO terminal_execution_events(execution_id,event_type,message,created_at) VALUES (?,'created','Command submitted for explicit approval.',?)",
            (execution_id, now),
        )
    return get_execution(execution_id)

def get_execution(execution_id: str) -> dict:
    with get_connection() as connection:
        row = connection.execute("SELECT * FROM terminal_executions WHERE id=?", (execution_id,)).fetchone()
        if row is None:
            raise TerminalExecutionNotFoundError(execution_id)
        events = connection.execute(
            "SELECT id,event_type,message,created_at FROM terminal_execution_events WHERE execution_id=? ORDER BY id",
            (execution_id,),
        ).fetchall()
        return {**_record(row), "events": [dict(event) for event in events]}

def list_executions(project_id: str | None = None, limit: int = 50) -> list[dict]:
    if project_id is not None:
        get_project(project_id)
    with get_connection() as connection:
        if project_id:
            rows = connection.execute(
                "SELECT * FROM terminal_executions WHERE project_id=? ORDER BY created_at DESC LIMIT ?",
                (project_id, min(max(limit, 1), 100)),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM terminal_executions ORDER BY created_at DESC LIMIT ?",
                (min(max(limit, 1), 100),),
            ).fetchall()
        return [_record(row) for row in rows]

def approve_execution(execution_id: str) -> dict:
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status, project_id FROM terminal_executions WHERE id=?", (execution_id,)).fetchone()
        if row is None:
            raise TerminalExecutionNotFoundError(execution_id)
        if row["status"] != "pending":
            raise TerminalExecutionStateError("Only pending commands can be approved.")
        connection.execute("UPDATE terminal_executions SET status='approved',updated_at=? WHERE id=?", (now, execution_id))
        connection.execute(
            "INSERT INTO terminal_execution_events(execution_id,event_type,message,created_at) VALUES (?,'approved','User explicitly approved this exact command.',?)",
            (execution_id, now),
        )
    return get_execution(execution_id)

def _start_execution(execution_id: str) -> dict:
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status, project_id FROM terminal_executions WHERE id=?", (execution_id,)).fetchone()
        if row is None:
            raise TerminalExecutionNotFoundError(execution_id)
        if row["status"] != "approved":
            raise TerminalExecutionStateError("Approve this exact command before execution.")
        active = connection.execute(
            "SELECT id FROM terminal_executions WHERE project_id=? AND status='running' LIMIT 1",
            (row["project_id"],),
        ).fetchone()
        if active is not None:
            raise TerminalExecutionStateError("Another terminal command is already running for this project.")
        connection.execute(
            "UPDATE terminal_executions SET status='running',started_at=?,updated_at=? WHERE id=?",
            (now, now, execution_id),
        )
        connection.execute(
            "INSERT INTO terminal_execution_events(execution_id,event_type,message,created_at) VALUES (?,'started','Approved command started in an isolated, network-disabled workspace sandbox.',?)",
            (execution_id, now),
        )
    return get_execution(execution_id)

def _finish(execution_id: str, status: str, *, exit_code: int | None = None, output: str = "", error: str | None = None) -> dict:
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT status FROM terminal_executions WHERE id=?", (execution_id,)).fetchone()
        if row is None:
            raise TerminalExecutionNotFoundError(execution_id)
        if row["status"] != "running":
            return get_execution(execution_id)
        connection.execute(
            """UPDATE terminal_executions SET status=?,exit_code=?,output=?,error=?,updated_at=?,completed_at=?
            WHERE id=? AND status='running'""",
            (status, exit_code, output[:MAX_OUTPUT_BYTES], error[:1000] if error else None, now, now, execution_id),
        )
        message = error[:1000] if error else (f"Command finished with exit code {exit_code}." if exit_code is not None else "Command finished.")
        connection.execute(
            "INSERT INTO terminal_execution_events(execution_id,event_type,message,created_at) VALUES (?,?,?,?)",
            (execution_id, status, message, now),
        )
    return get_execution(execution_id)

async def _run(execution_id: str) -> None:
    process = None
    reader = None
    try:
        record = get_execution(execution_id)
        root = _project_root(record["project_id"])
        _assert_workspace_has_no_external_hardlinks(root)
        command = build_sandbox_argv(root, record["command_argv"])
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
            limit=64 * 1024,
        )
        output = bytearray()
        overflow = False

        async def collect() -> None:
            nonlocal overflow
            assert process.stdout is not None
            while True:
                chunk = await process.stdout.read(8192)
                if not chunk:
                    break
                remaining = MAX_OUTPUT_BYTES - len(output)
                if remaining > 0:
                    output.extend(chunk[:remaining])
                if len(chunk) > remaining:
                    overflow = True
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    break

        reader = asyncio.create_task(collect())
        timed_out = False
        try:
            await asyncio.wait_for(process.wait(), timeout=MAX_RUNTIME_SECONDS)
        except asyncio.TimeoutError:
            timed_out = True
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.wait()
        await reader
        text_output = bytes(output).decode("utf-8", errors="replace")
        if timed_out:
            _finish(execution_id, "failed", exit_code=process.returncode, output=text_output, error=f"Command exceeded the {MAX_RUNTIME_SECONDS}-second time limit.")
        elif overflow:
            _finish(execution_id, "failed", exit_code=process.returncode, output=text_output, error=f"Command output exceeded the {MAX_OUTPUT_BYTES}-byte limit.")
        elif process.returncode == 0:
            _finish(execution_id, "succeeded", exit_code=0, output=text_output)
        else:
            _finish(execution_id, "failed", exit_code=process.returncode, output=text_output, error=f"Command exited with status {process.returncode}.")
    except asyncio.CancelledError:
        if process is not None and process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                await process.wait()
            except Exception:
                pass
        if reader is not None and not reader.done():
            try:
                await reader
            except Exception:
                pass
        raise
    except SandboxUnavailableError as exc:
        _finish(execution_id, "blocked", error=str(exc))
    except Exception as exc:
        try:
            _finish(execution_id, "failed", error=f"Local command runner failed: {type(exc).__name__}.")
        except Exception:
            pass
    finally:
        current = asyncio.current_task()
        if _ACTIVE.get(execution_id) is current:
            _ACTIVE.pop(execution_id, None)

def launch_execution(execution_id: str) -> None:
    current = _ACTIVE.get(execution_id)
    if current is not None and not current.done():
        raise TerminalExecutionStateError("This command is already active.")
    _start_execution(execution_id)
    _ACTIVE[execution_id] = asyncio.create_task(_run(execution_id))

def cancel_execution(execution_id: str) -> dict:
    record = get_execution(execution_id)
    if record["status"] not in {"pending", "approved", "running"}:
        raise TerminalExecutionStateError(f"Command cannot be cancelled from '{record['status']}'.")
    if record["status"] == "running":
        job = _ACTIVE.get(execution_id)
        if job is None:
            raise TerminalExecutionStateError("The active process is unavailable; restart recovery will mark it failed.")
        job.cancel()
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "UPDATE terminal_executions SET status='cancelled',updated_at=?,completed_at=? WHERE id=? AND status IN ('pending','approved','running')",
            (now, now, execution_id),
        )
        connection.execute(
            "INSERT INTO terminal_execution_events(execution_id,event_type,message,created_at) VALUES (?,'cancelled','Command cancelled by user.',?)",
            (execution_id, now),
        )
    return get_execution(execution_id)

def recover_interrupted_executions() -> int:
    now = _now()
    with get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        rows = connection.execute("SELECT id FROM terminal_executions WHERE status='running'").fetchall()
        for row in rows:
            connection.execute(
                "UPDATE terminal_executions SET status='failed',error='Runtime restarted before command completion.',updated_at=?,completed_at=? WHERE id=?",
                (now, now, row["id"]),
            )
            connection.execute(
                "INSERT INTO terminal_execution_events(execution_id,event_type,message,created_at) VALUES (?,'failed','Runtime restarted before command completion.',?)",
                (row["id"], now),
            )
    return len(rows)
