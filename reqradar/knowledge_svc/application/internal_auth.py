"""内部服务级可信鉴权：服务凭据签名 + 短期签名 Principal token。

knowledge-service 不对外暴露端口，也不信任裸 `X-Principal-*` 请求头：
- 调用方（api-service / cognitive-rt / integration-service / auth-service）使用
  各自独立凭据对请求签名（HMAC-SHA256）；
- PrincipalContext 序列化为短期签名 token（默认 TTL=120s），随请求头传递；
- knowledge-service 校验调用方服务身份、时间戳窗口、请求签名与 token 签名/过期，
  校验通过后才构造 PrincipalContext，并独立执行 AuthorizationPolicy。

请求签名 canonical string（`\\n` 连接）：
    service_id
    timestamp
    METHOD
    path
    query
    sha256(body_hex)
    principal_token

配置：
- `KNOWLEDGE_SERVICE_CREDENTIALS`：JSON map `{service_id: credential}`（生产必须显式配置）；
- 未配置时使用 `INTERNAL_API_KEY` + service_id 派生开发凭据（仅便于本地/compose 起步）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from typing import Any, Mapping

from reqradar.knowledge_svc.application.principal import PrincipalContext
from reqradar.knowledge_svc.config import Settings, get_settings
from reqradar.knowledge_svc.errors import UnauthorizedError

HEADER_SERVICE = "X-Knowledge-Service"
HEADER_TIMESTAMP = "X-Knowledge-Timestamp"
HEADER_SIGNATURE = "X-Knowledge-Signature"
HEADER_PRINCIPAL = "X-Knowledge-Principal"
HEADER_REQUEST_ID = "X-Request-Id"

TOKEN_PREFIX = "v1"


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _body_sha256(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def resolve_service_credential(
    service_id: str, settings: Settings | None = None
) -> str:
    """解析调用方服务凭据：显式配置优先，否则由 INTERNAL_API_KEY 派生开发凭据。"""
    cfg = settings or get_settings()
    configured = cfg.KNOWLEDGE_SERVICE_CREDENTIALS or {}
    if service_id in configured and configured[service_id]:
        return configured[service_id]
    return hashlib.sha256(
        f"{cfg.INTERNAL_API_KEY}:{service_id}".encode("utf-8")
    ).hexdigest()


def _canonical_string(
    *,
    service_id: str,
    timestamp: str,
    method: str,
    path: str,
    query: str,
    body_sha256: str,
    principal_token: str,
) -> bytes:
    return "\n".join(
        [
            service_id,
            timestamp,
            method.upper(),
            path,
            query,
            body_sha256,
            principal_token,
        ]
    ).encode("utf-8")


def _sign(secret: str, message: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def issue_principal_token(
    principal: PrincipalContext,
    *,
    service_id: str,
    credential: str,
    ttl_seconds: int | None = None,
    now: float | None = None,
) -> str:
    """签发短期 Principal token（HMAC 签名，绑定调用方 service_id）。"""
    cfg = get_settings()
    ttl = ttl_seconds if ttl_seconds is not None else cfg.PRINCIPAL_TOKEN_TTL_SECONDS
    issued_at = int(now if now is not None else time.time())
    payload: dict[str, Any] = {
        "sub": principal.actor_id,
        "role": principal.role,
        "project_scope": (
            sorted(str(pid) for pid in principal.project_scope)
            if principal.project_scope is not None
            else None
        ),
        "read_only": principal.read_only,
        "lax_mode": principal.lax_mode,
        "name": principal.display_name,
        "svc": service_id,
        "key_id": principal.key_id,
        "req": principal.request_id,
        "iat": issued_at,
        "exp": issued_at + int(ttl),
        "jti": secrets.token_hex(8),
    }
    payload_b64 = _b64encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signature = _sign(credential, payload_b64.encode("ascii"))
    return f"{TOKEN_PREFIX}.{payload_b64}.{signature}"


def decode_principal_token(
    token: str,
    *,
    service_id: str,
    credential: str,
    settings: Settings | None = None,
    now: float | None = None,
    request_id: str | None = None,
) -> PrincipalContext:
    """校验 Principal token 并构造 PrincipalContext；失败抛 UnauthorizedError。"""
    cfg = settings or get_settings()
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != TOKEN_PREFIX:
        raise UnauthorizedError("Principal token 格式无效")
    _, payload_b64, signature = parts
    expected = _sign(credential, payload_b64.encode("ascii"))
    if not hmac.compare_digest(signature, expected):
        raise UnauthorizedError("Principal token 签名无效")
    try:
        payload = json.loads(_b64decode(payload_b64).decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise UnauthorizedError("Principal token 无法解析") from exc
    if not isinstance(payload, dict):
        raise UnauthorizedError("Principal token 内容无效")
    if payload.get("svc") != service_id:
        raise UnauthorizedError("Principal token 与调用方服务不匹配")

    current = int(now if now is not None else time.time())
    try:
        exp = int(payload["exp"])
        iat = int(payload["iat"])
    except (KeyError, TypeError, ValueError) as exc:
        raise UnauthorizedError("Principal token 缺少时间字段") from exc
    if exp <= current:
        raise UnauthorizedError("Principal token 已过期")
    if iat > current + cfg.INTERNAL_SIGNATURE_TOLERANCE_SECONDS:
        raise UnauthorizedError("Principal token 签发时间无效")

    scope_raw = payload.get("project_scope")
    scope: frozenset[uuid.UUID] | None
    if scope_raw is None:
        scope = None
    else:
        if not isinstance(scope_raw, list):
            raise UnauthorizedError("Principal token project_scope 无效")
        try:
            scope = frozenset(uuid.UUID(str(item)) for item in scope_raw)
        except (ValueError, TypeError, AttributeError) as exc:
            raise UnauthorizedError("Principal token project_scope 含非法 UUID") from exc

    try:
        principal = PrincipalContext(
            actor_id=str(payload.get("sub") or ""),
            role=str(payload.get("role") or ""),
            project_scope=scope,
            read_only=bool(payload.get("read_only", False)),
            lax_mode=bool(payload.get("lax_mode", False)),
            display_name=payload.get("name"),
            caller_service=service_id,
            key_id=payload.get("key_id"),
            request_id=request_id or payload.get("req"),
        )
    except UnauthorizedError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise UnauthorizedError("Principal 内容无效") from exc
    return principal


def verify_internal_request(
    *,
    method: str,
    path: str,
    query: str,
    headers: Mapping[str, str],
    body: bytes = b"",
    settings: Settings | None = None,
    now: float | None = None,
) -> PrincipalContext:
    """校验服务级签名与 Principal token，返回 PrincipalContext。"""
    cfg = settings or get_settings()
    lower = {str(k).lower(): str(v) for k, v in headers.items()}
    service_id = lower.get(HEADER_SERVICE.lower(), "")
    timestamp_raw = lower.get(HEADER_TIMESTAMP.lower(), "")
    signature = lower.get(HEADER_SIGNATURE.lower(), "")
    token = lower.get(HEADER_PRINCIPAL.lower(), "")
    if not service_id or not timestamp_raw or not signature or not token:
        raise UnauthorizedError("缺少内部服务鉴权凭据")

    if service_id not in (cfg.KNOWLEDGE_TRUSTED_SERVICES or []):
        raise UnauthorizedError("调用方服务不在受信列表", code="UNTRUSTED_CALLER")

    try:
        timestamp = int(timestamp_raw)
    except ValueError as exc:
        raise UnauthorizedError("内部服务鉴权时间戳无效") from exc
    current = now if now is not None else time.time()
    if abs(current - timestamp) > cfg.INTERNAL_SIGNATURE_TOLERANCE_SECONDS:
        raise UnauthorizedError("内部服务鉴权时间戳超出容忍窗口", code="STALE_REQUEST")

    credential = resolve_service_credential(service_id, cfg)
    expected = _sign(
        credential,
        _canonical_string(
            service_id=service_id,
            timestamp=timestamp_raw,
            method=method,
            path=path,
            query=query,
            body_sha256=_body_sha256(body),
            principal_token=token,
        ),
    )
    if not hmac.compare_digest(signature, expected):
        raise UnauthorizedError("内部服务请求签名无效")

    request_id = lower.get(HEADER_REQUEST_ID.lower())
    return decode_principal_token(
        token,
        service_id=service_id,
        credential=credential,
        settings=cfg,
        now=current,
        request_id=request_id,
    )


def build_signed_headers(
    principal: PrincipalContext,
    *,
    method: str,
    path: str,
    query: str = "",
    body: bytes = b"",
    service_id: str | None = None,
    credential: str | None = None,
    settings: Settings | None = None,
    now: float | None = None,
    ttl_seconds: int | None = None,
    request_id: str | None = None,
) -> dict[str, str]:
    """调用方辅助：为内部请求生成签名头（含短期 Principal token）。"""
    cfg = settings or get_settings()
    svc = service_id or principal.caller_service
    if not svc:
        raise ValueError("service_id 必填（或设置 principal.caller_service）")
    if svc not in (cfg.KNOWLEDGE_TRUSTED_SERVICES or []):
        raise ValueError(f"调用方服务不在受信列表: {svc}")
    cred = credential or resolve_service_credential(svc, cfg)

    if request_id is not None:
        principal = PrincipalContext(
            actor_id=principal.actor_id,
            role=principal.role,
            project_scope=principal.project_scope,
            read_only=principal.read_only,
            lax_mode=principal.lax_mode,
            display_name=principal.display_name,
            caller_service=svc,
            key_id=principal.key_id,
            request_id=request_id,
        )
    token = issue_principal_token(
        principal,
        service_id=svc,
        credential=cred,
        ttl_seconds=ttl_seconds,
        now=now,
    )
    issued = int(now if now is not None else time.time())
    signature = _sign(
        cred,
        _canonical_string(
            service_id=svc,
            timestamp=str(issued),
            method=method,
            path=path,
            query=query,
            body_sha256=_body_sha256(body),
            principal_token=token,
        ),
    )
    headers = {
        HEADER_SERVICE: svc,
        HEADER_TIMESTAMP: str(issued),
        HEADER_SIGNATURE: signature,
        HEADER_PRINCIPAL: token,
    }
    if request_id:
        headers[HEADER_REQUEST_ID] = request_id
    return headers


def sign_json_request(
    principal: PrincipalContext,
    *,
    method: str,
    path: str,
    payload: Any = None,
    query: str = "",
    service_id: str | None = None,
    settings: Settings | None = None,
    now: float | None = None,
) -> tuple[dict[str, str], bytes]:
    """调用方辅助：序列化 JSON body 并生成签名头，返回 (headers, body)。"""
    body = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if payload is not None
        else b""
    )
    headers = build_signed_headers(
        principal,
        method=method,
        path=path,
        query=query,
        body=body,
        service_id=service_id,
        settings=settings,
        now=now,
    )
    if payload is not None:
        headers["Content-Type"] = "application/json"
    return headers, body
