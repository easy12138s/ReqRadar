"""敏感数据源地址脱敏工具（日志/API/审计统一使用）。"""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_SENSITIVE_QUERY_KEYS = frozenset(
    {"token", "access_token", "auth", "password", "passwd", "secret", "key", "api_key"}
)


def redact_location(location: str | None) -> str | None:
    """隐藏 URL userinfo/敏感 query 参数；本地路径保持不变。

    对非法 URL 或非法端口保持安全降级，不抛出异常。
    """
    if location is None:
        return None
    value = str(location).strip()
    if not value:
        return value
    try:
        parsed = urlsplit(value)
    except ValueError:
        return value
    if not parsed.scheme or not parsed.netloc:
        return value
    netloc = parsed.netloc
    try:
        if "@" in netloc:
            _userinfo, hostport = netloc.rsplit("@", 1)
            # 统一隐藏完整 userinfo（含 token 作 username 的场景）
            netloc = f"***@{hostport}"
        # 触发端口解析校验，非法端口时仍返回隐藏 userinfo 后的结果
        try:
            _ = parsed.port
        except ValueError:
            pass
        query = parsed.query
        if query:
            pairs = parse_qsl(query, keep_blank_values=True)
            if any(key.lower() in _SENSITIVE_QUERY_KEYS for key, _ in pairs):
                safe_pairs = [
                    (key, "***" if key.lower() in _SENSITIVE_QUERY_KEYS else val)
                    for key, val in pairs
                ]
                query = urlencode(safe_pairs)
        return urlunsplit((parsed.scheme, netloc, parsed.path, query, parsed.fragment))
    except Exception:  # noqa: BLE001 - 脱敏失败时保守隐藏 netloc
        return f"{parsed.scheme}://***{parsed.path}"
