"""应用层 DTO 序列化：统一时间 UTC ISO 8601 与字段口径。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from reqradar.knowledge_svc.approval.models import (
    ApprovalBatch,
    ApprovalItem,
    build_created_nodes_payload,
    count_created_edges,
)
from reqradar.knowledge_svc.knowledge.models import KnowledgeNode
from reqradar.knowledge_svc.search.fusion import SearchResult

SEARCH_RANK_FIELDS = frozenset({"rank_score", "rank_score_kind", "score_kind"})
SEARCH_FIELDS = frozenset(
    {
        "node_id",
        "title",
        "content",
        "node_type",
        "score",
        "vector_score",
        "vector_ready",
        "source",
        "properties",
        "tags",
        "rank_score",
        "rank_score_kind",
        "score_kind",
        "version",
        "confidence_score",
        "provenance_type",
        "trust_level",
        "impact_level",
        "requirement_key",
        "source_doc",
    }
)


def iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def uuid_str(value: uuid.UUID | None) -> str | None:
    return str(value) if value is not None else None


def node_to_dict(
    node: KnowledgeNode,
    *,
    vector_ready: bool | None = None,
    include_content: bool = True,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "node_id": str(node.id),
        "project_id": str(node.project_id),
        "type": node.type,
        "title": node.title,
        "properties": node.properties or {},
        "tags": node.tags or [],
        "source": node.source or {},
        "quality": node.quality or {},
        "status": node.status,
        "freshness": node.freshness,
        "provenance_type": getattr(node, "provenance_type", "ai_inferred"),
        "trust_level": getattr(node, "trust_level", "candidate"),
        "impact_level": getattr(node, "impact_level", "normal"),
        "confidence_score": node.confidence_score,
        "version": node.version,
        "requirement_key": node.requirement_key,
        "created_by": node.created_by,
        "created_at": iso_utc(node.created_at),
        "is_deleted": node.is_deleted,
    }
    if include_content:
        data["content"] = node.content
    if vector_ready is not None:
        data["vector_ready"] = vector_ready
    return data


def search_result_to_dict(
    result: SearchResult,
    *,
    vector_ready: bool,
    fields: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "node_id": str(result.node_id),
        "title": result.title,
        "content": result.content,
        "node_type": result.node_type,
        "score": result.score,
        "vector_score": result.score if result.score_kind == "vector" else None,
        "vector_ready": vector_ready,
        "source": result.source,
        "properties": result.properties or {},
        "tags": result.tags or [],
        # 排序口径字段恒回，避免调用方按 score 误重排
        "rank_score": result.rank_score,
        "rank_score_kind": result.rank_score_kind,
        "score_kind": result.score_kind,
        "version": result.version,
        "confidence_score": result.confidence_score,
        "provenance_type": result.provenance_type,
        "trust_level": result.trust_level,
        "impact_level": result.impact_level,
        "requirement_key": result.requirement_key,
        "source_doc": result.source_doc,
    }
    if fields is not None:
        core = {
            "node_id",
            "title",
            "node_type",
            "score",
            "vector_ready",
            "rank_score",
            "rank_score_kind",
            "score_kind",
        }
        keep = core | set(fields)
        payload = {key: value for key, value in payload.items() if key in keep}
    return payload


def approval_item_to_dict(item: ApprovalItem) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "seq": item.seq,
        "item_type": item.item_type,
        "action": item.action,
        "entity_type": item.entity_type,
        "payload": item.payload or {},
        "target_id": uuid_str(item.target_id),
        "created_at": iso_utc(item.created_at),
    }


def batch_to_dict(
    batch: ApprovalBatch,
    *,
    include_items: bool = True,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "batch_id": str(batch.id),
        "project_id": str(batch.project_id),
        "submission_id": uuid_str(batch.submission_id),
        "batch_type": batch.batch_type,
        "submitted_by": batch.submitted_by,
        "submitter_role": batch.submitter_role,
        "summary": batch.summary,
        "status": batch.status,
        "submitted_at": iso_utc(batch.submitted_at),
        "reviewed_by": batch.reviewed_by,
        "reviewed_at": iso_utc(batch.reviewed_at),
        "review_comment": batch.review_comment,
        "conflict_hint": batch.conflict_hint,
        "operation_id": batch.operation_id,
    }
    if include_items:
        data["items"] = [approval_item_to_dict(it) for it in (batch.items or [])]
        data["item_count"] = len(batch.items or [])
    elif "items" in batch.__dict__:
        # 已加载 items（如 list_batches_by_submission 的 selectinload）时
        # 无需展开明细也能给出准确条目数，供 MCP 摘要与分页展示使用。
        data["item_count"] = len(batch.items or [])
    if extra:
        data.update(extra)
    return data


def approval_result_to_dict(
    batch: ApprovalBatch,
    *,
    decision: str | None = None,
    conflict_hint: dict[str, Any] | None = None,
) -> dict[str, Any]:
    approved = batch.status == "approved"
    return batch_to_dict(
        batch,
        include_items=True,
        extra={
            "decision": decision,
            "conflict_hint": conflict_hint if conflict_hint is not None else batch.conflict_hint,
            "created": build_created_nodes_payload(batch) if approved else [],
            "edges_created": count_created_edges(batch) if approved else 0,
        },
    )
