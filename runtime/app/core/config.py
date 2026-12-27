"""Environment-backed configuration for the local runtime."""

from __future__ import annotations

import os
from dataclasses import dataclass

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
MIN_TOKEN_LENGTH = 16


def _csv_env(name: str, default: str) -> tuple[str, ...]:
    raw = os.getenv(name, default)
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _flag_env(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def remote_access_enabled() -> bool:
    """True when the operator explicitly opted in to remote access."""
    return _flag_env("NEXUS_REMOTE_ACCESS")


def access_token() -> str:
    """Admin bearer token for remote peers (never returned by any API)."""
    return os.getenv("NEXUS_ACCESS_TOKEN", "").strip()


def read_token() -> str:
    """Optional read-only bearer token for remote peers."""
    return os.getenv("NEXUS_READ_TOKEN", "").strip()


def loopback_bypass_disabled() -> bool:
    """When true, loopback peers must authenticate too (e.g. behind a same-host reverse proxy)."""
    return _flag_env("NEXUS_DISABLE_LOOPBACK_BYPASS")


def token_enforcement_active(host: str | None = None) -> bool:
    """Bearer tokens are required whenever remote exposure is possible."""
    bound = host if host is not None else os.getenv("NEXUS_HOST", "127.0.0.1").strip()
    return remote_access_enabled() or bound not in LOOPBACK_HOSTS


@dataclass(frozen=True, slots=True)
class Settings:
    app_name: str = "NEXUS IDE Local Runtime"
    version: str = "0.1.0"
    host: str = "127.0.0.1"
    port: int = 8765
    cors_origins: tuple[str, ...] = (
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    )
    allowed_hosts: tuple[str, ...] = (
        "127.0.0.1",
        "localhost",
        "[::1]",
    )

    @classmethod
    def from_environment(cls) -> "Settings":
        host = os.getenv("NEXUS_HOST", "127.0.0.1").strip()
        remote = remote_access_enabled()
        token = access_token()
        read_only = read_token()

        if host not in LOOPBACK_HOSTS and not remote:
            raise ValueError(
                "NEXUS runtime must bind to loopback only. "
                "Set NEXUS_REMOTE_ACCESS=1 and NEXUS_ACCESS_TOKEN (min 16 characters) "
                "to opt in to remote binding."
            )
        if (remote or host not in LOOPBACK_HOSTS) and len(token) < MIN_TOKEN_LENGTH:
            raise ValueError(
                "NEXUS_ACCESS_TOKEN must be at least 16 characters when remote access "
                "is enabled or the runtime binds outside loopback."
            )
        if read_only and len(read_only) < MIN_TOKEN_LENGTH:
            raise ValueError("NEXUS_READ_TOKEN must be at least 16 characters when set.")
        if read_only and read_only == token:
            raise ValueError("NEXUS_READ_TOKEN must differ from NEXUS_ACCESS_TOKEN.")

        try:
            port = int(os.getenv("NEXUS_PORT", "8765"))
        except ValueError as exc:
            raise ValueError("NEXUS_PORT must be an integer.") from exc

        if not 1 <= port <= 65535:
            raise ValueError("NEXUS_PORT must be between 1 and 65535.")

        exposed = remote or host not in LOOPBACK_HOSTS
        return cls(
            host=host,
            port=port,
            cors_origins=_csv_env(
                "NEXUS_CORS_ORIGINS",
                "http://127.0.0.1:5173,http://localhost:5173",
            ),
            # LAN peers reach the runtime by IP/hostname, so the Host allow-list
            # must accept any host once remote exposure is explicitly enabled.
            allowed_hosts=("*",) if exposed else ("127.0.0.1", "localhost", "[::1]"),
        )


settings = Settings.from_environment()
