"""Session Finalization：用户触发、7 阶段记录、租约/重启恢复、一致性完成事务。"""

from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta
from typing import Any, Callable
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.artifacts import service as artifact_service
from reqradar.cognitive_rt.domain import conversation as conv_service
from reqradar.cognitive_rt.domain import run as run_service
from reqradar.cognitive_rt.domain import session as session_service
from reqradar.cognitive_rt.domain.audit import write_audit
from reqradar.cognitive_rt.domain.enums import (
    CORE_FINALIZATION_STAGES,
    AnalysisSessionStatus as SS,
    ConversationStatus,
    FinalizationStageName,
    FinalizationStatus,
    RunStatus,
)
from reqradar.cognitive_rt.domain.models import (
    Artifact,
    ArtifactRevision,
    Finalization,
    FinalizationStage,
    Notification,
)
from reqradar.cognitive_rt.domain.state_machines import StateTransitionError
from reqradar.kernel.models import (
    AnalysisRunRecord,
    CognitiveSession,
    RuntimeWiki,
)


class FinalizationError(Exception):
    def __init__(self, message: str, *, code: str = "FINALIZATION_ERROR", status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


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


def _as_utc(v: datetime) -> datetime:
    return v.replace(tzinfo=UTC) if v.tzinfo is None else v


def finalization_to_dict(row: Finalization, stages: list[FinalizationStage] | None = None) -> dict[str, Any]:
    data = {
        "id": str(row.id),
        "session_id": str(row.session_id),
        "status": row.status,
        "operation_id": row.operation_id,
        "idempotency_key": row.idempotency_key,
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
        "created_at": _iso(row.created_at),
    }
    if stages is not None:
        data["stages"] = [
            {
                "id": str(s.id),
                "stage": s.stage,
                "status": s.status,
                "attempt": int(s.attempt or 0),
                "started_at": _iso(s.started_at),
                "finished_at": _iso(s.finished_at),
                "error": s.error,
                "output": dict(s.output or {}),
            }
            for s in sorted(stages, key=lambda x: list(FinalizationStageName).index(FinalizationStageName(x.stage)) if x.stage in {e.value for e in FinalizationStageName} else 99)
        ]
    return data


async def get_finalization(db: AsyncSession, finalization_id: Any) -> dict[str, Any]:
    row = await db.get(Finalization, _uuid(finalization_id))
    if row is None:
        raise FinalizationError("Finalization 不存在", code="FINALIZATION_NOT_FOUND", status_code=404)
    stages = (
        await db.execute(select(FinalizationStage).where(FinalizationStage.finalization_id == row.id))
    ).scalars().all()
    return finalization_to_dict(row, list(stages))


async def get_session_finalization(db: AsyncSession, session_id: Any) -> dict[str, Any] | None:
    row = (
        await db.execute(
            select(Finalization)
            .where(Finalization.session_id == _uuid(session_id))
            .order_by(Finalization.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    return await get_finalization(db, row.id)


async def trigger_finalization(
    db: AsyncSession,
    session_row: CognitiveSession,
    *,
    actor: str,
    idempotency_key: str | None = None,
    reason: str = "user",
) -> dict[str, Any]:
    # 锁住 Session 行并读取最新状态，保证并发触发只有一个能进入创建流程
    locked = await db.execute(
        select(CognitiveSession)
        .where(CognitiveSession.session_id == session_row.session_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    session_row = locked.scalar_one_or_none() or session_row
    # 同幂等键/已 FINALIZING/COMPLETED：返回同一操作，不启动第二套
    if idempotency_key:
        existing = (
            await db.execute(
                select(Finalization).where(Finalization.idempotency_key == idempotency_key)
            )
        ).scalar_one_or_none()
        if existing is not None:
            return await get_finalization(db, existing.id)
    if session_row.status in (SS.FINALIZING.value, SS.COMPLETED.value):
        existing = (
            await db.execute(
                select(Finalization)
                .where(Finalization.session_id == session_row.session_id)
                .order_by(Finalization.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing is not None and session_row.status == SS.FINALIZING.value:
            return await get_finalization(db, existing.id)
        raise FinalizationError("Session 已完成或正在固化", code="SESSION_READ_ONLY", status_code=409)
    if session_row.status not in (
        SS.ACTIVE.value,
        SS.REVIEWABLE.value,
        SS.NEEDS_ATTENTION.value,
        SS.FINALIZATION_FAILED.value,
    ):
        raise FinalizationError(f"当前状态 {session_row.status} 不允许触发 Finalization", code="STATE_CONFLICT", status_code=409)
    active = await run_service.list_active_runs(db, session_row.session_id)
    if active:
        raise FinalizationError(
            f"存在活跃 Run（{active[0].id}，{active[0].status}），请等待完成或取消后再固化",
            code="ACTIVE_RUN_EXISTS",
            status_code=409,
        )
    report = (
        await db.execute(
            select(Artifact).where(
                Artifact.session_id == session_row.session_id,
                Artifact.artifact_type == "REPORT",
            )
        )
    ).scalar_one_or_none()
    if report is None or report.current_revision_id is None:
        raise FinalizationError("缺少核心 Report 产物，无法完成", code="REPORT_MISSING", status_code=409)
    current_rev = await db.get(ArtifactRevision, report.current_revision_id)
    if current_rev is None:
        raise FinalizationError("Report 当前 Revision 不存在", code="REPORT_MISSING", status_code=409)
    if (current_rev.quality_status or "PENDING") not in ("PASS", "WARN", "OVERRIDDEN"):
        raise FinalizationError("Report 质量门禁未通过，无法完成", code="QUALITY_GATE_NOT_PASSED", status_code=409)

    now = datetime.now(UTC)
    finalization_id = uuid4()
    row = Finalization(
        id=finalization_id,
        session_id=session_row.session_id,
        status=FinalizationStatus.PENDING.value,
        operation_id=f"finalize:{finalization_id}",
        idempotency_key=idempotency_key,
        created_at=now,
    )
    db.add(row)
    await db.flush()
    for stage in FinalizationStageName:
        db.add(
            FinalizationStage(
                id=uuid4(),
                finalization_id=finalization_id,
                stage=stage.value,
                status="PENDING",
                attempt=0,
                output={},
            )
        )
    if session_row.status != SS.FINALIZING.value:
        await session_service.transition_session(
            db, session_row.session_id, SS.FINALIZING.value, reason=f"Finalization 触发（{reason}）", actor=actor
        )
    conv = await conv_service.get_conversation_by_session(db, session_row.session_id)
    if conv.status == ConversationStatus.OPEN.value:
        await conv_service.transition_conversation(db, conv.id, ConversationStatus.CLOSING.value)
    await write_audit(
        db,
        actor=actor,
        action="finalization.trigger",
        target_type="finalization",
        target_id=finalization_id,
        project_id=session_row.project_id,
        session_id=session_row.session_id,
        idempotency_key=idempotency_key,
        reason=reason,
    )
    await db.flush()
    return await get_finalization(db, finalization_id)


async def _set_stage(db: AsyncSession, stage_row: FinalizationStage, status: str, *, error: str | None = None, output: dict | None = None) -> None:
    now = datetime.now(UTC)
    if status == "RUNNING":
        stage_row.started_at = now
        stage_row.finished_at = None
        stage_row.attempt = int(stage_row.attempt or 0) + 1
        stage_row.error = None
    else:
        stage_row.finished_at = now
        if error:
            stage_row.error = error
        if output is not None:
            stage_row.output = dict(output)
    stage_row.status = status
    await db.flush()


async def execute_finalization(
    db_factory,
    finalization_id: Any,
    *,
    project_wiki_processor: Callable[..., Any] | None = None,
    candidate_detector: Callable[..., Any] | None = None,
    usage_aggregator: Callable[..., Any] | None = None,
    lease_owner: str = "finalization-worker",
    lease_seconds: int = 120,
    resume: bool = True,
) -> dict[str, Any]:
    """按阶段执行 Finalization；跳过已成功阶段，核心失败转 FINALIZATION_FAILED，非核心失败不阻塞。"""
    fin_id = _uuid(finalization_id)
    async with db_factory() as db:
        fin = (
            await db.execute(
                select(Finalization)
                .where(Finalization.id == fin_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if fin is None:
            raise FinalizationError("Finalization 不存在", code="FINALIZATION_NOT_FOUND", status_code=404)
        now = datetime.now(UTC)
        if fin.status == FinalizationStatus.SUCCEEDED.value:
            # SUCCEEDED 且 lease_expires_at 非空 = 存在非核心失败阶段待到期重试；其余情况直接返回
            due_retry = fin.lease_expires_at is not None and _as_utc(fin.lease_expires_at) <= now
            if not due_retry:
                return await get_finalization(db, fin.id)
        elif fin.status == FinalizationStatus.RUNNING.value:
            if not resume or fin.lease_expires_at is None or _as_utc(fin.lease_expires_at) > now:
                raise FinalizationError("Finalization 正在执行", code="STATE_CONFLICT", status_code=409)
        elif fin.status == FinalizationStatus.PENDING.value and fin.lease_expires_at is not None and _as_utc(fin.lease_expires_at) > now:
            raise FinalizationError("Finalization 重试退避中", code="STATE_CONFLICT", status_code=409)
        fin.status = FinalizationStatus.RUNNING.value
        fin.lease_owner = lease_owner
        fin.lease_expires_at = now + timedelta(seconds=lease_seconds)
        fin.started_at = fin.started_at or now
        session_row = await db.get(CognitiveSession, fin.session_id)
        if session_row is not None and session_row.status == SS.FINALIZATION_FAILED.value:
            await session_service.transition_session(
                db, session_row.session_id, SS.FINALIZING.value, reason="恢复 Finalization", actor=lease_owner
            )
        await db.flush()
        await db.commit()

    for stage_name in (s.value for s in FinalizationStageName):
        async with db_factory() as db:
            fin = await db.get(Finalization, fin_id)
            stage_row = (
                await db.execute(
                    select(FinalizationStage).where(
                        FinalizationStage.finalization_id == fin_id,
                        FinalizationStage.stage == stage_name,
                    )
                )
            ).scalar_one_or_none()
            if stage_row is None:
                stage_row = FinalizationStage(id=uuid4(), finalization_id=fin_id, stage=stage_name, status="PENDING")
                db.add(stage_row)
                await db.flush()
            if stage_row.status == "SUCCEEDED":
                continue
            session_row = await db.get(CognitiveSession, fin.session_id)
            if session_row is None:
                raise FinalizationError("Session 不存在", code="SESSION_NOT_FOUND", status_code=404)
            fin.lease_owner = lease_owner
            fin.lease_expires_at = datetime.now(UTC) + timedelta(seconds=lease_seconds)
            await _set_stage(db, stage_row, "RUNNING")
            await db.commit()

            try:
                output: dict[str, Any] = {}
                if stage_name == FinalizationStageName.REPORT_VALIDATION.value:
                    report = (
                        await db.execute(
                            select(Artifact).where(
                                Artifact.session_id == session_row.session_id,
                                Artifact.artifact_type == "REPORT",
                            )
                        )
                    ).scalar_one_or_none()
                    if report is None or report.current_revision_id is None:
                        raise FinalizationError("缺少核心 Report", code="REPORT_MISSING", status_code=409)
                    rev = await db.get(ArtifactRevision, report.current_revision_id)
                    if rev is None or (rev.quality_status or "PENDING") not in ("PASS", "WARN", "OVERRIDDEN"):
                        raise FinalizationError("Report 质量门禁未通过", code="QUALITY_GATE_NOT_PASSED", status_code=409)
                    output = {"revision_id": str(rev.id), "revision_no": rev.revision_no, "quality_status": rev.quality_status}
                elif stage_name == FinalizationStageName.ARTIFACT_FREEZE.value:
                    count = await artifact_service.freeze_session_artifacts(db, session_row.session_id)
                    output = {"frozen_artifacts": count}
                elif stage_name == FinalizationStageName.SESSION_WIKI_FREEZE.value:
                    wiki = (
                        await db.execute(select(RuntimeWiki).where(RuntimeWiki.session_id == session_row.session_id))
                    ).scalar_one_or_none()
                    if wiki is not None:
                        if wiki.frozen_at is None:
                            wiki.frozen_at = datetime.now(UTC)
                            wiki.updated_at = wiki.frozen_at
                        output = {"wiki_id": str(wiki.id), "revision": int(wiki.revision or 0), "frozen": True}
                    else:
                        output = {"frozen": False, "reason": "no_session_wiki"}
                elif stage_name == FinalizationStageName.PROJECT_WIKI_PROCESSING.value:
                    if project_wiki_processor is not None:
                        res = project_wiki_processor(db=db, session_row=session_row)
                        if inspect.isawaitable(res):
                            res = await res
                        output = dict(res or {})
                    else:
                        output = {"processed": 0}
                elif stage_name == FinalizationStageName.KNOWLEDGE_CANDIDATE_DETECTION.value:
                    if candidate_detector is not None:
                        res = candidate_detector(db=db, session_row=session_row)
                        if inspect.isawaitable(res):
                            res = await res
                        output = dict(res or {})
                    else:
                        output = {"candidates": 0}
                elif stage_name == FinalizationStageName.USAGE_AGGREGATION.value:
                    if usage_aggregator is not None:
                        res = usage_aggregator(db=db, session_row=session_row)
                        if inspect.isawaitable(res):
                            res = await res
                        output = dict(res or {})
                    else:
                        rows = (
                            await db.execute(
                                select(AnalysisRunRecord).where(AnalysisRunRecord.session_id == session_row.session_id)
                            )
                        ).scalars().all()
                        output = {
                            "runs": len(rows),
                            "calls": sum(int(r.call_count or 0) for r in rows),
                            "usage": {},
                            "cost_total": {},
                        }
                elif stage_name == FinalizationStageName.SESSION_COMPLETION.value:
                    # 完成事务：Session / Conversation / Artifact / Wiki 一致
                    if session_row.status == SS.FINALIZATION_FAILED.value:
                        await session_service.transition_session(
                            db, session_row.session_id, SS.FINALIZING.value, reason="重试固化", actor=lease_owner
                        )
                    if session_row.status == SS.FINALIZING.value:
                        await session_service.transition_session(
                            db, session_row.session_id, SS.COMPLETED.value, reason="Finalization 完成", actor=lease_owner
                        )
                    await artifact_service.freeze_session_artifacts(db, session_row.session_id)
                    wiki = (
                        await db.execute(select(RuntimeWiki).where(RuntimeWiki.session_id == session_row.session_id))
                    ).scalar_one_or_none()
                    if wiki is not None and wiki.frozen_at is None:
                        wiki.frozen_at = datetime.now(UTC)
                    conv = await conv_service.get_conversation_by_session(db, session_row.session_id)
                    if conv.status != ConversationStatus.CLOSED.value:
                        if conv.status == ConversationStatus.OPEN.value:
                            await conv_service.transition_conversation(db, conv.id, ConversationStatus.CLOSING.value)
                        await conv_service.transition_conversation(db, conv.id, ConversationStatus.CLOSED.value)
                    db.add(
                        Notification(
                            notification_id=uuid4(),
                            recipient_user_id=str(session_row.user_id) if session_row.user_id else None,
                            project_id=session_row.project_id,
                            session_id=session_row.session_id,
                            notification_type="SESSION_COMPLETED",
                            payload={"session_id": str(session_row.session_id), "status": "COMPLETED"},
                        )
                    )
                    fin = await db.get(Finalization, fin_id)
                    fin.status = FinalizationStatus.SUCCEEDED.value
                    fin.finished_at = datetime.now(UTC)
                    fin.lease_owner = None
                    fin.lease_expires_at = None
                    stage_row = await db.get(FinalizationStage, stage_row.id)
                    await _set_stage(db, stage_row, "SUCCEEDED", output={"session_status": "COMPLETED"})
                    await db.commit()
                    continue
                stage_row = await db.get(FinalizationStage, stage_row.id)
                await _set_stage(db, stage_row, "SUCCEEDED", output=output)
                await db.commit()
            except Exception as exc:  # noqa: BLE001
                await db.rollback()
                stage_row = (
                    await db.execute(
                        select(FinalizationStage).where(
                            FinalizationStage.finalization_id == fin_id,
                            FinalizationStage.stage == stage_name,
                        )
                    )
                ).scalar_one()
                await _set_stage(db, stage_row, "FAILED", error=str(exc)[:1000])
                core = stage_name in CORE_FINALIZATION_STAGES
                if core:
                    fin = await db.get(Finalization, fin_id)
                    fin.status = FinalizationStatus.FAILED.value
                    fin.finished_at = datetime.now(UTC)
                    fin.lease_owner = None
                    fin.lease_expires_at = None
                    session_row = await db.get(CognitiveSession, fin.session_id)
                    if session_row is not None and session_row.status == SS.FINALIZING.value:
                        await session_service.transition_session(
                            db, session_row.session_id, SS.FINALIZATION_FAILED.value,
                            reason=f"固化阶段失败: {stage_name}", error_message=str(exc)[:500], actor=lease_owner,
                        )
                    await db.commit()
                    return await get_finalization(db, fin_id)
                # 非核心阶段失败：保持可重试，不阻塞完成
                await db.commit()
                continue

    async with db_factory() as db:
        fin = await db.get(Finalization, fin_id)
        incomplete = (
            await db.execute(
                select(FinalizationStage).where(
                    FinalizationStage.finalization_id == fin_id,
                    FinalizationStage.status != "SUCCEEDED",
                )
            )
        ).scalars().all()
        non_core_pending = [s for s in incomplete if s.stage not in CORE_FINALIZATION_STAGES]
        if non_core_pending:
            # 非核心失败：Session 保持已完成，记录下次重试时间供后台 worker 到期重跑（仅重跑未成功阶段）
            fin.status = FinalizationStatus.SUCCEEDED.value
            fin.lease_owner = None
            fin.lease_expires_at = datetime.now(UTC) + timedelta(seconds=60)
            await db.commit()
        else:
            fin.status = FinalizationStatus.SUCCEEDED.value
            fin.finished_at = fin.finished_at or datetime.now(UTC)
            fin.lease_owner = None
            fin.lease_expires_at = None
            await db.commit()
        return await get_finalization(db, fin_id)
