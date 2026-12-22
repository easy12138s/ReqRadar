"""项目知识统计应用服务（替代旧 l3_knowledge COUNT 查询）。"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.principal import (
    DEFAULT_POLICY,
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.knowledge.models import KnowledgeNode


def _empty_stats() -> dict[str, Any]:
    return {
        "total": 0,
        "approved": 0,
        "archived": 0,
        "by_type": {},
        "by_freshness": {},
    }


async def get_project_stats(
    session: AsyncSession,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    *,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    policy.require_project_view(principal, project_id)
    stats = _empty_stats()
    type_rows = await session.execute(
        select(KnowledgeNode.type, func.count())
        .where(
            KnowledgeNode.project_id == project_id,
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
        .group_by(KnowledgeNode.type)
    )
    by_type = {str(t): int(c) for t, c in type_rows.all()}
    freshness_rows = await session.execute(
        select(KnowledgeNode.freshness, func.count())
        .where(
            KnowledgeNode.project_id == project_id,
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
        .group_by(KnowledgeNode.freshness)
    )
    by_freshness = {str(f): int(c) for f, c in freshness_rows.all()}
    approved = sum(by_type.values())
    archived = int(
        (
            await session.execute(
                select(func.count())
                .select_from(KnowledgeNode)
                .where(
                    KnowledgeNode.project_id == project_id,
                    KnowledgeNode.status == "archived",
                )
            )
        ).scalar_one()
    )
    stats.update(
        {
            "project_id": str(project_id),
            "total": approved,
            "approved": approved,
            "archived": archived,
            "by_type": by_type,
            "by_freshness": by_freshness,
        }
    )
    return stats


async def get_projects_stats(
    session: AsyncSession,
    principal: PrincipalContext,
    project_ids: list[uuid.UUID],
    *,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    accessible: list[uuid.UUID] = []
    for pid in dict.fromkeys(project_ids):
        if policy.can_view(principal, pid):
            accessible.append(pid)
    result_map: dict[str, Any] = {
        str(pid): _empty_stats() | {"project_id": str(pid)} for pid in project_ids
    }
    if not accessible:
        return {"stats": result_map}
    type_rows = await session.execute(
        select(KnowledgeNode.project_id, KnowledgeNode.type, func.count())
        .where(
            KnowledgeNode.project_id.in_(accessible),
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
        .group_by(KnowledgeNode.project_id, KnowledgeNode.type)
    )
    freshness_rows = await session.execute(
        select(KnowledgeNode.project_id, KnowledgeNode.freshness, func.count())
        .where(
            KnowledgeNode.project_id.in_(accessible),
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
        .group_by(KnowledgeNode.project_id, KnowledgeNode.freshness)
    )
    archived_rows = await session.execute(
        select(KnowledgeNode.project_id, func.count())
        .where(
            KnowledgeNode.project_id.in_(accessible),
            KnowledgeNode.status == "archived",
        )
        .group_by(KnowledgeNode.project_id)
    )
    by_project_type: dict[uuid.UUID, dict[str, int]] = {}
    for pid, node_type, count in type_rows.all():
        by_project_type.setdefault(pid, {})[str(node_type)] = int(count)
    by_project_freshness: dict[uuid.UUID, dict[str, int]] = {}
    for pid, freshness, count in freshness_rows.all():
        by_project_freshness.setdefault(pid, {})[str(freshness)] = int(count)
    archived_map = {pid: int(count) for pid, count in archived_rows.all()}
    for pid in accessible:
        by_type = by_project_type.get(pid, {})
        approved = sum(by_type.values())
        result_map[str(pid)] = {
            "project_id": str(pid),
            "total": approved,
            "approved": approved,
            "archived": archived_map.get(pid, 0),
            "by_type": by_type,
            "by_freshness": by_project_freshness.get(pid, {}),
        }
    return {"stats": result_map}
