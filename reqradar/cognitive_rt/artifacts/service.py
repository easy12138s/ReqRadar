"""Artifact / ArtifactRevision 领域服务：追加式、CAS 冲突、历史不可变。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.domain.audit import write_audit
from reqradar.cognitive_rt.domain.enums import ArtifactStatus, ArtifactType, QualityStatus
from reqradar.cognitive_rt.domain.session import ensure_session_writable
from reqradar.cognitive_rt.domain.state_machines import StateTransitionError
from reqradar.cognitive_rt.domain.models import Artifact, ArtifactRevision, QualityCheck, QualityOverride
from reqradar.kernel.models import CognitiveSession


class ArtifactError(Exception):
    def __init__(self, message: str, *, code: str = "ARTIFACT_ERROR", status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class RevisionConflictError(ArtifactError):
    def __init__(self, expected: Any, current: Any) -> None:
        super().__init__(
            f"Revision 冲突：期望父版本 {expected}，当前为 {current}",
            code="REVISION_CONFLICT",
            status_code=409,
        )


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


def revision_to_dict(row: ArtifactRevision) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "artifact_id": str(row.artifact_id),
        "session_id": str(row.session_id) if row.session_id else None,
        "revision_no": int(row.revision_no),
        "parent_revision_id": str(row.parent_revision_id) if row.parent_revision_id else None,
        "content": row.content,
        "metadata": dict(row.metadata_ or {}),
        "source_run_id": str(row.source_run_id) if row.source_run_id else None,
        "source_type": row.source_type,
        "validation_status": row.validation_status,
        "quality_status": row.quality_status,
        "created_by": row.created_by,
        "created_at": _iso(row.created_at),
        "schema_version": row.schema_version,
        "template_key": row.template_key,
        "template_version": row.template_version,
        "run_result_id": str(row.run_result_id) if row.run_result_id else None,
        "frozen_at": _iso(row.frozen_at),
    }


def artifact_to_dict(row: Artifact, current: ArtifactRevision | None = None) -> dict[str, Any]:
    data = {
        "id": str(row.id),
        "session_id": str(row.session_id),
        "artifact_type": row.artifact_type,
        "current_revision_id": str(row.current_revision_id) if row.current_revision_id else None,
        "status": row.status,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }
    if current is not None:
        data["current_revision"] = revision_to_dict(current)
    return data


async def get_or_create_artifact(
    db: AsyncSession, session_row: CognitiveSession, artifact_type: str
) -> Artifact:
    if artifact_type not in {t.value for t in ArtifactType}:
        raise ArtifactError(f"未知 Artifact 类型: {artifact_type}", code="VALIDATION_ERROR", status_code=422)
    row = (
        await db.execute(
            select(Artifact).where(
                Artifact.session_id == session_row.session_id,
                Artifact.artifact_type == artifact_type,
            )
        )
    ).scalar_one_or_none()
    if row is not None:
        return row
    row = Artifact(
        id=uuid4(),
        session_id=session_row.session_id,
        artifact_type=artifact_type,
        status=ArtifactStatus.ACTIVE.value,
    )
    db.add(row)
    await db.flush()
    return row


async def create_revision(
    db: AsyncSession,
    *,
    artifact_id: Any,
    content: str,
    session_row: CognitiveSession | None = None,
    expected_parent_revision_id: Any | None = None,
    parent_revision_id: Any | None = None,
    source_run_id: Any | None = None,
    source_type: str = "agent",
    created_by: str | None = None,
    metadata: dict[str, Any] | None = None,
    template_key: str | None = None,
    template_version: str | None = None,
    run_result_id: Any | None = None,
    quality_status: str = QualityStatus.PENDING.value,
    validation_status: str = "PENDING",
    schema_version: str = "v1",
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    artifact = await db.get(Artifact, _uuid(artifact_id))
    if artifact is None:
        raise ArtifactError("Artifact 不存在", code="ARTIFACT_NOT_FOUND", status_code=404)
    if artifact.status == ArtifactStatus.FROZEN.value:
        raise ArtifactError("Artifact 已冻结，拒绝修改", code="ARTIFACT_FROZEN", status_code=409)
    if session_row is None:
        session_row = await db.get(CognitiveSession, artifact.session_id)
    if session_row is not None:
        ensure_session_writable(session_row, action="创建 ArtifactRevision")
    current_id = artifact.current_revision_id
    if expected_parent_revision_id is not None:
        expected = _uuid(expected_parent_revision_id)
        if current_id != expected:
            raise RevisionConflictError(expected_parent_revision_id, current_id)
    max_no = (
        await db.execute(
            select(func.coalesce(func.max(ArtifactRevision.revision_no), 0)).where(
                ArtifactRevision.artifact_id == artifact.id
            )
        )
    ).scalar_one()
    row = ArtifactRevision(
        id=uuid4(),
        artifact_id=artifact.id,
        session_id=artifact.session_id,
        revision_no=int(max_no) + 1,
        parent_revision_id=_uuid(parent_revision_id) if parent_revision_id else current_id,
        content=str(content or ""),
        metadata_=dict(metadata or {}),
        source_run_id=_uuid(source_run_id) if source_run_id else None,
        source_type=source_type,
        validation_status=validation_status,
        quality_status=quality_status,
        created_by=created_by,
        schema_version=schema_version,
        template_key=template_key,
        template_version=template_version,
        run_result_id=_uuid(run_result_id) if run_result_id else None,
    )
    db.add(row)
    await db.flush()
    artifact.current_revision_id = row.id
    artifact.updated_at = datetime.now(UTC)
    await db.flush()
    await write_audit(
        db,
        actor=str(created_by or "system"),
        action="artifact_revision.create",
        target_type="artifact_revision",
        target_id=row.id,
        project_id=session_row.project_id if session_row is not None else None,
        session_id=artifact.session_id,
        idempotency_key=idempotency_key,
        context={"artifact_id": str(artifact.id), "revision_no": row.revision_no},
    )
    return revision_to_dict(row)


async def list_artifacts(db: AsyncSession, session_id: Any) -> list[dict[str, Any]]:
    rows = (
        await db.execute(select(Artifact).where(Artifact.session_id == _uuid(session_id)))
    ).scalars().all()
    result = []
    for row in rows:
        current = (
            await db.get(ArtifactRevision, row.current_revision_id) if row.current_revision_id else None
        )
        result.append(artifact_to_dict(row, current))
    return result


async def list_revisions(db: AsyncSession, artifact_id: Any) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(ArtifactRevision)
            .where(ArtifactRevision.artifact_id == _uuid(artifact_id))
            .order_by(ArtifactRevision.revision_no.asc())
        )
    ).scalars().all()
    return [revision_to_dict(r) for r in rows]


async def get_revision(db: AsyncSession, revision_id: Any) -> dict[str, Any]:
    row = await db.get(ArtifactRevision, _uuid(revision_id))
    if row is None:
        raise ArtifactError("ArtifactRevision 不存在", code="REVISION_NOT_FOUND", status_code=404)
    return revision_to_dict(row)


async def freeze_session_artifacts(db: AsyncSession, session_id: Any) -> int:
    session_uuid = _uuid(session_id)
    now = datetime.now(UTC)
    artifacts = (
        await db.execute(select(Artifact).where(Artifact.session_id == session_uuid))
    ).scalars().all()
    revisions = (
        await db.execute(select(ArtifactRevision).where(ArtifactRevision.session_id == session_uuid))
    ).scalars().all()
    for artifact in artifacts:
        artifact.status = ArtifactStatus.FROZEN.value
        artifact.updated_at = now
    for rev in revisions:
        if rev.frozen_at is None:
            rev.frozen_at = now
    await db.flush()
    return len(artifacts)


async def create_quality_check(
    db: AsyncSession,
    *,
    revision_id: Any,
    layer: str,
    status: str,
    findings: list[dict[str, Any]] | None = None,
    input_snapshot: dict[str, Any] | None = None,
    output_snapshot: dict[str, Any] | None = None,
    model_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row = QualityCheck(
        id=uuid4(),
        revision_id=_uuid(revision_id),
        layer=layer,
        status=status,
        findings=list(findings or []),
        input_snapshot=dict(input_snapshot or {}),
        output_snapshot=dict(output_snapshot or {}),
        model_meta=dict(model_meta or {}),
    )
    db.add(row)
    await db.flush()
    return {
        "id": str(row.id),
        "revision_id": str(row.revision_id),
        "layer": row.layer,
        "status": row.status,
        "findings": list(row.findings or []),
        "input_snapshot": dict(row.input_snapshot or {}),
        "output_snapshot": dict(row.output_snapshot or {}),
        "model_meta": row.model_meta,
        "created_at": _iso(row.created_at),
    }


async def apply_override(
    db: AsyncSession,
    *,
    revision_id: Any,
    actor: str,
    reason: str,
    quality_check_id: Any | None = None,
) -> dict[str, Any]:
    revision = await db.get(ArtifactRevision, _uuid(revision_id))
    if revision is None:
        raise ArtifactError("Revision 不存在", code="REVISION_NOT_FOUND", status_code=404)
    checks = (
        await db.execute(
            select(QualityCheck)
            .where(QualityCheck.revision_id == revision.id)
            .order_by(QualityCheck.created_at.desc())
        )
    ).scalars().all()
    if any(c.layer == "DETERMINISTIC" and c.status == "FAIL" for c in checks):
        raise ArtifactError("硬性确定性检查失败不可覆盖", code="HARD_CHECK_FAILED", status_code=409)
    semantic_fail = next((c for c in checks if c.layer == "SEMANTIC" and c.status in ("FAIL", "WARN")), None)
    if semantic_fail is None:
        raise ArtifactError("不存在可覆盖的语义警告", code="NO_SEMANTIC_WARNING", status_code=409)
    row = QualityOverride(
        id=uuid4(),
        revision_id=revision.id,
        quality_check_id=_uuid(quality_check_id) if quality_check_id else semantic_fail.id,
        actor=actor,
        reason=reason,
        original_status=semantic_fail.status,
        overridden_status="OVERRIDDEN",
    )
    db.add(row)
    revision.quality_status = QualityStatus.OVERRIDDEN.value
    await db.flush()
    return {
        "id": str(row.id),
        "revision_id": str(revision.id),
        "actor": row.actor,
        "reason": row.reason,
        "original_status": row.original_status,
        "overridden_status": row.overridden_status,
        "created_at": _iso(row.created_at),
    }
