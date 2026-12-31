"""执行记录仓储单测：每次尝试一条、重试/主备关联、成本桶与恢复扫描。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from reqradar.llm import records
from reqradar.llm.contracts import ExecutionContext


async def _seed_run(runtime_pg, *, session_id=None, status="running"):
    factory = runtime_pg["async_factory"]
    run_id = uuid4()
    async with factory() as session:
        ctx = ExecutionContext(
            run_id=str(run_id),
            task_type="requirement_analysis",
            project_id=str(uuid4()),
            session_id=str(session_id) if session_id else None,
        )
        snap = await records.write_snapshot(
            session,
            snapshot_type="run",
            run_id=run_id,
            model_config_hash="h" * 64,
            effective_params={"temperature": 0.2},
        )
        run = await records.create_run_record(
            session, ctx, run_id=run_id, run_snapshot_id=snap.snapshot_id
        )
        await session.commit()
        return str(run.run_id)


@pytest.mark.asyncio
async def test_each_attempt_call_record_and_retry_fallback_links(runtime_pg):
    run_id = await _seed_run(runtime_pg)
    factory = runtime_pg["async_factory"]
    t0 = datetime.now(UTC)
    async with factory() as session:
        call_snaps = [
            await records.write_call_snapshot(
                session, run_id=run_id, model_config_hash=f"h{i}", effective_params={"i": i}
            )
            for i in range(3)
        ]
        first = await records.write_call_record(
            session,
            run_id=run_id,
            task_type="requirement_analysis",
            call_snapshot_id=call_snaps[0].snapshot_id,
            requested_model_id="m-primary",
            actual_model_id="m-primary",
            attempt_index=0,
            status="error",
            error_type="rate_limit_error",
            usage={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
            currency="CNY",
            total_cost=0.1,
            cost_source="estimated",
            created_at=t0,
        )
        second = await records.write_call_record(
            session,
            run_id=run_id,
            task_type="requirement_analysis",
            call_snapshot_id=call_snaps[1].snapshot_id,
            requested_model_id="m-primary",
            actual_model_id="m-primary",
            attempt_index=1,
            retry_of_call_id=first.call_id,
            status="success",
            usage={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
            currency="USD",
            total_cost=0.05,
            cost_source="provider_reported",
            created_at=t0 + timedelta(milliseconds=1),
        )
        await records.write_call_record(
            session,
            run_id=run_id,
            task_type="requirement_analysis",
            call_snapshot_id=call_snaps[2].snapshot_id,
            requested_model_id="m-primary",
            actual_model_id="m-fallback",
            attempt_index=0,
            fallback_of_call_id=second.call_id,
            fallback_used=True,
            fallback_reason="timeout",
            status="success",
            usage={"input_tokens": 50, "output_tokens": 10, "total_tokens": 60},
            created_at=t0 + timedelta(milliseconds=2),
        )
        run = await records.refresh_run_aggregates(session, run_id)
        await session.commit()
        assert first.call_id != second.call_id
        assert run.call_count == 3
        assert run.retry_count == 1
        assert run.fallback_count == 1
        assert run.cost_total["CNY"]["estimated"] == pytest.approx(0.1)
        assert run.cost_total["USD"]["provider_reported"] == pytest.approx(0.05)
        assert run.cost_total["unpriced_call_count"] == 1
        assert run.usage["total_tokens"] == 300
        calls = await records.list_calls_for_run(session, run_id)
        assert [c.attempt_index for c in calls] == [0, 1, 0]
        assert calls[1].retry_of_call_id == first.call_id
        assert calls[2].fallback_of_call_id == second.call_id
        snap = await records.get_snapshot(session, call_snaps[0].snapshot_id)
        assert snap.snapshot_type == "call"


def test_records_module_has_no_update_delete_api():
    public = {name for name in dir(records) if not name.startswith("_")}
    for forbidden in ("update_call", "delete_call", "update_snapshot", "delete_snapshot"):
        assert forbidden not in public


@pytest.mark.asyncio
async def test_recover_stale_running_runs(runtime_pg):
    old_run = await _seed_run(runtime_pg, session_id=uuid4())
    fresh_run = await _seed_run(runtime_pg, session_id=uuid4())
    factory = runtime_pg["async_factory"]
    now = datetime.now(UTC)
    async with factory() as session:
        from uuid import UUID

        from reqradar.kernel.models import AnalysisRunRecord

        old = await session.get(AnalysisRunRecord, UUID(old_run))
        old.started_at = now - timedelta(hours=2)
        old.created_at = now - timedelta(hours=2)
        fresh = await session.get(AnalysisRunRecord, UUID(fresh_run))
        fresh.started_at = now
        await session.commit()
    async with factory() as session:
        sessions = await records.recover_stale_running_runs(
            session, threshold_seconds=3600, now=now, commit=True
        )
        assert len(sessions) == 1
        from uuid import UUID

        from reqradar.kernel.models import AnalysisRunRecord

        old = await session.get(AnalysisRunRecord, UUID(old_run))
        fresh = await session.get(AnalysisRunRecord, UUID(fresh_run))
        assert old.status == "failed"
        assert old.failure_reason == "process_crash_recovery"
        assert old.last_error_at is not None
        assert fresh.status == "running"
    # 幂等
    async with factory() as session:
        again = await records.recover_stale_running_runs(
            session, threshold_seconds=3600, now=now, commit=True
        )
        assert again == []
