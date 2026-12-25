"""冲突策略与自动审批。

职责：
- auto_process_batch：三层冲突检测 → 无冲突自动通过 / 有冲突升级人工（admin Agent 设计）。
- submit_batch_with_mode：按提交方审核模式创建批次，宽松模式下同事务自动处理。

依赖说明：检测/提交/审批执行等协作函数通过本包的对外门面
mem_lake.approval.service 在调用时解析（函数内 `import reqradar.knowledge_svc.approval.service
as _svc`）。原因：门面 re-export 这些符号，运行时按门面命名空间解析可保持
patch 行为（tests 即 patch 门面），同时避免加载期 service ↔ policy 循环依赖。
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.approval.executor import _build_conflict_query_vectors, _to_uuid
from reqradar.knowledge_svc.approval.models import (
    ApprovalBatch,
    collect_created_node_ids,
    iter_created_node_items,
)
from reqradar.knowledge_svc.approval.repository import BatchStatusError
from reqradar.knowledge_svc.approval.snapshot import (
    batch_payload_hash,
    build_conflict_snapshot,
    reusable_conflict_snapshot,
    snapshot_to_auto_hint,
)
from reqradar.knowledge_svc.embedding.client import EmbeddingClient
from reqradar.knowledge_svc.knowledge.embed import build_embed_text
from reqradar.knowledge_svc.knowledge.graph_store import GraphStore
from reqradar.knowledge_svc.knowledge.repository import get_nodes_by_ids
from reqradar.knowledge_svc.observability.metrics import APPROVAL_BATCHES
from reqradar.knowledge_svc.search.vector import VectorSearcher

# 宽松自动通过仅允许的高可信来源；analysis 等推断性来源必须人工审批。
LAX_TRUSTED_ORIGINS: frozenset[str] = frozenset({"user", "import", "approved-pipeline", "mcp"})


def item_allows_auto_approval(
    item_type: str,
    action: str,
    payload: dict[str, Any] | None,
    *,
    entity_type: str | None = None,
) -> bool:
    """单条提交项是否允许自动通过：来源可信且治理等级不要求人工复核。"""
    payload_map = payload if isinstance(payload, dict) else {}
    if item_type == "edge" and action == "create":
        # 替代/废弃类敏感关系必须人工审批，避免 lax 模式绕过治理
        edge_type = str(entity_type or payload_map.get("edge_type") or "")
        return edge_type not in {"supersedes", "conflicts_with"}
    if item_type != "node" or action != "create":
        return True
    source = payload_map.get("source") or {}
    source_map = source if isinstance(source, dict) else {}
    origin = str(source_map.get("origin") or "")
    if origin not in LAX_TRUSTED_ORIGINS:
        return False
    node_type = str(entity_type or payload_map.get("entity_type") or "")
    if not node_type:
        return True
    from reqradar.knowledge_svc.application.governance import (
        compute_governance_profile,
        has_structured_evidence,
    )

    properties = (
        payload_map.get("properties") if isinstance(payload_map.get("properties"), dict) else {}
    )
    profile = compute_governance_profile(
        node_type=node_type,
        source=source_map,
        quality=payload_map.get("quality") if isinstance(payload_map.get("quality"), dict) else {},
        properties=properties,
    )
    # 重要/关键节点缺结构化证据必须人工审批（即使来源为 user/import/mcp）
    if profile["impact_level"] in {"important", "critical"} and not has_structured_evidence(
        source_map
    ):
        return False
    if profile["trust_level"] == "needs_review":
        return False
    return True


def items_allow_auto_approval(items: list[dict[str, Any]]) -> bool:
    """提交 items 是否全部满足自动通过来源策略。"""
    for raw in items:
        if not isinstance(raw, dict):
            return False
        if not item_allows_auto_approval(
            str(raw.get("item_type") or ""),
            str(raw.get("action") or ""),
            raw.get("payload") if isinstance(raw.get("payload"), dict) else {},
            entity_type=raw.get("entity_type"),
        ):
            return False
    return True


def batch_allows_auto_approval(batch: ApprovalBatch) -> bool:
    """已落库批次是否全部满足自动通过来源策略。"""
    return all(
        item_allows_auto_approval(
            item.item_type,
            item.action,
            item.payload if isinstance(item.payload, dict) else {},
            entity_type=item.entity_type,
        )
        for item in batch.items
    )


def _is_content_update(item: Any) -> bool:
    """update item 是否改变向量相关字段（纯 tags/归属变更不算）。"""
    if item.item_type != "node" or item.action != "update":
        return False
    payload = item.payload or {}
    return any(key in payload for key in ("title", "content", "properties", "properties_patch"))


def _prospective_update(payload: dict[str, Any], node: Any) -> tuple[str, str, dict[str, Any]]:
    """计算 update item 执行后的预期 title/content/properties（只读）。"""
    title = payload["title"] if payload.get("title") is not None else node.title
    content = payload["content"] if payload.get("content") is not None else node.content
    properties = dict(node.properties or {})
    if payload.get("properties") is not None:
        properties = dict(payload["properties"])
    elif payload.get("properties_patch"):
        properties.update(payload["properties_patch"])
    return title, content, properties


async def auto_process_batch(
    session: AsyncSession,
    *,
    batch_id: uuid.UUID,
    reviewed_by: str,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient,
    vector_searcher: VectorSearcher,
) -> dict[str, Any]:
    """自动处理审批批次：三层冲突检测 → 无冲突自动通过 / 有冲突升级人工。

    为 admin Agent 设计（PDD v1.x 自动审批能力）。流程：
    1. 查询批次详情，校验 status == pending_review
    2. 遍历 approval_items 中的 node+create 项，对每个节点调用 detect_conflicts
       （三层检测：硬门控→关键属性比对→内容语义相似度，与 review_approve 同一实现）
    3. 合并所有节点的冲突检测结果
    4. 若无冲突：调用 review_approve 完成原子写入，返回 decision="auto_approved"
    5. 若有冲突：不写入图谱，返回 decision="needs_human_review" + 冲突详情

    事务性：与 review_approve 一致，本层不 commit，由调用方控制事务边界。
    无冲突时 review_approve 的所有写操作（节点/边/审计日志/状态更新）在同一
    AsyncSession 内，任一步骤失败整体回滚。有冲突时不写图谱，仅持久化批次
    conflict_hint 快照并 flush（供回查与单 item 批次的后续复用）。

    参数：
        session: 异步数据库会话
        batch_id: 审批批次 ID
        reviewed_by: 审批者 Access Key ID（自动审批时仍记录）
        graph_store: 图存储实例（传入 review_approve）
        embedding_client: Embedding 客户端（传入 review_approve）
        vector_searcher: 向量检索器（用于 detect_conflicts + 传入 review_approve）

    返回：
        {
            "decision": "auto_approved" | "needs_human_review",
            "conflict_hint": {
                "has_conflict": bool,
                "checked_nodes": int,        # 检测的 node+create 项数
                "candidates_examined": int,  # 向量检索召回的候选总数
                "conflicting_nodes": list,   # has_conflict=True 时的冲突详情
                "suggestion": "review" | None,
            },
            "batch": ApprovalBatch,  # auto_approved 时为 approved 状态，needs_human_review 时为 pending_review
        }
    """
    from reqradar.knowledge_svc.approval import (
        service as _svc,  # 门面：运行时解析，避免加载期循环依赖
    )

    batch = await _svc.get_pending_batch(session, batch_id, verb="自动处理")
    if not batch_allows_auto_approval(batch):
        raise BatchStatusError(
            "批次包含分析来源（analysis）或非高可信来源候选，按知识审批策略必须人工审批，不能自动通过"
        )

    # 0. 复用已落库的 v2 冲突快照（单 item 且 payload_hash 一致时免重算）
    cached_snapshot = reusable_conflict_snapshot(batch)
    if cached_snapshot is not None and cached_snapshot.get("has_conflict") is True:
        return {
            "decision": "needs_human_review",
            "conflict_hint": snapshot_to_auto_hint(cached_snapshot),
            "batch": batch,
        }

    # 1. 遍历 node+create 项执行三层冲突检测
    # 批量化（_build_conflict_query_vectors）：所有查询文本一次性 embed，
    # 再逐条用预计算向量比对。
    create_items = iter_created_node_items(batch)
    conflict_query_vectors = await _build_conflict_query_vectors(embedding_client, create_items)

    candidates_total = 0
    checked_nodes = 0
    checked_updates = 0
    qv_index = 0
    node_results: list[dict[str, Any]] = []
    update_results: list[dict[str, Any]] = []
    item_seqs = {
        id(item): (item.seq if isinstance(getattr(item, "seq", None), int) else idx)
        for idx, item in enumerate(batch.items)
    }

    for item in batch.items:
        if item.item_type != "node" or item.action != "create":
            continue

        item_seq = item_seqs[id(item)]
        checked_nodes += 1
        payload = item.payload or {}

        _pid_raw = payload.get("project_id")
        project_id = _to_uuid(_pid_raw) if _pid_raw else None
        if project_id is None:
            raise ValueError("node+create payload 缺必填字段: project_id")

        conflict_result = await _svc.detect_conflicts(
            session,
            vector_searcher=vector_searcher,
            project_id=project_id,
            node_type=item.entity_type,
            title=payload["title"],
            content=payload["content"],
            properties=payload.get("properties", {}),
            tags=payload.get("tags", []),
            query_vector=conflict_query_vectors[qv_index],
        )
        qv_index += 1

        candidates_total += conflict_result.get("candidates_examined", 0)
        node_results.append(
            {
                "item_seq": item_seq,
                "node_id": None,
                "title": payload["title"],
                "conflict": conflict_result,
            }
        )

    # 2b. node+update 内容变更同样做冲突检测（纯 tags 更新不查；归属变更不查）。
    update_items = [item for item in batch.items if _is_content_update(item)]
    if update_items:
        node_ids = [
            nid
            for nid in (_to_uuid(item.payload.get("node_id")) for item in update_items)
            if nid is not None
        ]
        nodes = await get_nodes_by_ids(session, node_ids=node_ids, status="approved")
        node_map = {node.id: node for node in nodes}
        checkable: list[tuple[Any, Any, str, str, dict[str, Any]]] = []
        query_texts: list[str] = []
        for item in update_items:
            node_id = _to_uuid(item.payload.get("node_id"))
            node = node_map.get(node_id) if node_id is not None else None
            if node is None:
                continue
            title, content, properties = _prospective_update(item.payload, node)
            checkable.append((item, node, title, content, properties))
            query_texts.append(build_embed_text(node.type, title, content, properties))
        update_vectors = (
            await embedding_client.embed(query_texts, prompt_name="query") if query_texts else []
        )
        for idx, (_item, node, title, content, properties) in enumerate(checkable):
            checked_updates += 1
            conflict_result = await _svc.detect_conflicts(
                session,
                vector_searcher=vector_searcher,
                project_id=node.project_id,
                node_type=node.type,
                title=title,
                content=content,
                properties=properties,
                tags=list((_item.payload or {}).get("tags") or node.tags or []),
                exclude_node_id=node.id,
                query_vector=update_vectors[idx],
            )
            candidates_total += conflict_result.get("candidates_examined", 0)
            update_results.append(
                {
                    "item_seq": item_seqs[id(_item)],
                    "node_id": str(node.id),
                    "title": title,
                    "conflict": conflict_result,
                }
            )

    snapshot = build_conflict_snapshot(
        source="auto_process",
        checked_nodes=checked_nodes,
        checked_updates=checked_updates,
        candidates_examined=candidates_total,
        node_results=node_results,
        update_results=update_results,
        payload_hash=batch_payload_hash(batch),
        conflict_checked=True,
    )

    # 3. 无冲突 → 自动审批通过
    if not snapshot["has_conflict"]:
        approved_batch = await _svc.review_approve(
            session,
            batch_id=batch_id,
            reviewed_by=reviewed_by,
            graph_store=graph_store,
            embedding_client=embedding_client,
            vector_searcher=vector_searcher,
            review_comment="auto_approved: no conflict detected",
            # 复用本函数 step2 已批量 embed 的冲突查询向量，消除 review_approve
            # 内部重复 embed
            conflict_query_vectors=conflict_query_vectors,
            precomputed_checked_updates=checked_updates,
            conflict_snapshot=snapshot,
        )
        # 新建节点 id 取自审批后 batch.items 中 node+create 项的 target_id
        created_node_ids = collect_created_node_ids(approved_batch)
        return {
            "decision": "auto_approved",
            "conflict_hint": snapshot_to_auto_hint(snapshot),
            "batch": approved_batch,
            "created_node_ids": created_node_ids,
        }

    # 4. 有冲突 → 升级人工审查（不写入图谱），快照落库供回查/复用
    batch.conflict_hint = snapshot
    await session.flush()
    APPROVAL_BATCHES.labels(status="pending").inc()
    return {
        "decision": "needs_human_review",
        "conflict_hint": snapshot_to_auto_hint(snapshot),
        "batch": batch,
    }


async def submit_batch_with_mode(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    batch_type: str,
    submitted_by: str,
    submitter_role: str,
    items: list[dict[str, Any]],
    operation_id: str | None = None,
    submission_id: uuid.UUID | None = None,
    lax_mode: bool,
    graph_store: GraphStore | None = None,
    embedding_client: EmbeddingClient | None = None,
    vector_searcher: VectorSearcher | None = None,
) -> tuple[ApprovalBatch, str | None, dict[str, Any] | None]:
    """按提交方审核模式创建批次：宽松模式提交即自动处理（同一事务）。

    宽松模式（lax_mode=True 且全局 LAX_MODE_ENABLED=True）：
    1. 同一事务内先 submit_batch 建批（幂等 + submit 审计不变）
    2. 立即调用 auto_process_batch：无冲突 → approved 直接入库；有冲突 →
       needs_human_review 批次保持 pending
    返回 (batch, decision, conflict_hint)；decision 为
    "auto_approved"/"needs_human_review" 或 None（严格模式/全局熔断），
    conflict_hint 仅在宽松路径有值。

    全局开关在此单一判定：lax_mode 即便传 True，若 LAX_MODE_ENABLED=False 也强制走审批，
    防止绕过（与 config 注释一致）。

    graph_store/embedding_client/vector_searcher 仅宽松路径需要（为 auto_process_batch
    提供）；严格模式下传 None 即可。

    不 commit（提交与自动审批在同一事务，由调用方提交）。
    """
    from reqradar.knowledge_svc.approval import (
        service as _svc,  # 门面：运行时解析，避免加载期循环依赖
    )

    # ReqRadar 5.4：lax 自动通过只允许高可信来源（user/import/approved-pipeline/mcp）；
    # analysis 推断性候选即使 lax 开启也强制进入人工审批。
    lax_eligible = items_allow_auto_approval(items)
    lax = lax_mode and _svc.get_settings().LAX_MODE_ENABLED and lax_eligible
    settings = _svc.get_settings()
    allowlist = {str(p).strip() for p in (settings.LAX_PROJECT_ALLOWLIST or []) if str(p).strip()}
    if lax and allowlist and str(project_id) not in allowlist:
        lax = False

    batch = await _svc.submit_batch(
        session,
        project_id=project_id,
        batch_type=batch_type,
        submitted_by=submitted_by,
        submitter_role=submitter_role,
        items=items,
        operation_id=operation_id,
        submission_id=submission_id,
    )

    if not lax:
        return batch, None, None

    if graph_store is None or embedding_client is None or vector_searcher is None:
        raise RuntimeError("宽松模式需要 graph_store/embedding_client/vector_searcher 依赖")

    result = await _svc.auto_process_batch(
        session,
        batch_id=batch.id,
        reviewed_by=submitted_by,
        graph_store=graph_store,
        embedding_client=embedding_client,
        vector_searcher=vector_searcher,
    )
    return batch, result["decision"], result.get("conflict_hint")
