"""外呼 URL 安全校验：仅允许指定协议的公网目标，阻断内网/回环/链路本地/凭据注入。"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit


class UnsafeUrlError(ValueError):
    """URL 不满足外呼安全策略。"""


def blocked_host(host: str) -> bool:
    """判断主机名是否指向本机/内网保留域名。"""
    lowered = str(host or "").strip().lower().rstrip(".")
    if lowered in {"localhost", "metadata.google.internal", "metadata"}:
        return True
    return lowered.endswith((".localhost", ".local", ".internal", ".localdomain"))


def _ensure_public_ip(address: str, *, label: str) -> None:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return
    if not ip.is_global:
        raise UnsafeUrlError(f"{label} 不允许指向内网/保留地址")


def validate_public_url(
    url: str,
    *,
    label: str = "URL",
    allowed_schemes: tuple[str, ...] = ("http", "https"),
    resolve_dns: bool = True,
) -> str:
    """校验外呼 URL 并返回规范化字符串。

    校验协议、主机名、凭据、端口、主机名黑名单与解析后的全部 IP 地址。
    """
    raw = str(url or "").strip()
    if not raw:
        raise UnsafeUrlError(f"{label} 不能为空")
    try:
        parts = urlsplit(raw)
    except ValueError as exc:
        raise UnsafeUrlError(f"{label} 格式无效") from exc
    if parts.scheme not in allowed_schemes:
        schemes = "/".join(allowed_schemes)
        raise UnsafeUrlError(f"{label} 仅支持 {schemes} 协议")
    if not parts.hostname:
        raise UnsafeUrlError(f"{label} 缺少合法主机名")
    if parts.username or parts.password:
        raise UnsafeUrlError(f"{label} 不允许包含用户名/密码")
    host = parts.hostname
    if blocked_host(host):
        raise UnsafeUrlError(f"{label} 不允许指向本机或内网主机")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafeUrlError(f"{label} 端口无效") from exc
    _ensure_public_ip(host, label=label)
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        except OSError as exc:
            raise UnsafeUrlError(f"{label} 主机名无法解析") from exc
        if not infos:
            raise UnsafeUrlError(f"{label} 主机名无法解析")
        for info in infos:
            _ensure_public_ip(str(info[4][0]), label=label)
    return raw.rstrip("/") if parts.path in ("", "/") else raw
