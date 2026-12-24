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

from sqlalchemy import DateTime, func, or_, select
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


def _match_source_revision(
    node: KnowledgeNode, source_revisions: dict[str, str]
) -> tuple[str, str, str] | None:
    """匹配节点 source 引用的数据源版本；返回 (source_id, recorded_revision, current_revision)。"""
    source = node.source if isinstance(node.source, dict) else {}
    if not source_revisions:
        return None

    def _current(source_id: Any) -> str | None:
        if not isinstance(source_id, str) or not source_id:
            return None
        if source_id not in source_revisions:
            return None
        current = str(source_revisions.get(source_id) or "").strip()
        return current or None

    code_refs: list[dict[str, Any]] = []
    single = source.get("code_ref")
    if isinstance(single, dict):
        code_refs.append(single)
    many = source.get("code_refs")
    if isinstance(many, list):
        code_refs.extend(item for item in many if isinstance(item, dict))
    for ref in code_refs:
        current = _current(ref.get("source_id"))
        recorded = ref.get("repo_revision")
        if current and recorded not in (None, "") and str(recorded).strip():
            if str(recorded) != current:
                return (str(ref["source_id"]), str(recorded), current)

    doc_refs: list[dict[str, Any]] = []
    doc_single = source.get("doc_ref")
    if isinstance(doc_single, dict):
        doc_refs.append(doc_single)
    doc_many = source.get("doc_refs")
    if isinstance(doc_many, list):
        doc_refs.extend(item for item in doc_many if isinstance(item, dict))
    for ref in doc_refs:
        raw_context_id = ref.get("raw_context_id")
        if raw_context_id in (None, ""):
            continue
        candidates: list[str] = []
        for key in ("source_id", "document_id"):
            value = ref.get(key)
            if isinstance(value, str) and value.strip():
                token = value.strip()
                candidates.append(token if token.startswith("doc:") else f"doc:{token}")
        # 兼容旧节点：仅有 raw_context_id 时沿用 doc:<raw_context_id>。
        candidates.append(f"doc:{raw_context_id}")
        candidates = list(dict.fromkeys(candidates))
        recorded = ref.get("content_hash")
        for source_id in candidates:
            current = _current(source_id)
            if not (current and recorded not in (None, "") and str(recorded).strip()):
                continue
            if str(recorded) != current:
                return (source_id, str(recorded), current)
            # 稳定身份命中且版本一致，本 ref 无需再匹配 legacy 别名。
            break

    source_id = source.get("source_id")
    current = _current(source_id)
    recorded = source.get("source_revision")
    if current and recorded not in (None, "") and str(recorded).strip():
        if str(recorded) != current:
            return (str(source_id), str(recorded), current)
    return None


async def reconcile_source_freshness(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    source_revisions: dict[str, str],
    dry_run: bool = False,
    limit: int = 500,
    actor: str = "system:freshness-sync",
) -> dict[str, Any]:
    """按数据源版本差异把引用旧版本的 active approved 节点标记为 stale。

    使用 (created_at, id) 游标分批遍历全部 active approved 节点，`limit` 作为每批大小；
    避免只检查前 limit 条导致大项目后续节点永远无法被判 stale。
    不修改 status/confidence_score/quality；不删除节点；不 commit（由调用方控制事务）。
    """
    effective_batch = max(1, min(int(limit), 2000))
    hits: list[tuple[KnowledgeNode, str, str, str]] = []
    checked = 0
    cursor_created: Any = None
    cursor_id: Any = None
    while True:
        clauses = [
            KnowledgeNode.project_id == project_id,
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
            KnowledgeNode.freshness == "active",
        ]
        if cursor_created is not None and cursor_id is not None:
            clauses.append(
                or_(
                    KnowledgeNode.created_at > cursor_created,
                    (KnowledgeNode.created_at == cursor_created)
                    & (KnowledgeNode.id > cursor_id),
                )
            )
        rows = list(
            (
                await session.execute(
                    select(KnowledgeNode)
                    .where(*clauses)
                    .order_by(KnowledgeNode.created_at.asc(), KnowledgeNode.id.asc())
                    .limit(effective_batch)
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            break
        checked += len(rows)
        for node in rows:
            matched = _match_source_revision(node, source_revisions)
            if matched is not None:
                hits.append((node, matched[0], matched[1], matched[2]))
        last = rows[-1]
        cursor_created = getattr(last, "created_at", None)
        cursor_id = getattr(last, "id", None)
        if len(rows) < effective_batch or cursor_created is None or cursor_id is None:
            break
    node_ids = [str(node.id) for node, *_ in hits]
    result: dict[str, Any] = {
        "project_id": str(project_id),
        "checked": checked,
        "marked": len(hits),
        "node_ids": node_ids,
        "dry_run": bool(dry_run),
        "has_more": False,
    }
    try:
        from reqradar.knowledge_svc.observability.metrics import COGNITION_RECONCILE_MARKED

        COGNITION_RECONCILE_MARKED.observe(len(hits))
    except Exception:  # noqa: BLE001
        pass
    if dry_run or not hits:
        return result

    for node, _source_id, _recorded, _current in hits:
        node.freshness = "stale"
        node.version += 1
    await session.flush()
    await record_revisions_bulk(
        session,
        [node for node, *_ in hits],
        action="mark_stale_source",
        actor=actor,
    )
    for node, source_id, recorded_revision, current_revision in hits:
        await write_audit_log(
            session,
            actor=actor,
            action="mark_stale",
            target_type="node",
            target_id=node.id,
            project_id=node.project_id,
            detail={
                "reason": "source_revision_changed",
                "source_id": source_id,
                "recorded_revision": recorded_revision,
                "current_revision": current_revision,
            },
        )
    return result
