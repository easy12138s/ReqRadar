"""分析领域通用幂等与审计服务。"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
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


def _dialect_name(db: AsyncSession) -> str:
    try:
        return str(getattr(db.get_bind().dialect, "name", "") or "")
    except Exception:  # noqa: BLE001 - mock/离线 session 按 PostgreSQL 主路径处理
        return ""


async def _reserve_idempotency_key(db: AsyncSession, *, scope: str, key: str, rhash: str) -> bool:
    """在当前事务中原子预占 (scope, key)；返回 True 表示首次占位成功。"""
    values = {
        "id": uuid4(),
        "scope": scope,
        "key": key,
        "request_hash": rhash,
        "response_ref": {},
        "status": "processing",
        "created_at": datetime.now(UTC),
    }
    dialect = _dialect_name(db)
    if dialect == "sqlite":
        stmt = sqlite_insert(IdempotencyKey).values(**values).on_conflict_do_nothing(
            index_elements=["scope", "key"]
        )
        result = await db.execute(stmt)
        return bool(result.rowcount)
    if dialect in ("postgresql", "postgres"):
        stmt = pg_insert(IdempotencyKey).values(**values).on_conflict_do_nothing(
            index_elements=["scope", "key"]
        )
        result = await db.execute(stmt)
        return bool(result.rowcount)
    # 未知方言：依赖唯一约束的普通插入，冲突时回退到查询
    try:
        db.add(IdempotencyKey(**values))
        await db.flush()
        return True
    except IntegrityError:
        await db.rollback()
        return False


async def idempotent(
    db: AsyncSession,
    *,
    scope: str,
    key: str | None,
    payload: Any,
    action,
) -> tuple[Any, bool]:
    """按 (scope, key) 返回首次结果；先原子占位再执行副作用，并发同键返回同一结果。"""
    if not key:
        return await action(), False
    rhash = request_hash(payload)
    reserved = await _reserve_idempotency_key(db, scope=scope, key=key, rhash=rhash)
    if not reserved:
        row = (
            await db.execute(
                select(IdempotencyKey)
                .where(IdempotencyKey.scope == scope, IdempotencyKey.key == key)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if row is None:
            raise IdempotencyConflictError("幂等键正在处理中，请稍后重试")
        if row.request_hash != rhash:
            raise IdempotencyConflictError()
        if row.status != "completed":
            raise IdempotencyConflictError("幂等键正在处理中，请稍后重试")
        return dict(row.response_ref or {}), True
    result = await action()
    response_ref = result if isinstance(result, dict) else {"value": result}
    await db.execute(
        update(IdempotencyKey)
        .where(IdempotencyKey.scope == scope, IdempotencyKey.key == key)
        .values(response_ref=response_ref, status="completed")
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
