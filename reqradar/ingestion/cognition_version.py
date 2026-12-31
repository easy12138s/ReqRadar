"""审批后认知更新闭环：knowledge_index → cognition_build/reconcile → Project Cognition Version。"""

from __future__ import annotations

import inspect
from datetime import UTC, datetime
from typing import Any, Callable
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognition.tasks import write_operation_audit
from reqradar.kernel.models import (
    CognitionBuildStep,
    CognitionBuildTask,
    ProjectCognitionVersion,
)


class CognitionReconcileError(RuntimeError):
    code = "COGNITION_RECONCILE_FAILED"


def _uuid(v: Any) -> UUID:
    if isinstance(v, UUID):
        return v
    return UUID(str(v))


async def get_project_cognition_version(db: AsyncSession, project_id: Any) -> dict[str, Any]:
    row = (
        await db.execute(
            select(ProjectCognitionVersion)
            .where(ProjectCognitionVersion.project_id == _uuid(project_id))
            .order_by(ProjectCognitionVersion.version_no.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        return {"project_id": str(project_id), "version_no": 0, "status": "NONE"}
    return {
        "project_id": str(row.project_id),
        "version_no": int(row.version_no),
        "id": str(row.id),
        "source_nomination_id": row.source_nomination_id,
        "approval_batch_id": row.approval_batch_id,
        "build_task_id": row.build_task_id,
        "status": row.status,
        "idempotency_key": row.idempotency_key,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def create_cognition_reconcile_task(
    db: AsyncSession,
    *,
    project_id: Any,
    actor: str,
    source_nomination_id: str | None = None,
    approval_batch_id: str | None = None,
    idempotency_key: str,
) -> CognitionBuildTask:
    project_uuid = _uuid(project_id)
    existing = (
        await db.execute(
            select(CognitionBuildTask).where(
                CognitionBuildTask.project_id == project_uuid,
                CognitionBuildTask.idempotency_key == idempotency_key,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    task = CognitionBuildTask(
        id=uuid4(),
        project_id=project_uuid,
        task_type="cognition_reconcile",
        trigger="approval",
        status="pending",
        options={
            "source_nomination_id": source_nomination_id,
            "approval_batch_id": approval_batch_id,
        },
        warnings=[],
        idempotency_key=idempotency_key,
        actor=actor,
    )
    db.add(task)
    for step_key, order in (("knowledge_index_check", 10), ("reconcile", 20), ("version_bump", 30)):
        db.add(
            CognitionBuildStep(
                id=uuid4(),
                task_id=task.id,
                step_key=step_key,
                step_order=order,
                status="pending",
            )
        )
    await db.flush()
    await write_operation_audit(
        db,
        project_id=project_uuid,
        actor=actor,
        action="create_cognition_reconcile_task",
        target_type="cognition_build_task",
        target_id=str(task.id),
        task_id=task.id,
        detail={"source_nomination_id": source_nomination_id, "approval_batch_id": approval_batch_id},
    )
    return task


async def execute_reconcile_task(
    db_factory,
    task_id: Any,
    *,
    knowledge_client: Any | None = None,
    reconcile_fn: Callable[..., Any] | None = None,
    actor: str = "system:cognition-reconcile",
    version_idempotency_key: str | None = None,
) -> dict[str, Any]:
    """执行 reconcile 步骤：知识/索引检查 → reconcile → 递增 project_cognition_version（幂等）。"""
    tid = _uuid(task_id)
    async with db_factory() as db:
        task = await db.get(CognitionBuildTask, tid)
        if task is None:
            raise ValueError(f"认知构建任务不存在: {task_id}")
        if task.status == "succeeded":
            version = await get_project_cognition_version(db, task.project_id)
            return {"task_id": str(tid), "status": "succeeded", "version": version}
        task.status = "running"
        task.started_at = task.started_at or datetime.now(UTC)
        task.error = None
        await db.flush()
        steps = {
            s.step_key: s
            for s in (
                await db.execute(select(CognitionBuildStep).where(CognitionBuildStep.task_id == tid))
            ).scalars().all()
        }
        project_id = task.project_id
        await db.commit()

    try:
        # 1) 知识与索引可用性检查
        async with db_factory() as db:
            step = steps["knowledge_index_check"]
            step.status = "running"
            step.attempts = int(step.attempts or 0) + 1
            await db.flush()
            await db.commit()
            check_info: dict[str, Any] = {}
            if knowledge_client is not None and hasattr(knowledge_client, "list_nodes"):
                from reqradar.infrastructure.knowledge import build_service_principal

                principal = build_service_principal(
                    actor_id=actor, project_id=str(project_id), caller_service=getattr(knowledge_client, "service_id", "ingestion-service")
                )
                data = await knowledge_client.list_nodes(principal, params={"project_id": str(project_id), "limit": 1})
                check_info = {"nodes_checked": len(data.get("items") or [])}
            step.status = "succeeded"
            step.stats = check_info
            step.started_at = step.started_at or datetime.now(UTC)
            step.finished_at = datetime.now(UTC)
            await db.commit()

        # 2) reconcile
        async with db_factory() as db:
            step = steps["reconcile"]
            step.status = "running"
            step.attempts = int(step.attempts or 0) + 1
            await db.flush()
            await db.commit()
            reconcile_info: dict[str, Any] = {}
            if reconcile_fn is not None:
                res = reconcile_fn(project_id=str(project_id))
                if inspect.isawaitable(res):
                    res = await res
                reconcile_info = dict(res or {})
            elif knowledge_client is not None and hasattr(knowledge_client, "reconcile_freshness"):
                from reqradar.infrastructure.knowledge import build_service_principal

                principal = build_service_principal(
                    actor_id=actor, project_id=str(project_id), caller_service=getattr(knowledge_client, "service_id", "ingestion-service")
                )
                res = await knowledge_client.reconcile_freshness(principal, str(project_id), {})
                reconcile_info = dict(res or {}) if isinstance(res, dict) else {"result": res}
            step.status = "succeeded"
            step.stats = reconcile_info
            step.started_at = step.started_at or datetime.now(UTC)
            step.finished_at = datetime.now(UTC)
            await db.commit()

        # 3) version bump（幂等键唯一，重复事件不重复递增）
        async with db_factory() as db:
            task = await db.get(CognitionBuildTask, tid)
            step = steps["version_bump"]
            step.status = "running"
            step.attempts = int(step.attempts or 0) + 1
            await db.flush()
            options = dict(task.options or {})
            idem = version_idempotency_key or f"cognition-reconcile:{tid}"
            existing = (
                await db.execute(
                    select(ProjectCognitionVersion).where(ProjectCognitionVersion.idempotency_key == idem)
                )
            ).scalar_one_or_none()
            if existing is None:
                max_no = (
                    await db.execute(
                        select(func.coalesce(func.max(ProjectCognitionVersion.version_no), 0)).where(
                            ProjectCognitionVersion.project_id == project_id
                        )
                    )
                ).scalar_one()
                existing = ProjectCognitionVersion(
                    id=uuid4(),
                    project_id=project_id,
                    version_no=int(max_no) + 1,
                    source_nomination_id=options.get("source_nomination_id"),
                    approval_batch_id=options.get("approval_batch_id"),
                    build_task_id=str(tid),
                    status="ACTIVE",
                    idempotency_key=idem,
                    created_at=datetime.now(UTC),
                )
                db.add(existing)
                await db.flush()
            step.status = "succeeded"
            step.stats = {"version_no": int(existing.version_no)}
            step.started_at = step.started_at or datetime.now(UTC)
            step.finished_at = datetime.now(UTC)
            task.status = "succeeded"
            task.current_step = None
            task.finished_at = datetime.now(UTC)
            task.stats = {"version_no": int(existing.version_no)}
            await db.commit()
            version = await get_project_cognition_version(db, project_id)
        return {"task_id": str(tid), "status": "succeeded", "version": version}
    except Exception as exc:  # noqa: BLE001
        async with db_factory() as db:
            task = await db.get(CognitionBuildTask, tid)
            if task is not None:
                task.status = "failed"
                task.error = f"{type(exc).__name__}: {str(exc)[:900]}"
                task.finished_at = datetime.now(UTC)
                prev_retry = int((task.stats or {}).get("retry_count") or 0)
                task.stats = {**dict(task.stats or {}), "failed": True, "retryable": True, "retry_count": prev_retry + 1}
                for step in (await db.execute(select(CognitionBuildStep).where(CognitionBuildStep.task_id == tid))).scalars().all():
                    if step.status == "running":
                        step.status = "failed"
                        step.error = str(exc)[:900]
                await write_operation_audit(
                    db, project_id=task.project_id, actor=actor, action="cognition_reconcile_failed",
                    target_type="cognition_build_task", target_id=str(tid), task_id=tid,
                    detail={"error": str(exc)[:500]},
                )
                await db.commit()
            return {"task_id": str(tid), "status": "failed", "error": str(exc)}


async def retry_reconcile_task(
    db_factory, task_id: Any, *, knowledge_client: Any | None = None, reconcile_fn: Any | None = None
) -> dict[str, Any]:
    async with db_factory() as db:
        task = await db.get(CognitionBuildTask, _uuid(task_id))
        if task is None:
            raise ValueError("任务不存在")
        if task.status == "failed":
            task.status = "pending"
            await db.commit()
    return await execute_reconcile_task(db_factory, task_id, knowledge_client=knowledge_client, reconcile_fn=reconcile_fn)


async def consume_approval_event(
    db_factory,
    *,
    project_id: Any,
    nomination_id: str | None,
    approval_batch_id: str | None,
    idempotency_key: str,
    knowledge_client: Any | None = None,
    reconcile_fn: Callable[..., Any] | None = None,
    actor: str = "system:approval-consumer",
) -> dict[str, Any]:
    """消费审批通过事件（outbox 语义幂等）：建任务 → 执行 reconcile → 递增版本。"""
    project_uuid = _uuid(project_id)
    async with db_factory() as db:
        existing_version = (
            await db.execute(
                select(ProjectCognitionVersion).where(ProjectCognitionVersion.idempotency_key == idempotency_key)
            )
        ).scalar_one_or_none()
        if existing_version is not None:
            return {
                "status": "succeeded",
                "idempotent": True,
                "version": await get_project_cognition_version(db, project_uuid),
            }
        task = await create_cognition_reconcile_task(
            db,
            project_id=project_uuid,
            actor=actor,
            source_nomination_id=nomination_id,
            approval_batch_id=approval_batch_id,
            idempotency_key=f"approve:{idempotency_key}",
        )
        task_id = task.id
        await db.commit()
    result = await execute_reconcile_task(
        db_factory, task_id, knowledge_client=knowledge_client,
        reconcile_fn=reconcile_fn, actor=actor, version_idempotency_key=idempotency_key,
    )
    if nomination_id and knowledge_client is not None and hasattr(knowledge_client, "update_nomination_processing"):
        stage_status = "succeeded" if result.get("status") == "succeeded" else "failed"
        try:
            from reqradar.infrastructure.knowledge import build_service_principal

            principal = build_service_principal(
                actor_id=actor, project_id=str(project_uuid), caller_service=getattr(knowledge_client, "service_id", "ingestion-service")
            )
            for stage in ("approval", "written", "indexed", "cognition_build", "reconcile"):
                await knowledge_client.update_nomination_processing(
                    principal, nomination_id, stage=stage, status=stage_status,
                    error=result.get("error") if stage_status == "failed" else None,
                    approval_batch_id=approval_batch_id,
                )
        except Exception:  # noqa: BLE001 - 状态回写失败不改变任务结果
            pass
    result["task_id"] = str(task_id)
    return result
