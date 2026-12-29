"""审批执行写入。

职责：审批通过（review_approve）与拒绝（review_reject）的状态机推进，及
node/edge 的执行写入（_execute_node_create / _execute_node_update /
_execute_edge_create）、临时引用解析（_resolve_ref）、冲突提示批量向量化
（_build_conflict_query_vectors）与合并（_merge_conflict_hints）、uuid 工具
（_to_uuid）。

事务性：本层不 commit，由调用方（gateway 工具或 policy.auto_process_batch）
控制事务边界。review_approve 内的所有写操作（create_node / add_edge /
audit_log / 状态更新 / target_id 回填）在同一 AsyncSession 内，任一步骤失败
整体回滚（PDD 3.4 硬约束）。
"""

import copy
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.approval.conflict import detect_conflicts
from reqradar.knowledge_svc.approval.models import (
    ApprovalBatch,
    ApprovalItem,
    iter_created_node_items,
)
from reqradar.knowledge_svc.approval.repository import (
    STATUS_APPROVED,
    STATUS_REJECTED,
    get_pending_batch,
)
from reqradar.knowledge_svc.approval.snapshot import (
    SNAPSHOT_SCHEMA,
    batch_payload_hash,
    build_conflict_snapshot,
    reusable_conflict_snapshot,
    snapshot_is_complete,
)
from reqradar.knowledge_svc.approval.validation import PayloadValidationError
from reqradar.knowledge_svc.audit.service import write_audit_log
from reqradar.knowledge_svc.embedding.client import EmbeddingClient
from reqradar.knowledge_svc.knowledge.embed import build_embed_text
from reqradar.knowledge_svc.knowledge.graph_store import GraphStore
from reqradar.knowledge_svc.knowledge.repository import (
    add_edge,
    create_node,
    get_node,
    get_nodes_by_ids,
    regenerate_node_vectors_batch,
    update_node,
)
from reqradar.knowledge_svc.knowledge.revisions import record_revision
from reqradar.knowledge_svc.observability.metrics import APPROVAL_BATCHES
from reqradar.knowledge_svc.search.vector import VectorSearcher

logger = logging.getLogger(__name__)


async def _build_conflict_query_vectors(
    embedding_client: EmbeddingClient,
    create_items: list[ApprovalItem],
) -> list[list[float]]:
    """批量构造冲突检测查询向量（review_approve / auto_process_batch 共用）。

    所有 node+create 项的查询文本一次性 embed（prompt_name="query"，与
    VectorSearcher.search 语义一致），避免每项各 embed 一次。查询文本用
    build_embed_text，与 conflict.detect_conflicts 内部构造一致。
    返回顺序与 create_items 一致；create_items 为空时返回 []。
    """
    if not create_items:
        return []
    return await embedding_client.embed(
        [
            build_embed_text(
                it.entity_type,
                it.payload["title"],
                it.payload["content"],
                it.payload.get("properties", {}),
            )
            for it in create_items
        ],
        prompt_name="query",
    )


def is_content_update(item: Any) -> bool:
    """update item 是否改变向量相关字段（纯 tags/归属变更不算）。"""
    if item.item_type != "node" or item.action != "update":
        return False
    payload = item.payload or {}
    return any(key in payload for key in ("title", "content", "properties", "properties_patch"))


def prospective_update(payload: dict[str, Any], node: Any) -> tuple[str, str, dict[str, Any]]:
    """计算 update item 执行后的预期 title/content/properties（只读）。"""
    title = payload["title"] if payload.get("title") is not None else node.title
    content = payload["content"] if payload.get("content") is not None else node.content
    properties = dict(node.properties or {})
    if payload.get("properties") is not None:
        properties = dict(payload["properties"])
    elif payload.get("properties_patch"):
        properties.update(payload["properties_patch"])
    return title, content, properties


async def detect_update_conflicts(
    session: AsyncSession,
    *,
    batch: ApprovalBatch,
    embedding_client: EmbeddingClient,
    vector_searcher: VectorSearcher,
    existing_nodes: list[Any] | None = None,
) -> tuple[list[dict[str, Any]], int, int]:
    """对批次中的内容型 update 做冲突检测（人工审批与自动审批共用）。"""
    update_items = [item for item in batch.items if is_content_update(item)]
    if not update_items:
        return [], 0, 0
    if existing_nodes is None:
        node_ids = [
            nid
            for nid in (_to_uuid((item.payload or {}).get("node_id")) for item in update_items)
            if nid is not None
        ]
        existing_nodes = list(
            await get_nodes_by_ids(session, node_ids=node_ids, status="approved")
        )
    node_map = {node.id: node for node in existing_nodes}
    checkable: list[tuple[Any, Any, str, str, dict[str, Any]]] = []
    query_texts: list[str] = []
    for item in update_items:
        node_id = _to_uuid((item.payload or {}).get("node_id"))
        node = node_map.get(node_id) if node_id is not None else None
        if node is None:
            continue
        title, content, properties = prospective_update(item.payload or {}, node)
        checkable.append((item, node, title, content, properties))
        query_texts.append(build_embed_text(node.type, title, content, properties))
    if not checkable:
        return [], 0, 0
    vectors = (
        await embedding_client.embed(query_texts, prompt_name="query") if query_texts else []
    )
    item_seqs = {
        id(item): (item.seq if isinstance(getattr(item, "seq", None), int) else idx)
        for idx, item in enumerate(batch.items)
    }
    results: list[dict[str, Any]] = []
    candidates_total = 0
    for idx, (item, node, title, content, properties) in enumerate(checkable):
        conflict_result = await detect_conflicts(
            session,
            vector_searcher=vector_searcher,
            project_id=node.project_id,
            node_type=node.type,
            title=title,
            content=content,
            properties=properties,
            tags=list((item.payload or {}).get("tags") or node.tags or []),
            exclude_node_id=node.id,
            query_vector=vectors[idx],
        )
        candidates_total += int(conflict_result.get("candidates_examined", 0))
        results.append(
            {
                "item_seq": item_seqs[id(item)],
                "node_id": str(node.id),
                "title": title,
                "conflict": conflict_result,
            }
        )
    return results, len(results), candidates_total


async def review_approve(
    session: AsyncSession,
    *,
    batch_id: uuid.UUID,
    reviewed_by: str,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient,
    vector_searcher: VectorSearcher,
    review_comment: str | None = None,
    conflict_query_vectors: list[list[float]] | None = None,
    precomputed_checked_updates: int | None = None,
    conflict_snapshot: dict[str, Any] | None = None,
) -> ApprovalBatch:
    """审批通过：原子写入 knowledge_node 表与 AGE 图，生成 conflict_hint。

    流程：
    1. 查询批次（含 items），校验 status == pending_review（否则抛 BatchStatusError）
    2. 遍历 approval_items，按 (item_type, action) 分发：
       - node + create：调用 create_node(status="approved", generate_vector=True)
         冲突检测：detect_conflicts(...)（统一三层实现，写入后检测并排除自身），
         累加 conflict_hint；回填 approval_item.target_id = node.id
       - node + update：调用 update_node
       - edge + create：解析 from_ref/to_ref 并校验端点存在，调用 add_edge
    3. 合并所有 node 的 conflict_hint，写入 approval_batch.conflict_hint
    4. 更新 approval_batch.status = approved, reviewed_by, reviewed_at, review_comment
    5. 写审计日志

    事务性：所有写操作在同一 AsyncSession 内，任一步骤失败整体回滚。
    不 commit。

    conflict_query_vectors：调用方（auto_process_batch）已预计算的冲突查询向量
    （与内部构造顺序一致），非 None 时跳过内部重新 embed，消除重复计算。
    """
    batch = await get_pending_batch(session, batch_id, verb="审批通过")

    # 0. 冲突快照复用判定：传入快照或已落库快照，需 v2/v1 形状、payload_hash 一致且单 item
    current_hash = batch_payload_hash(batch)
    reuse_snapshot: dict[str, Any] | None = None
    if (
        conflict_snapshot is not None
        and conflict_snapshot.get("schema") == SNAPSHOT_SCHEMA
        and snapshot_is_complete(conflict_snapshot)
        and conflict_snapshot.get("payload_hash") == current_hash
        and len(batch.items) == 1
    ):
        reuse_snapshot = conflict_snapshot
    if reuse_snapshot is None:
        reuse_snapshot = reusable_conflict_snapshot(batch)

    # 0. 写入前预检 update 目标：任一节点缺失/已删除则整批拒绝（避免 50 项里
    # 最后一项失败导致全部回滚，且回执能指明具体 node_id）。
    update_ids = [
        nid
        for nid in (
            _to_uuid(item.payload.get("node_id"))
            for item in batch.items
            if item.item_type == "node" and item.action == "update"
        )
        if nid is not None
    ]
    existing_nodes: list[Any] = []
    if update_ids:
        existing_nodes = list(
            await get_nodes_by_ids(
                session, node_ids=update_ids, status=None, include_deleted=False
            )
        )
        existing_ids = {node.id for node in existing_nodes}
        missing = [str(nid) for nid in update_ids if nid not in existing_ids]
        if missing:
            raise PayloadValidationError(f"审批目标节点不存在或已删除: {missing}")

    update_results: list[dict[str, Any]] = []
    checked_updates = 0
    update_candidates = 0
    if reuse_snapshot is None:
        update_results, checked_updates, update_candidates = await detect_update_conflicts(
            session,
            batch=batch,
            embedding_client=embedding_client,
            vector_searcher=vector_searcher,
            existing_nodes=existing_nodes,
        )

    # 1. 遍历 items 执行写入
    dirty_nodes: list[Any] = []
    node_results: list[dict[str, Any]] = []
    created_by_seq: dict[int, str] = {}
    item_seqs = {
        id(item): (item.seq if isinstance(getattr(item, "seq", None), int) else idx)
        for idx, item in enumerate(batch.items)
    }

    # 冲突检测批量向量化：所有新建节点的查询文本一次性 embed（prompt_name="query"，
    # 与 VectorSearcher.search 语义一致），避免每节点各 embed 一次（2N → 2）。
    # 查询文本用 build_embed_text，与 conflict.detect_conflicts 内部构造一致。
    # auto_process_batch 已预计算时复用，此处跳过内部重新 embed。
    create_items = iter_created_node_items(batch)
    if reuse_snapshot is None and conflict_query_vectors is None:
        # 复用 _build_conflict_query_vectors（与 auto_process_batch 同一实现）。
        conflict_query_vectors = await _build_conflict_query_vectors(embedding_client, create_items)

    qv_index = 0
    for item in batch.items:
        if item.item_type == "node" and item.action == "create":
            node = await _execute_node_create(
                session,
                graph_store=graph_store,
                embedding_client=embedding_client,
                item=item,
            )
            item.target_id = node.id
            item_seq = item_seqs[id(item)]
            created_by_seq[item_seq] = str(node.id)

            if reuse_snapshot is None:
                # 冲突检测（节点已写入，排除自身；可捕获同批次内先写入的重复节点）。
                # 使用预计算查询向量（conflict_query_vectors[qv_index]），跳过内部 embed。
                # node+create 不设 project_id 时在执行前即被校验拦截。
                assert conflict_query_vectors is not None
                conflict_hint = await detect_conflicts(
                    session,
                    vector_searcher=vector_searcher,
                    project_id=node.project_id,
                    node_type=node.type,
                    title=node.title,
                    content=node.content,
                    properties=node.properties or {},
                    tags=node.tags or [],
                    exclude_node_id=node.id,
                    query_vector=conflict_query_vectors[qv_index],
                )
                qv_index += 1
                node_results.append(
                    {
                        "item_seq": item_seq,
                        "node_id": str(node.id),
                        "title": node.title,
                        "conflict": conflict_hint,
                    }
                )

        elif item.item_type == "node" and item.action == "update":
            node, vector_dirty = await _execute_node_update(
                session,
                graph_store=graph_store,
                embedding_client=embedding_client,
                item=item,
                actor=reviewed_by,
            )
            item.target_id = node.id
            if vector_dirty:
                dirty_nodes.append(node)

        elif item.item_type == "edge" and item.action == "create":
            await _execute_edge_create(
                session,
                graph_store=graph_store,
                item=item,
                actor=reviewed_by,
                batch=batch,
            )
            # 边无 target_id，留空

    # 2. 新建节点向量化延迟到后台异步执行（node_embedding 暂缺，缺向量节点
    # 检索时自动排除）：由调用方经 start_embed_nodes_task 入队，复用 reindex
    # worker 补向量，避免大批次审批阻塞 MCP 调用超时。
    # update 则为「一次 embed 覆盖整批」：语义是覆盖已有向量，必须在事务内完成。
    if dirty_nodes:
        await regenerate_node_vectors_batch(
            session, nodes=dirty_nodes, embedding_client=embedding_client
        )

    # 3. 构建/回填冲突快照（v2，含旧 approve 形状兼容键）
    if reuse_snapshot is not None:
        snapshot = copy.deepcopy(reuse_snapshot)
        for result in snapshot.get("node_results", []):
            created_id = created_by_seq.get(result.get("item_seq"))
            if created_id is not None:
                result["node_id"] = created_id
        details = [
            {
                "node_id": r.get("node_id"),
                "title": r.get("title"),
                "conflict": r.get("conflict", {}),
            }
            for r in [
                *snapshot.get("node_results", []),
                *snapshot.get("update_results", []),
            ]
            if (r.get("conflict") or {}).get("has_conflict")
        ]
        snapshot["details"] = details
        snapshot["nodes_with_conflict"] = len(details)
        snapshot["has_conflict"] = bool(details) or bool(snapshot.get("has_conflict", False))
    else:
        snapshot = build_conflict_snapshot(
            source="approve",
            checked_nodes=len(node_results),
            checked_updates=max(precomputed_checked_updates or 0, checked_updates),
            candidates_examined=sum(
                int((r.get("conflict") or {}).get("candidates_examined", 0)) for r in node_results
            )
            + update_candidates,
            node_results=node_results,
            update_results=update_results,
            payload_hash=current_hash,
            conflict_checked=True,
        )
    batch.conflict_hint = snapshot

    # 4. 更新批次状态
    batch.status = STATUS_APPROVED
    batch.reviewed_by = reviewed_by
    batch.reviewed_at = datetime.now(UTC)
    if review_comment is not None:
        batch.review_comment = review_comment

    await session.flush()

    # 4.5 ProjectProfile 审批通过后 best-effort 创建认知水位（P3 T3.3）
    if any(
        item.item_type == "node"
        and item.entity_type == "ProjectProfile"
        and item.action in {"create", "update"}
        for item in batch.items
    ):
        try:
            from reqradar.knowledge_svc.application.watermarks import create_watermark_row

            async with session.begin_nested():
                await create_watermark_row(
                    session,
                    project_id=batch.project_id,
                    label="profile_approved",
                    source_revisions={},
                    created_by=reviewed_by,
                )
        except Exception as exc:  # noqa: BLE001 - 水位失败不阻断审批
            logger.warning("create profile approval watermark failed: %s", exc)

    # 5. 写审计日志
    await write_audit_log(
        session,
        actor=reviewed_by,
        action="approve",
        target_type="batch",
        target_id=batch.id,
        project_id=batch.project_id,
        detail={
            "batch_type": batch.batch_type,
            "item_count": len(batch.items),
            "conflict_detected": snapshot.get("has_conflict", False),
            "conflict_overridden": bool(snapshot.get("has_conflict", False)),
        },
    )

    APPROVAL_BATCHES.labels(status="approved").inc()

    return batch


async def review_reject(
    session: AsyncSession,
    *,
    batch_id: uuid.UUID,
    reviewed_by: str,
    review_comment: str,
) -> ApprovalBatch:
    """审批拒绝：不写入正式图谱，更新批次状态。

    流程：
    1. 查询批次，校验 status == pending_review（否则抛 BatchStatusError）
    2. 更新 approval_batch.status = rejected, reviewed_by, reviewed_at, review_comment
    3. 写审计日志
    4. approval_items 保留用于追溯（PDD 3.4）

    不 commit。
    """
    batch = await get_pending_batch(session, batch_id, verb="审批拒绝")

    # 1. 更新批次状态
    batch.status = STATUS_REJECTED
    batch.reviewed_by = reviewed_by
    batch.reviewed_at = datetime.now(UTC)
    batch.review_comment = review_comment

    await session.flush()

    # 3. 写审计日志
    await write_audit_log(
        session,
        actor=reviewed_by,
        action="reject",
        target_type="batch",
        target_id=batch.id,
        project_id=batch.project_id,
        detail={
            "batch_type": batch.batch_type,
            "review_comment": review_comment,
        },
    )

    APPROVAL_BATCHES.labels(status="rejected").inc()

    return batch


async def _execute_node_create(
    session: AsyncSession,
    *,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient,
    item: ApprovalItem,
) -> Any:
    """执行 node + create：调用 create_node 写入 PG 表与 AGE 图。"""
    payload = item.payload
    pid = _to_uuid(payload.get("project_id"))
    if pid is None:
        raise PayloadValidationError("node+create payload 缺必填字段: project_id")
    return await create_node(
        session,
        graph_store=graph_store,
        embedding_client=embedding_client,
        project_id=pid,
        node_type=item.entity_type,
        title=payload["title"],
        content=payload["content"],
        properties=payload["properties"],
        tags=payload.get("tags", []),
        source=payload.get("source", {}),
        created_by=payload["created_by"],
        requirement_key=payload.get("requirement_key"),
        freshness="active",
        confidence_score=float(payload.get("confidence_score", 0.5)),
        quality=dict(payload.get("quality") or {}),
        generate_vector=False,  # 延迟生成：审批通过后由 reindex worker 补向量
    )


async def _execute_node_update(
    session: AsyncSession,
    *,
    graph_store: GraphStore,
    embedding_client: EmbeddingClient,
    item: ApprovalItem,
    actor: str,
) -> Any:
    """执行 node + update：内容更新（update_node，版本递增）。

    返回 `(node, vector_dirty)`：vector_dirty 表示 title/content/properties 实际变更，
    由调用方在批次循环结束后统一批量重算向量（避免每节点一次 embedding HTTP）。
    """
    payload = item.payload
    node_id = _to_uuid(payload["node_id"])
    # node+update 的 node_id 为必填项（提交时已校验），解析必成功
    assert node_id is not None
    before = await get_node(session, node_id)
    # 注意：update_node 内部 get_node 与这里命中同一 identity map，返回同一 ORM
    # 实例；必须在调用前拷贝标量快照，否则更新后比较恒为相等（向量永不重算）。
    before_title = before.title
    before_content = before.content
    before_properties = dict(before.properties or {})
    incoming_source = payload.get("source")
    if payload.get("_source_merged") is True:
        merged_source: dict[str, Any] | None = (
            dict(incoming_source) if isinstance(incoming_source, dict) else None
        )
    elif isinstance(incoming_source, dict):
        # 兼容修复前入队的历史批次：保留提交时显式字段，仅补齐缺失的既有 source 字段。
        merged_source = dict(incoming_source)
        for key, value in (before.source or {}).items():
            merged_source.setdefault(key, value)
    else:
        merged_source = None
    node = await update_node(
        session,
        graph_store=graph_store,
        embedding_client=embedding_client,
        node_id=node_id,
        title=payload.get("title"),
        content=payload.get("content"),
        properties=payload.get("properties"),
        tags=payload.get("tags"),
        source=merged_source,
        tags_add=payload.get("tags_add"),
        tags_remove=payload.get("tags_remove"),
        properties_patch=payload.get("properties_patch"),
        expected_version=payload.get("base_version"),
        actor=actor,
        regenerate_vector=False,
    )
    vector_dirty = (
        node.title != before_title
        or node.content != before_content
        or (node.properties or {}) != before_properties
    )
    return node, vector_dirty


async def _execute_edge_create(
    session: AsyncSession,
    *,
    graph_store: GraphStore,
    item: ApprovalItem,
    actor: str,
    batch: ApprovalBatch,
) -> None:
    """执行 edge + create：解析 from_ref/to_ref → 校验节点存在 → 调用 add_edge。

    PDD 3.4 + 5.3：edge item 的 from_ref/to_ref 支持三种引用形式：
    1. 临时引用名（如 "requirement" / "LoginService"）：匹配同批次已 create 节点的
       payload.ref，反查 approval_item.target_id
    2. UUID 字符串（已有节点）：直接解析
    3. 业务可读键（如 requirement_key）：当前不支持，需 Agent 先查到节点 UUID

    PDD 3.4 硬约束：解析失败抛 PayloadValidationError 触发事务回滚（保证原子性）。
    解析成功后，校验节点在 knowledge_node 表存在（避免 AGE 静默丢失边创建）。

    注：AGE CREATE edge 在 MATCH 失败时静默跳过不抛错（Cypher 标准行为），
    因此必须在应用层显式校验节点存在性。
    """
    payload = item.payload
    from_ref = payload.get("from_ref")
    to_ref = payload.get("to_ref")

    if not from_ref or not to_ref:
        raise PayloadValidationError(
            f"edge item 缺少 from_ref/to_ref: from_ref={from_ref}, to_ref={to_ref}"
        )

    # 解析临时引用为 UUID
    from_id = await _resolve_ref(session, from_ref, batch)
    to_id = await _resolve_ref(session, to_ref, batch)

    # 前置校验：from_id/to_id 节点必须存在（PG 表）
    # 不存在抛 NodeNotFoundError，触发事务回滚
    from_node = await get_node(session, from_id)
    to_node = await get_node(session, to_id)
    # 注册表边端点类型约束（避免任意边类型挂载）
    from reqradar.knowledge_svc.knowledge.schema import validate_edge_endpoints

    validate_edge_endpoints(item.entity_type, from_node.type, to_node.type)

    await add_edge(
        session,
        graph_store=graph_store,
        from_id=from_id,
        to_id=to_id,
        edge_type=item.entity_type,
        properties=payload.get("properties", {}),
        actor=actor,
    )

    # 冲突处理矩阵：supersedes 边审批通过时同事务将旧节点标记 superseded（不删除）
    if item.entity_type == "supersedes" and to_node.freshness != "superseded":
        previous_freshness = to_node.freshness
        to_node.freshness = "superseded"
        to_node.version += 1
        await session.flush()
        await record_revision(session, to_node, action="supersede", actor=actor)
        await write_audit_log(
            session,
            actor=actor,
            action="supersede",
            target_type="node",
            target_id=to_node.id,
            project_id=to_node.project_id,
            detail={
                "node_type": to_node.type,
                "previous_freshness": previous_freshness,
                "freshness": "superseded",
                "superseded_by": str(from_id),
            },
        )


async def _resolve_ref(session: AsyncSession, ref: str, batch: ApprovalBatch) -> uuid.UUID:
    """解析临时引用为节点 UUID。

    解析顺序（PDD 5.3）：
    1. 尝试 UUID 解析（已有节点的 UUID 字符串）
    2. 匹配同批次 items 的 ref（同批次已 create 的节点，通过 target_id 反查）

    参数：
        session: DB 会话
        ref: 引用字符串（UUID 或 ref 名）
        batch: 当前审批批次（含 items）

    返回：节点 UUID

    抛出 PayloadValidationError：无法解析引用
    """
    normalized_ref = str(ref).strip() if ref is not None else ""
    # 1. 尝试 UUID 解析
    try:
        return uuid.UUID(normalized_ref)
    except (ValueError, TypeError, AttributeError):
        pass

    # 2. 匹配同批次 items 的 ref（两侧 strip，兼容历史批次中的空白 ref）
    # 遍历 batch.items，查找 item_type=node + action=create 且 payload.ref 匹配的项
    # 该项的 target_id 已在 _execute_node_create 后回填（审批通过时按顺序处理）
    for batch_item in batch.items:
        if batch_item.item_type != "node" or batch_item.action != "create":
            continue
        item_payload = batch_item.payload or {}
        item_ref = item_payload.get("ref")
        normalized_item_ref = str(item_ref).strip() if item_ref is not None else None
        if normalized_item_ref == normalized_ref and batch_item.target_id is not None:
            return batch_item.target_id

    raise PayloadValidationError(
        f"无法解析临时引用: {ref}（既不是 UUID，也未在同批次找到匹配的 ref）"
    )



def _merge_conflict_hints(hints: list[dict[str, Any]]) -> dict[str, Any]:
    """合并多个节点的 conflict_hint 为单个 JSONB。

    返回结构：
    {
        "has_conflict": bool,
        "nodes_with_conflict": int,
        "details": [...],  # 含冲突的节点列表
        "suggestion": "review"/None
    }

    detect_conflicts 的 suggestion 只为 "review" 或 None（conflict.py 由
    has_conflict 决定），故合并仅区分 review / None，无 manual_merge 分支。
    """
    if not hints:
        return {"has_conflict": False, "nodes_with_conflict": 0, "details": [], "suggestion": None}

    details_with_conflict = [h for h in hints if h["conflict"].get("has_conflict")]
    has_conflict = bool(details_with_conflict)

    # 聚合建议：任一节点冲突则整体 review（detect_conflicts 只产 review/None）
    suggestions = {h["conflict"].get("suggestion") for h in details_with_conflict}
    suggestion = "review" if "review" in suggestions else None

    return {
        "has_conflict": has_conflict,
        "nodes_with_conflict": len(details_with_conflict),
        "details": details_with_conflict,
        "suggestion": suggestion,
    }


def _to_uuid(value: str | uuid.UUID | None) -> uuid.UUID | None:
    """将字符串或 UUID 转换为 UUID。None/空串返回 None。"""
    if value is None or value == "":
        return None
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))
