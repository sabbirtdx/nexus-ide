"""Command-line interface for the NEXUS IDE local runtime and maintenance tasks."""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from app.core.config import settings


def _data_dir() -> Path:
    from app.database.connection import get_data_dir

    return get_data_dir()


def _pid_file() -> Path:
    return _data_dir() / "nexus.pid"


def _read_pid() -> int | None:
    path = _pid_file()
    if not path.exists():
        return None
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (ValueError, OSError):
        return None


def _pid_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _port_available(host: str, port: int) -> bool:
    """Return whether at least one address for this host can bind the requested port."""
    try:
        addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)
    except OSError:
        return False
    for family, socktype, proto, _, address in addresses:
        probe = socket.socket(family, socktype, proto)
        try:
            probe.bind(address)
            return True
        except OSError:
            continue
        finally:
            probe.close()
    return False


def _http_health(host: str, port: int, timeout: float = 2.0) -> dict | None:
    import httpx

    url_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    if ":" in url_host and not url_host.startswith("["):
        url_host = f"[{url_host}]"
    try:
        response = httpx.get(f"http://{url_host}:{port}/api/v1/health", timeout=timeout)
        if response.status_code == 200:
            return response.json()
    except Exception:
        return None
    return None


def cmd_init(args: argparse.Namespace) -> int:
    from app.database.connection import get_data_dir, initialize_database

    initialize_database()
    data_dir = get_data_dir()
    print(f"Initialized NEXUS IDE data directory: {data_dir}")
    print("Database migrations applied. No providers or models are enabled by default.")
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    import uvicorn

    from app.database.connection import initialize_database

    existing = _read_pid()
    if existing and _pid_alive(existing):
        print(
            f"NEXUS runtime already has a live PID record ({existing}). "
            "The --force option cannot safely override a live process; use 'nexus-runtime stop' first."
        )
        return 1

    host = args.host or settings.host
    port = args.port if args.port is not None else settings.port
    if not 1 <= port <= 65535:
        print("Port must be between 1 and 65535.", file=sys.stderr)
        return 2
    if host not in {"127.0.0.1", "localhost", "::1"}:
        from app.core.config import access_token, remote_access_enabled

        if not (remote_access_enabled() and len(access_token()) >= 16):
            print(
                "Refusing to bind NEXUS IDE outside loopback. "
                "Remote access requires NEXUS_REMOTE_ACCESS=1 and NEXUS_ACCESS_TOKEN (min 16 characters).",
                file=sys.stderr,
            )
            return 2
        print(
            "Remote access enabled: non-loopback peers must present NEXUS_ACCESS_TOKEN "
            "(or NEXUS_READ_TOKEN for read-only). Use a firewall/VPN or TLS tunnel; "
            "this runtime does not terminate TLS.",
            file=sys.stderr,
        )
    if not _port_available(host, port):
        print(f"Port {port} is already in use or cannot be bound on {host}.", file=sys.stderr)
        return 1

    initialize_database()
    pid_path = _pid_file()
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    if pid_path.exists():
        # A dead PID record is stale; remove only after confirming it is not alive.
        pid_path.unlink(missing_ok=True)
    try:
        descriptor = os.open(pid_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print("Another NEXUS runtime start is already initializing. Try again shortly.", file=sys.stderr)
        return 1
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        pid_path.unlink(missing_ok=True)
        raise
    if os.name != "nt":
        os.chmod(pid_path, 0o600)
    print(f"Starting NEXUS IDE runtime on http://{host}:{port} (data: {_data_dir()})")
    print("Press Ctrl+C to stop. Background agents and schedulers run inside this process.")
    try:
        uvicorn.run("app.main:app", host=host, port=port, log_level="info", access_log=False)
    except OSError as exc:
        print(f"Could not start NEXUS runtime on {host}:{port}: {exc}", file=sys.stderr)
        return 1
    finally:
        try:
            if _read_pid() == os.getpid():
                pid_path.unlink(missing_ok=True)
        except OSError:
            pass
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    pid = _read_pid()
    host = args.host or settings.host
    port = args.port or settings.port
    health = _http_health(host, port)
    payload = {
        "running": bool(health) or (pid is not None and _pid_alive(pid)),
        "pid": pid if pid is not None and _pid_alive(pid) else None,
        "pid_file": str(_pid_file()),
        "health_url": f"http://{host}:{port}/api/v1/health",
        "health": health,
        "data_dir": str(_data_dir()),
        "version": settings.version,
    }
    print(json.dumps(payload, indent=2))
    return 0 if payload["running"] and health else 1


def cmd_stop(args: argparse.Namespace) -> int:
    pid = _read_pid()
    if pid is None or not _pid_alive(pid):
        print("NEXUS runtime is not running according to the pid file.")
        _pid_file().unlink(missing_ok=True)
        return 0
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as exc:
        print(f"Could not signal process {pid}: {exc}", file=sys.stderr)
        return 1
    deadline = time.time() + 10
    while time.time() < deadline:
        if not _pid_alive(pid):
            _pid_file().unlink(missing_ok=True)
            print(f"Stopped NEXUS runtime (pid {pid}).")
            return 0
        time.sleep(0.25)
    print(f"Process {pid} did not stop within 10 seconds. No SIGKILL was sent; stop it manually if needed.", file=sys.stderr)
    return 1


def cmd_doctor(args: argparse.Namespace) -> int:
    from app.database.connection import initialize_database
    from app.security.service import get_diagnostics

    initialize_database()
    diagnostics = get_diagnostics()
    print(f"NEXUS IDE diagnostics — runtime {diagnostics['runtime']['app_version']} on {diagnostics['runtime']['platform']}/{diagnostics['runtime']['machine']}")
    print(f"Python {diagnostics['runtime']['python']} · database {diagnostics['paths']['database']}")
    failed_required = False
    for check in diagnostics["checks"]:
        mark = "PASS" if check["ok"] else "WARN"
        if check["name"] in {"data_dir_writable", "database_integrity"} and not check["ok"]:
            failed_required = True
        print(f"[{mark}] {check['name']}: {check['detail']}")
    if args.json:
        print(json.dumps(diagnostics, indent=2))
    print("Diagnostics never print API keys or tokens.")
    return 1 if failed_required else 0


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def cmd_update(args: argparse.Namespace) -> int:
    repo = _repo_root()
    if not (repo / ".git").exists():
        print(f"No git checkout found at {repo}. Update by replacing the application files manually; your data directory is untouched.")
        return 1
    print(f"Repository: {repo}")
    print("This will run 'git pull --ff-only' and reinstall the runtime package in editable mode.")
    print("Your local data, credentials, and workspaces are preserved.")
    if not args.yes:
        answer = input("Continue? [y/N] ").strip().lower()
        if answer != "y":
            print("Update cancelled.")
            return 1
    pull = subprocess.run(["git", "-C", str(repo), "pull", "--ff-only"], capture_output=True, text=True)
    print((pull.stdout or "").strip() or "(no output)")
    if pull.returncode != 0:
        print((pull.stderr or "git pull failed").strip(), file=sys.stderr)
        return pull.returncode
    install = subprocess.run([sys.executable, "-m", "pip", "install", "--no-build-isolation", "-e", f"{repo / 'runtime'}[dev]"], capture_output=True, text=True)
    if install.returncode != 0:
        print((install.stderr or "pip install failed").strip(), file=sys.stderr)
        return install.returncode
    print("Runtime package updated in editable mode. No migrations are deleted and no data is removed.")
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    print("NEXUS IDE keeps its data unless you explicitly purge it:")
    print(f"  Data directory: {_data_dir()}")
    print("  Application files: remove the repository folder yourself if desired.")
    print("  Python package: run 'pip uninstall nexus-ide-runtime'.")
    if not args.purge_data:
        print("Uninstall guidance complete. Nothing was deleted.")
        return 0
    if not args.yes:
        answer = input("This permanently deletes the data directory above, including projects, chats, backups, and credentials.\nType DELETE to confirm: ").strip()
        if answer != "DELETE":
            print("Purge cancelled. Nothing was deleted.")
            return 1
    import shutil

    target = _data_dir()
    if target.exists():
        if args.purge_backups:
            shutil.rmtree(target)
        else:
            for child in target.iterdir():
                if child.name == "backups":
                    continue
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            print(f"Removed data in {target} except backups/ (use --purge-backups to remove those too).")
            return 0
        print(f"Removed {target}.")
    else:
        print("Data directory does not exist; nothing to purge.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="nexus-runtime", description="NEXUS IDE local runtime CLI")
    parser.add_argument("--version", action="version", version=f"NEXUS IDE runtime {settings.version}")
    sub = parser.add_subparsers(dest="command", required=True)

    init_parser = sub.add_parser("init", help="Initialize the local database and data directory")
    init_parser.set_defaults(func=cmd_init)

    start = sub.add_parser("start", help="Start the local runtime on loopback")
    start.add_argument("--host", default=None, help="Loopback host (default 127.0.0.1)")
    start.add_argument("--port", type=int, default=None, help="Port (default 8765)")
    start.add_argument("--force", action="store_true", help="Deprecated compatibility flag; never overrides a live PID record")
    start.set_defaults(func=cmd_start)

    status = sub.add_parser("status", help="Show runtime health and process status")
    status.add_argument("--host", default=None)
    status.add_argument("--port", type=int, default=None)
    status.set_defaults(func=cmd_status)

    stop = sub.add_parser("stop", help="Stop the running runtime via its pid file")
    stop.set_defaults(func=cmd_stop)

    doctor = sub.add_parser("doctor", help="Run local diagnostics without exposing secrets")
    doctor.add_argument("--json", action="store_true", help="Also print the raw diagnostics JSON")
    doctor.set_defaults(func=cmd_doctor)

    update = sub.add_parser("update", help="Update application code from git without touching data")
    update.add_argument("--yes", action="store_true")
    update.set_defaults(func=cmd_update)

    uninstall = sub.add_parser("uninstall", help="Show uninstall steps; purge data only when explicitly requested")
    uninstall.add_argument("--purge-data", action="store_true", help="Explicitly delete the local data directory")
    uninstall.add_argument("--purge-backups", action="store_true", help="Also delete backups when purging data")
    uninstall.add_argument("--yes", action="store_true", help="Skip interactive confirmation (requires --purge-data to take effect)")
    uninstall.set_defaults(func=cmd_uninstall)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
