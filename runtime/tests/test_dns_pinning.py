from __future__ import annotations

import asyncio
import json
import socket
import ssl
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app.core.netguard import validate_http_url
from app.providers.http import PinnedNetworkTransport


class _RecordingTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.requests: list[dict[str, object]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(
            {
                "url": str(request.url),
                "host_header": request.headers.get("host"),
                "sni_hostname": request.extensions.get("sni_hostname"),
            }
        )
        return httpx.Response(200, json={"ok": True}, request=request)

    async def aclose(self) -> None:
        return None


def _public_answer(ip: str):
    def fake_getaddrinfo(host: str, port: int, **kwargs: object):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    return fake_getaddrinfo


def test_transport_connects_to_validated_ip_and_preserves_host_and_sni(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.core.netguard.socket.getaddrinfo", _public_answer("93.184.216.34"))
    inner = _RecordingTransport()

    async def run() -> dict[str, object]:
        async with httpx.AsyncClient(transport=PinnedNetworkTransport(inner=inner), follow_redirects=False) as client:
            response = await client.post("https://api.example.test:8443/v1/chat?q=1", json={"hello": "world"})
            assert response.status_code == 200
            return inner.requests[0]

    seen = asyncio.run(run())
    assert seen["url"] == "https://93.184.216.34:8443/v1/chat?q=1"
    assert seen["host_header"] == "api.example.test:8443"
    assert seen["sni_hostname"] == "api.example.test"


def test_transport_keeps_default_port_out_of_host_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.core.netguard.socket.getaddrinfo", _public_answer("93.184.216.34"))
    inner = _RecordingTransport()

    async def run() -> None:
        async with httpx.AsyncClient(transport=PinnedNetworkTransport(inner=inner), follow_redirects=False) as client:
            await client.get("https://api.example.test/v1/models")

    asyncio.run(run())
    assert inner.requests[0]["url"] == "https://93.184.216.34/v1/models"
    assert inner.requests[0]["host_header"] == "api.example.test"
    assert inner.requests[0]["sni_hostname"] == "api.example.test"


def test_transport_falls_back_across_validated_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.core.netguard.socket.getaddrinfo",
        lambda host, port, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.35", port)),
        ],
    )
    seen: list[str] = []

    class _FailoverTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            if len(seen) == 1:
                raise httpx.ConnectError("first address unreachable", request=request)
            return httpx.Response(200, json={"ok": True}, request=request)

    async def run() -> httpx.Response:
        async with httpx.AsyncClient(transport=PinnedNetworkTransport(inner=_FailoverTransport())) as client:
            return await client.get("https://api.example.test/v1/models")

    response = asyncio.run(run())
    assert response.status_code == 200
    assert seen == [
        "https://93.184.216.34/v1/models",
        "https://93.184.216.35/v1/models",
    ]


@pytest.mark.parametrize(
    "rebound_ip",
    ["10.0.0.5", "127.0.0.1", "169.254.169.254", "::1", "fe80::1", "::ffff:169.254.169.254"],
)
def test_rebinding_after_validation_is_rejected_at_connection_time(
    monkeypatch: pytest.MonkeyPatch, rebound_ip: str
) -> None:
    answers = iter(["93.184.216.34", rebound_ip])

    def flipping_getaddrinfo(host: str, port: int, **kwargs: object):
        family = socket.AF_INET6 if ":" in rebound_ip else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (next(answers), port))]

    monkeypatch.setattr("app.core.netguard.socket.getaddrinfo", flipping_getaddrinfo)
    assert validate_http_url("https://api.example.test/v1") == "https://api.example.test/v1"
    inner = _RecordingTransport()

    async def run() -> None:
        async with httpx.AsyncClient(transport=PinnedNetworkTransport(inner=inner), follow_redirects=False) as client:
            await client.post("https://api.example.test/v1/chat", json={"hello": "world"})

    with pytest.raises(httpx.ConnectError, match="Blocked by outbound network policy"):
        asyncio.run(run())
    assert inner.requests == []


def _write_tls_material(directory: Path, hostname: str) -> tuple[Path, Path, Path]:
    now = datetime.now(timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Nexus Test CA")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=2))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    server_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    server_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    server_cert = (
        x509.CertificateBuilder()
        .subject_name(server_name)
        .issuer_name(ca_name)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=2))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(server_key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    ca_path = directory / "ca.pem"
    cert_path = directory / "server.pem"
    key_path = directory / "server.key"
    ca_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    cert_path.write_bytes(server_cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        server_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    return ca_path, cert_path, key_path


class _TLSHandler(BaseHTTPRequestHandler):
    seen_hosts: list[str] = []

    def do_GET(self) -> None:  # noqa: N802
        type(self).seen_hosts.append(self.headers.get("Host", ""))
        body = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return None


def _start_tls_server(directory: Path, hostname: str):
    ca_path, cert_path, key_path = _write_tls_material(directory, hostname)
    _TLSHandler.seen_hosts = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _TLSHandler)
    server_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ssl.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    server.socket = server_ssl.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, ca_path


def _force_localhost_ipv4(monkeypatch: pytest.MonkeyPatch) -> None:
    real_getaddrinfo = socket.getaddrinfo

    def ipv4_localhost(host: str, port: int, **kwargs: object):
        if host == "localhost":
            return real_getaddrinfo("localhost", port, family=socket.AF_INET, type=socket.SOCK_STREAM)
        return real_getaddrinfo(host, port, type=socket.SOCK_STREAM)

    monkeypatch.setattr("app.core.netguard.socket.getaddrinfo", ipv4_localhost)


def test_real_tls_handshake_verifies_original_hostname_while_connecting_to_pinned_ip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _force_localhost_ipv4(monkeypatch)
    server, ca_path = _start_tls_server(tmp_path, "localhost")
    try:
        client_ssl = ssl.create_default_context(cafile=str(ca_path))
        transport = PinnedNetworkTransport(inner=httpx.AsyncHTTPTransport(verify=client_ssl))

        async def run() -> httpx.Response:
            async with httpx.AsyncClient(transport=transport, follow_redirects=False) as client:
                return await client.get(f"https://localhost:{server.server_address[1]}/ping")

        response = asyncio.run(asyncio.wait_for(run(), timeout=10))
        assert response.status_code == 200
        assert response.json() == {"ok": True}
        assert _TLSHandler.seen_hosts == [f"localhost:{server.server_address[1]}"]
    finally:
        server.shutdown()
        server.server_close()


def test_real_tls_rejects_certificate_for_a_different_hostname(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _force_localhost_ipv4(monkeypatch)
    server, ca_path = _start_tls_server(tmp_path, "other-host.test")
    try:
        client_ssl = ssl.create_default_context(cafile=str(ca_path))
        transport = PinnedNetworkTransport(inner=httpx.AsyncHTTPTransport(verify=client_ssl))

        async def run() -> None:
            async with httpx.AsyncClient(transport=transport, follow_redirects=False) as client:
                await client.get(f"https://localhost:{server.server_address[1]}/ping")

        with pytest.raises(httpx.ConnectError) as excinfo:
            asyncio.run(asyncio.wait_for(run(), timeout=10))
        assert "certificate" in str(excinfo.value).lower()
    finally:
        server.shutdown()
        server.server_close()
