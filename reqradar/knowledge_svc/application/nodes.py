"""节点读取/列表/归档应用服务。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.principal import (
    DEFAULT_POLICY,
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.application.serializers import node_to_dict
from reqradar.knowledge_svc.audit.models import AuditLog
from reqradar.knowledge_svc.audit.service import write_audit_log
from reqradar.knowledge_svc.errors import NotFoundError, UserInputError
from reqradar.knowledge_svc.knowledge.models import KnowledgeNode
from reqradar.knowledge_svc.knowledge.repository import (
    NodeNotFoundError,
    get_node,
    get_node_ids_with_vectors,
)
from reqradar.knowledge_svc.knowledge.revisions import (
    record_revision,
    record_revisions_bulk,
)
from reqradar.knowledge_svc.search.filters import FilterSpec, compile_sqlalchemy


async def get_node_detail(
    session: AsyncSession,
    principal: PrincipalContext,
    node_id: uuid.UUID,
    *,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    try:
        node = await get_node(session, node_id, include_deleted=True)
    except NodeNotFoundError as exc:
        raise NotFoundError("知识节点不存在", code="NODE_NOT_FOUND") from exc
    policy.require_project_view(principal, node.project_id)
    ready_ids = await get_node_ids_with_vectors(session, [node.id])
    return node_to_dict(node, vector_ready=node.id in ready_ids)


async def list_nodes(
    session: AsyncSession,
    principal: PrincipalContext,
    *,
    project_id: uuid.UUID | None = None,
    node_type: str | None = None,
    node_types: tuple[str, ...] | None = None,
    title: str | None = None,
    external_id: str | None = None,
    requirement_key: str | None = None,
    module_name: str | None = None,
    module_kind: str | None = None,
    tags: tuple[str, ...] | None = None,
    tags_op: str = "all",
    status: str = "approved",
    freshness: str | None = None,
    confidence_min: float | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
    order_by: str = "created_at",
    order: str = "desc",
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    if order_by not in {"created_at", "updated_at", "title"}:
        raise UserInputError(f"非法 order_by: {order_by!r}")
    if order not in {"asc", "desc"}:
        raise UserInputError(f"非法 order: {order!r}")

    # status="all" 表示不按审批状态过滤（与 graph/explorer 等入口语义一致）；
    # FilterSpec 中空字符串代表不过滤状态。
    if status is not None and str(status).strip().lower() in {"", "all"}:
        status = ""

    project_ids_scope: tuple[uuid.UUID, ...] | None = None
    if project_id is not None:
        policy.require_project_view(principal, project_id)
    elif not (principal.role == "admin" and principal.project_scope is None):
        policy.require_any_project(principal)
        project_ids_scope = tuple(principal.project_scope or ())

    effective_types: tuple[str, ...] | None = None
    if node_types:
        effective_types = tuple(node_types)
    elif node_type:
        effective_types = (node_type,)
    spec = FilterSpec(
        project_id=project_id,
        project_ids=project_ids_scope,
        node_types=effective_types,
        status=status or "",
        freshness=freshness,
        confidence_min=confidence_min,
        tags=tags,
        tags_op=tags_op,
        created_after=created_after,
        created_before=created_before,
    )
    clauses = compile_sqlalchemy(spec)
    if title:
        clauses.append(KnowledgeNode.title.ilike(f"%{title}%"))
    if external_id:
        clauses.append(KnowledgeNode.properties["external_id"].astext == external_id)
    if requirement_key:
        clauses.append(KnowledgeNode.requirement_key == requirement_key)
    if module_name:
        clauses.append(KnowledgeNode.properties["module_name"].astext == module_name)
    if module_kind:
        clauses.append(KnowledgeNode.properties["module_kind"].astext == module_kind)

    total = int(
        (
            await session.execute(select(func.count()).select_from(KnowledgeNode).where(*clauses))
        ).scalar_one()
    )

    sort_col: Any
    if order_by == "updated_at":
        last_update_at = (
            select(func.max(AuditLog.created_at))
            .where(
                AuditLog.target_type == "node",
                AuditLog.action == "update",
                AuditLog.target_id == KnowledgeNode.id,
            )
            .correlate(KnowledgeNode)
            .scalar_subquery()
        )
        sort_col = func.coalesce(last_update_at, KnowledgeNode.created_at)
    elif order_by == "title":
        sort_col = KnowledgeNode.title
    else:
        sort_col = KnowledgeNode.created_at
    main_order = sort_col.desc() if order == "desc" else sort_col.asc()

    stmt = (
        select(KnowledgeNode)
        .where(*clauses)
        .order_by(main_order, KnowledgeNode.id.asc())
        .limit(limit)
        .offset(offset)
    )
    rows = list((await session.execute(stmt)).scalars().all())
    ready_ids = await get_node_ids_with_vectors(session, [n.id for n in rows])
    return {
        "items": [
            node_to_dict(n, vector_ready=n.id in ready_ids, include_content=True) for n in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(rows) < total,
    }


async def find_wiki_references(
    session: AsyncSession,
    principal: PrincipalContext,
    *,
    project_id: uuid.UUID,
    session_id: str,
    wiki_revision: int,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """查询是否存在引用指定 Runtime Wiki 会话 revision 的长期知识节点。

    用于 Runtime Wiki 过期清理的引用保护（被 source.wiki_revision 引用的快照
    不物理删除）。
    """
    policy.require_project_view(principal, project_id)
    clauses = [
        KnowledgeNode.project_id == project_id,
        KnowledgeNode.is_deleted.is_(False),
        KnowledgeNode.source["session_id"].astext == str(session_id),
        KnowledgeNode.source["wiki_revision"].astext == str(int(wiki_revision)),
    ]
    rows = (await session.execute(select(KnowledgeNode.id).where(*clauses).limit(20))).all()
    node_ids = [str(row[0]) for row in rows]
    return {
        "project_id": str(project_id),
        "session_id": str(session_id),
        "wiki_revision": int(wiki_revision),
        "referenced": bool(node_ids),
        "node_ids": node_ids,
    }


async def archive_project_nodes(
    session: AsyncSession,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    *,
    reason: str = "project_deleted",
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """项目删除编排：软归档该项目全部 approved 知识节点并取消 pending 审批批次。"""
    from reqradar.knowledge_svc.approval.models import ApprovalBatch
    from reqradar.knowledge_svc.approval.repository import (
        STATUS_PENDING_REVIEW,
        STATUS_REJECTED,
    )

    policy.require_manage(principal, project_id)
    now = datetime.now(UTC)
    pending_batches = list(
        (
            await session.execute(
                select(ApprovalBatch)
                .where(
                    ApprovalBatch.project_id == project_id,
                    ApprovalBatch.status == STATUS_PENDING_REVIEW,
                )
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    cancelled_batch_ids: list[str] = []
    for batch in pending_batches:
        batch.status = STATUS_REJECTED
        batch.reviewed_by = principal.actor_id
        batch.reviewed_at = now
        batch.review_comment = f"项目已删除，自动取消待审批批次（{reason}）"
        cancelled_batch_ids.append(str(batch.id))
        await write_audit_log(
            session,
            actor=principal.actor_id,
            action="cancel",
            target_type="batch",
            target_id=batch.id,
            project_id=project_id,
            detail={"reason": reason, "previous_status": STATUS_PENDING_REVIEW},
        )
    await session.flush()

    nodes = list(
        (
            await session.execute(
                select(KnowledgeNode).where(
                    KnowledgeNode.project_id == project_id,
                    KnowledgeNode.status == "approved",
                    KnowledgeNode.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    node_ids = [str(node.id) for node in nodes]
    for node in nodes:
        node.status = "archived"
        node.is_deleted = True
        node.version += 1
    await session.flush()
    await record_revisions_bulk(
        session, nodes, action="archive_project", actor=principal.actor_id
    )
    if nodes or cancelled_batch_ids:
        await write_audit_log(
            session,
            actor=principal.actor_id,
            action="archive_project",
            target_type="project",
            target_id=project_id,
            project_id=project_id,
            detail={
                "reason": reason,
                "node_count": len(nodes),
                "node_ids": node_ids[:200],
                "cancelled_batch_count": len(cancelled_batch_ids),
                "cancelled_batch_ids": cancelled_batch_ids[:200],
                "soft_delete": True,
            },
        )
    await session.commit()
    return {
        "project_id": str(project_id),
        "archived": len(nodes),
        "node_ids": node_ids,
        "cancelled_batches": len(cancelled_batch_ids),
        "cancelled_batch_ids": cancelled_batch_ids,
        "reason": reason,
    }


async def archive_node(
    session: AsyncSession,
    principal: PrincipalContext,
    node_id: uuid.UUID,
    *,
    reason: str | None = None,
    freshness: str | None = None,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """归档节点（软删除，保留审计与关系；不物理删除）。"""
    try:
        node = await get_node(session, node_id, include_deleted=False, for_update=True)
    except NodeNotFoundError as exc:
        raise NotFoundError("知识节点不存在", code="NODE_NOT_FOUND") from exc
    policy.require_manage(principal, node.project_id)
    if freshness is not None and freshness not in {
        "active",
        "stale",
        "conflicted",
        "deprecated",
        "superseded",
    }:
        raise UserInputError(f"非法 freshness: {freshness!r}")
    if node.status != "archived":
        node.status = "archived"
        node.is_deleted = True
        if freshness is not None:
            node.freshness = freshness
        node.version += 1
        await session.flush()
        await record_revision(session, node, action="archive", actor=principal.actor_id)
        await write_audit_log(
            session,
            actor=principal.actor_id,
            action="archive",
            target_type="node",
            target_id=node.id,
            project_id=node.project_id,
            detail={
                "node_type": node.type,
                "reason": reason,
                "freshness": node.freshness,
            },
        )
        await session.commit()
    ready_ids = await get_node_ids_with_vectors(session, [node.id])
    return node_to_dict(node, vector_ready=node.id in ready_ids)
