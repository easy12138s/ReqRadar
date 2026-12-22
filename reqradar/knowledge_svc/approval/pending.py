"""待审队列决策视图辅助：字段解析、重复标记、冲突摘要与聚合（不改工具面）。"""

from __future__ import annotations

import hashlib
import uuid
from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.approval.models import ApprovalBatch
from reqradar.knowledge_svc.knowledge.models import KnowledgeNode


def _domain_key(payload: dict[str, Any]) -> str:
    return str(payload.get("project_id") or "")


def _parse_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def conflict_summary_from_hint(hint: dict[str, Any] | None) -> dict[str, Any] | None:
    """把持久化 conflict_hint 投影为列表用精简摘要；非 dict 返回 None。"""
    if not isinstance(hint, dict):
        return None
    if "nodes_with_conflict" in hint:
        count = hint.get("nodes_with_conflict", 0)
    elif "conflicting_count" in hint:
        count = hint.get("conflicting_count", 0)
    else:
        count = len(hint.get("conflicting_nodes", []) or [])
    return {
        "has_conflict": bool(hint.get("has_conflict")),
        "conflicting_count": int(count or 0),
        "checked_at": hint.get("checked_at"),
    }


def batch_view_fields(
    batch: ApprovalBatch,
    *,
    target_nodes: dict[uuid.UUID, Any] | None = None,
) -> dict[str, Any]:
    """从批次 items 解析标题/实体类型/项数/归属项目（update 取目标节点）。"""
    targets = target_nodes or {}
    title: str | None = None
    project_id: uuid.UUID | None = None
    entity_types: list[str] = []
    items = getattr(batch, "items", None) or []
    for item in items:
        entity_type = getattr(item, "entity_type", None)
        if entity_type is not None and entity_type not in entity_types:
            entity_types.append(entity_type)
        payload = getattr(item, "payload", None) or {}
        if item.item_type == "node" and item.action == "create":
            if title is None and payload.get("title") is not None:
                title = str(payload["title"])
            if project_id is None:
                project_id = _parse_uuid(payload.get("project_id"))
        elif item.item_type == "node" and item.action == "update":
            nid = _parse_uuid(payload.get("node_id"))
            target = targets.get(nid) if nid is not None else None
            if target is not None:
                if title is None:
                    title = str(target.title)
                if project_id is None:
                    project_id = target.project_id
    return {
        "title": title,
        "entity_types": entity_types,
        "item_count": len(items),
        "project_id": project_id,
    }


def duplicate_flags_for_batch(
    batch: ApprovalBatch,
    *,
    pending_title_counts: dict[tuple[str, str], int],
    pending_content_counts: dict[tuple[str, str], int],
    approved_title_keys: set[tuple[str, str, str]],
) -> dict[str, Any] | None:
    """仅 node+create 批次返回重复标记（同 project 域内判定）。"""
    create_items = [
        item
        for item in (getattr(batch, "items", None) or [])
        if item.item_type == "node" and item.action == "create"
    ]
    if not create_items:
        return None
    same_title_pending = 0
    same_title_approved = False
    exact_content_pending = False
    for item in create_items:
        payload = item.payload or {}
        domain = _domain_key(payload)
        title = str(payload.get("title") or "").strip()
        content = str(payload.get("content") or "")
        content_key = hashlib.md5(content.encode("utf-8")).hexdigest()
        same_title_pending = max(
            same_title_pending, int(pending_title_counts.get((domain, title), 0))
        )
        if (item.entity_type, title, domain) in approved_title_keys:
            same_title_approved = True
        if int(pending_content_counts.get((domain, content_key), 0)) > 1:
            exact_content_pending = True
    return {
        "same_title_pending": same_title_pending,
        "same_title_approved": same_title_approved,
        "exact_content_pending": exact_content_pending,
    }


async def enrich_pending_batches(
    session: AsyncSession,
    batches: list[ApprovalBatch],
    *,
    all_pending: list[ApprovalBatch],
) -> dict[uuid.UUID, dict[str, Any]]:
    """批量补齐页批次的展示字段/重复标记/冲突摘要/系统名/提交者名。"""
    target_ids: set[uuid.UUID] = set()
    for batch in all_pending:
        for item in getattr(batch, "items", None) or []:
            if item.item_type == "node" and item.action == "update":
                nid = _parse_uuid((item.payload or {}).get("node_id"))
                if nid is not None:
                    target_ids.add(nid)

    target_nodes: dict[uuid.UUID, Any] = {}
    if target_ids:
        result = await session.execute(
            select(KnowledgeNode).where(
                KnowledgeNode.id.in_(target_ids),
                KnowledgeNode.is_deleted.is_(False),
            )
        )
        target_nodes = {node.id: node for node in result.scalars().all()}

    pending_title_counts: Counter[tuple[str, str]] = Counter()
    pending_content_counts: Counter[tuple[str, str]] = Counter()
    titles: set[str] = set()
    for batch in all_pending:
        for item in getattr(batch, "items", None) or []:
            if item.item_type == "node" and item.action == "create":
                payload = item.payload or {}
                domain = _domain_key(payload)
                title = str(payload.get("title") or "").strip()
                titles.add(title)
                content = str(payload.get("content") or "")
                pending_title_counts[(domain, title)] += 1
                pending_content_counts[
                    (domain, hashlib.md5(content.encode("utf-8")).hexdigest())
                ] += 1

    approved_title_keys: set[tuple[str, str, str]] = set()
    if titles:
        title_rows = await session.execute(
            select(
                KnowledgeNode.type,
                KnowledgeNode.title,
                KnowledgeNode.project_id,
            ).where(
                KnowledgeNode.status == "approved",
                KnowledgeNode.title.in_(titles),
            )
        )
        for row in title_rows.all():
            node_type, title, node_project_id = row[0], row[1], row[2]
            domain = str(node_project_id or "")
            approved_title_keys.add((str(node_type), str(title).strip(), domain))

    # ReqRadar 适配：不查询 MemLake AccessKey 表；提交者显示名由上层 PrincipalDirectory 解析
    submitter_names: dict[str, str] = {}

    enrichment: dict[uuid.UUID, dict[str, Any]] = {}
    for batch in batches:
        fields = batch_view_fields(batch, target_nodes=target_nodes)
        enrichment[batch.id] = {
            **fields,
            "submitter_name": submitter_names.get(str(getattr(batch, "submitted_by", ""))),
            "conflict": conflict_summary_from_hint(getattr(batch, "conflict_hint", None)),
            "duplicates": duplicate_flags_for_batch(
                batch,
                pending_title_counts=pending_title_counts,
                pending_content_counts=pending_content_counts,
                approved_title_keys=approved_title_keys,
            ),
        }
    return enrichment


def summarize_pending_queue(
    batches: list[ApprovalBatch],
    enrichment: dict[uuid.UUID, dict[str, Any]],
) -> dict[str, Any]:
    """基于筛选后的全量 pending 批次与 enrichment 生成聚合统计。"""
    by_batch_type: dict[str, int] = {}
    by_project: dict[str | None, dict[str, Any]] = {}
    title_counts: Counter[tuple[str, str]] = Counter()
    exact_duplicate_batches = 0
    same_title_approved_batches = 0
    conflict_pending = 0

    for batch in batches:
        info = enrichment.get(batch.id, {})
        batch_type = str(getattr(batch, "batch_type", ""))
        by_batch_type[batch_type] = by_batch_type.get(batch_type, 0) + 1

        project_id = info.get("project_id")
        project_key = str(project_id) if project_id else None
        if project_key not in by_project:
            by_project[project_key] = {
                "project_id": project_key,
                "count": 0,
            }
        by_project[project_key]["count"] += 1

        duplicates = info.get("duplicates") or {}
        if duplicates.get("exact_content_pending"):
            exact_duplicate_batches += 1
        if duplicates.get("same_title_approved"):
            same_title_approved_batches += 1
        conflict = info.get("conflict")
        if conflict and conflict.get("has_conflict"):
            conflict_pending += 1

        for item in getattr(batch, "items", None) or []:
            if item.item_type == "node" and item.action == "create":
                payload = item.payload or {}
                title_counts[(_domain_key(payload), str(payload.get("title") or "").strip())] += 1

    return {
        "pending_total": len(batches),
        "by_batch_type": by_batch_type,
        "by_project": list(by_project.values()),
        "duplicate_groups": sum(1 for count in title_counts.values() if count > 1),
        "exact_duplicate_batches": exact_duplicate_batches,
        "same_title_approved_batches": same_title_approved_batches,
        "conflict_pending": conflict_pending,
    }
