"""执行记录仓储：写入 call/run/snapshot、run 聚合计数与多币种成本桶、异常恢复。

llm_call_record 与 execution_snapshot 为 append-only：本模块只提供写入/读取，不提供更新/删除接口。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.kernel.models import (
    AnalysisRunRecord,
    CognitiveSession,
    Event,
    ExecutionSnapshot,
    LLMCallRecord,
)
from reqradar.llm.contracts import ExecutionContext, merge_usage


def _uuid(value: UUID | str | None) -> UUID | None:
    if value is None or value == "":
        return None
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _now() -> datetime:
    return datetime.now(UTC)


async def write_snapshot(
    session: AsyncSession,
    *,
    snapshot_type: str,
    run_id: UUID | str | None = None,
    call_id: UUID | str | None = None,
    agent_id: UUID | str | None = None,
    agent_key: str | None = None,
    agent_version: int | None = None,
    profile_id: UUID | str | None = None,
    profile_version: int | None = None,
    provider_id: UUID | str | None = None,
    model_id: UUID | str | None = None,
    model_config_hash: str,
    effective_params: dict[str, Any] | None = None,
    degraded_params: dict[str, Any] | None = None,
    config_resolution_trace: dict[str, Any] | None = None,
    snapshot_id: UUID | str | None = None,
    created_at: datetime | None = None,
    commit: bool = False,
) -> ExecutionSnapshot:
    snapshot = ExecutionSnapshot(
        snapshot_id=_uuid(snapshot_id) or uuid4(),
        snapshot_type=snapshot_type,
        run_id=_uuid(run_id),
        call_id=_uuid(call_id),
        agent_id=_uuid(agent_id),
        agent_key=agent_key,
        agent_version=agent_version,
        profile_id=_uuid(profile_id),
        profile_version=profile_version,
        provider_id=_uuid(provider_id),
        model_id=_uuid(model_id),
        model_config_hash=model_config_hash,
        effective_params=dict(effective_params or {}),
        degraded_params=dict(degraded_params or {}),
        config_resolution_trace=dict(config_resolution_trace or {}),
        created_at=created_at or _now(),
    )
    session.add(snapshot)
    await session.flush()
    if commit:
        await session.commit()
    return snapshot


async def write_run_snapshot(session: AsyncSession, **kwargs: Any) -> ExecutionSnapshot:
    kwargs["snapshot_type"] = "run"
    return await write_snapshot(session, **kwargs)


async def write_call_snapshot(session: AsyncSession, **kwargs: Any) -> ExecutionSnapshot:
    kwargs["snapshot_type"] = "call"
    return await write_snapshot(session, **kwargs)


async def create_run_record(
    session: AsyncSession,
    context: ExecutionContext,
    *,
    status: str = "running",
    run_snapshot_id: UUID | str | None = None,
    primary_model_id: UUID | str | None = None,
    triggered_by: str | None = None,
    run_id: UUID | str | None = None,
    started_at: datetime | None = None,
    report_ref: dict[str, Any] | None = None,
    commit: bool = False,
) -> AnalysisRunRecord:
    now = _now()
    run = AnalysisRunRecord(
        run_id=_uuid(run_id) or _uuid(context.run_id) or uuid4(),
        session_id=_uuid(context.session_id),
        task_type=context.task_type,
        project_id=_uuid(context.project_id),
        requirement_id=_uuid(context.requirement_id),
        triggered_by=triggered_by or context.triggered_by,
        agent_id=_uuid(context.agent_id),
        agent_key=context.agent_key,
        agent_version=context.agent_version,
        profile_id=_uuid(context.profile_id),
        profile_version=context.profile_version,
        run_snapshot_id=_uuid(run_snapshot_id),
        primary_model_id=_uuid(primary_model_id),
        status=status,
        call_count=0,
        retry_count=0,
        fallback_count=0,
        usage={},
        cost_total={"unpriced_call_count": 0},
        report_ref=report_ref,
        started_at=started_at or (now if status == "running" else None),
        created_at=now,
        updated_at=now,
    )
    if run.run_id != _uuid(context.run_id) and context.run_id:
        # 保持 context.run_id 与 run 主键一致，便于调用方直接引用
        run.run_id = _uuid(context.run_id)
    session.add(run)
    await session.flush()
    if commit:
        await session.commit()
    return run


async def write_call_record(
    session: AsyncSession,
    *,
    run_id: UUID | str,
    task_type: str,
    requested_model_id: str,
    call_snapshot_id: UUID | str | None = None,
    call_id: UUID | str | None = None,
    session_id: UUID | str | None = None,
    step_index: int | None = None,
    attempt_index: int = 0,
    retry_of_call_id: UUID | str | None = None,
    fallback_of_call_id: UUID | str | None = None,
    agent_id: UUID | str | None = None,
    agent_key: str | None = None,
    agent_version: int | None = None,
    profile_id: UUID | str | None = None,
    profile_version: int | None = None,
    provider_id: UUID | str | None = None,
    model_id: UUID | str | None = None,
    actual_model_id: str | None = None,
    adapter_protocol: str | None = None,
    status: str = "success",
    error_type: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    http_status: int | None = None,
    provider_request_id: str | None = None,
    usage: dict[str, Any] | None = None,
    cache: dict[str, Any] | None = None,
    io_meta: dict[str, Any] | None = None,
    latency_ms: int | None = None,
    ttft_ms: int | None = None,
    ttft_source: str | None = None,
    degraded_params: dict[str, Any] | None = None,
    fallback_used: bool = False,
    fallback_reason: str | None = None,
    pricing_snapshot_id: UUID | str | None = None,
    cost_source: str = "estimated",
    currency: str | None = None,
    input_cost: float | None = None,
    output_cost: float | None = None,
    cached_input_cost: float | None = None,
    reasoning_cost: float | None = None,
    total_cost: float | None = None,
    cost_reason: str | None = None,
    started_at: datetime | None = None,
    finished_at: datetime | None = None,
    created_at: datetime | None = None,
    commit: bool = False,
) -> LLMCallRecord:
    record = LLMCallRecord(
        call_id=_uuid(call_id) or uuid4(),
        run_id=_uuid(run_id),
        task_type=str(task_type),
        session_id=_uuid(session_id),
        step_index=step_index,
        attempt_index=attempt_index,
        retry_of_call_id=_uuid(retry_of_call_id),
        fallback_of_call_id=_uuid(fallback_of_call_id),
        call_snapshot_id=_uuid(call_snapshot_id),
        agent_id=_uuid(agent_id),
        agent_key=agent_key,
        agent_version=agent_version,
        profile_id=_uuid(profile_id),
        profile_version=profile_version,
        provider_id=_uuid(provider_id),
        model_id=_uuid(model_id),
        requested_model_id=requested_model_id,
        actual_model_id=actual_model_id,
        adapter_protocol=adapter_protocol,
        status=status,
        error_type=error_type,
        error_code=error_code,
        error_message=error_message,
        http_status=http_status,
        provider_request_id=provider_request_id,
        usage=dict(usage or {}),
        cache=dict(cache or {}),
        io_meta=dict(io_meta or {}),
        latency_ms=latency_ms,
        ttft_ms=ttft_ms,
        ttft_source=ttft_source,
        degraded_params=dict(degraded_params or {}),
        fallback_used=fallback_used,
        fallback_reason=fallback_reason,
        pricing_snapshot_id=_uuid(pricing_snapshot_id),
        cost_source=cost_source,
        currency=currency,
        input_cost=input_cost,
        output_cost=output_cost,
        cached_input_cost=cached_input_cost,
        reasoning_cost=reasoning_cost,
        total_cost=total_cost,
        cost_reason=cost_reason,
        started_at=started_at,
        finished_at=finished_at,
        created_at=created_at or _now(),
    )
    session.add(record)
    await session.flush()
    if commit:
        await session.commit()
    return record


def aggregate_run_calls(calls: list[LLMCallRecord]) -> dict[str, Any]:
    """按 run 聚合调用计数、usage 与多币种成本桶（不跨币种相加）。"""
    call_count = 0
    retry_count = 0
    fallback_count = 0
    usage: dict[str, Any] = {}
    buckets: dict[str, dict[str, float]] = {}
    unpriced = 0
    for call in calls:
        call_count += 1
        if call.retry_of_call_id is not None or int(call.attempt_index or 0) > 0:
            retry_count += 1
        if call.fallback_used:
            fallback_count += 1
        usage = merge_usage(usage, call.usage or {})
        if call.total_cost is None or not call.currency:
            unpriced += 1
            continue
        bucket = buckets.setdefault(call.currency, {"estimated": 0.0, "provider_reported": 0.0})
        source = "provider_reported" if call.cost_source == "provider_reported" else "estimated"
        bucket[source] = round(bucket[source] + float(call.total_cost or 0.0), 10)
    cost_total: dict[str, Any] = {}
    for currency in sorted(buckets):
        cost_total[currency] = {
            "estimated": round(buckets[currency]["estimated"], 10),
            "provider_reported": round(buckets[currency]["provider_reported"], 10),
        }
    cost_total["unpriced_call_count"] = unpriced
    return {
        "call_count": call_count,
        "retry_count": retry_count,
        "fallback_count": fallback_count,
        "usage": usage,
        "cost_total": cost_total,
    }


async def aggregate_run(session: AsyncSession, run_id: UUID | str) -> dict[str, Any]:
    rows = (
        (
            await session.execute(
                select(LLMCallRecord)
                .where(LLMCallRecord.run_id == _uuid(run_id))
                .order_by(LLMCallRecord.created_at.asc(), LLMCallRecord.attempt_index.asc())
            )
        )
        .scalars()
        .all()
    )
    return aggregate_run_calls(list(rows))


async def refresh_run_aggregates(
    session: AsyncSession, run_id: UUID | str, *, commit: bool = False
) -> AnalysisRunRecord | None:
    run = await session.get(AnalysisRunRecord, _uuid(run_id))
    if run is None:
        return None
    agg = await aggregate_run(session, run_id)
    run.call_count = agg["call_count"]
    run.retry_count = agg["retry_count"]
    run.fallback_count = agg["fallback_count"]
    run.usage = agg["usage"]
    run.cost_total = agg["cost_total"]
    run.updated_at = _now()
    await session.flush()
    if commit:
        await session.commit()
    return run


async def finish_run_record(
    session: AsyncSession,
    run_id: UUID | str,
    *,
    status: str,
    failure_reason: str | None = None,
    error_code: str | None = None,
    duration_ms: int | None = None,
    report_ref: dict[str, Any] | None = None,
    finished_at: datetime | None = None,
    commit: bool = False,
) -> AnalysisRunRecord | None:
    run = await session.get(AnalysisRunRecord, _uuid(run_id))
    if run is None:
        return None
    now = finished_at or _now()
    run.status = status
    if failure_reason is not None:
        run.failure_reason = failure_reason
    if error_code is not None:
        run.error_code = error_code
    if duration_ms is not None:
        run.duration_ms = duration_ms
    if report_ref is not None:
        run.report_ref = report_ref
    run.finished_at = now
    run.updated_at = now
    if status == "failed" and run.last_error_at is None:
        run.last_error_at = now
    await refresh_run_aggregates(session, run_id)
    await session.flush()
    if commit:
        await session.commit()
    return run


async def get_snapshot(
    session: AsyncSession, snapshot_id: UUID | str
) -> ExecutionSnapshot | None:
    return await session.get(ExecutionSnapshot, _uuid(snapshot_id))


async def list_calls_for_run(
    session: AsyncSession, run_id: UUID | str
) -> list[LLMCallRecord]:
    return list(
        (
            await session.execute(
                select(LLMCallRecord)
                .where(LLMCallRecord.run_id == _uuid(run_id))
                .order_by(LLMCallRecord.created_at.asc(), LLMCallRecord.attempt_index.asc())
            )
        )
        .scalars()
        .all()
    )


async def recover_stale_running_runs(
    session: AsyncSession,
    *,
    threshold_seconds: int = 3600,
    now: datetime | None = None,
    failure_reason: str = "process_crash_recovery",
    commit: bool = False,
) -> list[str]:
    """扫描超过阈值的 running run 标记 failed，返回关联 session_id 列表（去重）。"""
    current = now or _now()
    cutoff = current - timedelta(seconds=max(0, int(threshold_seconds)))
    rows = (
        (
            await session.execute(
                select(AnalysisRunRecord).where(AnalysisRunRecord.status == "running")
            )
        )
        .scalars()
        .all()
    )
    session_ids: list[str] = []
    for run in rows:
        reference_time = run.started_at or run.created_at
        if reference_time is not None and reference_time.tzinfo is None:
            reference_time = reference_time.replace(tzinfo=UTC)
        if reference_time is not None and reference_time > cutoff:
            continue
        run.status = "failed"
        run.failure_reason = failure_reason
        run.error_code = "process_crash_recovery"
        run.last_error_at = current
        run.finished_at = current
        run.updated_at = current
        if run.session_id and str(run.session_id) not in session_ids:
            session_ids.append(str(run.session_id))
    await session.flush()
    if commit:
        await session.commit()
    return session_ids


async def mark_crashed_sessions_failed(
    session: AsyncSession,
    session_ids: list[str] | list[UUID],
    *,
    now: datetime | None = None,
    producer: str = "cognitive-rt",
    failure_reason: str = "process_crash_recovery",
    commit: bool = False,
) -> list[str]:
    """将崩溃恢复关联的非终态 Session 统一标记 FAILED 并写入 SESSION_FAILED 事件。"""
    current = now or _now()
    terminal = {"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "ABORTED"}
    marked: list[str] = []
    for raw_id in session_ids:
        session_uuid = _uuid(raw_id)
        if session_uuid is None:
            continue
        row = await session.get(CognitiveSession, session_uuid)
        if row is None or str(row.status).upper() in terminal:
            continue
        previous_status = str(row.status)
        history = list(row.status_history or [])
        history.append(
            {
                "from": previous_status,
                "to": "FAILED",
                "timestamp": current.isoformat(),
                "reason": failure_reason,
            }
        )
        row.status = "FAILED"
        row.error_type = failure_reason
        row.error_message = "进程异常退出，运行记录已标记失败；可重新发起分析"
        row.status_history = history
        row.finished_at = current
        row.updated_at = current
        max_seq = (
            await session.execute(
                select(func.max(Event.sequence)).where(Event.session_id == session_uuid)
            )
        ).scalar_one_or_none()
        session.add(
            Event(
                session_id=session_uuid,
                sequence=int(max_seq or 0) + 1,
                event_type="SESSION_FAILED",
                event_level="session",
                timestamp=current,
                producer=producer,
                payload={
                    "error": "process_crash_recovery",
                    "error_type": failure_reason,
                    "reason": failure_reason,
                    "message": "进程异常退出后启动恢复，会话标记失败，不自动续跑",
                },
            )
        )
        marked.append(str(session_uuid))
    await session.flush()
    if commit:
        await session.commit()
    return marked
