"""外呼 URL 安全校验：仅允许指定协议的公网目标，阻断内网/回环/链路本地/凭据注入。"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Iterable
from urllib.parse import urlsplit


class UnsafeUrlError(ValueError):
    """URL 不满足外呼安全策略。"""


def blocked_host(host: str) -> bool:
    """判断主机名是否指向本机/内网保留域名。"""
    lowered = str(host or "").strip().lower().rstrip(".")
    if lowered in {"localhost", "metadata.google.internal", "metadata"}:
        return True
    return lowered.endswith((".localhost", ".local", ".internal", ".localdomain"))


def parse_allowed_private_hosts(
    value: str | Iterable[str] | None,
) -> tuple[set[str], list[ipaddress.IPv4Network | ipaddress.IPv6Network]]:
    """解析显式授权的私网主机名/CIDR 列表（逗号分隔字符串或可迭代对象）。"""
    if value is None:
        return set(), []
    items = value.split(",") if isinstance(value, str) else list(value)
    hosts: set[str] = set()
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for raw in items:
        item = str(raw or "").strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            hosts.add(item.lower().rstrip("."))
    return hosts, networks


def _ip_in_allowed_networks(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    return any(ip.version == net.version and ip in net for net in networks)


def ensure_allowed_ip(
    address: str,
    *,
    label: str = "URL",
    allowed_host: bool = False,
    allowed_networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] | None = None,
) -> None:
    """校验单个 IP；显式授权主机或 CIDR 命中时放行。"""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return
    if allowed_host:
        return
    if allowed_networks and _ip_in_allowed_networks(ip, allowed_networks):
        return
    if not ip.is_global:
        raise UnsafeUrlError(f"{label} 不允许指向内网/保留地址")


def validate_resolved_ips(
    host: str,
    addresses: Iterable[str],
    *,
    label: str = "URL",
    allowed_private_hosts: str | Iterable[str] | None = None,
) -> list[str]:
    """校验解析后的全部 IP（供连接层绑定与 SSRF 扩展复用）。"""
    allowed_hosts, allowed_networks = parse_allowed_private_hosts(allowed_private_hosts)
    allowed_host = str(host or "").strip().lower().rstrip(".") in allowed_hosts
    resolved = [str(addr) for addr in addresses]
    if not resolved:
        raise UnsafeUrlError(f"{label} 主机名无法解析")
    for address in resolved:
        ensure_allowed_ip(
            address,
            label=label,
            allowed_host=allowed_host,
            allowed_networks=allowed_networks,
        )
    return resolved


def validate_public_url(
    url: str,
    *,
    label: str = "URL",
    allowed_schemes: tuple[str, ...] = ("http", "https"),
    resolve_dns: bool = True,
    allowed_private_hosts: str | Iterable[str] | None = None,
) -> str:
    """校验外呼 URL 并返回规范化字符串。

    校验协议、主机名、凭据、端口、主机名黑名单与解析后的全部 IP 地址。
    ``allowed_private_hosts`` 可显式放行主机名或 CIDR（用于本地模型/自建网关）。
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
    allowed_hosts, allowed_networks = parse_allowed_private_hosts(allowed_private_hosts)
    normalized_host = host.strip().lower().rstrip(".")
    allowed_host = normalized_host in allowed_hosts
    if not allowed_host and blocked_host(host):
        raise UnsafeUrlError(f"{label} 不允许指向本机或内网主机")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafeUrlError(f"{label} 端口无效") from exc
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        ensure_allowed_ip(
            str(ip),
            label=label,
            allowed_host=allowed_host,
            allowed_networks=allowed_networks,
        )
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        except OSError as exc:
            raise UnsafeUrlError(f"{label} 主机名无法解析") from exc
        if not infos:
            raise UnsafeUrlError(f"{label} 主机名无法解析")
        for info in infos:
            ensure_allowed_ip(
                str(info[4][0]),
                label=label,
                allowed_host=allowed_host,
                allowed_networks=allowed_networks,
            )
    return raw.rstrip("/") if parts.path in ("", "/") else raw
