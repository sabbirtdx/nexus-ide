"""Shared HTTP client construction with a test transport hook."""

from __future__ import annotations

import httpx

_transport_override: httpx.AsyncBaseTransport | None = None


def set_transport_override(transport: httpx.AsyncBaseTransport | None) -> None:
    """Testing hook: route provider HTTP calls through an in-memory transport."""
    global _transport_override
    _transport_override = transport


def get_transport_override() -> httpx.AsyncBaseTransport | None:
    return _transport_override


def provider_timeout(read_seconds: float = 90.0) -> httpx.Timeout:
    return httpx.Timeout(connect=5.0, read=read_seconds, write=15.0, pool=5.0)


def build_http_client(read_seconds: float = 90.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=provider_timeout(read_seconds),
        follow_redirects=False,
        transport=_transport_override,
    )
