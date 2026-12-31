"""LLM 外呼 SSRF 防护：保存/测试/调用三处校验、连接层 IP 固定、重定向与响应限制。"""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from reqradar.kernel.url_safety import (
    UnsafeUrlError,
    validate_public_url,
    validate_resolved_ips,
)

MAX_RESPONSE_BYTES_DEFAULT = 10 * 1024 * 1024
MAX_REDIRECTS_DEFAULT = 3
_FORBIDDEN_HEADER_NAMES = {
    "host",
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    "content-length",
    "forwarded",
    "x-real-ip",
}


class SSRFBlockedError(UnsafeUrlError):
    """目标地址或重定向被 SSRF 策略拒绝。"""


class ResponseTooLargeError(ValueError):
    """响应体超过配置上限。"""


class TooManyRedirectsError(ValueError):
    """重定向次数超过上限。"""


def allowed_private_hosts_from_env() -> list[str]:
    raw = os.environ.get("LLM_ALLOWED_PRIVATE_HOSTS", "")
    return [item.strip() for item in raw.split(",") if item.strip()]


def validate_llm_url(
    url: str,
    *,
    label: str = "URL",
    allowed_private_hosts: str | list[str] | None = None,
    resolve_dns: bool = True,
) -> str:
    """统一 URL 校验入口（保存/测试/调用）。"""
    allowed = (
        allowed_private_hosts
        if allowed_private_hosts is not None
        else allowed_private_hosts_from_env()
    )
    try:
        return validate_public_url(
            url,
            label=label,
            resolve_dns=resolve_dns,
            allowed_private_hosts=allowed,
        )
    except UnsafeUrlError as exc:
        raise SSRFBlockedError(str(exc)) from exc


@dataclass
class ValidatedEndpoint:
    url: str
    host: str
    port: int
    scheme: str
    addresses: list[str]

    @property
    def pinned_ip(self) -> str:
        return self.addresses[0]


def resolve_endpoint(
    url: str,
    *,
    label: str = "URL",
    allowed_private_hosts: str | list[str] | None = None,
) -> ValidatedEndpoint:
    """解析并校验全部目标 IP；返回结果供连接层固定使用（防 DNS rebinding）。"""
    allowed = (
        allowed_private_hosts
        if allowed_private_hosts is not None
        else allowed_private_hosts_from_env()
    )
    normalized = validate_llm_url(
        url, label=label, allowed_private_hosts=allowed, resolve_dns=False
    )
    parts = urlsplit(normalized)
    host = parts.hostname or ""
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    except OSError as exc:
        raise SSRFBlockedError(f"{label} 主机名无法解析") from exc
    addresses: list[str] = []
    for info in infos:
        addr = str(info[4][0])
        if addr not in addresses:
            addresses.append(addr)
    try:
        validated = validate_resolved_ips(
            host, addresses, label=label, allowed_private_hosts=allowed
        )
    except UnsafeUrlError as exc:
        raise SSRFBlockedError(str(exc)) from exc
    return ValidatedEndpoint(
        url=normalized,
        host=host,
        port=port,
        scheme=parts.scheme,
        addresses=validated,
    )


def sanitize_custom_headers(headers: dict[str, str] | None) -> dict[str, str]:
    """禁止自定义 Header 覆盖 Host/X-Forwarded-*/Connection 等敏感头。"""
    cleaned: dict[str, str] = {}
    for raw_name, raw_value in (headers or {}).items():
        name = str(raw_name or "").strip().lower()
        if not name:
            continue
        if (
            name in _FORBIDDEN_HEADER_NAMES
            or name.startswith("x-forwarded-")
            or name.startswith("proxy-")
        ):
            raise SSRFBlockedError(f"不允许覆盖敏感 Header: {name}")
        cleaned[name] = str(raw_value)
    return cleaned


def validate_proxy_url(
    proxy_url: str | None,
    *,
    allowed_private_hosts: str | list[str] | None = None,
) -> str | None:
    """代理地址同样经过 SSRF 校验，仅允许 http/https 代理。"""
    if not proxy_url:
        return None
    return validate_llm_url(
        proxy_url,
        label="代理 URL",
        allowed_private_hosts=allowed_private_hosts,
        resolve_dns=True,
    ).rstrip("/")


class PinnedIPTransport(httpx.AsyncBaseTransport):
    """把请求连接到已校验 IP，同时保留原 Host 与 TLS SNI/证书校验主机名。"""

    def __init__(
        self,
        host: str,
        ip: str,
        *,
        proxy: str | None = None,
        inner_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._host = host
        self._ip = ip
        self._inner = inner_transport or httpx.AsyncHTTPTransport(
            trust_env=False, retries=0, proxy=proxy
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        original_host = request.url.host
        original_port = request.url.port
        default_port = 443 if request.url.scheme == "https" else 80
        host_header = (
            original_host
            if original_port in (None, default_port)
            else f"{original_host}:{original_port}"
        )
        if ":" in original_host and not original_host.startswith("["):
            host_header = (
                f"[{original_host}]"
                if original_port in (None, default_port)
                else f"[{original_host}]:{original_port}"
            )
        headers = [
            (k, v) for k, v in request.headers.multi_items() if k.lower() != "host"
        ]
        headers.append(("host", host_header))
        ip_host = f"[{self._ip}]" if ":" in self._ip else self._ip
        pinned_url = request.url.copy_with(host=ip_host)
        extensions = dict(request.extensions)
        if request.url.scheme == "https":
            extensions["sni_hostname"] = original_host
        pinned = httpx.Request(
            request.method,
            pinned_url,
            headers=headers,
            stream=request.stream,
            extensions=extensions,
        )
        return await self._inner.handle_async_request(pinned)

    async def aclose(self) -> None:
        await self._inner.aclose()


@dataclass
class SSRFResponse:
    status_code: int
    headers: dict[str, str]
    content: bytes
    url: str

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        import json

        return json.loads(self.content.decode("utf-8"))


async def ssrf_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    timeout_s: float = 120.0,
    max_response_bytes: int = MAX_RESPONSE_BYTES_DEFAULT,
    allowed_private_hosts: str | list[str] | None = None,
    max_redirects: int = MAX_REDIRECTS_DEFAULT,
    proxy: str | None = None,
    label: str = "LLM Base URL",
    _validation_label: str | None = None,
) -> SSRFResponse:
    """经 SSRF 校验发送单次 HTTP 请求：每跳重新校验并固定 IP，禁自动重定向，限制响应体。"""
    allowed = (
        allowed_private_hosts
        if allowed_private_hosts is not None
        else allowed_private_hosts_from_env()
    )
    validated_proxy = validate_proxy_url(proxy, allowed_private_hosts=allowed)
    safe_headers = sanitize_custom_headers(headers)
    current_url = url
    current_method = method.upper()
    body = json_body
    seen = 0
    while True:
        endpoint = resolve_endpoint(
            current_url,
            label=_validation_label or label,
            allowed_private_hosts=allowed,
        )
        transport = PinnedIPTransport(
            endpoint.host,
            endpoint.pinned_ip,
            proxy=validated_proxy,
        )
        try:
            async with httpx.AsyncClient(
                transport=transport,
                follow_redirects=False,
                trust_env=False,
                timeout=httpx.Timeout(timeout_s),
            ) as client:
                request_kwargs: dict[str, Any] = {"headers": safe_headers}
                if body is not None and current_method != "GET":
                    request_kwargs["json"] = body
                async with client.stream(current_method, endpoint.url, **request_kwargs) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("location")
                        await resp.aread()
                        if not location:
                            return SSRFResponse(
                                resp.status_code, dict(resp.headers), b"", endpoint.url
                            )
                        seen += 1
                        if seen > max_redirects:
                            raise TooManyRedirectsError("重定向次数超过上限")
                        current_url = urljoin(endpoint.url, location)
                        if resp.status_code == 303:
                            current_method = "GET"
                            body = None
                        continue
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes():
                        total += len(chunk)
                        if total > max_response_bytes:
                            raise ResponseTooLargeError(
                                f"响应体超过上限 {max_response_bytes} 字节"
                            )
                        chunks.append(chunk)
                    return SSRFResponse(
                        resp.status_code,
                        dict(resp.headers),
                        b"".join(chunks),
                        endpoint.url,
                    )
        except (SSRFBlockedError, ResponseTooLargeError, TooManyRedirectsError):
            raise
        except httpx.TimeoutException:
            raise
        except httpx.HTTPError:
            raise
        finally:
            await transport.aclose()
