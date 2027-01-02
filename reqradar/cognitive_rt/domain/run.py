"""Run 领域服务：创建（单活跃约束）、状态机、租约领取、取消、Checkpoint、run_result。"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.domain.audit import idempotent, write_audit
from reqradar.cognitive_rt.domain.enums import (
    ACTIVE_RUN_STATUSES,
    AnalysisSessionStatus as SS,
    Intent,
    RunStatus,
    RunType,
)
from reqradar.cognitive_rt.domain.models import (
    Run,
    RunCheckpoint,
    RunInputSnapshot,
    RunResult,
    SessionInput,
)
from reqradar.cognitive_rt.domain.session import (
    ensure_session_writable,
    get_session_row,
    transition_session,
)
from reqradar.cognitive_rt.domain.state_machines import RUN_TRANSITIONS, assert_transition
from reqradar.cognitive_rt.harness.budgets import resolve_budget
from reqradar.kernel.models import CognitiveSession

RUN_TYPE_INTENTS = {
    Intent.INCREMENTAL_EXPLORATION.value: RunType.INCREMENTAL_EXPLORATION.value,
    Intent.LOCAL_VALIDATION.value: RunType.LOCAL_VALIDATION.value,
    Intent.PLAN_GENERATION.value: RunType.PLAN_GENERATION.value,
}


class RunError(Exception):
    def __init__(self, message: str, *, code: str = "RUN_ERROR", status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


class ActiveRunExistsError(RunError):
    def __init__(self) -> None:
        super().__init__("Session 已存在活跃 Run", code="ACTIVE_RUN_EXISTS", status_code=409)


class RunNotFoundError(RunError):
    def __init__(self, run_id: Any) -> None:
        super().__init__(f"Run 不存在: {run_id}", code="RUN_NOT_FOUND", status_code=404)


class RunResultImmutableError(RunError):
    def __init__(self) -> None:
        super().__init__("run_result 不可修改", code="RUN_RESULT_IMMUTABLE", status_code=409)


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


def run_to_dict(row: Run) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "session_id": str(row.session_id),
        "conversation_id": str(row.conversation_id) if row.conversation_id else None,
        "project_id": str(row.project_id) if row.project_id else None,
        "run_type": row.run_type,
        "status": row.status,
        "triggered_by_message_id": str(row.triggered_by_message_id) if row.triggered_by_message_id else None,
        "input_snapshot_id": str(row.input_snapshot_id) if row.input_snapshot_id else None,
        "profile_snapshot_id": str(row.profile_snapshot_id) if row.profile_snapshot_id else None,
        "result_artifact_ids": list(row.result_artifact_ids or []),
        "error_code": row.error_code,
        "error_message": row.error_message,
        "termination_reason": row.termination_reason,
        "budget": dict(row.budget or {}),
        "profile_snapshot": dict(row.profile_snapshot or {}),
        "rounds_used": int(row.rounds_used or 0),
        "tool_calls_used": int(row.tool_calls_used or 0),
        "lease_owner": row.lease_owner,
        "lease_expires_at": _iso(row.lease_expires_at),
        "schema_version": row.schema_version,
        "created_at": _iso(row.created_at),
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
        "updated_at": _iso(row.updated_at),
    }


def checkpoint_to_dict(row: RunCheckpoint) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "run_id": str(row.run_id),
        "version": int(row.version),
        "stage": row.stage,
        "state": dict(row.state or {}),
        "frozen_versions": dict(row.frozen_versions or {}),
        "wiki_revision": int(row.wiki_revision or 0),
        "created_at": _iso(row.created_at),
    }


def run_result_to_dict(row: RunResult) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "run_id": str(row.run_id),
        "schema_version": row.schema_version,
        "content": dict(row.content or {}),
        "content_hash": row.content_hash,
        "created_at": _iso(row.created_at),
    }


async def list_active_runs(db: AsyncSession, session_id: Any) -> list[Run]:
    rows = (
        await db.execute(
            select(Run).where(
                Run.session_id == _uuid(session_id),
                Run.status.in_(list(ACTIVE_RUN_STATUSES)),
            )
        )
    ).scalars().all()
    return list(rows)


async def get_run_row(db: AsyncSession, run_id: Any) -> Run:
    row = await db.get(Run, _uuid(run_id))
    if row is None:
        raise RunNotFoundError(run_id)
    return row


async def create_run(
    db: AsyncSession,
    *,
    session_id: Any,
    run_type: str | RunType,
    conversation_id: Any | None = None,
    triggered_by_message_id: Any | None = None,
    agent_run_params: dict[str, Any] | None = None,
    server_budget_override: dict[str, Any] | None = None,
    profile_snapshot: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    actor: str | None = None,
    input_snapshot_id: Any | None = None,
    budget: dict[str, Any] | None = None,
) -> dict[str, Any]:
    session_row = await get_session_row(db, session_id)
    ensure_session_writable(session_row, action="创建 Run")
    rt = run_type.value if hasattr(run_type, "value") else str(run_type)
    if rt not in {x.value for x in RunType}:
        raise RunError(f"未知 Run 类型: {rt}", code="VALIDATION_ERROR", status_code=422)
    if budget is not None:
        effective_budget = dict(budget)
    elif isinstance((profile_snapshot or {}).get("budget"), dict) and (profile_snapshot or {}).get("budget"):
        effective_budget = dict(profile_snapshot["budget"])
    else:
        effective_budget = resolve_budget(
            rt,
            run_params=agent_run_params,
            server_override=server_budget_override,
        )

    async def _do() -> dict[str, Any]:
        active = await list_active_runs(db, session_row.session_id)
        if active:
            raise ActiveRunExistsError()
        now = datetime.now(UTC)
        row = Run(
            id=uuid4(),
            session_id=session_row.session_id,
            conversation_id=_uuid(conversation_id) if conversation_id else None,
            project_id=session_row.project_id,
            run_type=rt,
            status=RunStatus.PENDING.value,
            triggered_by_message_id=_uuid(triggered_by_message_id) if triggered_by_message_id else None,
            input_snapshot_id=_uuid(input_snapshot_id) if input_snapshot_id else None,
            profile_snapshot=dict(profile_snapshot or {}),
            budget=effective_budget,
            idempotency_key=idempotency_key,
            created_at=now,
            updated_at=now,
        )
        # REQ 场景：REVIEWABLE 发起新 Run 回到 ACTIVE
        if session_row.status == SS.REVIEWABLE.value:
            await transition_session(
                db, session_row.session_id, SS.ACTIVE.value, reason="发起新 Run", actor=actor
            )
        db.add(row)
        try:
            await db.flush()
        except IntegrityError as exc:
            raise ActiveRunExistsError() from exc
        await write_audit(
            db,
            actor=str(actor or "system"),
            action="run.create",
            target_type="run",
            target_id=row.id,
            project_id=session_row.project_id,
            session_id=session_row.session_id,
            idempotency_key=idempotency_key,
            context={"run_type": rt, "budget": effective_budget},
        )
        return run_to_dict(row)

    result, _ = await idempotent(
        db,
        scope="run.create",
        key=idempotency_key,
        payload={
            "session_id": str(session_id),
            "run_type": rt,
            "triggered_by_message_id": str(triggered_by_message_id or ""),
            "server_budget_override": server_budget_override or {},
        },
        action=_do,
    )
    return result


async def transition_run(
    db: AsyncSession,
    run_id: Any,
    target: str,
    *,
    reason: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
) -> dict[str, Any]:
    row = await get_run_row(db, run_id)
    assert_transition(row.status, target, RUN_TRANSITIONS, entity="Run")
    if row.status == target:
        return run_to_dict(row)
    now = datetime.now(UTC)
    row.status = target
    row.updated_at = now
    if target == RunStatus.RUNNING.value and row.started_at is None:
        row.started_at = now
    if target in {
        RunStatus.SUCCESS.value,
        RunStatus.PARTIAL.value,
        RunStatus.FAILED.value,
        RunStatus.CANCELLED.value,
    }:
        row.finished_at = now
        row.lease_owner = None
        row.lease_expires_at = None
    if reason:
        row.termination_reason = reason
    if error_code:
        row.error_code = error_code
    if error_message:
        row.error_message = error_message
    await db.flush()
    return run_to_dict(row)


async def claim_run(db: AsyncSession, run_id: Any, *, owner: str, lease_seconds: int = 120) -> dict[str, Any]:
    """原子领取 Run：条件 UPDATE 保证并发执行器仅一个成功。"""
    run_uuid = _uuid(run_id)
    now = datetime.now(UTC)
    lease_until = now + timedelta(seconds=int(lease_seconds))
    claimable = and_(
        Run.id == run_uuid,
        Run.status.in_([RunStatus.PENDING.value, RunStatus.RUNNING.value]),
        or_(
            Run.status == RunStatus.PENDING.value,
            Run.lease_expires_at.is_(None),
            Run.lease_expires_at <= now,
            Run.lease_owner == owner,
        ),
    )
    result = await db.execute(
        update(Run)
        .where(claimable)
        .values(
            status=RunStatus.RUNNING.value,
            lease_owner=owner,
            lease_expires_at=lease_until,
            updated_at=now,
            started_at=case((Run.started_at.is_(None), now), else_=Run.started_at),
        )
        .execution_options(synchronize_session=False)
    )
    if not result.rowcount:
        row = await db.get(Run, run_uuid)
        if row is None:
            raise RunNotFoundError(run_id)
        if row.status == RunStatus.WAITING_USER.value:
            raise RunError("Run 正在等待用户输入", code="STATE_CONFLICT", status_code=409)
        if row.status not in (RunStatus.PENDING.value, RunStatus.RUNNING.value):
            raise RunError(f"Run 状态 {row.status} 不可领取", code="STATE_CONFLICT", status_code=409)
        raise RunError("Run 已被其他执行器持有", code="RUN_LEASED", status_code=409)
    row = await db.execute(select(Run).where(Run.id == run_uuid).execution_options(populate_existing=True))
    return run_to_dict(row.scalar_one())


async def cancel_run(db: AsyncSession, run_id: Any, *, actor: str | None = None) -> dict[str, Any]:
    row = await get_run_row(db, run_id)
    if row.status in (
        RunStatus.SUCCESS.value,
        RunStatus.PARTIAL.value,
        RunStatus.FAILED.value,
        RunStatus.CANCELLED.value,
    ):
        return run_to_dict(row)
    row.status = RunStatus.CANCELLED.value
    row.termination_reason = "USER_CANCELLED"
    now = datetime.now(UTC)
    row.finished_at = now
    row.updated_at = now
    row.lease_owner = None
    row.lease_expires_at = None
    await db.flush()
    await write_audit(
        db,
        actor=str(actor or "system"),
        action="run.cancel",
        target_type="run",
        target_id=row.id,
        project_id=row.project_id,
        session_id=row.session_id,
    )
    return run_to_dict(row)


async def save_checkpoint(
    db: AsyncSession,
    run_id: Any,
    *,
    stage: str = "loop",
    state: dict[str, Any] | None = None,
    frozen_versions: dict[str, Any] | None = None,
    wiki_revision: int = 0,
) -> dict[str, Any]:
    row = await get_run_row(db, run_id)
    # 串行化同一 Run 的版本分配，避免并发 save_checkpoint 生成相同 version。
    await db.execute(select(Run.id).where(Run.id == row.id).with_for_update())
    max_ver = (
        await db.execute(select(func.coalesce(func.max(RunCheckpoint.version), 0)).where(RunCheckpoint.run_id == row.id))
    ).scalar_one()
    cp = RunCheckpoint(
        id=uuid4(),
        run_id=row.id,
        version=int(max_ver) + 1,
        stage=stage,
        state=dict(state or {}),
        frozen_versions=dict(frozen_versions or row.profile_snapshot or {}),
        wiki_revision=int(wiki_revision or 0),
    )
    db.add(cp)
    await db.flush()
    return checkpoint_to_dict(cp)


async def latest_checkpoint(db: AsyncSession, run_id: Any) -> dict[str, Any] | None:
    row = (
        await db.execute(
            select(RunCheckpoint).where(RunCheckpoint.run_id == _uuid(run_id)).order_by(RunCheckpoint.version.desc()).limit(1)
        )
    ).scalar_one_or_none()
    return checkpoint_to_dict(row) if row else None


async def wait_for_user(db: AsyncSession, run_id: Any, *, question: str = "") -> dict[str, Any]:
    row = await get_run_row(db, run_id)
    assert_transition(row.status, RunStatus.WAITING_USER.value, RUN_TRANSITIONS, entity="Run")
    row.status = RunStatus.WAITING_USER.value
    row.error_message = question or row.error_message
    await db.flush()
    return run_to_dict(row)


async def resume_with_session_input(
    db: AsyncSession,
    run_id: Any,
    *,
    content: str,
    created_by: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    row = await get_run_row(db, run_id)
    if row.status == RunStatus.WAITING_USER.value:
        assert_transition(row.status, RunStatus.PENDING.value, RUN_TRANSITIONS, entity="Run")
        row.status = RunStatus.PENDING.value
        row.lease_owner = None
        row.lease_expires_at = None
        row.updated_at = datetime.now(UTC)
        await db.flush()
    return run_to_dict(row)


async def get_run_result(db: AsyncSession, run_id: Any) -> dict[str, Any] | None:
    row = (
        await db.execute(select(RunResult).where(RunResult.run_id == _uuid(run_id)))
    ).scalar_one_or_none()
    return run_result_to_dict(row) if row else None


async def save_run_result(
    db: AsyncSession,
    run_id: Any,
    content: dict[str, Any],
    *,
    schema_version: str = "v1",
) -> dict[str, Any]:
    """不可变 run_result：重复相同内容幂等，不同内容显式失败。"""
    run_row = await get_run_row(db, run_id)
    encoded = json.dumps(content, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    chash = hashlib.sha256(encoded).hexdigest()
    existing = (
        await db.execute(select(RunResult).where(RunResult.run_id == run_row.id))
    ).scalar_one_or_none()
    if existing is not None:
        if existing.content_hash == chash:
            return run_result_to_dict(existing)
        raise RunResultImmutableError()
    result = RunResult(
        id=uuid4(),
        run_id=run_row.id,
        schema_version=schema_version,
        content=dict(content),
        content_hash=chash,
    )
    db.add(result)
    await db.flush()
    return run_result_to_dict(result)


async def create_input_snapshot(
    db: AsyncSession,
    *,
    run_id: Any,
    session_id: Any,
    cognition_version: int = 0,
    project_wiki_snapshot: dict[str, Any] | None = None,
    session_wiki_snapshot: dict[str, Any] | None = None,
    evidence_refs: list[Any] | None = None,
    artifact_revision_refs: list[Any] | None = None,
) -> dict[str, Any]:
    run_row = await get_run_row(db, run_id)
    row = RunInputSnapshot(
        id=uuid4(),
        run_id=run_row.id,
        session_id=_uuid(session_id),
        cognition_version=int(cognition_version or 0),
        project_wiki_snapshot=dict(project_wiki_snapshot or {}),
        session_wiki_snapshot=dict(session_wiki_snapshot or {}),
        evidence_refs=list(evidence_refs or []),
        artifact_revision_refs=list(artifact_revision_refs or []),
    )
    db.add(row)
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
