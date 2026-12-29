"""审计查询应用服务（按项目权限隔离）。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.principal import (
    DEFAULT_POLICY,
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.application.serializers import iso_utc
from reqradar.knowledge_svc.audit.models import AuditLog
from reqradar.knowledge_svc.knowledge.registry import canonical_node_type


def _audit_to_dict(log: AuditLog) -> dict[str, Any]:
    return {
        "id": str(log.id),
        "actor": log.actor,
        "action": log.action,
        "target_type": log.target_type,
        "target_id": str(log.target_id) if log.target_id else None,
        "project_id": str(log.project_id) if log.project_id else None,
        "operation_id": log.operation_id,
        "detail": log.detail or {},
        "created_at": iso_utc(log.created_at),
    }


async def query_audit(
    session: AsyncSession,
    principal: PrincipalContext,
    *,
    project_id: uuid.UUID | None = None,
    actor: str | None = None,
    action: str | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
    node_type: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    limit: int = 100,
    offset: int = 0,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    clauses = []
    if project_id is not None:
        policy.require_project_view(principal, project_id)
        clauses.append(AuditLog.project_id == project_id)
    elif not (principal.role == "admin" and principal.project_scope is None):
        policy.require_any_project(principal)
        clauses.append(AuditLog.project_id.in_(tuple(principal.project_scope or ())))
    if actor is not None:
        clauses.append(AuditLog.actor == actor)
    if action is not None:
        clauses.append(AuditLog.action == action)
    if target_type is not None:
        clauses.append(AuditLog.target_type == target_type)
    if target_id is not None:
        clauses.append(AuditLog.target_id == target_id)
    if node_type is not None:
        clauses.append(AuditLog.detail["node_type"].astext == canonical_node_type(node_type))
    if start_time is not None:
        clauses.append(AuditLog.created_at >= start_time)
    if end_time is not None:
        clauses.append(AuditLog.created_at <= end_time)

    total = int(
        (
            await session.execute(select(func.count()).select_from(AuditLog).where(*clauses))
        ).scalar_one()
    )
    stmt = (
        select(AuditLog)
        .where(*clauses)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.asc())
        .limit(limit)
        .offset(offset)
    )
    rows = list((await session.execute(stmt)).scalars().all())
    return {
        "items": [_audit_to_dict(log) for log in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(rows) < total,
    }
