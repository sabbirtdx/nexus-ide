"""Shared outbound URL safety validation and DNS-pinned resolution helpers."""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlparse

LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "::1", "[::1]"}
LOCAL_SUFFIXES = (".local", ".localdomain", ".lan", ".internal", ".localhost")
BLOCKED_HOSTNAMES = {"metadata.google.internal", "metadata", "instance-data"}
BLOCKED_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


class UnsafeUrlError(ValueError):
    """Raised when a URL violates the outbound SSRF policy."""


@dataclass(frozen=True, slots=True)
class PinnedTarget:
    """A validated outbound destination.

    ``addresses`` are IP literals from the same DNS answer that passed
    validation; connecting only to them prevents a second, unvalidated DNS
    lookup (DNS rebinding). ``original_host`` must still be used for TLS SNI /
    certificate hostname verification and ``host_header`` for the HTTP Host header.
    """

    scheme: str
    addresses: tuple[str, ...]
    original_host: str
    port: int
    host_header: str
    literal: bool

    @property
    def connect_host(self) -> str:
        return self.addresses[0]


@dataclass(frozen=True, slots=True)
class _Endpoint:
    cleaned: str
    scheme: str
    host: str
    port: int
    host_header: str
    literal: IPAddress | None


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


def _blocked_reason(address: IPAddress) -> str | None:
    """Return a rejection reason for a literal/resolved address, unwrapping IPv4-mapped IPv6."""
    candidates: list[IPAddress] = [address]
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


def _parse_endpoint(url: str, purpose: str) -> _Endpoint:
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
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafeUrlError(f"{purpose} has an invalid port.") from exc
    try:
        literal: IPAddress | None = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None:
        reason = _blocked_reason(literal)
        if reason:
            raise UnsafeUrlError(reason)
    if parsed.scheme == "http" and not host_is_local(host):
        raise UnsafeUrlError(f"HTTPS is required for non-local {purpose.lower()}s.")
    return _Endpoint(
        cleaned=cleaned,
        scheme=parsed.scheme,
        host=host,
        port=port,
        host_header=parsed.netloc,
        literal=literal,
    )


def _resolve(host: str, port: int, purpose: str) -> list[IPAddress]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, OSError) as exc:
        raise UnsafeUrlError(f"Could not resolve the {purpose.lower()} hostname.") from exc
    addresses: list[IPAddress] = []
    for info in infos:
        try:
            address = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise UnsafeUrlError(f"Could not resolve the {purpose.lower()} hostname.")
    return addresses


def _validate_resolved(addresses: list[IPAddress], host: str, purpose: str) -> None:
    local = host_is_local(host)
    for address in addresses:
        reason = _blocked_reason(address)
        if reason:
            raise UnsafeUrlError(reason)
        if not local and not address.is_global:
            raise UnsafeUrlError("Hostname resolves to a non-public address.")


def validate_http_url(url: str, *, purpose: str = "Endpoint") -> str:
    """Validate a configured HTTP endpoint against SSRF and transport rules.

    Returns the cleaned URL (stripped, no trailing slash) or raises UnsafeUrlError.
    Rules: http/https only, no embedded credentials or fragments, no blocked
    hostnames/metadata/link-local addresses, HTTPS required for non-local hosts,
    and HTTPS hostnames must not resolve into blocked or non-public networks.
    DNS failures are deferred to request time; the HTTP transport re-resolves and
    validates the exact address it connects to (see ``resolve_pinned_target``).
    """
    endpoint = _parse_endpoint(url, purpose)
    if endpoint.literal is None and endpoint.scheme == "https" and not host_is_local(endpoint.host):
        try:
            addresses = _resolve(endpoint.host, endpoint.port, purpose)
        except UnsafeUrlError:
            addresses = []
        if addresses:
            _validate_resolved(addresses, endpoint.host, purpose)
    return endpoint.cleaned


def resolve_pinned_target(url: str, *, purpose: str = "Endpoint") -> PinnedTarget:
    """Validate ``url`` and resolve a hostname to addresses from one validated DNS answer.

    Raises ``UnsafeUrlError`` on policy violations or resolution failure. Callers
    must connect only to ``addresses`` while keeping ``original_host`` for TLS
    hostname verification / SNI and ``host_header`` for the HTTP Host header.
    """
    endpoint = _parse_endpoint(url, purpose)
    if endpoint.literal is not None:
        return PinnedTarget(
            scheme=endpoint.scheme,
            addresses=(str(endpoint.literal),),
            original_host=endpoint.host,
            port=endpoint.port,
            host_header=endpoint.host_header,
            literal=True,
        )
    addresses = _resolve(endpoint.host, endpoint.port, purpose)
    _validate_resolved(addresses, endpoint.host, purpose)
    return PinnedTarget(
        scheme=endpoint.scheme,
        addresses=tuple(str(address) for address in addresses),
        original_host=endpoint.host,
        port=endpoint.port,
        host_header=endpoint.host_header,
        literal=False,
    )
