"""Run 崩溃恢复扫描与冻结版本校验。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.domain.enums import RunStatus
from reqradar.cognitive_rt.domain.models import Run
from reqradar.cognitive_rt.domain.state_machines import RUN_TRANSITIONS, StateTransitionError, assert_transition
from reqradar.cognitive_rt.prompts.assembler import ASSEMBLER_VERSIONS, FrozenVersionUnavailableError


async def recover_expired_runs(db: AsyncSession, *, now: datetime | None = None, max_age_seconds: int = 0) -> dict[str, Any]:
    """扫描租约过期的 RUNNING Run：释放租约回到 PENDING 以便重启恢复。"""
    now = now or datetime.now(UTC)
    rows = (
        await db.execute(select(Run).where(Run.status == RunStatus.RUNNING.value))
    ).scalars().all()
    recovered = []
    for row in rows:
        expires = row.lease_expires_at
        if expires is not None:
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=UTC)
            if expires > now:
                continue
        row.status = RunStatus.PENDING.value
        row.lease_owner = None
        row.lease_expires_at = None
        row.updated_at = now
        recovered.append(str(row.id))
    await db.flush()
    return {"scanned": len(rows), "recovered": recovered}


def validate_frozen_versions(frozen: dict[str, Any]) -> None:
    """恢复必须使用冻结版本；缺失/不可用显式失败，不静默升级。"""
    assembler_version = frozen.get("assembler_version")
    if assembler_version and assembler_version not in ASSEMBLER_VERSIONS:
        raise FrozenVersionUnavailableError("assembler", str(assembler_version))
    agents = frozen.get("agents") or {}
    if isinstance(agents, dict):
        for key, snap in agents.items():
            if not isinstance(snap, dict):
                continue
            av = snap.get("assembler_version")
            if av and av not in ASSEMBLER_VERSIONS:
                raise FrozenVersionUnavailableError("assembler", str(av))
            if snap.get("missing"):
                raise FrozenVersionUnavailableError("agent", str(key))


async def resume_checkpoint_versions(db: AsyncSession, run_id: Any) -> dict[str, Any]:
    from reqradar.cognitive_rt.domain.run import get_run_row, latest_checkpoint

    run = await get_run_row(db, run_id)
    cp = await latest_checkpoint(db, run_id)
    if cp is None:
        return {"run_id": str(run_id), "checkpoint": None, "frozen_versions": dict(run.profile_snapshot or {})}
    frozen = dict(cp.get("frozen_versions") or {})
    validate_frozen_versions(frozen)
    return {"run_id": str(run_id), "checkpoint": cp, "frozen_versions": frozen}
