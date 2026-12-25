"""ReqRadar Requirement 只读知识投影同步应用服务。

规则（P1 冻结）：
- ReqRadar `requirement_documents` / `requirement_releases` 是需求正文/版本/状态唯一主数据；
- knowledge-service `Requirement` 节点只是只读投影，以 `(project_id, properties.external_id)`
  为幂等锚点（external_id 建议为 ReqRadar release/document ID）；
- **需求身份约定**：稳定需求身份 = `source.document_id`（= release_code，同一需求跨版本共享）；
  版本身份 = `requirement_key`（`{release_code}:v{version}`，同项目内唯一）；
  业务模块 `ModuleProfile.properties.related_requirements` 使用稳定身份 release_code 列表；
- 新版本可同时提交 `supersedes` / `version_of` 关系边（指向旧投影节点）；
- 废弃/删除 -> 投影节点归档（status=archived, is_deleted=true，保留审计，不物理删除）；
- 同步操作幂等键 `operation_id` 由调用方/outbox 生成，重复提交返回同一批次/同一投影节点。
"""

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
from reqradar.knowledge_svc.application.serializers import node_to_dict
from reqradar.knowledge_svc.application.submit import submit_knowledge
from reqradar.knowledge_svc.approval.executor import review_reject
from reqradar.knowledge_svc.approval.repository import list_pending_batches
from reqradar.knowledge_svc.audit.service import write_audit_log
from reqradar.knowledge_svc.embedding.client import EmbeddingClient
from reqradar.knowledge_svc.errors import ConflictError, NotFoundError, UserInputError
from reqradar.knowledge_svc.knowledge.graph_store import GraphStore
from reqradar.knowledge_svc.knowledge.models import KnowledgeNode
from reqradar.knowledge_svc.knowledge.repository import get_node_ids_with_vectors
from reqradar.knowledge_svc.knowledge.revisions import record_revision
from reqradar.knowledge_svc.search.vector import VectorSearcher


async def _find_projection(
    session: AsyncSession,
    project_id: uuid.UUID,
    external_id: str,
) -> KnowledgeNode | None:
    stmt = (
        select(KnowledgeNode)
        .where(
            KnowledgeNode.type == "Requirement",
            KnowledgeNode.project_id == project_id,
            KnowledgeNode.properties["external_id"].astext == external_id,
        )
        .order_by(KnowledgeNode.created_at.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _reject_superseded_pending_batches(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    target_external_id: str,
    actor: str,
) -> list[str]:
    """拒绝已被新版本替代、但尚未审批入库的旧 Requirement 投影批次。"""
    pending_batches = await list_pending_batches(
        session,
        project_id=project_id,
        batch_type="sync_requirement",
        limit=None,
        offset=0,
        with_items=True,
    )
    rejected: list[str] = []
    for batch in pending_batches:
        matched = False
        for item in batch.items or []:
            if item.item_type != "node" or item.entity_type != "Requirement":
                continue
            payload = item.payload if isinstance(item.payload, dict) else {}
            props = payload.get("properties") if isinstance(payload.get("properties"), dict) else {}
            item_external_id = str(
                props.get("external_id") or payload.get("external_id") or ""
            ).strip()
            if item_external_id == str(target_external_id):
                matched = True
                break
        if not matched:
            continue
        await review_reject(
            session,
            batch_id=batch.id,
            reviewed_by=actor,
            review_comment=f"已被新版本需求同步替代（supersedes {target_external_id}）",
        )
        rejected.append(str(batch.id))
    return rejected


async def sync_requirement(
    session: AsyncSession,
    *,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    operation_id: str,
    external_id: str,
    requirement: dict[str, Any] | None = None,
    archived: bool = False,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient,
    vector_searcher: VectorSearcher,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
    session_factory: Any | None = None,
    enqueue_embed: bool = True,
) -> dict[str, Any]:
    if not operation_id or not str(operation_id).strip():
        raise UserInputError("operation_id 必填（同步幂等键）")
    if not external_id or not str(external_id).strip():
        raise UserInputError("external_id 必填（Requirement 投影幂等锚点）")
    policy.require_submit(principal, project_id, "sync_requirement", ["Requirement"])
    existing = await _find_projection(session, project_id, external_id)

    if archived:
        if existing is None:
            raise NotFoundError(
                "Requirement 投影不存在，无法归档", code="REQUIREMENT_PROJECTION_NOT_FOUND"
            )
        if existing.status != "archived":
            existing.status = "archived"
            existing.is_deleted = True
            existing.version += 1
            await session.flush()
            await record_revision(
                session,
                existing,
                action="requirement_sync",
                actor=principal.actor_id,
                operation_id=operation_id,
            )
            await write_audit_log(
                session,
                actor=principal.actor_id,
                action="archive",
                target_type="node",
                target_id=existing.id,
                project_id=project_id,
                operation_id=operation_id,
                detail={
                    "node_type": "Requirement",
                    "external_id": external_id,
                    "reason": "requirement_sync_archived",
                },
            )
            await session.commit()
        ready_ids = await get_node_ids_with_vectors(session, [existing.id])
        return {
            "batch_id": None,
            "decision": "archived",
            "status": "archived",
            "node_id": str(existing.id),
            "node": node_to_dict(existing, vector_ready=existing.id in ready_ids),
        }

    requirement = requirement or {}
    if existing is not None and existing.status == "archived":
        raise ConflictError(
            "Requirement 投影已归档，禁止通过同步自动恢复",
            code="REQUIREMENT_PROJECTION_ARCHIVED",
            details={"external_id": external_id, "node_id": str(existing.id)},
        )

    title = str(requirement.get("title") or "").strip()
    content = str(requirement.get("content") or "").strip()
    priority = str(requirement.get("priority") or "P2")
    module = str(requirement.get("module") or "").strip()
    if not title or not content or not module:
        raise UserInputError("Requirement 投影缺少必填字段: title/content/module")
    properties: dict[str, Any] = {
        "priority": priority,
        "module": module,
        "external_id": external_id,
    }
    for key in (
        "acceptance_criteria",
        "source_doc",
        "version",
        "source_document_id",
        "supersedes_external_id",
        "version_of_external_id",
    ):
        if requirement.get(key) is not None:
            properties[key] = requirement[key]

    source: dict[str, Any] = {
        "origin": "import",
        "source_ref": requirement.get("source_ref") or f"reqradar://requirements/{external_id}",
    }
    if requirement.get("release_id"):
        source["release_id"] = str(requirement["release_id"])
    # 稳定需求身份：同一 release_code 的所有版本共享 source.document_id；
    # 版本身份由 requirement_key = "{release_code}:v{version}" 区分。
    document_id = str(requirement.get("document_id") or "").strip()
    if document_id:
        source["document_id"] = document_id
    if requirement.get("requirement_key"):
        source["requirement_key"] = str(requirement["requirement_key"])

    doc_ref = requirement.get("doc_ref")
    if isinstance(doc_ref, dict) and doc_ref:
        source["doc_ref"] = dict(doc_ref)
    doc_refs = requirement.get("doc_refs")
    if isinstance(doc_refs, list) and doc_refs:
        source["doc_refs"] = [dict(item) for item in doc_refs if isinstance(item, dict)]
    evidence = requirement.get("evidence")
    if isinstance(evidence, list) and evidence:
        source["evidence"] = [dict(item) for item in evidence if isinstance(item, dict)]

    requirement_key = requirement.get("requirement_key")
    if requirement_key and existing is None:
        key_stmt = (
            select(KnowledgeNode)
            .where(
                KnowledgeNode.type == "Requirement",
                KnowledgeNode.project_id == project_id,
                KnowledgeNode.requirement_key == str(requirement_key),
                KnowledgeNode.is_deleted.is_(False),
            )
            .limit(1)
        )
        occupied = (await session.execute(key_stmt)).scalar_one_or_none()
        if occupied is not None:
            occupied_ext = (occupied.properties or {}).get("external_id")
            if str(occupied_ext) != str(external_id):
                raise ConflictError(
                    f"requirement_key 已被其他需求投影占用: {requirement_key}",
                    code="REQUIREMENT_KEY_CONFLICT",
                    details={
                        "requirement_key": str(requirement_key),
                        "existing_external_id": occupied_ext,
                    },
                )

    items: list[dict[str, Any]] = []
    if existing is not None:
        items.append(
            {
                "item_type": "node",
                "action": "update",
                "entity_type": "Requirement",
                "payload": {
                    "node_id": str(existing.id),
                    "title": title,
                    "content": content,
                    "properties": properties,
                    "tags": list(requirement.get("tags") or []),
                    "source": source,
                },
            }
        )
    else:
        items.append(
            {
                "item_type": "node",
                "action": "create",
                "entity_type": "Requirement",
                "payload": {
                    "ref": "requirement-current",
                    "title": title,
                    "content": content,
                    "properties": properties,
                    "tags": list(requirement.get("tags") or []),
                    "source": source,
                    "requirement_key": requirement_key,
                },
            }
        )

    relation_specs = [
        ("supersedes", requirement.get("supersedes_external_id")),
        ("version_of", requirement.get("version_of_external_id")),
    ]
    supersedes_skipped = False
    for edge_type, target_external_id in relation_specs:
        if not target_external_id:
            continue
        target = await _find_projection(session, project_id, str(target_external_id))
        if target is None and edge_type == "supersedes":
            # 旧版本尚未审批入库：拒绝旧待审批次并省略边（不存在可指向的旧投影节点），
            # 新版本节点保留 supersedes_external_id 属性用于追溯。
            rejected_ids = await _reject_superseded_pending_batches(
                session,
                project_id=project_id,
                target_external_id=str(target_external_id),
                actor=principal.actor_id,
            )
            if rejected_ids:
                supersedes_skipped = True
                continue
        if target is None:
            raise NotFoundError(
                f"关联的旧 Requirement 投影不存在: {target_external_id}",
                code="REQUIREMENT_PROJECTION_NOT_FOUND",
            )
        items.append(
            {
                "item_type": "edge",
                "action": "create",
                "entity_type": edge_type,
                "payload": {
                    "from_ref": "requirement-current" if existing is None else str(existing.id),
                    "to_ref": str(target.id),
                    "properties": {"external_id": external_id},
                },
            }
        )

    result = await submit_knowledge(
        session,
        principal=principal,
        project_id=project_id,
        items=items,
        operation_id=operation_id,
        batch_type="sync_requirement",
        graph_store=graph_store,
        embedding_client=embedding_client,
        vector_searcher=vector_searcher,
        policy=policy,
        session_factory=session_factory,
        enqueue_embed=enqueue_embed,
    )
    result["projection_node_id"] = str(existing.id) if existing is not None else None
    result["external_id"] = external_id
    if supersedes_skipped:
        result["supersedes_skipped_pending"] = True
    return result
