from __future__ import annotations

import socket

import pytest

from app.core.netguard import UnsafeUrlError, validate_http_url


def test_literal_ipv4_mapped_metadata_and_ipv6_link_local_are_blocked() -> None:
    for url in (
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "https://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://[fe80::1]/",
        "http://[fd00:ec2::254]/latest/meta-data/",
    ):
        with pytest.raises(UnsafeUrlError, match="Link-local"):
            validate_http_url(url)


def test_public_literal_and_local_loopback_endpoints_remain_allowed() -> None:
    assert validate_http_url("https://8.8.8.8/v1") == "https://8.8.8.8/v1"
    assert validate_http_url("http://127.0.0.1:11434/v1") == "http://127.0.0.1:11434/v1"
    assert validate_http_url("http://localhost:11434/v1") == "http://localhost:11434/v1"


def test_https_hostname_resolving_to_private_address_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(host: str, port: int, **kwargs: object):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))]

    monkeypatch.setattr("app.core.netguard.socket.getaddrinfo", fake_getaddrinfo)
    with pytest.raises(UnsafeUrlError, match="non-public"):
        validate_http_url("https://api.example.test/v1")

    def fake_loopback(host: str, port: int, **kwargs: object):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    monkeypatch.setattr("app.core.netguard.socket.getaddrinfo", fake_loopback)
    with pytest.raises(UnsafeUrlError, match="non-public"):
        validate_http_url("https://api.example.test/v1")

    def fake_metadata(host: str, port: int, **kwargs: object):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]

    monkeypatch.setattr("app.core.netguard.socket.getaddrinfo", fake_metadata)
    with pytest.raises(UnsafeUrlError, match="Link-local"):
        validate_http_url("https://api.example.test/v1")


def test_https_hostname_resolving_to_public_address_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(host: str, port: int, **kwargs: object):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr("app.core.netguard.socket.getaddrinfo", fake_getaddrinfo)
    assert validate_http_url("https://api.example.test/v1") == "https://api.example.test/v1"


def test_dns_resolution_failure_defers_to_request_time() -> None:
    assert validate_http_url("https://nonexistent.invalid/v1") == "https://nonexistent.invalid/v1"
