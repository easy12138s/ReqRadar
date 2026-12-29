"""知识候选提交 / 待审队列 / 审批应用服务。"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.cognition import normalize_source
from reqradar.knowledge_svc.application.governance import (
    build_initial_quality,
    initial_confidence_for_source,
)
from reqradar.knowledge_svc.application.principal import (
    DEFAULT_POLICY,
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.application.serializers import (
    approval_result_to_dict,
    batch_to_dict,
)
from reqradar.knowledge_svc.approval.conflict import detect_conflicts  # noqa: F401
from reqradar.knowledge_svc.approval.executor import review_approve, review_reject
from reqradar.knowledge_svc.approval.models import (
    build_created_nodes_payload,
    collect_created_node_ids,
    count_created_edges,
)
from reqradar.knowledge_svc.approval.pending import (
    enrich_pending_batches,
    summarize_pending_queue,
)
from reqradar.knowledge_svc.approval.policy import (
    auto_process_batch,
    submit_batch_with_mode,
)
from reqradar.knowledge_svc.approval.repository import (
    BatchNotFoundError,
    BatchStatusError,
    find_batch_by_operation_any_type,
    find_batch_by_operation_id,
    get_batch_detail,
    get_pending_batch,
    list_batches_by_submission,
    list_pending_batches,
)
from reqradar.knowledge_svc.approval.validation import PayloadValidationError
from reqradar.knowledge_svc.embedding.client import EmbeddingClient
from reqradar.knowledge_svc.errors import (
    ConflictError,
    NotFoundError,
    UserInputError,
)
from reqradar.knowledge_svc.indexing.background_tasks import start_embed_nodes_task
from reqradar.knowledge_svc.knowledge.graph_store import GraphStore
from reqradar.knowledge_svc.knowledge.registry import canonical_node_type
from reqradar.knowledge_svc.knowledge.repository import (
    NodeNotFoundError,
    VersionConflictError,
    get_nodes_by_ids,
)
from reqradar.knowledge_svc.knowledge.schema import (
    SchemaValidationError,
    validate_edge_endpoints,
)
from reqradar.knowledge_svc.search.vector import VectorSearcher

logger = logging.getLogger("reqradar.knowledge_svc.application.submit")


def _batch_affects_requirement_code_links(batch: Any) -> bool:
    for item in getattr(batch, "items", None) or []:
        if getattr(item, "item_type", "") == "edge":
            return True
        if getattr(item, "entity_type", "") in {"Requirement", "CodeSnippet"}:
            return True
    return False


async def _safe_notify_code_links_recompute(project_id: uuid.UUID, batch: Any) -> bool:
    """审批提交后尽力触发派生关联重算；失败不影响审批结果。"""
    api_url = os.environ.get("API_SERVICE_URL", "").strip().rstrip("/")
    if not api_url or not _batch_affects_requirement_code_links(batch):
        return False
    if os.environ.get("REQUIREMENT_CODE_LINKS_SYNC_ENABLED", "true").strip().lower() in {
        "0",
        "false",
        "no",
        "off",
    }:
        return False
    url = f"{api_url}/internal/v2/projects/{project_id}/requirement-code-links/recompute"
    headers = {"X-Internal-API-Key": os.environ.get("INTERNAL_API_KEY", "dev-internal-key")}
    for attempt in range(2):
        try:
            import httpx

            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(url, headers=headers)
            if resp.status_code < 400:
                return True
            logger.warning(
                "派生关联重算触发失败: project=%s status=%s attempt=%s",
                project_id,
                resp.status_code,
                attempt + 1,
            )
        except Exception as exc:  # noqa: BLE001 - 审批已提交，重算失败仅记录
            logger.warning(
                "派生关联重算出错: project=%s error=%s attempt=%s",
                project_id,
                type(exc).__name__,
                attempt + 1,
            )
        await asyncio.sleep(0.1)
    return False

_DEFAULT_ORIGIN_BY_CALLER = {
    "integration-service": "mcp",
    "cognitive-rt": "analysis",
    "api-service": "user",
    "auth-service": "user",
}


def _default_origin(principal: PrincipalContext, batch_type: str = "submit_knowledge") -> str:
    """服务端按调用方强制映射来源，禁止调用方通过 payload.source.origin 伪造来源。"""
    if batch_type == "sync_requirement":
        # Release/Requirement 投影同步来自可信内部服务，统一按导入来源治理。
        return "import"
    if batch_type == "profile_rebuild":
        # 扫描重建画像属于扫描来源，不得伪装为用户/导入来源绕过人工确认保护。
        return "scan"
    mapped = _DEFAULT_ORIGIN_BY_CALLER.get(principal.caller_service)
    if mapped:
        return mapped
    if principal.role == "service":
        return "import"
    return "user"


def _prepare_items(
    principal: PrincipalContext,
    project_id: uuid.UUID,
    items: list[dict[str, Any]],
    *,
    batch_type: str = "submit_knowledge",
) -> list[dict[str, Any]]:
    prepared: list[dict[str, Any]] = []
    forced_origin = _default_origin(principal, batch_type)
    for idx, raw in enumerate(items):
        if not isinstance(raw, dict):
            raise UserInputError(f"items[{idx}] 必须为对象")
        item = dict(raw)
        payload = dict(item.get("payload") or {})
        if not isinstance(payload, dict):
            raise UserInputError(f"items[{idx}].payload 必须为对象")
        item_type = item.get("item_type")
        action = item.get("action")
        if item_type == "node" and item.get("entity_type"):
            # 旧类型别名在校验/落库前统一规范化为 canonical 类型
            item["entity_type"] = canonical_node_type(str(item["entity_type"]))
        if item_type == "node" and action == "create":
            raw_ref = payload.get("ref")
            if isinstance(raw_ref, str):
                normalized_ref = raw_ref.strip()
                if normalized_ref:
                    payload["ref"] = normalized_ref
                else:
                    payload.pop("ref", None)
            payload["project_id"] = str(project_id)
            payload["created_by"] = principal.actor_id
            source = dict(payload.get("source") or {})
            source["origin"] = forced_origin
            source["project_id"] = str(project_id)
            source["created_by"] = principal.actor_id
            if principal.key_id:
                source.setdefault("agent_key_id", principal.key_id)
            if principal.request_id:
                source.setdefault("request_id", principal.request_id)
            source = normalize_source(source)
            payload["source"] = source
            # 初始置信度/质量规则：按来源确定性赋值（调用方显式值需在 0~1 内）
            if payload.get("confidence_score") is None:
                confidence, basis = initial_confidence_for_source(source)
                payload["confidence_score"] = confidence
            else:
                confidence = float(payload["confidence_score"])
                if not 0.0 <= confidence <= 1.0:
                    raise UserInputError(f"items[{idx}].payload.confidence_score 必须在 0~1")
                payload["confidence_score"] = confidence
                _, basis = initial_confidence_for_source(source)
            quality = dict(payload.get("quality") or {})
            initial_quality = build_initial_quality(source, confidence, basis)
            for key, value in initial_quality.items():
                quality.setdefault(key, value)
            payload["quality"] = quality
        elif item_type == "node" and action == "update":
            if "project_id" in payload:
                raise UserInputError(f"items[{idx}] 不允许通过 update 变更节点归属项目")
            if batch_type == "sync_requirement":
                source = dict(payload.get("source") or {})
                source["origin"] = forced_origin
                source["project_id"] = str(project_id)
                source["created_by"] = principal.actor_id
                payload["source"] = normalize_source(source)
            elif "source" in payload and payload.get("source") is not None:
                incoming_source = payload.get("source")
                if not isinstance(incoming_source, dict):
                    raise UserInputError(f"items[{idx}].payload.source 必须为对象")
                sanitized_source = dict(incoming_source)
                # update 不允许调用方伪造/覆盖可信来源元数据；既有 source 字段由合并逻辑保留。
                for trusted_key in (
                    "origin",
                    "project_id",
                    "created_by",
                    "agent_key_id",
                    "request_id",
                ):
                    sanitized_source.pop(trusted_key, None)
                if principal.key_id:
                    sanitized_source["agent_key_id"] = principal.key_id
                if principal.request_id:
                    sanitized_source["request_id"] = principal.request_id
                payload["source"] = normalize_source(sanitized_source)
            else:
                payload.pop("source", None)
        elif item_type == "edge" and action == "create":
            for ref_key in ("from_ref", "to_ref"):
                raw_ref = payload.get(ref_key)
                if isinstance(raw_ref, str):
                    payload[ref_key] = raw_ref.strip()
            props = dict(payload.get("properties") or {})
            props["project_id"] = str(project_id)
            props["created_by"] = principal.actor_id
            payload["properties"] = props
        item["payload"] = payload
        prepared.append(item)
    return prepared


async def _merge_update_sources(
    session: AsyncSession,
    project_id: uuid.UUID,
    prepared: list[dict[str, Any]],
    *,
    batch_type: str,
) -> None:
    """update 候选以目标节点现有 source 为基线合并，保留 evidence/code_refs/doc_refs。

    sync_requirement 是权威投影同步，采用整体替换语义，不继承旧 doc_ref/evidence，
    避免新版本缺少文档引用时仍残留旧引用导致误判 stale。
    """
    update_items = [
        item
        for item in prepared
        if item.get("item_type") == "node" and item.get("action") == "update"
    ]
    if not update_items:
        return
    if batch_type == "sync_requirement":
        for item in update_items:
            payload = item.get("payload")
            if isinstance(payload, dict):
                payload["_source_merged"] = True
        return
    update_ids = [
        nid
        for nid in (
            _parse_uuid((item.get("payload") or {}).get("node_id"))
            for item in prepared
            if item.get("item_type") == "node" and item.get("action") == "update"
        )
        if nid is not None
    ]
    if not update_ids:
        return
    nodes = await get_nodes_by_ids(
        session,
        node_ids=update_ids,
        status=None,
        include_deleted=False,
        project_id=project_id,
    )
    node_map = {node.id: node for node in nodes}
    for item in prepared:
        if item.get("item_type") != "node" or item.get("action") != "update":
            continue
        payload = item.get("payload")
        if not isinstance(payload, dict):
            continue
        nid = _parse_uuid(payload.get("node_id"))
        node = node_map.get(nid) if nid is not None else None
        if node is None:
            continue
        existing_source = dict(node.source or {})
        incoming_source = payload.get("source")
        if isinstance(incoming_source, dict):
            merged = dict(existing_source)
            for key, value in incoming_source.items():
                if value is not None:
                    merged[key] = value
            payload["source"] = merged
        else:
            payload.pop("source", None)
        payload["_source_merged"] = True


def _parse_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


async def _validate_project_refs(
    session: AsyncSession,
    project_id: uuid.UUID,
    items: list[dict[str, Any]],
) -> list[str]:
    """校验 update/edge 引用、项目归属与边端点类型（提交时提前拒绝非法候选）。

    edge+create 支持两类引用：
    - 已有节点 UUID（必须属于当前项目且未删除）
    - 同批次前序 node+create 的 payload.ref（临时引用）
    提交时即校验端点类型符合边注册表约束，避免非法候选进入待审队列后
    才在审批执行阶段失败。
    """
    ref_ids: set[uuid.UUID] = set()
    local_ref_types: dict[str, tuple[str, int]] = {}
    for idx, item in enumerate(items):
        payload = item.get("payload") or {}
        if not isinstance(payload, dict):
            continue
        if item.get("item_type") == "node" and item.get("action") == "update":
            nid = _parse_uuid(payload.get("node_id"))
            if nid is None:
                raise UserInputError("node+update 缺少合法 node_id")
            ref_ids.add(nid)
        elif item.get("item_type") == "node" and item.get("action") == "create":
            local_ref = payload.get("ref")
            if isinstance(local_ref, str) and local_ref.strip():
                ref_name = local_ref.strip()
                if ref_name in local_ref_types:
                    raise UserInputError(f"同批次 node+create 的 ref 不能重复: {ref_name}")
                local_ref_types[ref_name] = (
                    canonical_node_type(str(item.get("entity_type") or "")),
                    idx,
                )
        elif item.get("item_type") == "edge" and item.get("action") == "create":
            for key in ("from_ref", "to_ref"):
                nid = _parse_uuid(payload.get(key))
                if nid is not None:
                    ref_ids.add(nid)
    nodes = (
        await get_nodes_by_ids(
            session, node_ids=list(ref_ids), status=None, include_deleted=False
        )
        if ref_ids
        else []
    )
    node_map = {n.id: n for n in nodes}
    if len(node_map) != len(ref_ids):
        raise NotFoundError("引用的知识节点不存在或已删除", code="NODE_NOT_FOUND")
    for node in node_map.values():
        if node.project_id != project_id:
            raise NotFoundError("引用的知识节点不存在或已删除", code="NODE_NOT_FOUND")

    # 边端点类型提前校验（已有节点 + 同批次临时引用）
    for idx, item in enumerate(items):
        if item.get("item_type") != "edge" or item.get("action") != "create":
            continue
        payload = item.get("payload") or {}
        if not isinstance(payload, dict):
            continue
        endpoint_types: list[str] = []
        for key in ("from_ref", "to_ref"):
            raw_ref = payload.get(key)
            ref = str(raw_ref).strip() if raw_ref is not None else ""
            if not ref:
                raise UserInputError(f"items[{idx}] edge+create 缺少 {key}")
            nid = _parse_uuid(raw_ref)
            if nid is not None:
                endpoint_types.append(node_map[nid].type)
                continue
            local = local_ref_types.get(ref)
            if local is None:
                raise UserInputError(
                    f"items[{idx}] edge+create 引用了无法解析的临时引用: {ref}"
                    "（需为已有节点 UUID 或同批次前序 node+create 的 ref）"
                )
            endpoint_type, create_idx = local
            if create_idx >= idx:
                raise UserInputError(
                    f"items[{idx}] edge+create 引用的同批次节点必须排在边之前: {ref}"
                )
            endpoint_types.append(endpoint_type)
        try:
            validate_edge_endpoints(str(item.get("entity_type") or ""), *endpoint_types)
        except SchemaValidationError as exc:
            raise UserInputError(f"items[{idx}] 边端点校验失败: {exc}") from exc

    target_types: list[str] = []
    for item in items:
        if item.get("item_type") == "node" and item.get("action") == "update":
            nid = _parse_uuid((item.get("payload") or {}).get("node_id"))
            target_node = node_map.get(nid) if nid else None
            if target_node is not None:
                target_types.append(target_node.type)
    return target_types


async def _safe_enqueue_embed(
    project_id: uuid.UUID,
    node_ids: list[uuid.UUID],
    *,
    session_factory: Any | None,
    embedding_client: EmbeddingClient | None,
) -> None:
    if not node_ids or session_factory is None:
        return
    try:
        await start_embed_nodes_task(
            project_id,
            node_ids,
            actor="system:embed",
            session_factory=session_factory,
            embedding_client=embedding_client,
        )
    except Exception as exc:  # noqa: BLE001 - 入队失败不阻断已提交的审批/提交结果
        # 不在事务内抛错；记录 error 级别告警，缺失向量由启动/周期 reconcile 自动补建
        # （reindex_task 记录创建失败/进程中断场景），仍可通过 /reindex 手动重建。
        logger.error(
            "enqueue embed task failed (project=%s, nodes=%d): %s",
            project_id,
            len(node_ids),
            exc,
            exc_info=True,
        )


async def _effective_lax_mode(
    session: AsyncSession,
    prepared: list[dict[str, Any]],
    *,
    batch_type: str,
    principal_lax: bool,
) -> bool:
    """profile_rebuild 更新人工确认节点时强制人工审批，其余批次保持原行为。"""
    if not principal_lax or batch_type != "profile_rebuild":
        return principal_lax
    update_ids = [
        nid
        for nid in (
            _parse_uuid((it.get("payload") or {}).get("node_id"))
            for it in prepared
            if it.get("item_type") == "node" and it.get("action") == "update"
        )
        if nid is not None
    ]
    if not update_ids:
        return principal_lax
    target_nodes = await get_nodes_by_ids(
        session, node_ids=update_ids, status=None, include_deleted=False
    )
    if any(bool((node.quality or {}).get("human_verified")) for node in target_nodes):
        return False
    return principal_lax


async def submit_knowledge(
    session: AsyncSession,
    *,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    items: list[dict[str, Any]],
    operation_id: str,
    batch_type: str = "submit_knowledge",
    submission_id: uuid.UUID | None = None,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient,
    vector_searcher: VectorSearcher,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
    session_factory: Any | None = None,
    enqueue_embed: bool = True,
) -> dict[str, Any]:
    if not operation_id or not str(operation_id).strip():
        raise UserInputError("operation_id 必填（提交幂等键）")
    if not items:
        raise UserInputError("items 不能为空")

    create_types = [
        canonical_node_type(str(it.get("entity_type")))
        for it in items
        if isinstance(it, dict) and it.get("item_type") == "node" and it.get("action") == "create"
    ]
    policy.require_submit(principal, project_id, batch_type, create_types)

    # 幂等查询先于本次新增的强校验：历史批次即使在新校验规则下不再合法，
    # 同一 operation_id 重放也应返回已有批次而不是 400/404。
    existing_batch = await find_batch_by_operation_id(
        session,
        project_id=project_id,
        submitted_by=principal.actor_id,
        batch_type=batch_type,
        operation_id=str(operation_id),
    )
    if existing_batch is not None:
        from reqradar.knowledge_svc.approval.snapshot import (
            SNAPSHOT_SCHEMA,
            snapshot_to_auto_hint,
        )

        replay_decision = (
            "auto_approved"
            if existing_batch.status == "approved"
            and existing_batch.reviewed_by == existing_batch.submitted_by
            else None
        )
        replay_hint = existing_batch.conflict_hint
        if isinstance(replay_hint, dict) and replay_hint.get("schema") == SNAPSHOT_SCHEMA:
            replay_hint = snapshot_to_auto_hint(replay_hint)
            if existing_batch.status == "pending_review":
                replay_decision = "needs_human_review"
        return approval_result_to_dict(
            existing_batch,
            decision=replay_decision,
            conflict_hint=replay_hint,
        )

    prepared = _prepare_items(principal, project_id, items, batch_type=batch_type)
    await _merge_update_sources(session, project_id, prepared, batch_type=batch_type)
    update_types = await _validate_project_refs(session, project_id, prepared)
    if update_types:
        policy.require_submit(principal, project_id, batch_type, update_types)

    effective_lax = await _effective_lax_mode(
        session, prepared, batch_type=batch_type, principal_lax=principal.lax_mode
    )
    effective_submission_id = submission_id or uuid.uuid4()

    try:
        batch, decision, conflict_hint = await submit_batch_with_mode(
            session,
            project_id=project_id,
            batch_type=batch_type,
            submitted_by=principal.actor_id,
            submitter_role=principal.role[:16],
            items=prepared,
            operation_id=str(operation_id),
            submission_id=effective_submission_id,
            lax_mode=effective_lax,
            graph_store=graph_store,
            embedding_client=embedding_client,
            vector_searcher=vector_searcher,
        )
        created_ids = collect_created_node_ids(batch) if decision == "auto_approved" else []
        await session.commit()
    except PayloadValidationError as exc:
        await session.rollback()
        raise UserInputError(str(exc)) from exc
    except SchemaValidationError as exc:
        await session.rollback()
        raise UserInputError(str(exc)) from exc
    except BatchStatusError as exc:
        await session.rollback()
        raise ConflictError(str(exc)) from exc

    if enqueue_embed and created_ids:
        await _safe_enqueue_embed(
            project_id,
            created_ids,
            session_factory=session_factory,
            embedding_client=embedding_client,
        )
    return approval_result_to_dict(batch, decision=decision, conflict_hint=conflict_hint)


def _as_tag_list(value: Any) -> list[str] | None:
    if not isinstance(value, list):
        return None
    return [str(item) for item in value]


def _build_item_diff(
    item: Any,
    target_nodes: dict[uuid.UUID, Any],
    *,
    historical: bool = False,
) -> dict[str, Any]:
    """为审批 item 生成逐项变更对比（update 显示前后值；create/edge 标注类型）。

    historical=True 表示批次已处理，目标节点为当前状态，不再与审批时基线做
    实时差异对比，仅标注历史批次避免误导。
    """
    payload = item.payload if isinstance(item.payload, dict) else {}
    if item.item_type == "node" and item.action == "update":
        nid = _parse_uuid(payload.get("node_id"))
        target = target_nodes.get(nid) if nid is not None else None
        if historical:
            return {
                "kind": "update",
                "historical": True,
                "target_missing": target is None,
                "target_version": target.version if target is not None else None,
                "changes": [],
            }
        if target is None:
            return {"kind": "update", "target_missing": True, "changes": []}
        changes: list[dict[str, Any]] = []
        if payload.get("title") is not None and payload.get("title") != target.title:
            changes.append(
                {
                    "field": "title",
                    "label": "标题",
                    "before": target.title,
                    "after": payload.get("title"),
                }
            )
        if payload.get("content") is not None and payload.get("content") != target.content:
            changes.append(
                {
                    "field": "content",
                    "label": "正文",
                    "before": target.content,
                    "after": payload.get("content"),
                }
            )
        before_props = dict(target.properties or {})
        after_props: dict[str, Any] | None = None
        if isinstance(payload.get("properties"), dict):
            after_props = dict(payload.get("properties") or {})
        elif isinstance(payload.get("properties_patch"), dict):
            after_props = {**before_props, **dict(payload.get("properties_patch") or {})}
        if after_props is not None and after_props != before_props:
            changes.append(
                {
                    "field": "properties",
                    "label": "属性",
                    "before": before_props,
                    "after": after_props,
                }
            )
        before_source = dict(target.source or {})
        after_source = payload.get("source")
        if isinstance(after_source, dict) and after_source != before_source:
            changes.append(
                {
                    "field": "source",
                    "label": "来源",
                    "before": before_source,
                    "after": after_source,
                }
            )
        before_tags = list(target.tags or [])
        after_tags: list[str] | None = None
        if "tags" in payload and payload.get("tags") is not None:
            after_tags = _as_tag_list(payload.get("tags"))
        elif payload.get("tags_add") is not None or payload.get("tags_remove") is not None:
            after_tags = list(before_tags)
            for tag in _as_tag_list(payload.get("tags_add")) or []:
                if tag not in after_tags:
                    after_tags.append(tag)
            remove_tags = set(_as_tag_list(payload.get("tags_remove")) or [])
            if remove_tags:
                after_tags = [tag for tag in after_tags if tag not in remove_tags]
        if after_tags is not None and after_tags != before_tags:
            changes.append(
                {"field": "tags", "label": "标签", "before": before_tags, "after": after_tags}
            )
        return {
            "kind": "update",
            "target_version": target.version,
            "changes": changes,
        }
    if item.item_type == "node" and item.action == "create":
        return {"kind": "create", "changes": []}
    if item.item_type == "edge" and item.action == "create":
        return {"kind": "edge", "edge_type": item.entity_type, "changes": []}
    return {"kind": item.action, "changes": []}


async def _build_batch_detail(session: AsyncSession, batch: Any) -> dict[str, Any]:
    """组装批次详情：items payload/diff、目标节点快照与已创建节点回执。"""
    target_ids: list[uuid.UUID] = []
    for item in batch.items:
        if item.item_type == "node" and item.action == "update":
            nid = _parse_uuid((item.payload or {}).get("node_id"))
            if nid is not None:
                target_ids.append(nid)
    targets: dict[str, Any] = {}
    target_nodes: dict[uuid.UUID, Any] = {}
    if target_ids:
        nodes = await get_nodes_by_ids(
            session,
            node_ids=target_ids,
            status=None,
            include_deleted=True,
            project_id=batch.project_id,
        )
        target_nodes = {n.id: n for n in nodes}
        targets = {
            str(n.id): {
                "node_id": str(n.id),
                "type": n.type,
                "title": n.title,
                "content": n.content,
                "properties": dict(n.properties or {}),
                "tags": list(n.tags or []),
                "source": dict(n.source or {}),
                "status": n.status,
                "freshness": n.freshness,
                "version": n.version,
            }
            for n in nodes
        }
    approved = batch.status == "approved"
    data = batch_to_dict(
        batch,
        include_items=True,
        extra={
            "targets": targets,
            "created": build_created_nodes_payload(batch) if approved else [],
            "edges_created": count_created_edges(batch) if approved else 0,
        },
    )
    historical = batch.status != "pending_review"
    for idx, item in enumerate(batch.items or []):
        if idx < len(data.get("items", [])):
            data["items"][idx]["diff"] = _build_item_diff(
                item, target_nodes, historical=historical
            )
    return data


async def get_batch(
    session: AsyncSession,
    principal: PrincipalContext,
    batch_id: uuid.UUID,
    *,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    try:
        batch = await get_batch_detail(session, batch_id)
    except BatchNotFoundError as exc:
        raise NotFoundError("审批批次不存在", code="BATCH_NOT_FOUND") from exc
    policy.require_project_view(principal, batch.project_id)
    return await _build_batch_detail(session, batch)


async def get_batch_by_operation(
    session: AsyncSession,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    operation_id: str,
    *,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """按 operation_id 定位批次详情（仅限项目可见范围内）。"""
    policy.require_project_view(principal, project_id)
    if not operation_id or not str(operation_id).strip():
        raise UserInputError("operation_id 不能为空")
    batch = await find_batch_by_operation_any_type(
        session,
        project_id=project_id,
        operation_id=str(operation_id),
        submitted_by=principal.actor_id,
    )
    if batch is None:
        batch = await find_batch_by_operation_any_type(
            session,
            project_id=project_id,
            operation_id=str(operation_id),
        )
    if batch is None:
        raise NotFoundError("审批批次不存在", code="BATCH_NOT_FOUND")
    return await _build_batch_detail(session, batch)


async def list_pending(
    session: AsyncSession,
    principal: PrincipalContext,
    *,
    project_id: uuid.UUID | None = None,
    submission_id: uuid.UUID | None = None,
    batch_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    if project_id is not None:
        policy.require_project_view(principal, project_id)
    elif not (principal.role == "admin" and principal.project_scope is None):
        policy.require_any_project(principal)

    all_pending = await list_pending_batches(
        session,
        project_id=project_id,
        submission_id=submission_id,
        batch_type=batch_type,
        limit=None,
        offset=0,
        with_items=True,
    )
    accessible = [b for b in all_pending if policy.can_view(principal, b.project_id)]
    enrichment = await enrich_pending_batches(session, accessible, all_pending=accessible)
    summary = summarize_pending_queue(accessible, enrichment)
    page = accessible[offset : offset + limit]
    batches: list[dict[str, Any]] = []
    for batch in page:
        extra = enrichment.get(batch.id, {})
        batches.append(batch_to_dict(batch, include_items=False, extra=extra))
    return {
        "batches": batches,
        "total": len(accessible),
        "returned": len(batches),
        "has_more": len(accessible) > offset + limit,
        "limit": limit,
        "offset": offset,
        "summary": summary,
    }


async def approve_batch(
    session: AsyncSession,
    *,
    principal: PrincipalContext,
    batch_id: uuid.UUID,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient,
    vector_searcher: VectorSearcher,
    review_comment: str | None = None,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
    session_factory: Any | None = None,
    enqueue_embed: bool = True,
) -> dict[str, Any]:
    try:
        batch = await get_pending_batch(session, batch_id, verb="审批通过")
        policy.require_review(principal, batch.project_id)
        batch = await review_approve(
            session,
            batch_id=batch_id,
            reviewed_by=principal.actor_id,
            graph_store=graph_store,
            embedding_client=embedding_client,
            vector_searcher=vector_searcher,
            review_comment=review_comment,
        )
        created_ids = collect_created_node_ids(batch)
        await session.commit()
    except BatchNotFoundError as exc:
        await session.rollback()
        raise NotFoundError("审批批次不存在", code="BATCH_NOT_FOUND") from exc
    except BatchStatusError as exc:
        await session.rollback()
        raise ConflictError(str(exc)) from exc
    except PayloadValidationError as exc:
        await session.rollback()
        raise UserInputError(str(exc)) from exc
    except SchemaValidationError as exc:
        await session.rollback()
        raise UserInputError(str(exc)) from exc
    except NodeNotFoundError as exc:
        await session.rollback()
        raise NotFoundError(str(exc), code="NODE_NOT_FOUND") from exc
    except VersionConflictError as exc:
        await session.rollback()
        raise ConflictError(str(exc)) from exc

    if enqueue_embed and created_ids:
        await _safe_enqueue_embed(
            batch.project_id,
            created_ids,
            session_factory=session_factory,
            embedding_client=embedding_client,
        )
    await _safe_notify_code_links_recompute(batch.project_id, batch)
    return approval_result_to_dict(batch, conflict_hint=batch.conflict_hint)


async def reject_batch(
    session: AsyncSession,
    *,
    principal: PrincipalContext,
    batch_id: uuid.UUID,
    review_comment: str,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    if not review_comment or not review_comment.strip():
        raise UserInputError("review_comment 不能为空")
    try:
        batch = await get_pending_batch(session, batch_id, verb="审批退回")
        policy.require_review(principal, batch.project_id)
        batch = await review_reject(
            session,
            batch_id=batch_id,
            reviewed_by=principal.actor_id,
            review_comment=review_comment,
        )
        await session.commit()
    except BatchNotFoundError as exc:
        await session.rollback()
        raise NotFoundError("审批批次不存在", code="BATCH_NOT_FOUND") from exc
    except BatchStatusError as exc:
        await session.rollback()
        raise ConflictError(str(exc)) from exc
    return approval_result_to_dict(batch, conflict_hint=None)


async def auto_process_batch_service(
    session: AsyncSession,
    *,
    principal: PrincipalContext,
    batch_id: uuid.UUID,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient,
    vector_searcher: VectorSearcher,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
    session_factory: Any | None = None,
    enqueue_embed: bool = True,
) -> dict[str, Any]:
    try:
        batch = await get_pending_batch(session, batch_id, verb="自动处理")
        policy.require_review(principal, batch.project_id)
        result = await auto_process_batch(
            session,
            batch_id=batch_id,
            reviewed_by=principal.actor_id,
            graph_store=graph_store,
            embedding_client=embedding_client,
            vector_searcher=vector_searcher,
        )
        approved_batch = result["batch"]
        created_ids = result.get("created_node_ids") or []
        await session.commit()
    except BatchNotFoundError as exc:
        await session.rollback()
        raise NotFoundError("审批批次不存在", code="BATCH_NOT_FOUND") from exc
    except BatchStatusError as exc:
        await session.rollback()
        raise ConflictError(str(exc)) from exc

    if enqueue_embed and created_ids:
        await _safe_enqueue_embed(
            approved_batch.project_id,
            created_ids,
            session_factory=session_factory,
            embedding_client=embedding_client,
        )
    await _safe_notify_code_links_recompute(approved_batch.project_id, approved_batch)
    return approval_result_to_dict(
        approved_batch,
        decision=result["decision"],
        conflict_hint=result.get("conflict_hint"),
    )


async def list_submission_batches(
    session: AsyncSession,
    principal: PrincipalContext,
    submission_id: uuid.UUID,
    *,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    batches = await list_batches_by_submission(session, submission_id=submission_id)
    accessible = [b for b in batches if policy.can_view(principal, b.project_id)]
    return {
        "submission_id": str(submission_id),
        "batches": [batch_to_dict(b, include_items=False) for b in accessible],
        "total": len(accessible),
    }


async def review_submission(
    session: AsyncSession,
    *,
    principal: PrincipalContext,
    submission_id: uuid.UUID | None,
    action: str,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient,
    vector_searcher: VectorSearcher,
    review_comment: str | None = None,
    batch_ids: list[uuid.UUID] | None = None,
    limit: int = 200,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
    session_factory: Any | None = None,
    enqueue_embed: bool = True,
) -> dict[str, Any]:
    if action not in {"auto", "approve", "reject"}:
        raise UserInputError(f"非法 action: {action}，合法值: auto/approve/reject")
    if action == "reject" and (not review_comment or not review_comment.strip()):
        raise UserInputError("action=reject 时 review_comment 不能为空")
    if submission_id is None and not batch_ids:
        raise UserInputError("submission_id 与 batch_ids 至少提供一个")
    limit = max(1, min(int(limit), 200))

    pending = await list_pending_batches(
        session,
        submission_id=submission_id,
        batch_ids=batch_ids,
        order_asc=True,
        limit=limit,
        with_items=False,
    )
    targets = [(b.id, b.project_id) for b in pending]
    results: list[dict[str, Any]] = []
    created_by_project: dict[uuid.UUID, list[uuid.UUID]] = {}
    approved_batches: list[tuple[uuid.UUID, Any]] = []

    for batch_id, project_id in targets:
        try:
            policy.require_review(principal, project_id)
            if action == "auto":
                res = await auto_process_batch(
                    session,
                    batch_id=batch_id,
                    reviewed_by=principal.actor_id,
                    graph_store=graph_store,
                    embedding_client=embedding_client,
                    vector_searcher=vector_searcher,
                )
                batch = res["batch"]
                await session.commit()
                if res["decision"] == "auto_approved":
                    created_by_project.setdefault(project_id, []).extend(
                        res.get("created_node_ids") or []
                    )
                    approved_batches.append((project_id, batch))
                results.append(
                    approval_result_to_dict(
                        batch,
                        decision=res["decision"],
                        conflict_hint=res.get("conflict_hint"),
                    )
                )
            elif action == "approve":
                batch = await review_approve(
                    session,
                    batch_id=batch_id,
                    reviewed_by=principal.actor_id,
                    graph_store=graph_store,
                    embedding_client=embedding_client,
                    vector_searcher=vector_searcher,
                    review_comment=review_comment,
                )
                await session.commit()
                created_by_project.setdefault(project_id, []).extend(
                    collect_created_node_ids(batch)
                )
                approved_batches.append((project_id, batch))
                results.append(approval_result_to_dict(batch, conflict_hint=batch.conflict_hint))
            else:
                batch = await review_reject(
                    session,
                    batch_id=batch_id,
                    reviewed_by=principal.actor_id,
                    review_comment=review_comment or "",
                )
                await session.commit()
                results.append(approval_result_to_dict(batch, conflict_hint=None))
        except Exception as exc:  # noqa: BLE001 - 单批失败不阻断其余批次
            await session.rollback()
            error_message = getattr(exc, "message", None)
            if not error_message and isinstance(
                exc,
                (
                    BatchStatusError,
                    PayloadValidationError,
                    NodeNotFoundError,
                    VersionConflictError,
                    SchemaValidationError,
                ),
            ):
                error_message = str(exc)
            results.append(
                {
                    "batch_id": str(batch_id),
                    "project_id": str(project_id),
                    "status": "error",
                    "error": error_message or "处理失败",
                }
            )

    if enqueue_embed:
        for project_id, node_ids in created_by_project.items():
            if node_ids:
                await _safe_enqueue_embed(
                    project_id,
                    node_ids,
                    session_factory=session_factory,
                    embedding_client=embedding_client,
                )
    notified_projects: set[uuid.UUID] = set()
    for project_id, batch in approved_batches:
        if project_id in notified_projects:
            continue
        notified_projects.add(project_id)
        await _safe_notify_code_links_recompute(project_id, batch)
    return {
        "submission_id": str(submission_id) if submission_id else None,
        "action": action,
        "processed": len(results),
        "items": results,
    }
