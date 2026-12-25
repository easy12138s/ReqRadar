"""认知构建任务与项目操作审计的公共模型辅助（API 与 worker 共用）。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.kernel.models import (
    CognitionBuildStep,
    CognitionBuildTask,
    OperationAuditLog,
)

BUILD_STEPS: tuple[tuple[str, int], ...] = (
    ("index_code", 10),
    ("ingest_git", 20),
    ("build_requirement_code_links", 30),
    ("recompute_governance", 40),
    ("audit", 50),
)


async def write_operation_audit(
    session: AsyncSession,
    *,
    project_id: uuid.UUID | None,
    actor: str,
    action: str,
    target_type: str,
    target_id: str | None = None,
    task_id: uuid.UUID | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    session.add(
        OperationAuditLog(
            project_id=project_id,
            actor=str(actor or "system"),
            action=str(action)[:64],
            target_type=str(target_type)[:64],
            target_id=str(target_id) if target_id else None,
            task_id=task_id,
            detail=dict(detail or {}),
        )
    )


async def create_cognition_build_task(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    actor: str,
    trigger: str = "manual",
    options: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> CognitionBuildTask:
    """创建待执行任务与步骤；同项目 idempotency_key 重复时返回已有任务。"""
    idempotency_key = (str(idempotency_key).strip() if idempotency_key else "") or None
    if idempotency_key:
        existing = (
            await session.execute(
                select(CognitionBuildTask).where(
                    CognitionBuildTask.project_id == project_id,
                    CognitionBuildTask.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing
    task = CognitionBuildTask(
        id=uuid.uuid4(),
        project_id=project_id,
        task_type="cognition_build",
        trigger=str(trigger)[:32],
        status="pending",
        options=dict(options or {}),
        warnings=[],
        idempotency_key=idempotency_key,
        actor=str(actor),
    )
    session.add(task)
    for step_key, order in BUILD_STEPS:
        session.add(
            CognitionBuildStep(
                id=uuid.uuid4(),
                task_id=task.id,
                step_key=step_key,
                step_order=order,
                status="pending",
            )
        )
    await session.flush()
    await write_operation_audit(
        session,
        project_id=project_id,
        actor=actor,
        action="create_build_task",
        target_type="cognition_build_task",
        target_id=str(task.id),
        task_id=task.id,
        detail={"trigger": trigger, "options": dict(options or {})},
    )
    return task


def task_to_dict(task: CognitionBuildTask, steps: list[CognitionBuildStep] | None = None) -> dict:
    step_items = steps
    if step_items is None:
        step_items = list(getattr(task, "steps", []) or [])
    return {
        "task_id": str(task.id),
        "project_id": str(task.project_id),
        "task_type": task.task_type,
        "trigger": task.trigger,
        "status": task.status,
        "current_step": task.current_step,
        "options": dict(task.options or {}),
        "stats": dict(task.stats or {}),
        "warnings": list(task.warnings or []),
        "error": task.error,
        "actor": task.actor,
        "idempotency_key": task.idempotency_key,
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "updated_at": task.updated_at.isoformat() if task.updated_at else None,
        "steps": [
            {
                "step_key": s.step_key,
                "step_order": s.step_order,
                "status": s.status,
                "attempts": s.attempts,
                "total": s.total,
                "processed": s.processed,
                "stats": dict(s.stats or {}),
                "warnings": list(s.warnings or []),
                "error": s.error,
                "started_at": s.started_at.isoformat() if s.started_at else None,
                "finished_at": s.finished_at.isoformat() if s.finished_at else None,
            }
            for s in sorted(step_items, key=lambda x: (x.step_order, x.step_key))
        ],
    }


async def touch_task_step(
    session: AsyncSession,
    *,
    task_id: uuid.UUID,
    step_key: str,
    status: str,
    stats: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
    error: str | None = None,
    total: int = 0,
    processed: int = 0,
    increment_attempt: bool = False,
) -> None:
    step = (
        await session.execute(
            select(CognitionBuildStep).where(
                CognitionBuildStep.task_id == task_id,
                CognitionBuildStep.step_key == step_key,
            )
        )
    ).scalar_one_or_none()
    if step is None:
        return
    now = datetime.now(UTC)
    step.status = status
    step.stats = dict(stats or {})
    step.warnings = list(warnings or [])
    step.error = error
    step.total = int(total)
    step.processed = int(processed)
    if increment_attempt:
        step.attempts += 1
    if status == "running" and step.started_at is None:
        step.started_at = now
    if status in {"succeeded", "failed", "skipped", "cancelled"}:
        step.finished_at = now
