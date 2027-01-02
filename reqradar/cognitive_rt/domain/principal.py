"""内部 principal 签名协议与领域权限校验（cognitive-rt / knowledge 共用）。"""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import Request

WRITE_ROLES = frozenset({"owner", "admin", "pm", "dev", "service"})
READ_ROLES = frozenset({"owner", "admin", "pm", "dev", "viewer", "service"})
MAX_SKEW_SECONDS = 300


class PrincipalError(Exception):
    def __init__(self, message: str, *, code: str = "UNAUTHORIZED", status_code: int = 401) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass
class Principal:
    user_id: str
    project_id: str | None
    roles: list[str] = field(default_factory=list)
    request_id: str | None = None
    idempotency_key: str | None = None
    service: str | None = None
    is_admin: bool = False

    def has_role(self, *roles: str) -> bool:
        role_set = {r.strip().lower() for r in self.roles if r}
        return self.is_admin or bool(role_set & {r.lower() for r in roles})

    def can_write(self) -> bool:
        return self.has_role(*WRITE_ROLES)

    def can_read(self) -> bool:
        return self.has_role(*READ_ROLES)

    def can_override_quality(self) -> bool:
        return self.has_role("owner", "admin", "pm")

    def ensure_project(self, project_id: Any, *, write: bool = False) -> None:
        if not self.can_read() or (write and not self.can_write()):
            raise PrincipalError("当前主体无权执行该操作", code="FORBIDDEN", status_code=403)
        target = str(project_id or "")
        if self.project_id and target and str(self.project_id) != target:
            raise PrincipalError("跨项目访问被拒绝", code="PROJECT_FORBIDDEN", status_code=403)
        if not self.project_id and not self.is_admin and self.service is None:
            raise PrincipalError("缺少项目主体上下文", code="PROJECT_FORBIDDEN", status_code=403)


def _signing_key() -> bytes:
    key = os.environ.get("PRINCIPAL_SIGNING_KEY") or os.environ.get("INTERNAL_API_KEY") or "dev-internal-key"
    return key.encode("utf-8")


def _canonical(
    user_id: str,
    project_id: str,
    roles: str,
    request_id: str,
    ts: str,
    method: str,
    path: str,
    is_admin: str = "0",
    service: str = "",
    idempotency_key: str = "",
) -> str:
    # 所有授权相关字段（含 admin 标志/服务身份/幂等键）都必须被签名覆盖，防止请求头篡改提权。
    return "|".join(
        [user_id, project_id, roles, request_id, ts, method.upper(), path, is_admin, service, idempotency_key]
    )


def sign_principal(
    *,
    user_id: str,
    project_id: str,
    roles: list[str] | tuple[str, ...] | str,
    request_id: str = "",
    idempotency_key: str | None = None,
    timestamp: int | None = None,
    method: str = "GET",
    path: str = "/",
    service: str | None = None,
    is_admin: bool = False,
) -> dict[str, str]:
    roles_str = roles if isinstance(roles, str) else ",".join(roles)
    ts = str(int(timestamp if timestamp is not None else time.time()))
    service_str = str(service or "")
    idem_str = str(idempotency_key or "")
    sig = hmac.new(
        _signing_key(),
        _canonical(
            user_id, project_id, roles_str, request_id, ts, method, path,
            "1" if is_admin else "0", service_str, idem_str,
        ).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    headers = {
        "X-Principal-User-Id": str(user_id),
        "X-Principal-Project-Id": str(project_id),
        "X-Principal-Roles": roles_str,
        "X-Principal-Request-Id": str(request_id or ""),
        "X-Principal-Timestamp": ts,
        "X-Principal-Signature": sig,
    }
    if idempotency_key:
        headers["Idempotency-Key"] = idem_str
    if service:
        headers["X-Principal-Service"] = service_str
    if is_admin:
        headers["X-Principal-Admin"] = "1"
    return headers


def verify_principal_headers(headers: dict[str, str], *, method: str = "GET", path: str = "/") -> Principal:
    user_id = headers.get("x-principal-user-id") or headers.get("X-Principal-User-Id") or ""
    project_id = headers.get("x-principal-project-id") or headers.get("X-Principal-Project-Id") or ""
    roles = headers.get("x-principal-roles") or headers.get("X-Principal-Roles") or ""
    request_id = headers.get("x-principal-request-id") or headers.get("X-Principal-Request-Id") or ""
    ts = headers.get("x-principal-timestamp") or headers.get("X-Principal-Timestamp") or ""
    sig = headers.get("x-principal-signature") or headers.get("X-Principal-Signature") or ""
    if not user_id or not project_id or not sig:
        raise PrincipalError("缺少签名 principal 上下文", code="PRINCIPAL_REQUIRED", status_code=401)
    try:
        ts_int = int(ts)
    except (TypeError, ValueError) as exc:
        raise PrincipalError("principal 时间戳非法", code="PRINCIPAL_INVALID", status_code=401) from exc
    if abs(time.time() - ts_int) > MAX_SKEW_SECONDS:
        raise PrincipalError("principal 签名已过期", code="PRINCIPAL_EXPIRED", status_code=401)
    admin_header = headers.get("x-principal-admin") or headers.get("X-Principal-Admin") or ""
    admin_flag = "1" if admin_header == "1" else "0"
    service = headers.get("x-principal-service") or headers.get("X-Principal-Service") or ""
    idem = headers.get("idempotency-key") or headers.get("Idempotency-Key") or ""
    expected = hmac.new(
        _signing_key(),
        _canonical(
            user_id, project_id, roles, request_id, ts, method, path,
            admin_flag, str(service or ""), str(idem or ""),
        ).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, sig):
        raise PrincipalError("principal 签名无效", code="PRINCIPAL_INVALID", status_code=401)
    role_list = [r.strip() for r in roles.split(",") if r.strip()]
    is_admin = admin_flag == "1"
    return Principal(
        user_id=user_id,
        project_id=project_id or None,
        roles=role_list,
        request_id=request_id or None,
        idempotency_key=idem or None,
        service=service or None,
        is_admin=is_admin,
    )


async def require_principal(
    request: Request,
    *,
    write: bool | None = None,
) -> Principal:
    """FastAPI 依赖：校验签名 principal；写接口必须带 principal 且具备写权限。"""
    headers = {k.lower(): v for k, v in request.headers.items()}
    principal = verify_principal_headers(headers, method=request.method, path=request.url.path)
    if write is True and not principal.can_write():
        raise PrincipalError("当前主体只读，拒绝写操作", code="READ_ONLY", status_code=403)
    return principal


def require_principal_from_headers(
    headers: dict[str, str], *, method: str = "GET", path: str = "/", write: bool | None = None
) -> Principal:
    lowered = {k.lower(): v for k, v in headers.items()}
    principal = verify_principal_headers(lowered, method=method, path=path)
    if write is True and not principal.can_write():
        raise PrincipalError("当前主体只读，拒绝写操作", code="READ_ONLY", status_code=403)
    return principal
