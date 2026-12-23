"""知识治理：初始置信度规则、人工验证、freshness 后台标记。

规则来源：`docs/04_MEMLAKE_FUSION_MASTER_PLAN.md` §5.4.1。
- 初始 confidence_score 按来源确定性赋值（0~1）并记录在 quality；
- 人工验证提升 confidence_score、更新 verification_count/last_verified_at，
  stale 节点验证后恢复 active；不做隐式衰减；
- 后台任务将超过 STALE_AFTER_DAYS 未验证/引用的 active 节点标记为 stale，
  不自动废弃旧节点（仅 freshness=stale）。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import DateTime, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.principal import (
    DEFAULT_POLICY,
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.application.serializers import iso_utc, node_to_dict
from reqradar.knowledge_svc.audit.service import write_audit_log
from reqradar.knowledge_svc.config import get_settings
from reqradar.knowledge_svc.errors import NotFoundError, UserInputError
from reqradar.knowledge_svc.knowledge.models import KnowledgeNode
from reqradar.knowledge_svc.knowledge.repository import (
    NodeNotFoundError,
    get_node,
    get_node_ids_with_vectors,
)
from reqradar.knowledge_svc.knowledge.revisions import (
    record_revision,
    record_revisions_bulk,
)

# 来源 → (基础置信度, 说明)
_SOURCE_CONFIDENCE: dict[str, tuple[float, str]] = {
    "user": (0.9, "human_confirmed"),
    "import": (0.85, "imported"),
    "approved-pipeline": (0.85, "approved_pipeline"),
    "mcp": (0.75, "mcp_submitted"),
    "scan": (0.6, "scan_generated"),
}
_HUMAN_VERIFIED_ORIGINS = frozenset({"user", "import", "approved-pipeline"})


def initial_confidence_for_source(source: dict[str, Any]) -> tuple[float, str]:
    """按 source.origin 与证据引用确定性计算初始置信度与依据。"""
    origin = str((source or {}).get("origin") or "").strip()
    if origin in _SOURCE_CONFIDENCE:
        return _SOURCE_CONFIDENCE[origin]
    has_evidence = any(
        (source or {}).get(key)
        for key in ("evidence_id", "source_ref", "source_refs", "evidence_ref")
    )
    if origin == "analysis":
        return (
            (0.7, "analysis_with_evidence") if has_evidence else (0.45, "analysis_without_evidence")
        )
    return 0.5, "default"


def build_initial_quality(
    source: dict[str, Any], confidence_score: float, basis: str, *, now: datetime | None = None
) -> dict[str, Any]:
    """构造初始 quality 元数据（verification_count/last_verified_at 等）。"""
    origin = str((source or {}).get("origin") or "").strip()
    human_verified = origin in _HUMAN_VERIFIED_ORIGINS
    timestamp = now or datetime.now(UTC)
    quality: dict[str, Any] = {
        "verification_count": 0,
        "human_verified": human_verified,
        "confidence_basis": basis,
        "initial_confidence": float(confidence_score),
    }
    if human_verified:
        quality["last_verified_at"] = timestamp.isoformat()
    return quality


async def verify_node(
    session: AsyncSession,
    principal: PrincipalContext,
    node_id: uuid.UUID,
    *,
    note: str | None = None,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """显式人工验证节点：提升置信度并刷新 last_verified_at。

    - confidence_score 每次验证 +0.05（上限 1.0，保留 4 位小数）；
    - quality.verification_count +1，记录 last_verified_at/last_verified_by；
    - freshness 为 active/stale 时恢复 active；conflicted/deprecated/superseded 不自动改；
    - 版本 +1 并写 verify 审计。
    """
    try:
        node = await get_node(session, node_id, include_deleted=False, for_update=True)
    except NodeNotFoundError as exc:
        raise NotFoundError("知识节点不存在", code="NODE_NOT_FOUND") from exc
    # 人工验证属于知识治理操作，仅项目管理员/PM（admin/pm）可执行。
    policy.require_manage(principal, node.project_id)

    now = datetime.now(UTC)
    quality = dict(node.quality or {})
    old_confidence = float(node.confidence_score or 0.0)
    old_freshness = node.freshness
    new_confidence = min(1.0, round(old_confidence + 0.05, 4))
    count = int(quality.get("verification_count") or 0) + 1
    quality.update(
        {
            "verification_count": count,
            "human_verified": True,
            "last_verified_at": now.isoformat(),
            "last_verified_by": principal.actor_id,
        }
    )
    if note:
        quality["last_verification_note"] = str(note)[:1000]

    node.confidence_score = new_confidence
    node.quality = quality
    if node.freshness in {"active", "stale"}:
        node.freshness = "active"
    node.version += 1
    await session.flush()
    await record_revision(session, node, action="verify", actor=principal.actor_id)

    await write_audit_log(
        session,
        actor=principal.actor_id,
        action="verify",
        target_type="node",
        target_id=node.id,
        project_id=node.project_id,
        detail={
            "node_type": node.type,
            "previous_confidence": old_confidence,
            "confidence_score": new_confidence,
            "verification_count": count,
            "previous_freshness": old_freshness,
            "freshness": node.freshness,
            "note": note,
        },
    )
    await session.commit()
    ready_ids = await get_node_ids_with_vectors(session, [node.id])
    return node_to_dict(node, vector_ready=node.id in ready_ids)


async def mark_stale_nodes(
    session: AsyncSession,
    *,
    stale_after_days: int | None = None,
    project_id: uuid.UUID | None = None,
    limit: int = 500,
    now: datetime | None = None,
) -> dict[str, Any]:
    """后台标记任务：把超期未验证的 active approved 节点标记为 stale。

    不修改 status/不删除节点；仅 freshness=active -> stale，并逐节点写审计。
    不 commit，由调用方控制事务。
    """
    settings = get_settings()
    days = int(stale_after_days if stale_after_days is not None else settings.STALE_AFTER_DAYS)
    if days < 0:
        raise UserInputError("stale_after_days 不能为负数")
    effective_now = now or datetime.now(UTC)
    cutoff = effective_now - timedelta(days=days)
    limit = max(1, min(int(limit), 2000))

    last_verified = func.nullif(KnowledgeNode.quality["last_verified_at"].astext, "").cast(
        DateTime(timezone=True)
    )
    effective_verified_at = func.coalesce(last_verified, KnowledgeNode.created_at)

    clauses = [
        KnowledgeNode.status == "approved",
        KnowledgeNode.is_deleted.is_(False),
        KnowledgeNode.freshness == "active",
        effective_verified_at < cutoff,
    ]
    if project_id is not None:
        clauses.append(KnowledgeNode.project_id == project_id)

    nodes = list(
        (
            await session.execute(
                select(KnowledgeNode)
                .where(*clauses)
                .order_by(KnowledgeNode.created_at.asc(), KnowledgeNode.id.asc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    for node in nodes:
        node.freshness = "stale"
        node.version += 1
        await write_audit_log(
            session,
            actor="system:freshness-sweep",
            action="mark_stale",
            target_type="node",
            target_id=node.id,
            project_id=node.project_id,
            detail={
                "node_type": node.type,
                "previous_freshness": "active",
                "freshness": "stale",
                "stale_after_days": days,
                "cutoff": cutoff.isoformat(),
            },
        )
    await session.flush()
    await record_revisions_bulk(
        session, nodes, action="mark_stale", actor="system:freshness-sweep"
    )

    return {
        "marked": len(nodes),
        "node_ids": [str(n.id) for n in nodes],
        "stale_after_days": days,
        "cutoff": iso_utc(cutoff),
        "checked_at": effective_now.isoformat(),
    }
