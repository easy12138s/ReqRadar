"""Project Wiki / Knowledge Nomination / Consumption 领域服务（knowledge-service 归属）。

- 去重仅基于规范化内容指纹；冲突仅显式记录；检索仅 SQL 过滤，不调用 embedding/向量检索。
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.wiki.models import (
    KnowledgeConsumption,
    KnowledgeNomination,
    KnowledgeNominationDuplicate,
    KnowledgeNominationSource,
    ProjectWikiEntry,
    ProjectWikiRevision,
)

VALID_MEMORY_TYPES = {"FACT", "DECISION", "FINDING", "ASSUMPTION", "EXPERIENCE"}
VALID_WIKI_STATUSES = {"ACTIVE", "SUPERSEDED", "CONFLICTED", "ARCHIVED"}


class WikiDomainError(ValueError):
    def __init__(self, message: str, *, code: str = "WIKI_INVALID", status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def content_fingerprint(content: str, *, knowledge_type: str | None = None) -> str:
    normalized = unicodedata.normalize("NFC", str(content or "")).strip().lower()
    normalized = re.sub(r"\s+", " ", normalized)
    if knowledge_type:
        normalized = f"{str(knowledge_type).strip().lower()}::{normalized}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _uuid(v: Any) -> UUID:
    if isinstance(v, UUID):
        return v
    return UUID(str(v))


def _iso(v: datetime | None) -> str | None:
    if v is None:
        return None
    if v.tzinfo is None:
        v = v.replace(tzinfo=UTC)
    return v.isoformat()


def entry_to_dict(row: ProjectWikiEntry) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "section": row.section,
        "key": row.key,
        "content": row.content,
        "content_fingerprint": row.content_fingerprint,
        "memory_type": row.memory_type,
        "status": row.status,
        "confidence": float(row.confidence or 0.0),
        "source_refs": list(row.source_refs or []),
        "supersedes": row.supersedes,
        "conflicts_with": list(row.conflicts_with or []),
        "schema_version": row.schema_version,
        "created_by": row.created_by,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "unverified": row.memory_type == "ASSUMPTION" and row.status == "ACTIVE",
        "conflict": row.status == "CONFLICTED",
    }


def _snapshot(row: ProjectWikiEntry) -> dict[str, Any]:
    return entry_to_dict(row)


async def get_entry_by_fingerprint(
    db: AsyncSession, project_id: Any, fingerprint: str
) -> ProjectWikiEntry | None:
    return (
        await db.execute(
            select(ProjectWikiEntry).where(
                ProjectWikiEntry.project_id == _uuid(project_id),
                ProjectWikiEntry.content_fingerprint == fingerprint,
            )
        )
    ).scalar_one_or_none()


async def upsert_project_wiki_entry(
    db: AsyncSession,
    *,
    project_id: Any,
    section: str,
    key: str,
    content: str,
    memory_type: str = "FACT",
    confidence: float = 0.5,
    status: str = "ACTIVE",
    source_refs: list[Any] | None = None,
    created_by: str | None = None,
    supersedes: str | None = None,
    conflicts_with: list[str] | None = None,
) -> dict[str, Any]:
    if memory_type not in VALID_MEMORY_TYPES:
        raise WikiDomainError(f"未知 memory_type: {memory_type}", code="VALIDATION_ERROR", status_code=422)
    if status not in VALID_WIKI_STATUSES:
        raise WikiDomainError(f"未知 status: {status}", code="VALIDATION_ERROR", status_code=422)
    if not 0.0 <= float(confidence) <= 1.0:
        raise WikiDomainError("confidence 必须在 0~1", code="VALIDATION_ERROR", status_code=422)
    project_uuid = _uuid(project_id)
    fp = content_fingerprint(content, knowledge_type=memory_type)
    existing = await get_entry_by_fingerprint(db, project_uuid, fp)
    refs = list(source_refs or [])
    if existing is not None:
        # 相同指纹合并引用，不产生重复条目
        merged = list(existing.source_refs or [])
        for ref in refs:
            if ref not in merged:
                merged.append(ref)
        existing.source_refs = merged
        existing.updated_at = datetime.now(UTC)
        await db.flush()
        return {**entry_to_dict(existing), "deduplicated": True}
    now = datetime.now(UTC)
    row = ProjectWikiEntry(
        id=uuid4(),
        project_id=project_uuid,
        section=str(section or "general"),
        key=str(key or fp[:16]),
        content=str(content),
        content_fingerprint=fp,
        memory_type=memory_type,
        status=status,
        confidence=float(confidence),
        source_refs=refs,
        supersedes=supersedes,
        conflicts_with=list(conflicts_with or []),
        schema_version="v1",
        created_by=created_by,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.flush()
    if conflicts_with:
        for other_id in conflicts_with:
            try:
                other = await db.get(ProjectWikiEntry, _uuid(other_id))
            except (ValueError, TypeError):
                other = None
            if other is not None and other.project_id == project_uuid:
                other.status = "CONFLICTED"
                other.conflicts_with = sorted(set([*(other.conflicts_with or []), str(row.id)]))
                other.updated_at = now
                row.status = "CONFLICTED"
    db.add(
        ProjectWikiRevision(
            id=uuid4(),
            entry_id=row.id,
            revision=1,
            snapshot=_snapshot(row),
            created_at=now,
        )
    )
    await db.flush()
    return {**entry_to_dict(row), "deduplicated": False}


async def create_project_wiki_revision(
    db: AsyncSession, entry_id: Any, updates: dict[str, Any], *, actor: str | None = None
) -> dict[str, Any]:
    row = await db.get(ProjectWikiEntry, _uuid(entry_id))
    if row is None:
        raise WikiDomainError("Project Wiki 条目不存在", code="WIKI_NOT_FOUND", status_code=404)
    for field in ("content", "status", "memory_type", "confidence", "source_refs", "conflicts_with", "supersedes"):
        if field in updates and updates[field] is not None:
            setattr(row, field, updates[field])
    if "content" in updates:
        row.content_fingerprint = content_fingerprint(row.content, knowledge_type=row.memory_type)
    row.updated_at = datetime.now(UTC)
    await db.flush()
    max_rev = (
        await db.execute(select(func.coalesce(func.max(ProjectWikiRevision.revision), 0)).where(ProjectWikiRevision.entry_id == row.id))
    ).scalar_one()
    db.add(
        ProjectWikiRevision(
            id=uuid4(),
            entry_id=row.id,
            revision=int(max_rev) + 1,
            snapshot=_snapshot(row),
            created_at=row.updated_at,
        )
    )
    await db.flush()
    return entry_to_dict(row)


async def search_project_wiki(
    db: AsyncSession,
    *,
    project_id: Any,
    section: str | None = None,
    key: str | None = None,
    keyword: str | None = None,
    memory_type: str | None = None,
    status: str | None = None,
    include_history: bool = False,
    min_confidence: float | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """非向量过滤检索；默认 ACTIVE+CONFLICTED，SUPERSEDED/ARCHIVED 仅历史查询返回。"""
    stmt = select(ProjectWikiEntry).where(ProjectWikiEntry.project_id == _uuid(project_id))
    if status:
        stmt = stmt.where(ProjectWikiEntry.status == status)
    elif include_history:
        pass
    else:
        stmt = stmt.where(ProjectWikiEntry.status.in_(["ACTIVE", "CONFLICTED"]))
    if section:
        stmt = stmt.where(ProjectWikiEntry.section == section)
    if key:
        stmt = stmt.where(ProjectWikiEntry.key == key)
    if memory_type:
        stmt = stmt.where(ProjectWikiEntry.memory_type == memory_type)
    if keyword:
        pattern = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                ProjectWikiEntry.content.ilike(pattern),
                ProjectWikiEntry.key.ilike(pattern),
                ProjectWikiEntry.section.ilike(pattern),
            )
        )
    if min_confidence is not None:
        stmt = stmt.where(ProjectWikiEntry.confidence >= float(min_confidence))
    stmt = stmt.order_by(ProjectWikiEntry.updated_at.desc()).limit(int(limit))
    rows = (await db.execute(stmt)).scalars().all()
    return [entry_to_dict(r) for r in rows]


async def list_project_wiki_revisions(db: AsyncSession, entry_id: Any) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(ProjectWikiRevision)
            .where(ProjectWikiRevision.entry_id == _uuid(entry_id))
            .order_by(ProjectWikiRevision.revision.asc())
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "entry_id": str(r.entry_id),
            "revision": r.revision,
            "snapshot": dict(r.snapshot or {}),
            "created_at": _iso(r.created_at),
        }
        for r in rows
    ]


# ── Knowledge Nomination ────────────────────────────────────────────────


def nomination_to_dict(row: KnowledgeNomination, sources: list[KnowledgeNominationSource] | None = None) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "content_fingerprint": row.content_fingerprint,
        "knowledge_type": row.knowledge_type,
        "title": row.title,
        "content": row.content,
        "payload": dict(row.payload or {}),
        "status": row.status,
        "approval_batch_id": row.approval_batch_id,
        "submitted_by": row.submitted_by,
        "submitted_at": _iso(row.submitted_at),
        "processing_status": dict(row.processing_status or {}),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "sources": [
            {
                "id": str(s.id),
                "source_type": s.source_type,
                "session_id": s.session_id,
                "run_id": s.run_id,
                "actor": s.actor,
                "source_refs": list(s.source_refs or []),
                "created_at": _iso(s.created_at),
            }
            for s in (sources or [])
        ],
    }


async def create_nomination(
    db: AsyncSession,
    *,
    project_id: Any,
    title: str,
    content: str,
    knowledge_type: str = "constraint",
    payload: dict[str, Any] | None = None,
    source_type: str = "USER",
    session_id: Any | None = None,
    run_id: Any | None = None,
    actor: str | None = None,
    source_refs: list[Any] | None = None,
) -> dict[str, Any]:
    if source_type not in {"AGENT", "USER", "FINALIZATION"}:
        raise WikiDomainError("source_type 非法", code="VALIDATION_ERROR", status_code=422)
    if not str(content or "").strip():
        raise WikiDomainError("提名内容不能为空", code="VALIDATION_ERROR", status_code=422)
    project_uuid = _uuid(project_id)
    fp = content_fingerprint(content, knowledge_type=knowledge_type)
    existing = (
        await db.execute(
            select(KnowledgeNomination).where(
                KnowledgeNomination.project_id == project_uuid,
                KnowledgeNomination.content_fingerprint == fp,
            )
        )
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    if existing is not None:
        source = KnowledgeNominationSource(
            id=uuid4(),
            nomination_id=existing.id,
            source_type=source_type,
            session_id=str(session_id) if session_id else None,
            run_id=str(run_id) if run_id else None,
            actor=actor,
            source_refs=list(source_refs or []),
            created_at=now,
        )
        db.add(source)
        db.add(
            KnowledgeNominationDuplicate(
                id=uuid4(),
                nomination_id=existing.id,
                reason="same_fingerprint_merged_source",
                created_at=now,
            )
        )
        await db.flush()
        sources = (
            await db.execute(
                select(KnowledgeNominationSource).where(KnowledgeNominationSource.nomination_id == existing.id)
            )
        ).scalars().all()
        return {**nomination_to_dict(existing, list(sources)), "deduplicated": True}
    row = KnowledgeNomination(
        id=uuid4(),
        project_id=project_uuid,
        content_fingerprint=fp,
        knowledge_type=str(knowledge_type),
        title=str(title or content[:80]),
        content=str(content),
        payload=dict(payload or {}),
        status="pending",
        submitted_by=actor,
        processing_status={},
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.flush()
    source = KnowledgeNominationSource(
        id=uuid4(),
        nomination_id=row.id,
        source_type=source_type,
        session_id=str(session_id) if session_id else None,
        run_id=str(run_id) if run_id else None,
        actor=actor,
        source_refs=list(source_refs or []),
        created_at=now,
    )
    db.add(source)
    await db.flush()
    return {**nomination_to_dict(row, [source]), "deduplicated": False}


async def submit_nomination(
    db: AsyncSession,
    nomination_id: Any,
    *,
    approval_batch_id: str | None = None,
    actor: str | None = None,
) -> dict[str, Any]:
    row = await db.get(KnowledgeNomination, _uuid(nomination_id))
    if row is None:
        raise WikiDomainError("提名不存在", code="NOMINATION_NOT_FOUND", status_code=404)
    if row.status in {"approved", "completed"}:
        raise WikiDomainError("提名已完成，禁止补充修改", code="NOMINATION_CLOSED", status_code=409)
    row.status = "submitted"
    row.approval_batch_id = approval_batch_id
    row.submitted_by = actor or row.submitted_by
    row.submitted_at = datetime.now(UTC)
    row.processing_status = {**dict(row.processing_status or {}), "approval": "pending_review"}
    row.updated_at = datetime.now(UTC)
    await db.flush()
    return nomination_to_dict(row)


async def update_nomination_processing(
    db: AsyncSession,
    nomination_id: Any,
    *,
    stage: str,
    status: str,
    error: str | None = None,
    approval_batch_id: str | None = None,
) -> dict[str, Any]:
    row = await db.get(KnowledgeNomination, _uuid(nomination_id))
    if row is None:
        raise WikiDomainError("提名不存在", code="NOMINATION_NOT_FOUND", status_code=404)
    processing = dict(row.processing_status or {})
    processing[stage] = {"status": status, "error": error, "updated_at": datetime.now(UTC).isoformat()}
    row.processing_status = processing
    if approval_batch_id:
        row.approval_batch_id = approval_batch_id
    if status == "failed":
        row.status = "failed"
    elif all(processing.get(s, {}).get("status") == "succeeded" for s in ("approval", "written", "indexed", "cognition_build", "reconcile")):
        row.status = "completed"
    row.updated_at = datetime.now(UTC)
    await db.flush()
    return nomination_to_dict(row)


async def list_nominations(
    db: AsyncSession, project_id: Any, *, status: str | None = None, limit: int = 50
) -> list[dict[str, Any]]:
    stmt = select(KnowledgeNomination).where(KnowledgeNomination.project_id == _uuid(project_id))
    if status:
        stmt = stmt.where(KnowledgeNomination.status == status)
    stmt = stmt.order_by(KnowledgeNomination.created_at.desc()).limit(int(limit))
    rows = (await db.execute(stmt)).scalars().all()
    result = []
    for row in rows:
        sources = (
            await db.execute(
                select(KnowledgeNominationSource).where(KnowledgeNominationSource.nomination_id == row.id)
            )
        ).scalars().all()
        result.append(nomination_to_dict(row, list(sources)))
    return result


# ── Consumption ─────────────────────────────────────────────────────────


async def record_knowledge_consumption(
    db: AsyncSession,
    *,
    knowledge_id: str,
    project_id: Any,
    session_id: str | None = None,
    run_id: str | None = None,
    consumer_type: str = "tool_return",
) -> dict[str, Any]:
    existing = (
        await db.execute(
            select(KnowledgeConsumption).where(
                KnowledgeConsumption.knowledge_id == str(knowledge_id),
                KnowledgeConsumption.project_id == _uuid(project_id),
                KnowledgeConsumption.session_id == (str(session_id) if session_id else None),
                KnowledgeConsumption.run_id == (str(run_id) if run_id else None),
                KnowledgeConsumption.consumer_type == consumer_type,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        existing.reference_count = int(existing.reference_count or 0) + 1
        existing.referenced_at = datetime.now(UTC)
        await db.flush()
        return {"id": str(existing.id), "reference_count": existing.reference_count}
    row = KnowledgeConsumption(
        id=uuid4(),
        knowledge_id=str(knowledge_id),
        project_id=_uuid(project_id),
        session_id=str(session_id) if session_id else None,
        run_id=str(run_id) if run_id else None,
        consumer_type=consumer_type,
        reference_count=1,
    )
    db.add(row)
    await db.flush()
    return {"id": str(row.id), "reference_count": 1}
