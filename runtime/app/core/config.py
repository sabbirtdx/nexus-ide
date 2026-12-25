"""Environment-backed configuration for the local runtime."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _csv_env(name: str, default: str) -> tuple[str, ...]:
    raw = os.getenv(name, default)
    return tuple(item.strip() for item in raw.split(",") if item.strip())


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
        "testserver",
    )

    @classmethod
    def from_environment(cls) -> "Settings":
        host = os.getenv("NEXUS_HOST", "127.0.0.1").strip()
        if host not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError(
                "NEXUS runtime must bind to loopback only. "
                "Remote binding is not supported by this runtime foundation."
            )

        try:
            port = int(os.getenv("NEXUS_PORT", "8765"))
        except ValueError as exc:
            raise ValueError("NEXUS_PORT must be an integer.") from exc

        if not 1 <= port <= 65535:
            raise ValueError("NEXUS_PORT must be between 1 and 65535.")

        return cls(
            host=host,
            port=port,
            cors_origins=_csv_env(
                "NEXUS_CORS_ORIGINS",
                "http://127.0.0.1:5173,http://localhost:5173",
            ),
        )


settings = Settings.from_environment()
