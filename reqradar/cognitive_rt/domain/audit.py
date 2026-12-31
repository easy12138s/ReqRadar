"""分析领域通用幂等与审计服务。"""

from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.domain.models import AnalysisAuditLog, IdempotencyKey


class IdempotencyConflictError(Exception):
    code = "IDEMPOTENCY_CONFLICT"
    status_code = 409

    def __init__(self, message: str = "相同幂等键但请求内容不同") -> None:
        super().__init__(message)


def request_hash(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


async def idempotent(
    db: AsyncSession,
    *,
    scope: str,
    key: str | None,
    payload: Any,
    action,
) -> tuple[Any, bool]:
    """按 (scope, key) 返回首次结果；重复请求同一 key+hash 返回首次 response_ref。"""
    if not key:
        return await action(), False
    rhash = request_hash(payload)
    row = (
        await db.execute(
            select(IdempotencyKey).where(IdempotencyKey.scope == scope, IdempotencyKey.key == key)
        )
    ).scalar_one_or_none()
    if row is not None:
        if row.request_hash != rhash:
            raise IdempotencyConflictError()
        return dict(row.response_ref or {}), True
    result = await action()
    response_ref = result if isinstance(result, dict) else {"value": result}
    db.add(
        IdempotencyKey(
            scope=scope,
            key=key,
            request_hash=rhash,
            response_ref=response_ref,
            status="completed",
        )
    )
    await db.flush()
    return result, False


async def write_audit(
    db: AsyncSession,
    *,
    actor: str,
    action: str,
    target_type: str,
    target_id: Any,
    project_id: Any = None,
    session_id: Any = None,
    result: str = "success",
    reason: str | None = None,
    idempotency_key: str | None = None,
    context: dict[str, Any] | None = None,
) -> AnalysisAuditLog:
    def _uuid(v):
        if v in (None, ""):
            return None
        if isinstance(v, UUID):
            return v
        try:
            return UUID(str(v))
        except (ValueError, TypeError):
            return None

    row = AnalysisAuditLog(
        project_id=_uuid(project_id),
        session_id=_uuid(session_id),
        actor=str(actor or "system"),
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        result=result,
        reason=reason,
        idempotency_key=idempotency_key,
        context=dict(context or {}),
    )
    db.add(row)
    await db.flush()
    return row
