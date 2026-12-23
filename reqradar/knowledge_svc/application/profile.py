"""项目知识画像（ProjectProfile）应用服务：读取与提交（走审批/治理规则）。"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.cognition import normalize_source
from reqradar.knowledge_svc.application.principal import (
    DEFAULT_POLICY,
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.application.serializers import node_to_dict
from reqradar.knowledge_svc.application.submit import submit_knowledge
from reqradar.knowledge_svc.embedding.client import EmbeddingClient
from reqradar.knowledge_svc.errors import UserInputError
from reqradar.knowledge_svc.knowledge.graph_store import GraphStore
from reqradar.knowledge_svc.knowledge.models import KnowledgeNode
from reqradar.knowledge_svc.knowledge.registry import ALLOWED_FIELDS
from reqradar.knowledge_svc.knowledge.repository import (
    get_node_ids_with_vectors,
    get_project_profiles_by_ids,
)
from reqradar.knowledge_svc.search.vector import VectorSearcher

_PROFILE_FIELDS = ALLOWED_FIELDS["ProjectProfile"]
_PROFILE_REQUIRED = {"name", "description", "tech_stack", "architecture"}


async def get_profile(
    session: AsyncSession,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    *,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    policy.require_project_view(principal, project_id)
    stmt = (
        select(KnowledgeNode)
        .where(
            KnowledgeNode.type == "ProjectProfile",
            KnowledgeNode.project_id == project_id,
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
        .order_by(KnowledgeNode.created_at.desc())
        .limit(1)
    )
    node = (await session.execute(stmt)).scalar_one_or_none()
    if node is None:
        return {"project_id": str(project_id), "profile": None}
    ready_ids = await get_node_ids_with_vectors(session, [node.id])
    return {
        "project_id": str(project_id),
        "profile": node_to_dict(node, vector_ready=node.id in ready_ids),
    }


async def get_profiles_batch(
    session: AsyncSession,
    principal: PrincipalContext,
    project_ids: list[uuid.UUID],
    *,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """批量读取项目 ProjectProfile 摘要（仅返回当前主体可见项目）。"""
    accessible = [pid for pid in dict.fromkeys(project_ids) if policy.can_view(principal, pid)]
    items: dict[str, dict[str, Any] | None] = {str(pid): None for pid in project_ids}
    if not accessible:
        return {"items": items}
    nodes = await get_project_profiles_by_ids(session, project_ids=accessible)
    for node in nodes:
        key = str(node.project_id)
        if items.get(key) is not None:
            continue
        items[key] = {
            "node_id": str(node.id),
            "version": node.version,
            "title": node.title,
            "updated_at": (
                node.created_at.isoformat() if getattr(node, "created_at", None) else None
            ),
        }
    return {"items": items}


async def put_profile(
    session: AsyncSession,
    *,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    payload: dict[str, Any],
    operation_id: str,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient,
    vector_searcher: VectorSearcher,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
    session_factory: Any | None = None,
    enqueue_embed: bool = True,
) -> dict[str, Any]:
    """提交项目知识画像候选（新建或更新既有 ProjectProfile 节点，走审批规则）。"""
    if not isinstance(payload, dict):
        raise UserInputError("payload 必须为对象")
    properties = {key: value for key, value in payload.items() if key in _PROFILE_FIELDS}
    missing = _PROFILE_REQUIRED - set(properties.keys())
    if missing:
        raise UserInputError(f"ProjectProfile 缺失必填字段: {sorted(missing)}")
    for required in _PROFILE_REQUIRED:
        if properties.get(required) in (None, "", [], {}):
            raise UserInputError(f"ProjectProfile 字段不能为空: {required}")

    title = str(payload.get("title") or f"项目知识画像: {properties['name']}")
    content = str(payload.get("content") or properties["description"])
    tags = list(payload.get("tags") or [])
    source = normalize_source(payload.get("source") if isinstance(payload.get("source"), dict) else {})

    existing = (
        await session.execute(
            select(KnowledgeNode)
            .where(
                KnowledgeNode.type == "ProjectProfile",
                KnowledgeNode.project_id == project_id,
                KnowledgeNode.status == "approved",
                KnowledgeNode.is_deleted.is_(False),
            )
            .order_by(KnowledgeNode.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if existing is not None:
        item = {
            "item_type": "node",
            "action": "update",
            "entity_type": "ProjectProfile",
            "payload": {
                "node_id": str(existing.id),
                "base_version": existing.version,
                "title": title,
                "content": content,
                "properties": properties,
                "tags": tags,
                "source": source,
            },
        }
    else:
        item = {
            "item_type": "node",
            "action": "create",
            "entity_type": "ProjectProfile",
            "payload": {
                "title": title,
                "content": content,
                "properties": properties,
                "tags": tags,
                "source": source,
            },
        }
    return await submit_knowledge(
        session,
        principal=principal,
        project_id=project_id,
        items=[item],
        operation_id=operation_id,
        batch_type="submit_knowledge",
        graph_store=graph_store,
        embedding_client=embedding_client,
        vector_searcher=vector_searcher,
        policy=policy,
        session_factory=session_factory,
        enqueue_embed=enqueue_embed,
    )
