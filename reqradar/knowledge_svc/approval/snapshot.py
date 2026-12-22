"""冲突检测结果快照（v2）：持久化到 approval_batch.conflict_hint，供回查与复用。

快照同时包含旧 approve 形状兼容键（nodes_with_conflict / details / conflict_checked），
以及 v2 规范的 node_results / update_results，便于 pending 回查与 approve 回执复用。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from reqradar.knowledge_svc.approval.models import ApprovalBatch

SNAPSHOT_SCHEMA = "v2"


def batch_payload_hash(batch: ApprovalBatch) -> str:
    """批次 items 的规范化内容指纹（payload 变更即使快照失效）。"""
    payload = [
        [getattr(item, "seq", None), item.item_type, item.action, item.entity_type, item.payload]
        for item in batch.items
    ]
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def snapshot_is_complete(hint: Any) -> bool:
    """v2 快照完整性校验：须含 list 型 node_results/update_results 与 bool 型 has_conflict。"""
    return (
        isinstance(hint, dict)
        and isinstance(hint.get("node_results"), list)
        and isinstance(hint.get("update_results"), list)
        and isinstance(hint.get("has_conflict"), bool)
    )


def build_conflict_snapshot(
    *,
    source: str,
    checked_nodes: int,
    checked_updates: int,
    candidates_examined: int,
    node_results: list[dict[str, Any]],
    update_results: list[dict[str, Any]],
    payload_hash: str,
    conflict_checked: bool,
    checked_at: datetime | None = None,
) -> dict[str, Any]:
    """构造 v2 冲突快照（含旧 approve 形状兼容键）。"""
    all_results = [*node_results, *update_results]
    details = [
        {
            "node_id": result.get("node_id"),
            "title": result.get("title"),
            "conflict": result.get("conflict", {}),
        }
        for result in all_results
        if (result.get("conflict") or {}).get("has_conflict")
    ]
    has_conflict = bool(details)
    timestamp = (checked_at or datetime.now(timezone.utc)).isoformat()
    return {
        "schema": SNAPSHOT_SCHEMA,
        "has_conflict": has_conflict,
        "checked_at": timestamp,
        "payload_hash": payload_hash,
        "source": source,
        "checked_nodes": checked_nodes,
        "checked_updates": checked_updates,
        "candidates_examined": candidates_examined,
        "suggestion": "review" if has_conflict else None,
        "conflict_checked": conflict_checked,
        "node_results": node_results,
        "update_results": update_results,
        "nodes_with_conflict": len(details),
        "details": details,
    }


def reusable_conflict_snapshot(batch: ApprovalBatch) -> dict[str, Any] | None:
    """仅单 item、完整 v2 快照且 payload_hash 与当前批次一致时返回可复用快照。"""
    hint = getattr(batch, "conflict_hint", None)
    if not isinstance(hint, dict) or hint.get("schema") != SNAPSHOT_SCHEMA:
        return None
    if len(batch.items) != 1:
        return None
    if not snapshot_is_complete(hint):
        return None
    if hint.get("payload_hash") != batch_payload_hash(batch):
        return None
    return hint


def snapshot_to_auto_hint(snapshot: dict[str, Any]) -> dict[str, Any]:
    """把快照投影为 auto_process 的 conflict_hint 形状。"""
    conflicting_nodes: list[dict[str, Any]] = []
    for result in [
        *snapshot.get("node_results", []),
        *snapshot.get("update_results", []),
    ]:
        conflict = result.get("conflict") or {}
        conflicting_nodes.extend(conflict.get("conflicting_nodes") or [])
    return {
        "has_conflict": bool(snapshot.get("has_conflict")),
        "conflict_checked": snapshot.get("conflict_checked"),
        "checked_nodes": snapshot.get("checked_nodes", 0),
        "checked_updates": snapshot.get("checked_updates", 0),
        "candidates_examined": snapshot.get("candidates_examined", 0),
        "conflicting_nodes": conflicting_nodes,
        "suggestion": snapshot.get("suggestion"),
        "checked_at": snapshot.get("checked_at"),
        "source": snapshot.get("source"),
    }
