"""按模型角色/任务 Agent 的成本聚合、质量通过率与软预算提醒（不中断 Run）。"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.domain.enums import TASK_ROLE_MODEL_ROLE
from reqradar.cognitive_rt.domain.models import (
    ArtifactRevision,
    Notification,
    QualityCheck,
    RunResult,
    ToolExecution,
)
from reqradar.kernel.models import LLMCallRecord


def _uuid(v: Any):
    if v in (None, ""):
        return None
    if isinstance(v, UUID):
        return v
    try:
        return UUID(str(v))
    except (ValueError, TypeError):
        return None


def evaluate_soft_budget(
    *,
    used_tokens: int,
    warn_tokens: int = 10000,
    high_tokens: int = 20000,
    projected_tokens: int | None = None,
) -> dict[str, Any]:
    """非阻断预算提醒：只提示，不中断 Run、不自动切换模型。"""
    level = "NORMAL"
    message = ""
    if used_tokens >= high_tokens:
        level = "HIGH"
        message = f"Token 消耗已达到高阈值 {used_tokens}，预计后续消耗 {projected_tokens if projected_tokens is not None else used_tokens}"
    elif used_tokens >= warn_tokens:
        level = "WARNING"
        message = f"Token 消耗已达到预警值 {used_tokens}（预警 {warn_tokens}）"
    return {
        "level": level,
        "message": message,
        "used_tokens": int(used_tokens),
        "warn_tokens": int(warn_tokens),
        "high_tokens": int(high_tokens),
        "projected_tokens": int(projected_tokens) if projected_tokens is not None else None,
        "non_blocking": True,
        "should_interrupt": False,
        "auto_switch_model": False,
    }


async def emit_soft_budget_alert(
    db: AsyncSession,
    *,
    session_id: Any,
    recipient_user_id: str | None,
    used_tokens: int,
    warn_tokens: int = 10000,
    high_tokens: int = 20000,
) -> dict[str, Any] | None:
    alert = evaluate_soft_budget(used_tokens=used_tokens, warn_tokens=warn_tokens, high_tokens=high_tokens)
    if alert["level"] == "NORMAL":
        return None
    db.add(
        Notification(
            recipient_user_id=recipient_user_id,
            session_id=_uuid(session_id),
            notification_type="USAGE_BUDGET_WARNING",
            payload={"schema_version": "v1", **alert},
            action_required=False,
        )
    )
    await db.flush()
    return alert


async def aggregate_cost_observability(
    db: AsyncSession,
    *,
    session_id: Any | None = None,
    project_id: Any | None = None,
) -> dict[str, Any]:
    stmt = select(LLMCallRecord)
    if session_id:
        stmt = stmt.where(LLMCallRecord.session_id == _uuid(session_id))
    if project_id:
        from reqradar.kernel.models import AnalysisRunRecord

        run_ids = select(AnalysisRunRecord.run_id).where(AnalysisRunRecord.project_id == _uuid(project_id))
        stmt = stmt.where(LLMCallRecord.run_id.in_(run_ids))
    calls = (await db.execute(stmt)).scalars().all()

    by_role: dict[str, dict[str, Any]] = {}
    by_task: dict[str, dict[str, Any]] = {}
    currency_totals: dict[str, float] = {}
    for call in calls:
        task_type = str(call.task_type or "unknown")
        model_role = TASK_ROLE_MODEL_ROLE.get(task_type, "primary")
        usage = dict(call.usage or {})
        tokens_in = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        tokens_out = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        tokens_cached = int(usage.get("cached_tokens") or 0)
        cost = float(call.total_cost or 0.0)
        currency = str(call.currency or "UNKNOWN")
        for bucket, key in ((by_role, model_role), (by_task, task_type)):
            entry = bucket.setdefault(
                key,
                {
                    "calls": 0, "failures": 0, "fallbacks": 0,
                    "input_tokens": 0, "output_tokens": 0, "cached_tokens": 0,
                    "cost": {}, "agents": set(),
                },
            )
            entry["calls"] += 1
            if call.status != "success":
                entry["failures"] += 1
            if call.fallback_used:
                entry["fallbacks"] += 1
            entry["input_tokens"] += tokens_in
            entry["output_tokens"] += tokens_out
            entry["cached_tokens"] += tokens_cached
            if call.agent_key:
                entry["agents"].add(call.agent_key)
            entry["cost"][currency] = entry["cost"].get(currency, 0.0) + cost
        currency_totals[currency] = currency_totals.get(currency, 0.0) + cost
    for bucket in (by_role, by_task):
        for entry in bucket.values():
            entry["agents"] = sorted(entry["agents"])

    # 质量门禁通过率（PASS/OVERRIDDEN / 总确定性+语义检查记录）
    q_stmt = select(QualityCheck).where(QualityCheck.layer == "SEMANTIC")
    if session_id:
        rev_ids = select(ArtifactRevision.id).where(ArtifactRevision.session_id == _uuid(session_id))
        q_stmt = q_stmt.where(QualityCheck.revision_id.in_(rev_ids))
    checks = (await db.execute(q_stmt)).scalars().all()
    passed = sum(1 for c in checks if c.status in ("PASS", "WARN"))
    pass_rate = (passed / len(checks)) if checks else None

    # 有效结论 / 有效证据成本
    conclusion_count = len((await db.execute(select(RunResult))).scalars().all())
    ev_stmt = select(ToolExecution)
    if session_id:
        ev_stmt = ev_stmt.where(ToolExecution.session_id == _uuid(session_id))
    evidence_count = len((await db.execute(ev_stmt)).scalars().all())
    total_tokens = sum(
        int((c.usage or {}).get("total_tokens") or 0)
        or int((c.usage or {}).get("input_tokens") or 0) + int((c.usage or {}).get("output_tokens") or 0)
        for c in calls
    )
    total_cost = sum(currency_totals.values())
    return {
        "session_id": str(session_id) if session_id else None,
        "calls": len(calls),
        "tokens": {
            "input": sum(int((c.usage or {}).get("input_tokens") or 0) for c in calls),
            "output": sum(int((c.usage or {}).get("output_tokens") or 0) for c in calls),
            "cached": sum(int((c.usage or {}).get("cached_tokens") or 0) for c in calls),
            "total": total_tokens,
        },
        "cost_by_currency": currency_totals,
        "by_model_role": by_role,
        "by_task_agent": by_task,
        "quality_gate_pass_rate": pass_rate,
        "effective_conclusions": conclusion_count,
        "effective_evidence": evidence_count,
        "cost_per_valid_conclusion": (total_cost / conclusion_count) if conclusion_count else None,
        "cost_per_valid_evidence": (total_cost / evidence_count) if evidence_count else None,
        "soft_budget": evaluate_soft_budget(used_tokens=total_tokens),
    }
