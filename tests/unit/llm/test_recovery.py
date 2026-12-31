"""崩溃恢复与 session 协调测试。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from reqradar.kernel.models import AnalysisRunRecord, CognitiveSession, Event
from reqradar.llm import records
from reqradar.llm.contracts import ExecutionContext


@pytest.mark.asyncio
async def test_crash_recovery_marks_runs_and_sessions_failed_without_auto_resume(runtime_pg):
    factory = runtime_pg["async_factory"]
    now = datetime.now(UTC)
    stale_session_id = uuid.uuid4()
    active_session_id = uuid.uuid4()
    async with factory() as session:
        session.add_all(
            [
                CognitiveSession(
                    session_id=stale_session_id,
                    status="READY",
                    config={},
                    state={},
                    status_history=[],
                ),
                CognitiveSession(
                    session_id=active_session_id,
                    status="READY",
                    config={},
                    state={},
                    status_history=[],
                ),
            ]
        )
        await session.flush()
        stale_run_id = uuid.uuid4()
        stale_ctx = ExecutionContext(
            run_id=str(stale_run_id),
            task_type="requirement_analysis",
            session_id=str(stale_session_id),
        )
        snap = await records.write_snapshot(
            session, snapshot_type="run", run_id=stale_run_id, model_config_hash="h" * 64
        )
        run = await records.create_run_record(
            session, stale_ctx, run_id=stale_run_id, run_snapshot_id=snap.snapshot_id
        )
        run.started_at = now - timedelta(hours=2)
        run.created_at = now - timedelta(hours=2)
        fresh_run_id = uuid.uuid4()
        fresh_ctx = ExecutionContext(
            run_id=str(fresh_run_id),
            task_type="requirement_analysis",
            session_id=str(active_session_id),
        )
        fresh_snap = await records.write_snapshot(
            session, snapshot_type="run", run_id=fresh_run_id, model_config_hash="f" * 64
        )
        fresh = await records.create_run_record(
            session, fresh_ctx, run_id=fresh_run_id, run_snapshot_id=fresh_snap.snapshot_id
        )
        fresh.started_at = now
        await session.commit()

    async with factory() as session:
        recovered = await records.recover_stale_running_runs(
            session, threshold_seconds=3600, now=now
        )
        assert recovered == [str(stale_session_id)]
        marked = await records.mark_crashed_sessions_failed(
            session, recovered, now=now
        )
        assert marked == [str(stale_session_id)]
        await session.commit()

    async with factory() as session:
        stale_run = await session.get(AnalysisRunRecord, stale_run_id)
        fresh_run = await session.get(AnalysisRunRecord, fresh_run_id)
        assert stale_run.status == "failed"
        assert stale_run.failure_reason == "process_crash_recovery"
        assert stale_run.last_error_at is not None
        assert fresh_run.status == "running"
        stale_session = await session.get(CognitiveSession, stale_session_id)
        assert stale_session.status == "FAILED"
        assert stale_session.error_type == "process_crash_recovery"
        assert stale_session.finished_at is not None
        active_session = await session.get(CognitiveSession, active_session_id)
        assert active_session.status == "READY"
        events = (
            await session.execute(
                select(Event).where(Event.session_id == stale_session_id)
            )
        ).scalars().all()
        assert len(events) == 1
        assert events[0].event_type == "SESSION_FAILED"
        assert events[0].payload["error_type"] == "process_crash_recovery"

    # 幂等：再次扫描不重复处理，不重复写事件
    async with factory() as session:
        assert await records.recover_stale_running_runs(
            session, threshold_seconds=3600, now=now
        ) == []
        assert await records.mark_crashed_sessions_failed(
            session, [str(stale_session_id)], now=now
        ) == []

    # 正常启动恢复：已 FAILED 的会话不会被载入内存活跃集合，未超时 active 会话仍加载
    from reqradar.cognitive_rt.runtime.session_api import SessionService

    service = SessionService(db_session_factory=factory)
    loaded = await service.load_active_sessions()
    assert loaded == 1
    assert str(active_session_id) in service._sessions
    assert str(stale_session_id) not in service._sessions
