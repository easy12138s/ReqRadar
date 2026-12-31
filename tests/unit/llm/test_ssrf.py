"""SSRF 防护单测：私网拒绝、显式授权、连接层固定 IP、重定向与响应上限。"""

from __future__ import annotations

import http.server
import socket
import threading

import httpx
import pytest

from reqradar.kernel.url_safety import UnsafeUrlError, validate_public_url
from reqradar.llm.ssrf import (
    PinnedIPTransport,
    ResponseTooLargeError,
    SSRFBlockedError,
    TooManyRedirectsError,
    resolve_endpoint,
    sanitize_custom_headers,
    ssrf_request,
    validate_llm_url,
    validate_proxy_url,
)


def test_validate_public_url_blocks_private_and_allows_explicit(monkeypatch):
    private_ips = [
        "http://127.0.0.1:11434/v1",
        "http://169.254.169.254/latest/meta-data",
        "http://192.168.1.10:11434/v1",
        "http://localhost:8000/v1",
        "http://metadata.google.internal/computeMetadata/v1",
        "http://[::1]:8000/v1",
    ]
    for url in private_ips:
        with pytest.raises(UnsafeUrlError):
            validate_public_url(url, resolve_dns=False)
    assert validate_public_url(
        "http://192.168.1.10:11434/v1",
        resolve_dns=False,
        allowed_private_hosts="192.168.1.0/24",
    )
    assert validate_public_url(
        "http://host.docker.internal:11434/v1",
        resolve_dns=False,
        allowed_private_hosts=["host.docker.internal"],
    )
    assert validate_public_url(
        "http://localhost:11434/v1",
        resolve_dns=False,
        allowed_private_hosts=["localhost"],
    )
    with pytest.raises(UnsafeUrlError):
        validate_llm_url("http://198.51.100.1/v1", resolve_dns=False)
    with pytest.raises(UnsafeUrlError):
        validate_llm_url("ftp://api.example.com/v1", resolve_dns=False)
    with pytest.raises(UnsafeUrlError):
        validate_llm_url("https://user:pass@api.example.com/v1", resolve_dns=False)


def test_dns_resolution_blocks_private_and_allowed_host_passes(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))],
    )
    with pytest.raises(SSRFBlockedError):
        validate_llm_url("https://api.example.com/v1", resolve_dns=True)
    assert validate_llm_url(
        "https://api.example.com/v1", allowed_private_hosts=["api.example.com"]
    )
    monkeypatch.setattr(
        "reqradar.kernel.url_safety.socket.getaddrinfo",
        lambda host, port, *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))],
    )
    assert validate_llm_url("https://api.example.com/v1", resolve_dns=True)


def test_pinned_ip_transport_keeps_host_and_sni_and_no_second_resolution(monkeypatch):
    captured: list[httpx.Request] = []

    class CaptureTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))
        ],
    )
    endpoint = resolve_endpoint("https://api.example.com/v1/chat", allowed_private_hosts=[])
    assert endpoint.addresses == ["93.184.216.34"]

    # 模拟 DNS rebinding：校验后解析结果变为内网地址，连接仍固定到已校验 IP
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))
        ],
    )

    async def run():
        transport = PinnedIPTransport(
            endpoint.host, endpoint.pinned_ip, inner_transport=CaptureTransport()
        )
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get("https://api.example.com/v1/chat")

    import asyncio

    asyncio.run(run())
    assert str(captured[0].url.host) == "93.184.216.34"
    assert captured[0].headers["host"] == "api.example.com"
    assert captured[0].extensions.get("sni_hostname") == "api.example.com"


def test_sensitive_headers_and_proxy_validation():
    assert sanitize_custom_headers({"X-Custom": "1"}) == {"x-custom": "1"}
    for bad in ("Host", "Connection", "X-Forwarded-For", "X-Forwarded-Host", "Proxy-Authorization"):
        with pytest.raises(SSRFBlockedError):
            sanitize_custom_headers({bad: "x"})
    with pytest.raises(SSRFBlockedError):
        validate_proxy_url("http://127.0.0.1:8080")
    assert validate_proxy_url("http://127.0.0.1:8080", allowed_private_hosts=["127.0.0.1"]) == "http://127.0.0.1:8080"


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        self.rfile.read(length)
        if self.path == "/redirect-private":
            self.send_response(302)
            self.send_header("Location", "http://10.0.0.1/secret")
            self.end_headers()
            return
        if self.path == "/redirect-loop":
            self.send_response(302)
            self.send_header("Location", "/redirect-loop")
            self.end_headers()
            return
        if self.path == "/big":
            body = b"x" * 2048
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def local_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.mark.asyncio
async def test_ssrf_request_redirect_limits_and_private_target_blocked(local_server):
    base = local_server
    # 未授权本地地址直接拒绝
    with pytest.raises(SSRFBlockedError):
        await ssrf_request("POST", f"{base}/ok", json_body={})
    allowed = ["127.0.0.1"]
    resp = await ssrf_request("POST", f"{base}/ok", json_body={"a": 1}, allowed_private_hosts=allowed)
    assert resp.status_code == 200 and resp.json() == {"ok": True}
    # 重定向到内网被阻断
    with pytest.raises(SSRFBlockedError):
        await ssrf_request(
            "POST",
            f"{base}/redirect-private",
            json_body={},
            allowed_private_hosts=allowed,
            max_redirects=3,
        )
    # 重定向循环超上限
    with pytest.raises(TooManyRedirectsError):
        await ssrf_request(
            "POST",
            f"{base}/redirect-loop",
            json_body={},
            allowed_private_hosts=allowed,
            max_redirects=2,
        )
    # 响应体超限中断
    with pytest.raises(ResponseTooLargeError):
        await ssrf_request(
            "POST",
            f"{base}/big",
            json_body={},
            allowed_private_hosts=allowed,
            max_response_bytes=100,
        )
