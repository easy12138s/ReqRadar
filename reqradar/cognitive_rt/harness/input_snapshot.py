"""RunInputSnapshot：不可变输入快照（认知版本、两级 Wiki 快照、证据与 Revision 引用）。"""

from __future__ import annotations

import inspect
import os
from typing import Any
from uuid import UUID, uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.domain import run as run_service
from reqradar.cognitive_rt.domain.models import Artifact, ArtifactRevision, RunInputSnapshot
from reqradar.kernel.models import CognitiveSession, EvidenceRecord, RuntimeWiki, RuntimeWikiEntry


async def fetch_cognition_version(project_id: Any) -> int:
    base = os.environ.get("INGESTION_SERVICE_URL", "http://localhost:8007").rstrip("/")
    key = os.environ.get("INTERNAL_API_KEY", "dev-internal-key")
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{base}/internal/v2/projects/{project_id}/cognition/version",
                headers={"X-Internal-API-Key": key},
            )
            if resp.status_code == 200:
                return int(resp.json().get("version_no") or 0)
    except Exception:  # noqa: BLE001 - 下游不可用时降级 0，不阻塞 Run
        pass
    return 0


async def build_run_input_snapshot(
    db: AsyncSession,
    *,
    run_id: Any,
    session_row: CognitiveSession,
    cognition_version: int | None = None,
    project_wiki_search: Any | None = None,
) -> dict[str, Any]:
    session_uuid = session_row.session_id
    project_id = session_row.project_id
    if cognition_version is None:
        cognition_version = await fetch_cognition_version(project_id) if project_id else 0
    # Session Wiki 快照：保存条目内容事实快照，而非仅 ID
    wiki = (
        await db.execute(select(RuntimeWiki).where(RuntimeWiki.session_id == session_uuid))
    ).scalar_one_or_none()
    session_wiki_snapshot: dict[str, Any] = {"revision": int(wiki.revision or 0) if wiki else 0, "entries": []}
    if wiki is not None:
        entries = (
            await db.execute(select(RuntimeWikiEntry).where(RuntimeWikiEntry.wiki_id == wiki.id))
        ).scalars().all()
        session_wiki_snapshot["entries"] = [
            {
                "id": str(e.id),
                "section": e.section,
                "key": e.key,
                "content": e.content,
                "memory_type": str(getattr(e, "memory_type", None) or "FACT"),
                "status": str(e.status or "ACTIVE"),
                "confidence": float(e.confidence or 0.0),
                "source_refs": list(e.source_refs or []),
            }
            for e in entries
        ]
    # Project Wiki 快照：通过 knowledge-service 非向量过滤检索获取条目内容快照
    project_wiki_snapshot: dict[str, Any] = {"cognition_version": int(cognition_version), "entries": []}
    if project_wiki_search is not None:
        res = project_wiki_search(project_id=str(project_id))
        if inspect.isawaitable(res):
            res = await res
        if isinstance(res, dict):
            project_wiki_snapshot["entries"] = list(res.get("items") or res.get("entries") or [])
        elif isinstance(res, list):
            project_wiki_snapshot["entries"] = list(res)
    # 证据与当前 Revision 引用快照
    evidence_rows = (
        await db.execute(select(EvidenceRecord).where(EvidenceRecord.session_id == session_uuid))
    ).scalars().all()
    evidence_refs = [
        {"evidence_id": e.id, "type": e.type, "content_hash": __import__("hashlib").sha256(str(e.content).encode()).hexdigest()}
        for e in evidence_rows
    ]
    artifacts = (
        await db.execute(select(Artifact).where(Artifact.session_id == session_uuid))
    ).scalars().all()
    revision_refs = []
    for art in artifacts:
        if art.current_revision_id:
            rev = await db.get(ArtifactRevision, art.current_revision_id)
            if rev is not None:
                revision_refs.append(
                    {
                        "artifact_id": str(art.id),
                        "artifact_type": art.artifact_type,
                        "revision_id": str(rev.id),
                        "revision_no": int(rev.revision_no),
                        "template_key": rev.template_key,
                        "template_version": rev.template_version,
                        "content_hash": __import__("hashlib").sha256(str(rev.content).encode()).hexdigest(),
                    }
                )
    existing = (
        await db.execute(select(RunInputSnapshot).where(RunInputSnapshot.run_id == run_service._uuid(run_id)))
    ).scalar_one_or_none()
    if existing is not None:
        return {
            "id": str(existing.id), "run_id": str(existing.run_id), "session_id": str(existing.session_id),
            "cognition_version": existing.cognition_version,
            "project_wiki_snapshot": dict(existing.project_wiki_snapshot or {}),
            "session_wiki_snapshot": dict(existing.session_wiki_snapshot or {}),
            "evidence_refs": list(existing.evidence_refs or []),
            "artifact_revision_refs": list(existing.artifact_revision_refs or []),
        }
    row = RunInputSnapshot(
        id=uuid4(),
        run_id=run_service._uuid(run_id),
        session_id=session_uuid,
        cognition_version=int(cognition_version or 0),
        project_wiki_snapshot=project_wiki_snapshot,
        session_wiki_snapshot=session_wiki_snapshot,
        evidence_refs=evidence_refs,
        artifact_revision_refs=revision_refs,
    )
    db.add(row)
    run_row = await run_service.get_run_row(db, run_id)
    run_row.input_snapshot_id = row.id
    await db.flush()
    return {
        "id": str(row.id),
        "run_id": str(row.run_id),
        "session_id": str(row.session_id),
        "cognition_version": row.cognition_version,
        "project_wiki_snapshot": row.project_wiki_snapshot,
        "session_wiki_snapshot": row.session_wiki_snapshot,
        "evidence_refs": row.evidence_refs,
        "artifact_revision_refs": row.artifact_revision_refs,
    }
