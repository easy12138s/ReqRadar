"""节点版本历史应用服务：查询、单版本快照与恢复。"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.principal import (
    DEFAULT_POLICY,
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.application.serializers import iso_utc, node_to_dict
from reqradar.knowledge_svc.audit.service import write_audit_log
from reqradar.knowledge_svc.embedding.client import EmbeddingClient
from reqradar.knowledge_svc.errors import ConflictError, NotFoundError
from reqradar.knowledge_svc.knowledge.graph_store import GraphStore
from reqradar.knowledge_svc.knowledge.models import KnowledgeNodeRevision
from reqradar.knowledge_svc.knowledge.repository import (
    NodeNotFoundError,
    VersionConflictError,
    delete_node_embeddings,
    get_node,
    get_node_ids_with_vectors,
    update_node,
)
from reqradar.knowledge_svc.knowledge.revisions import (
    count_revisions,
    get_revision,
    list_revisions,
)
from reqradar.knowledge_svc.search.vector import VectorSearcher

REVISION_CONTENT_PREVIEW_CHARS = 2000
logger = logging.getLogger(__name__)


def revision_to_dict(
    revision: KnowledgeNodeRevision, *, truncate_content: bool = False
) -> dict[str, Any]:
    content = revision.content or ""
    truncated = False
    if truncate_content and len(content) > REVISION_CONTENT_PREVIEW_CHARS:
        content = content[:REVISION_CONTENT_PREVIEW_CHARS]
        truncated = True
    return {
        "id": str(revision.id),
        "seq": int(revision.seq),
        "node_id": str(revision.node_id),
        "project_id": str(revision.project_id),
        "version": int(revision.version),
        "action": revision.action,
        "title": revision.title,
        "content": content,
        "content_truncated": truncated,
        "properties": revision.properties or {},
        "tags": revision.tags or [],
        "source": revision.source or {},
        "quality": revision.quality or {},
        "freshness": revision.freshness,
        "status": revision.status,
        "confidence_score": revision.confidence_score,
        "provenance_type": getattr(revision, "provenance_type", None),
        "trust_level": getattr(revision, "trust_level", None),
        "impact_level": getattr(revision, "impact_level", None),
        "requirement_key": revision.requirement_key,
        "actor": revision.actor,
        "operation_id": revision.operation_id,
        "created_at": iso_utc(revision.created_at),
    }


async def _get_node_for_revision(
    session: AsyncSession,
    principal: PrincipalContext,
    node_id: uuid.UUID,
    policy: AuthorizationPolicy,
):
    try:
        node = await get_node(session, node_id, include_deleted=True)
    except NodeNotFoundError as exc:
        raise NotFoundError("知识节点不存在", code="NODE_NOT_FOUND") from exc
    policy.require_project_view(principal, node.project_id)
    return node


async def list_node_revisions(
    session: AsyncSession,
    principal: PrincipalContext,
    node_id: uuid.UUID,
    limit: int = 50,
    offset: int = 0,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    node = await _get_node_for_revision(session, principal, node_id, policy)
    effective_limit = max(1, min(int(limit), 200))
    effective_offset = max(0, int(offset))
    rows = await list_revisions(
        session, node_id, limit=effective_limit, offset=effective_offset
    )
    total = await count_revisions(session, node_id)
    return {
        "node_id": str(node.id),
        "total": total,
        "limit": effective_limit,
        "offset": effective_offset,
        "items": [revision_to_dict(r, truncate_content=True) for r in rows],
    }


async def get_node_revision(
    session: AsyncSession,
    principal: PrincipalContext,
    node_id: uuid.UUID,
    version: int,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    await _get_node_for_revision(session, principal, node_id, policy)
    revision = await get_revision(session, node_id, version)
    if revision is None:
        raise NotFoundError("历史版本不存在", code="REVISION_NOT_FOUND")
    return revision_to_dict(revision, truncate_content=False)


async def restore_node_revision(
    session: AsyncSession,
    principal: PrincipalContext,
    node_id: uuid.UUID,
    version: int,
    operation_id: str | None,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient,
    vector_search: VectorSearcher | None = None,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
    session_factory: Any | None = None,
) -> dict[str, Any]:
    """把节点内容恢复到指定历史版本（生成新版本，不改变 status/freshness/quality）。

    恢复会改变向量检索内容：先删除旧 facet 向量（避免旧语义继续召回），提交后
    best-effort 入队异步重嵌入任务；入队失败仅降级记录日志，可用 /reindex 手动补建。
    """
    del vector_search  # 预留依赖签名兼容
    try:
        node = await get_node(session, node_id, include_deleted=True, for_update=True)
    except NodeNotFoundError as exc:
        raise NotFoundError("知识节点不存在", code="NODE_NOT_FOUND") from exc
    policy.require_manage(principal, node.project_id)
    if node.status != "approved" or node.is_deleted:
        raise ConflictError("当前节点状态不可恢复历史版本", code="NODE_NOT_RESTORABLE")
    revision = await get_revision(session, node_id, version)
    if revision is None:
        raise NotFoundError("历史版本不存在", code="REVISION_NOT_FOUND")

    before_title = node.title
    before_content = node.content
    before_properties = dict(node.properties or {})
    from_version = int(node.version)
    merged_source = dict(node.source or {})
    merged_source["restored_from_version"] = int(version)
    try:
        updated = await update_node(
            session,
            graph_store=graph_store,
            embedding_client=embedding_client,
            node_id=node_id,
            title=revision.title,
            content=revision.content,
            properties=dict(revision.properties or {}),
            tags=list(revision.tags or []),
            source=merged_source,
            expected_version=from_version,
            actor=principal.actor_id,
            regenerate_vector=False,
            revision_action="restore",
            operation_id=operation_id,
        )
    except VersionConflictError as exc:
        await session.rollback()
        raise ConflictError(str(exc), code="VERSION_CONFLICT") from exc

    vector_dirty = (
        updated.title != before_title
        or updated.content != before_content
        or (updated.properties or {}) != before_properties
    )
    if vector_dirty:
        await delete_node_embeddings(session, node_ids=[updated.id])

    await write_audit_log(
        session,
        actor=principal.actor_id,
        action="restore",
        target_type="node",
        target_id=updated.id,
        project_id=updated.project_id,
        operation_id=operation_id,
        detail={
            "node_type": updated.type,
            "from_version": from_version,
            "to_version": updated.version,
            "restored_from_version": int(version),
        },
    )
    await session.commit()
    if vector_dirty and session_factory is not None:
        try:
            from reqradar.knowledge_svc.indexing.background_tasks import start_embed_nodes_task

            await start_embed_nodes_task(
                updated.project_id,
                [updated.id],
                actor=principal.actor_id,
                session_factory=session_factory,
                embedding_client=embedding_client,
            )
        except Exception as exc:  # noqa: BLE001 - 入队失败不阻断恢复结果
            logger.warning(
                "restore enqueue embed task failed (project=%s node=%s): %s",
                updated.project_id,
                updated.id,
                exc,
            )
    ready_ids = await get_node_ids_with_vectors(session, [updated.id])
    return node_to_dict(updated, vector_ready=updated.id in ready_ids)
