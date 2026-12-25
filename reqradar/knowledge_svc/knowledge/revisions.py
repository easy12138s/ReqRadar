"""知识节点版本历史（knowledge_node_revision）写入与查询。

append-only 约束：本模块只提供 INSERT 与 SELECT，不提供 UPDATE/DELETE 路径。
"""

from __future__ import annotations

import copy
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.knowledge.models import KnowledgeNode, KnowledgeNodeRevision


def _record_write_metric(action: str, count: int = 1) -> None:
    try:
        from reqradar.knowledge_svc.observability.metrics import KNOWLEDGE_REVISION_WRITES

        KNOWLEDGE_REVISION_WRITES.labels(action=str(action)[:32]).inc(count)
    except Exception:  # noqa: BLE001 - 指标失败不影响业务
        pass


def snapshot_node(node: KnowledgeNode) -> dict[str, Any]:
    """返回节点当前完整快照（深拷贝 JSON 字段，避免后续变更影响快照）。"""
    return {
        "node_id": node.id,
        "project_id": node.project_id,
        "version": int(node.version),
        "title": node.title,
        "content": node.content,
        "properties": copy.deepcopy(node.properties or {}),
        "tags": copy.deepcopy(node.tags or []),
        "source": copy.deepcopy(node.source or {}),
        "quality": copy.deepcopy(node.quality or {}),
        "freshness": node.freshness,
        "provenance_type": getattr(node, "provenance_type", "ai_inferred"),
        "trust_level": getattr(node, "trust_level", "candidate"),
        "impact_level": getattr(node, "impact_level", "normal"),
        "status": node.status,
        "confidence_score": float(node.confidence_score or 0.0),
        "requirement_key": node.requirement_key,
    }


def _revision_values(
    node: KnowledgeNode,
    *,
    action: str,
    actor: str,
    operation_id: str | None = None,
) -> dict[str, Any]:
    snap = snapshot_node(node)
    return {
        "node_id": snap["node_id"],
        "project_id": snap["project_id"],
        "version": snap["version"],
        "action": action,
        "title": snap["title"],
        "content": snap["content"],
        "properties": snap["properties"],
        "tags": snap["tags"],
        "source": snap["source"],
        "quality": snap["quality"],
        "freshness": snap["freshness"],
        "provenance_type": snap["provenance_type"],
        "trust_level": snap["trust_level"],
        "impact_level": snap["impact_level"],
        "status": snap["status"],
        "confidence_score": snap["confidence_score"],
        "requirement_key": snap["requirement_key"],
        "actor": actor,
        "operation_id": operation_id,
    }


def _dialect_name(session: AsyncSession) -> str:
    try:
        bind = session.get_bind()
        dialect = getattr(bind, "dialect", None)
        return str(getattr(dialect, "name", "") or "")
    except Exception:  # noqa: BLE001 - mock/离线 session 按 PostgreSQL 主路径处理
        return ""


async def record_revision(
    session: AsyncSession,
    node: KnowledgeNode,
    *,
    action: str,
    actor: str,
    operation_id: str | None = None,
) -> None:
    """写入一条节点版本快照；同 (node_id, version) 幂等（ON CONFLICT DO NOTHING）。"""
    values = _revision_values(node, action=action, actor=actor, operation_id=operation_id)
    if _dialect_name(session) == "sqlite":
        exists = (
            await session.execute(
                select(KnowledgeNodeRevision.id).where(
                    KnowledgeNodeRevision.node_id == values["node_id"],
                    KnowledgeNodeRevision.version == values["version"],
                )
            )
        ).first()
        if exists is None:
            session.add(KnowledgeNodeRevision(**values))
            _record_write_metric(action)
        return
    stmt = (
        pg_insert(KnowledgeNodeRevision)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["node_id", "version"])
    )
    await session.execute(stmt)
    _record_write_metric(action)


async def record_revisions_bulk(
    session: AsyncSession,
    nodes: list[KnowledgeNode],
    *,
    action: str,
    actor: str,
    operation_id: str | None = None,
) -> int:
    """批量写入节点版本快照（幂等）；返回尝试写入的节点数。"""
    if not nodes:
        return 0
    rows = [
        _revision_values(node, action=action, actor=actor, operation_id=operation_id)
        for node in nodes
    ]
    if _dialect_name(session) == "sqlite":
        for values in rows:
            exists = (
                await session.execute(
                    select(KnowledgeNodeRevision.id).where(
                        KnowledgeNodeRevision.node_id == values["node_id"],
                        KnowledgeNodeRevision.version == values["version"],
                    )
                )
            ).first()
            if exists is None:
                session.add(KnowledgeNodeRevision(**values))
                _record_write_metric(action)
        return len(rows)
    stmt = pg_insert(KnowledgeNodeRevision).values(rows).on_conflict_do_nothing(
        index_elements=["node_id", "version"]
    )
    await session.execute(stmt)
    _record_write_metric(action, len(rows))
    return len(rows)


async def list_revisions(
    session: AsyncSession,
    node_id: uuid.UUID,
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[KnowledgeNodeRevision]:
    stmt = (
        select(KnowledgeNodeRevision)
        .where(KnowledgeNodeRevision.node_id == node_id)
        .order_by(KnowledgeNodeRevision.version.desc())
        .limit(max(1, min(int(limit), 200)))
        .offset(max(0, int(offset)))
    )
    return list((await session.execute(stmt)).scalars().all())


async def count_revisions(session: AsyncSession, node_id: uuid.UUID) -> int:
    stmt = (
        select(func.count())
        .select_from(KnowledgeNodeRevision)
        .where(KnowledgeNodeRevision.node_id == node_id)
    )
    return int((await session.execute(stmt)).scalar_one())


async def get_revision(
    session: AsyncSession,
    node_id: uuid.UUID,
    version: int,
) -> KnowledgeNodeRevision | None:
    stmt = (
        select(KnowledgeNodeRevision)
        .where(
            KnowledgeNodeRevision.node_id == node_id,
            KnowledgeNodeRevision.version == int(version),
        )
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()
