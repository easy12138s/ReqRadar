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

import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.principal import (
    DEFAULT_POLICY,
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.application.serializers import (
    approval_result_to_dict,
    node_to_dict,
)
from reqradar.knowledge_svc.application.submit import _safe_enqueue_embed, submit_knowledge
from reqradar.knowledge_svc.approval.executor import review_approve, review_reject
from reqradar.knowledge_svc.approval.models import collect_created_node_ids
from reqradar.knowledge_svc.approval.repository import (
    BatchStatusError,
    find_batch_by_operation_id,
    get_batch_detail,
    list_pending_batches,
)
from reqradar.knowledge_svc.audit.service import write_audit_log
from reqradar.knowledge_svc.embedding.client import EmbeddingClient
from reqradar.knowledge_svc.errors import ConflictError, NotFoundError, UserInputError
from reqradar.knowledge_svc.knowledge.graph_store import GraphStore
from reqradar.knowledge_svc.knowledge.models import KnowledgeNode
from reqradar.knowledge_svc.knowledge.registry import canonical_node_type
from reqradar.knowledge_svc.knowledge.repository import get_node, get_node_ids_with_vectors
from reqradar.knowledge_svc.knowledge.revisions import record_revision
from reqradar.knowledge_svc.knowledge.schema import (
    SchemaValidationError,
    validate_edge_endpoints,
)
from reqradar.knowledge_svc.search.vector import VectorSearcher

logger = logging.getLogger(__name__)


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


def _is_requirement_item(item: Any) -> bool:
    if getattr(item, "item_type", None) != "node" or getattr(item, "action", None) != "create":
        return False
    try:
        return canonical_node_type(str(getattr(item, "entity_type", "") or "")) == "Requirement"
    except Exception:  # noqa: BLE001 - 历史脏类型不匹配
        return False


def _item_requirement_external_id(item: Any) -> str:
    raw_payload = getattr(item, "payload", None)
    payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
    raw_props = payload.get("properties")
    props: dict[str, Any] = raw_props if isinstance(raw_props, dict) else {}
    return str(props.get("external_id") or payload.get("external_id") or "").strip()


def _is_rejectable_stale_batch(batch: Any, normalized_target: str) -> bool:
    """批次是否全部属于同一个被替代旧 Requirement 的创建候选。

    仅当批次中所有节点项都是目标 external_id 的 Requirement 创建项，且边项
    都引用这些同批次临时 ref 时才可整批拒绝；混合批次（含其他新节点/边）跳过，
    避免误拒仍需保留的候选。
    """
    items = list(getattr(batch, "items", None) or [])
    if not items:
        return False
    target_refs: set[str] = set()
    matched = False
    for item in items:
        item_type = getattr(item, "item_type", None)
        action = getattr(item, "action", None)
        payload = item.payload if isinstance(getattr(item, "payload", None), dict) else {}
        if item_type == "node":
            if not _is_requirement_item(item):
                return False
            if _item_requirement_external_id(item) != normalized_target:
                return False
            matched = True
            ref = payload.get("ref")
            if isinstance(ref, str) and ref.strip():
                target_refs.add(ref.strip())
        elif item_type == "edge" and action == "create":
            refs = {
                str(payload.get(key) or "").strip()
                for key in ("from_ref", "to_ref")
                if payload.get(key) is not None
            }
            if not refs or not (refs & target_refs):
                return False
        else:
            return False
    return matched


async def _reject_superseded_pending_batches(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    target_external_id: str,
    actor: str,
) -> tuple[list[str], list[str]]:
    """拒绝已被新版本替代、但尚未审批入库的旧 Requirement 投影批次。

    返回 (rejected_batch_ids, skipped_mixed_batch_ids)。扫描项目内所有待审批
    批次类型（不限于 sync_requirement），覆盖 publish_requirement /
    submit_knowledge 等入口；并发审批/拒绝导致的 BatchStatusError 不中断同步。
    """
    normalized_target = str(target_external_id).strip()
    pending_batches = await list_pending_batches(
        session,
        project_id=project_id,
        limit=None,
        offset=0,
        with_items=True,
    )
    rejected: list[str] = []
    skipped: list[str] = []
    for batch in pending_batches:
        items = list(batch.items or [])
        matched = any(
            _is_requirement_item(item)
            and _item_requirement_external_id(item) == normalized_target
            for item in items
        )
        if not matched:
            continue
        if not _is_rejectable_stale_batch(batch, normalized_target):
            skipped.append(str(batch.id))
            continue
        try:
            await review_reject(
                session,
                batch_id=batch.id,
                reviewed_by=actor,
                review_comment=f"已被新版本需求同步替代（supersedes {target_external_id}）",
            )
            rejected.append(str(batch.id))
        except BatchStatusError:
            current = await get_batch_detail(session, batch.id)
            if current.status == "rejected":
                rejected.append(str(batch.id))
    return rejected, skipped


async def _build_sync_replay_result(
    session: AsyncSession,
    *,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    operation_id: str,
    external_id: str,
) -> dict[str, Any] | None:
    """命中同一 operation_id 时构造与首次同步一致的幂等回放结果。"""
    batch = await find_batch_by_operation_id(
        session,
        project_id=project_id,
        submitted_by=principal.actor_id,
        batch_type="sync_requirement",
        operation_id=str(operation_id),
    )
    if batch is None:
        return None
    decision = (
        "auto_approved"
        if batch.status == "approved" and batch.reviewed_by == batch.submitted_by
        else None
    )
    conflict_hint = batch.conflict_hint
    from reqradar.knowledge_svc.approval.snapshot import (
        SNAPSHOT_SCHEMA,
        snapshot_to_auto_hint,
    )

    if isinstance(conflict_hint, dict) and conflict_hint.get("schema") == SNAPSHOT_SCHEMA:
        conflict_hint = snapshot_to_auto_hint(conflict_hint)
        if batch.status == "pending_review":
            decision = "needs_human_review"
    result = approval_result_to_dict(
        batch, decision=decision, conflict_hint=conflict_hint
    )
    projection_node_id: str | None = None
    stored_external_id = external_id
    supersedes_requested = False
    has_supersedes_edge = False
    for item in batch.items or []:
        raw_payload = item.payload
        payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
        if item.item_type == "node":
            raw_props = payload.get("properties")
            props: dict[str, Any] = raw_props if isinstance(raw_props, dict) else {}
            if props.get("external_id"):
                stored_external_id = str(props["external_id"])
            if props.get("supersedes_external_id"):
                supersedes_requested = True
            if item.action == "update" and payload.get("node_id"):
                projection_node_id = str(payload.get("node_id"))
        elif item.item_type == "edge" and item.entity_type == "supersedes":
            has_supersedes_edge = True
    result["projection_node_id"] = projection_node_id
    result["external_id"] = stored_external_id
    if supersedes_requested and not has_supersedes_edge:
        result["supersedes_skipped_pending"] = True
    return result


async def sync_requirement(
    session: AsyncSession,
    *,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    operation_id: str,
    external_id: str,
    requirement: dict[str, Any] | None = None,
    archived: bool = False,
    auto_approve: bool = False,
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
    replay = await _build_sync_replay_result(
        session,
        principal=principal,
        project_id=project_id,
        operation_id=operation_id,
        external_id=external_id,
    )
    if replay is not None:
        return replay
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
        "external_id",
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
    if requirement.get("analysis_session_id"):
        source["analysis_session_id"] = str(requirement["analysis_session_id"])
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
    try:
        for edge_type, target_external_id in relation_specs:
            if not target_external_id:
                continue
            target = await _find_projection(session, project_id, str(target_external_id))
            if target is None and edge_type == "supersedes":
                # 旧版本尚未审批入库：拒绝旧待审批次并省略边（不存在可指向的旧投影节点），
                # 新版本节点保留 supersedes_external_id 属性用于追溯。
                rejected_ids, skipped_ids = await _reject_superseded_pending_batches(
                    session,
                    project_id=project_id,
                    target_external_id=str(target_external_id),
                    actor=principal.actor_id,
                )
                # 并发审批可能在拒绝扫描期间把旧批次落库；重新查询后优先建立边。
                target = await _find_projection(session, project_id, str(target_external_id))
                if target is None and skipped_ids:
                    raise ConflictError(
                        "存在包含被替代旧版本需求的混合待审批批次，请先处理旧批次",
                        code="SUPERSEDED_REQUIREMENT_MIXED_PENDING",
                        details={
                            "target_external_id": str(target_external_id),
                            "batch_ids": skipped_ids,
                        },
                    )
                if target is None and rejected_ids:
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
                        "from_ref": "requirement-current"
                        if existing is None
                        else str(existing.id),
                        "to_ref": str(target.id),
                        "properties": {"external_id": external_id},
                    },
                }
            )

        # PM 人工确认的历史认知/证据引用关系（默认 relates_to 等注册表合法边）
        raw_relations = requirement.get("related_relations")
        if isinstance(raw_relations, list):
            from reqradar.knowledge_svc.knowledge.repository import NodeNotFoundError

            for relation in raw_relations[:50]:
                if not isinstance(relation, dict):
                    continue
                edge_type = str(relation.get("edge_type") or "relates_to").strip()
                target_raw = relation.get("target_node_id") or relation.get("node_id")
                try:
                    target_uuid = uuid.UUID(str(target_raw))
                except (ValueError, TypeError):
                    continue
                try:
                    target_node = await get_node(session, target_uuid)
                except NodeNotFoundError:
                    continue
                if target_node.project_id != project_id or target_node.status != "approved":
                    continue
                if target_node.is_deleted:
                    continue
                try:
                    validate_edge_endpoints(edge_type, "Requirement", target_node.type)
                except SchemaValidationError:
                    continue
                items.append(
                    {
                        "item_type": "edge",
                        "action": "create",
                        "entity_type": edge_type,
                        "payload": {
                            "from_ref": "requirement-current"
                            if existing is None
                            else str(existing.id),
                            "to_ref": str(target_node.id),
                            "properties": {
                                "relation_basis": str(
                                    relation.get("relation_basis") or "analysis_confirmed"
                                )[:64],
                                "external_id": external_id,
                            },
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
            enqueue_embed=False,
        )
        # Requirement 是已发布需求的权威只读投影：outbox 发布同步批次由系统自动通过，
        # 发布完成且 outbox 投递成功后 dev Agent 即可查询 Requirement 节点。
        if (
            auto_approve
            and result.get("status") == "pending_review"
            and result.get("batch_id")
        ):
            approved = await review_approve(
                session,
                batch_id=uuid.UUID(str(result["batch_id"])),
                reviewed_by=principal.actor_id,
                graph_store=graph_store,
                embedding_client=embedding_client,
                vector_searcher=vector_searcher,
                review_comment="sync_requirement: auto_approved",
            )
            await session.commit()
            created_ids = collect_created_node_ids(approved)
            result = approval_result_to_dict(
                approved,
                decision="auto_approved",
                conflict_hint=approved.conflict_hint,
            )
            if enqueue_embed and created_ids:
                await _safe_enqueue_embed(
                    project_id,
                    created_ids,
                    session_factory=session_factory,
                    embedding_client=embedding_client,
                )
    except BaseException:
        # 拒绝旧待审批次与新批次提交必须原子；任一失败回滚本会话内未提交的拒绝动作。
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - 回滚失败不能掩盖原始异常
            logger.exception("Requirement 同步失败后回滚失败: project=%s", project_id)
        raise
    result["projection_node_id"] = str(existing.id) if existing is not None else None
    result["external_id"] = external_id
    if supersedes_skipped:
        result["supersedes_skipped_pending"] = True
    return result
