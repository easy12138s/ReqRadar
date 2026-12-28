"""认知水位与差异查询（P3 T3.3/T3.4）。"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.principal import (
    DEFAULT_POLICY,
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.application.serializers import iso_utc
from reqradar.knowledge_svc.errors import NotFoundError, UserInputError
from reqradar.knowledge_svc.knowledge.models import CognitionWatermark, KnowledgeNodeRevision
from reqradar.knowledge_svc.observability.metrics import COGNITION_WATERMARKS_CREATED


def watermark_to_dict(watermark: CognitionWatermark) -> dict[str, Any]:
    return {
        "id": str(watermark.id),
        "project_id": str(watermark.project_id),
        "label": watermark.label,
        "revision_seq": int(watermark.revision_seq),
        "source_revisions": watermark.source_revisions or {},
        "indexed_revision": watermark.indexed_revision,
        "created_by": watermark.created_by,
        "created_at": iso_utc(watermark.created_at),
    }


async def create_watermark_row(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    label: str,
    source_revisions: dict[str, str] | None = None,
    indexed_revision: str | None = None,
    created_by: str | None = None,
) -> CognitionWatermark:
    """内部创建水位（不做权限校验，不 commit；调用方负责事务/权限）。"""
    max_seq = int(
        (
            await session.execute(
                select(func.coalesce(func.max(KnowledgeNodeRevision.seq), 0)).where(
                    KnowledgeNodeRevision.project_id == project_id
                )
            )
        ).scalar_one()
        or 0
    )
    watermark = CognitionWatermark(
        id=uuid.uuid4(),
        project_id=project_id,
        label=str(label or "watermark")[:128],
        revision_seq=max_seq,
        source_revisions=dict(source_revisions or {}),
        indexed_revision=indexed_revision,
        created_by=created_by,
    )
    session.add(watermark)
    await session.flush()
    COGNITION_WATERMARKS_CREATED.inc()
    return watermark


async def create_watermark(
    session: AsyncSession,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    label: str,
    source_revisions: dict[str, str] | None = None,
    *,
    indexed_revision: str | None = None,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    if not str(label or "").strip():
        raise UserInputError("label 不能为空")
    if principal.role == "service":
        policy.require_project_view(principal, project_id)
    else:
        policy.require_manage(principal, project_id)
    watermark = await create_watermark_row(
        session,
        project_id=project_id,
        label=label,
        source_revisions=source_revisions or {},
        indexed_revision=indexed_revision,
        created_by=principal.actor_id,
    )
    return watermark_to_dict(watermark)


async def list_watermarks(
    session: AsyncSession,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    *,
    limit: int = 50,
    offset: int = 0,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    policy.require_project_view(principal, project_id)
    effective_limit = max(1, min(int(limit), 200))
    effective_offset = max(0, int(offset))
    total = int(
        (
            await session.execute(
                select(func.count())
                .select_from(CognitionWatermark)
                .where(CognitionWatermark.project_id == project_id)
            )
        ).scalar_one()
    )
    rows = list(
        (
            await session.execute(
                select(CognitionWatermark)
                .where(CognitionWatermark.project_id == project_id)
                .order_by(CognitionWatermark.created_at.desc(), CognitionWatermark.id.desc())
                .limit(effective_limit)
                .offset(effective_offset)
            )
        )
        .scalars()
        .all()
    )
    return {
        "project_id": str(project_id),
        "total": total,
        "items": [watermark_to_dict(w) for w in rows],
    }


async def _get_watermark_row(
    session: AsyncSession, project_id: uuid.UUID, watermark_id: uuid.UUID
) -> CognitionWatermark:
    row = (
        await session.execute(
            select(CognitionWatermark).where(
                CognitionWatermark.id == watermark_id,
                CognitionWatermark.project_id == project_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("认知水位不存在", code="WATERMARK_NOT_FOUND")
    return row


async def get_watermark(
    session: AsyncSession,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    watermark_id: uuid.UUID,
    *,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    policy.require_project_view(principal, project_id)
    row = await _get_watermark_row(session, project_id, watermark_id)
    return watermark_to_dict(row)


def _parse_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


def _classify_revision(revision: KnowledgeNodeRevision) -> str:
    if revision.action == "create":
        return "added"
    if revision.action == "supersede" or revision.freshness == "superseded":
        return "superseded"
    if revision.action in {"archive", "archive_project", "requirement_sync"} or revision.status == "archived":
        return "archived"
    if revision.action in {"mark_stale", "mark_stale_source"} or revision.freshness == "stale":
        return "stale"
    if revision.action == "restore":
        return "restored"
    return "updated"


async def diff_watermarks(
    session: AsyncSession,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    from_id: Any,
    to_id: Any = "latest",
    *,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    policy.require_project_view(principal, project_id)
    from_uuid = _parse_uuid(from_id)
    if from_uuid is None:
        raise UserInputError("from 必须为合法水位 ID")
    from_row = await _get_watermark_row(session, project_id, from_uuid)
    from_seq = int(from_row.revision_seq)

    to_uuid: uuid.UUID | None = None
    if to_id is None or str(to_id).strip().lower() == "latest":
        max_seq = int(
            (
                await session.execute(
                    select(func.coalesce(func.max(KnowledgeNodeRevision.seq), 0)).where(
                        KnowledgeNodeRevision.project_id == project_id
                    )
                )
            ).scalar_one()
            or 0
        )
        to_seq = max_seq
    else:
        to_uuid = _parse_uuid(to_id)
        if to_uuid is None:
            raise UserInputError("to 必须为合法水位 ID 或 latest")
        to_row = await _get_watermark_row(session, project_id, to_uuid)
        to_seq = int(to_row.revision_seq)

    revisions = list(
        (
            await session.execute(
                select(KnowledgeNodeRevision)
                .where(
                    KnowledgeNodeRevision.project_id == project_id,
                    KnowledgeNodeRevision.seq > from_seq,
                    KnowledgeNodeRevision.seq <= to_seq,
                )
                .order_by(KnowledgeNodeRevision.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    latest_by_node: dict[uuid.UUID, KnowledgeNodeRevision] = {}
    for rev in revisions:
        latest_by_node[rev.node_id] = rev

    buckets: dict[str, list[dict[str, Any]]] = {
        "added": [],
        "updated": [],
        "stale": [],
        "archived": [],
        "superseded": [],
        "restored": [],
    }
    for rev in latest_by_node.values():
        bucket = _classify_revision(rev)
        buckets[bucket].append(
            {
                "node_id": str(rev.node_id),
                "project_id": str(rev.project_id),
                "version": int(rev.version),
                "action": rev.action,
                "title": rev.title,
                "freshness": rev.freshness,
                "status": rev.status,
                "actor": rev.actor,
                "operation_id": rev.operation_id,
                "created_at": iso_utc(rev.created_at),
            }
        )
    summary = {key: len(value) for key, value in buckets.items()}
    summary["total"] = sum(len(v) for v in buckets.values())
    return {
        "project_id": str(project_id),
        "from": {"watermark_id": str(from_row.id), "revision_seq": from_seq},
        "to": {
            "watermark_id": str(to_uuid) if to_uuid else "latest",
            "revision_seq": to_seq,
        },
        **buckets,
        "summary": summary,
    }
