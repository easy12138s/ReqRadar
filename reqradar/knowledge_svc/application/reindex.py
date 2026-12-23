"""向量补全/重建任务应用服务（权限校验 + 幂等复用 + 后台 worker 注入）。"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.principal import (
    DEFAULT_POLICY,
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.application.serializers import iso_utc
from reqradar.knowledge_svc.embedding.client import EmbeddingClient
from reqradar.knowledge_svc.errors import ForbiddenError, NotFoundError
from reqradar.knowledge_svc.indexing.background_tasks import (
    find_running_task,
    start_embed_nodes_task,
    start_reindex_task,
)
from reqradar.knowledge_svc.indexing.models import ReindexTask
from reqradar.knowledge_svc.knowledge.repository import get_nodes_by_ids


def task_to_dict(task: ReindexTask) -> dict[str, Any]:
    return {
        "task_id": str(task.id),
        "project_id": str(task.project_id) if task.project_id else None,
        "status": task.status,
        "total": task.total,
        "processed": task.processed,
        "reindexed": task.reindexed,
        "error": task.error,
        "target_node_ids": [str(n) for n in (task.target_node_ids or [])],
        "created_by": task.created_by,
        "started_at": iso_utc(task.started_at),
        "finished_at": iso_utc(task.finished_at),
        "created_at": iso_utc(task.created_at),
        "updated_at": iso_utc(task.updated_at),
    }


async def create_reindex_task(
    *,
    principal: PrincipalContext,
    project_id: uuid.UUID | None = None,
    node_ids: list[uuid.UUID] | None = None,
    batch_size: int | None = None,
    session_factory: Any,
    embedding_client: EmbeddingClient | None = None,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    if node_ids:
        if project_id is None:
            raise ForbiddenError("按节点补向量必须指定 project_id", code="PROJECT_REQUIRED")
        policy.require_manage(principal, project_id)
        # 校验所有指定节点均存在且归属当前项目，禁止跨项目重嵌/写审计
        unique_ids = list(dict.fromkeys(node_ids))
        async with session_factory() as check_session:
            owned_nodes = await get_nodes_by_ids(
                check_session,
                node_ids=unique_ids,
                status=None,
                include_deleted=False,
                project_id=project_id,
            )
        if {n.id for n in owned_nodes} != set(unique_ids):
            raise NotFoundError(
                "部分节点不存在或不属于当前项目",
                code="NODE_NOT_FOUND",
                details={"project_id": str(project_id)},
            )
        task_id = await start_embed_nodes_task(
            project_id,
            node_ids,
            actor=principal.actor_id,
            batch_size=batch_size,
            session_factory=session_factory,
            embedding_client=embedding_client,
        )
        return {"task_id": str(task_id), "project_id": str(project_id), "reused": False}

    if project_id is not None:
        policy.require_manage(principal, project_id)
    else:
        # 全库重嵌仅允许全局 admin（project_scope=None）
        if not (principal.role == "admin" and principal.project_scope is None):
            raise ForbiddenError("全库重嵌仅允许管理员执行", code="MANAGE_FORBIDDEN")

    existing = await find_running_task(project_id, session_factory=session_factory)
    if existing is not None:
        return {
            "task_id": str(existing.id),
            "project_id": str(existing.project_id) if existing.project_id else None,
            "reused": True,
        }
    task_id = await start_reindex_task(
        project_id,
        actor=principal.actor_id,
        batch_size=batch_size,
        session_factory=session_factory,
        embedding_client=embedding_client,
    )
    return {
        "task_id": str(task_id),
        "project_id": str(project_id) if project_id else None,
        "reused": False,
    }


async def get_reindex_task(
    session: AsyncSession,
    principal: PrincipalContext,
    task_id: uuid.UUID,
    *,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    task = await session.get(ReindexTask, task_id)
    if task is None:
        raise NotFoundError("重嵌任务不存在", code="TASK_NOT_FOUND")
    if task.project_id is not None:
        policy.require_project_view(principal, task.project_id)
    elif not (principal.role == "admin" and principal.project_scope is None):
        raise ForbiddenError("无权访问全库重嵌任务", code="PROJECT_FORBIDDEN")
    return task_to_dict(task)


async def list_reindex_tasks(
    session: AsyncSession,
    principal: PrincipalContext,
    *,
    project_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    clauses = []
    if project_id is not None:
        policy.require_project_view(principal, project_id)
        clauses.append(ReindexTask.project_id == project_id)
    elif not (principal.role == "admin" and principal.project_scope is None):
        policy.require_any_project(principal)
        clauses.append(ReindexTask.project_id.in_(tuple(principal.project_scope or ())))
    stmt = (
        select(ReindexTask)
        .where(*clauses)
        .order_by(ReindexTask.created_at.desc(), ReindexTask.id.asc())
        .limit(limit)
        .offset(offset)
    )
    rows = list((await session.execute(stmt)).scalars().all())
    return {"items": [task_to_dict(t) for t in rows], "limit": limit, "offset": offset}
