"""MCP 身份上下文与工具权限 — Key 绑定 user/project/scope/role。

- ASGI 中间件校验 Bearer Access Key 后写入 ContextVar（access key + request_id）；
- MCP 工具调用前必须通过 `require_tool_access` 校验 scope/项目归属；
- 传给 knowledge-service 的 PrincipalContext 由 Key 绑定身份构造，外部工具参数
  不能伪造 user/project/role；
- 提供每 Key 令牌桶限流与认证失败限流（进程内实现）。
"""

from __future__ import annotations

import os
import threading
import time
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any

from services.integration.mcp_keys import AccessKey, normalize_mcp_role
from services.integration.mcp_registry import TOOL_SPECS, get_tool_spec

_current_access_key: ContextVar[AccessKey | None] = ContextVar(
    "mcp_current_access_key", default=None
)
_current_request_id: ContextVar[str] = ContextVar("mcp_current_request_id", default="")
_current_trace_id: ContextVar[str] = ContextVar("mcp_current_trace_id", default="")


class MCPIdentityError(PermissionError):
    """MCP 身份/权限/限流错误（工具返回 error，不执行下游调用）。"""

    def __init__(self, code: str, message: str, *, status_code: int = 403) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


# 工具 → 所需 scope / 允许角色统一来自 mcp_registry.TOOL_SPECS
TOOL_REQUIRED_SCOPES: dict[str, str] = {
    name: (spec.scopes[0] if spec.scopes else "read") for name, spec in TOOL_SPECS.items()
}

# 工具 → 允许角色（None 表示所有绑定角色可用）
TOOL_REQUIRED_ROLES: dict[str, frozenset[str]] = {
    name: spec.roles for name, spec in TOOL_SPECS.items() if spec.roles is not None
}


def set_mcp_context(
    access_key: AccessKey | None, request_id: str, trace_id: str | None = None
) -> tuple[Token, Token, Token]:
    return (
        _current_access_key.set(access_key),
        _current_request_id.set(request_id or ""),
        _current_trace_id.set(trace_id or request_id or ""),
    )


def reset_mcp_context(tokens: tuple[Token, ...]) -> None:
    if len(tokens) == 3:
        key_token, req_token, trace_token = tokens
        _current_trace_id.reset(trace_token)
    else:
        key_token, req_token = tokens[:2]
    _current_request_id.reset(req_token)
    _current_access_key.reset(key_token)


def get_current_access_key() -> AccessKey | None:
    return _current_access_key.get()


def get_current_request_id() -> str:
    return _current_request_id.get()


def get_current_trace_id() -> str:
    return _current_trace_id.get()


def has_scope(access_key: AccessKey, scope: str) -> bool:
    scopes = {str(s).strip().lower() for s in (access_key.scopes or [])}
    if scope in scopes:
        return True
    # admin 角色默认具备 read/write 但 admin 工具仍要求显式 admin scope
    if access_key.role == "admin" and scope in {"read", "write"}:
        return True
    return False


def tool_allowed_for_key(access_key: AccessKey, tool_name: str) -> bool:
    """按统一注册元数据校验 scope + role；未注册/未声明权限的工具默认拒绝。"""
    spec = get_tool_spec(tool_name)
    if spec is None:
        return False
    if not spec.scopes or not all(has_scope(access_key, scope) for scope in spec.scopes):
        return False
    if spec.roles is not None and normalize_mcp_role(access_key.role) not in spec.roles:
        return False
    return True


def tool_visible_for_key(access_key: AccessKey, tool_name: str) -> bool:
    """tools/list 可见性：授权通过且默认可见；兼容工具默认隐藏但可调用。"""
    spec = get_tool_spec(tool_name)
    if spec is None:
        return False
    if not tool_allowed_for_key(access_key, tool_name):
        return False
    if spec.deprecated:
        expose = os.environ.get("MCP_EXPOSE_DEPRECATED_TOOLS", "").strip().lower()
        return expose in {"1", "true", "yes", "on"}
    return spec.default_visible


def require_tool_access(
    tool_name: str,
    *,
    project_id: str | None = None,
) -> AccessKey:
    """校验当前 MCP Key 的 scope/角色/项目归属；返回绑定的 AccessKey。"""
    key = get_current_access_key()
    if key is None:
        raise MCPIdentityError("MCP_UNAUTHENTICATED", "缺少有效的 MCP 身份上下文", status_code=401)
    if key.revoked:
        raise MCPIdentityError("MCP_KEY_REVOKED", "MCP Key 已撤销", status_code=401)
    if not key.project_id:
        raise MCPIdentityError(
            "MCP_KEY_UNBOUND",
            "MCP Key 未绑定项目，请重新创建绑定项目的 Key",
            status_code=403,
        )
    spec = get_tool_spec(tool_name)
    if spec is None:
        raise MCPIdentityError(
            "MCP_TOOL_NOT_FOUND",
            f"MCP 工具未注册: {tool_name}",
            status_code=404,
        )
    if not tool_allowed_for_key(key, tool_name):
        required = spec.scopes[0] if spec.scopes else "read"
        raise MCPIdentityError(
            "MCP_SCOPE_FORBIDDEN",
            f"当前 Key 无权限调用工具 {tool_name}（需要 scope={required}）",
            status_code=403,
        )
    if project_id is not None and str(project_id).strip() != str(key.project_id):
        raise MCPIdentityError(
            "MCP_PROJECT_FORBIDDEN",
            "MCP Key 仅允许访问其绑定项目",
            status_code=403,
        )
    return key


def resolve_project_id(key: AccessKey, project_id: str | None) -> str:
    """解析工具调用项目：缺省取 Key 绑定项目；显式传入必须与绑定项目一致。"""
    if not key.project_id:
        raise MCPIdentityError("MCP_KEY_UNBOUND", "MCP Key 未绑定项目", status_code=403)
    if project_id is not None and str(project_id).strip():
        if str(project_id).strip() != str(key.project_id):
            raise MCPIdentityError(
                "MCP_PROJECT_FORBIDDEN",
                "MCP Key 仅允许访问其绑定项目",
                status_code=403,
            )
    return str(key.project_id)


def build_principal_for_key(
    key: AccessKey,
    *,
    project_id: str | None = None,
    request_id: str | None = None,
) -> Any:
    """由 MCP Key 构造 knowledge-service PrincipalContext（可信服务签名发送）。"""
    from reqradar.infrastructure.knowledge import build_user_principal

    effective_project = project_id or key.project_id
    normalized_role = normalize_mcp_role(key.role)
    effective_request_id = (
        request_id if request_id is not None else get_current_request_id() or None
    )
    return build_user_principal(
        actor_id=str(key.user_id or key.key_id),
        project_id=effective_project,
        role=normalized_role,
        lax_mode=normalized_role in {"admin", "pm"},
        display_name=key.name,
        key_id=key.key_id,
        request_id=effective_request_id,
    )


@dataclass
class _Bucket:
    tokens: float
    updated_at: float


class TokenBucketLimiter:
    """进程内每 Key 令牌桶限流（线程安全，用于 ASGI 中间件）。"""

    def __init__(self, capacity: int = 60, refill_per_second: float = 1.0) -> None:
        self.capacity = max(1, int(capacity))
        self.refill_per_second = max(0.01, float(refill_per_second))
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, *, cost: float = 1.0, now: float | None = None) -> tuple[bool, float]:
        """返回 (是否允许, 建议重试秒数)。"""
        current = time.monotonic() if now is None else now
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                bucket = _Bucket(tokens=float(self.capacity), updated_at=current)
                self._buckets[key] = bucket
            elapsed = max(0.0, current - bucket.updated_at)
            bucket.tokens = min(
                float(self.capacity), bucket.tokens + elapsed * self.refill_per_second
            )
            bucket.updated_at = current
            if bucket.tokens >= cost:
                bucket.tokens -= cost
                return True, 0.0
            missing = cost - bucket.tokens
            retry_after = missing / self.refill_per_second
            return False, retry_after

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


class AuthFailureLimiter:
    """认证失败限流（按客户端 IP，短窗口计数）。"""

    def __init__(self, max_failures: int = 10, window_seconds: float = 60.0) -> None:
        self.max_failures = max(1, int(max_failures))
        self.window_seconds = max(1.0, float(window_seconds))
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def is_blocked(self, client: str, *, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        with self._lock:
            timestamps = [
                t for t in self._failures.get(client, []) if current - t < self.window_seconds
            ]
            self._failures[client] = timestamps
            return len(timestamps) >= self.max_failures

    def record_failure(self, client: str, *, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        with self._lock:
            timestamps = [
                t for t in self._failures.get(client, []) if current - t < self.window_seconds
            ]
            timestamps.append(current)
            self._failures[client] = timestamps[-self.max_failures :]

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
