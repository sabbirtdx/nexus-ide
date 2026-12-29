"""Shared HTTP client construction with DNS pinning and a test transport hook."""

from __future__ import annotations

import httpx

from app.core.netguard import UnsafeUrlError, resolve_pinned_target

_transport_override: httpx.AsyncBaseTransport | None = None


def set_transport_override(transport: httpx.AsyncBaseTransport | None) -> None:
    """Testing hook: route provider HTTP calls through an in-memory transport."""
    global _transport_override
    _transport_override = transport


def get_transport_override() -> httpx.AsyncBaseTransport | None:
    return _transport_override


class PinnedNetworkTransport(httpx.AsyncBaseTransport):
    """Connect only to DNS answers validated at request time.

    Hostnames are resolved and validated immediately before connecting, the URL
    host is replaced with a validated IP literal from that same DNS answer (with
    fallback across the other validated addresses), and the original hostname is
    preserved via the Host header and the ``sni_hostname`` extension (which
    httpcore passes as ``server_hostname`` for TLS certificate verification).
    This closes the validate-to-connect DNS rebinding gap for every request made
    through this transport. Redirects are disabled by callers.
    """

    def __init__(self, inner: httpx.AsyncBaseTransport | None = None) -> None:
        self._inner = inner if inner is not None else httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        try:
            target = resolve_pinned_target(str(request.url))
        except UnsafeUrlError as exc:
            raise httpx.ConnectError(f"Blocked by outbound network policy: {exc}", request=request) from exc
        if target.literal:
            return await self._inner.handle_async_request(request)
        for index, address in enumerate(target.addresses):
            request.url = request.url.copy_with(host=address)
            request.headers["Host"] = target.host_header
            request.extensions["sni_hostname"] = target.original_host
            try:
                return await self._inner.handle_async_request(request)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if index == len(target.addresses) - 1:
                    raise
        raise httpx.ConnectError("Blocked by outbound network policy: no validated addresses.", request=request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def provider_timeout(read_seconds: float = 90.0) -> httpx.Timeout:
    return httpx.Timeout(connect=5.0, read=read_seconds, write=15.0, pool=5.0)


def build_http_client(read_seconds: float = 90.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=provider_timeout(read_seconds),
        follow_redirects=False,
        transport=_transport_override if _transport_override is not None else PinnedNetworkTransport(),
    )
