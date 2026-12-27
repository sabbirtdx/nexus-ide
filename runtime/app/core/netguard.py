"""Shared outbound URL safety validation (SSRF guard) for HTTP endpoints."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "::1", "[::1]"}
LOCAL_SUFFIXES = (".local", ".localdomain", ".lan", ".internal", ".localhost")
BLOCKED_HOSTNAMES = {"metadata.google.internal", "metadata", "instance-data"}
BLOCKED_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)


class UnsafeUrlError(ValueError):
    """Raised when a URL violates the outbound SSRF policy."""


def host_is_local(host: str) -> bool:
    lowered = host.strip("[]").casefold()
    if lowered in {"localhost", "::1"}:
        return True
    if lowered.endswith(LOCAL_SUFFIXES):
        return True
    try:
        address = ipaddress.ip_address(lowered)
    except ValueError:
        return False
    return address.is_loopback or address.is_private or address.is_link_local


def _blocked_reason(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str | None:
    """Return a rejection reason for a literal/resolved address, unwrapping IPv4-mapped IPv6."""
    candidates: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [address]
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        candidates.append(address.ipv4_mapped)
    for candidate in candidates:
        if candidate.is_link_local or any(
            candidate.version == network.version and candidate in network for network in BLOCKED_NETWORKS
        ):
            return "Link-local and metadata addresses are blocked."
    for candidate in candidates:
        if candidate.is_unspecified or candidate.is_multicast or candidate.is_reserved:
            return "This IP address range is not allowed."
    return None


def validate_http_url(url: str, *, purpose: str = "Endpoint") -> str:
    """Validate a configured HTTP endpoint against SSRF and transport rules.

    Returns the cleaned URL (stripped, no trailing slash) or raises UnsafeUrlError.
    Rules: http/https only, no embedded credentials or fragments, no blocked
    hostnames/metadata/link-local addresses, HTTPS required for non-local hosts,
    and HTTPS hostnames must not resolve into blocked networks.
    """
    cleaned = url.strip().rstrip("/")
    if not cleaned or len(cleaned) > 500:
        raise UnsafeUrlError(f"{purpose} must be between 1 and 500 characters.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise UnsafeUrlError(f"{purpose} must use http:// or https://.")
    if parsed.username or parsed.password:
        raise UnsafeUrlError(f"{purpose} must not contain embedded credentials.")
    if parsed.fragment:
        raise UnsafeUrlError(f"{purpose} must not contain a fragment.")
    host = (parsed.hostname or "").casefold()
    if not host:
        raise UnsafeUrlError(f"{purpose} must include a hostname.")
    if host in BLOCKED_HOSTNAMES:
        raise UnsafeUrlError("This hostname is blocked by the SSRF policy.")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        reason = _blocked_reason(literal)
        if reason:
            raise UnsafeUrlError(reason)
    if parsed.scheme == "http" and not host_is_local(host):
        raise UnsafeUrlError(f"HTTPS is required for non-local {purpose.lower()}s.")
    if parsed.scheme == "https" and not host_is_local(host):
        try:
            infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
        except (socket.gaierror, OSError):
            infos = []
        for info in infos:
            try:
                resolved = ipaddress.ip_address(info[4][0])
            except ValueError:
                continue
            reason = _blocked_reason(resolved)
            if reason:
                raise UnsafeUrlError(reason)
            if not resolved.is_global:
                raise UnsafeUrlError("Hostname resolves to a non-public address.")
    return cleaned
