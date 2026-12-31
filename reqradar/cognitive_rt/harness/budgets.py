"""Run 预算解析（优先级：服务端默认 → Agent.run_params.default → by_run_type → 服务端覆盖）。"""

from __future__ import annotations

from typing import Any

RUN_TYPE_BUDGET_DEFAULTS: dict[str, dict[str, int]] = {
    "FULL_ANALYSIS": {
        "max_rounds": 30,
        "max_tool_calls": 60,
        "max_no_progress_rounds": 6,
        "max_consecutive_failures": 5,
        "max_sub_run_depth": 2,
        "max_duration_seconds": 1800,
    },
    "INCREMENTAL_EXPLORATION": {
        "max_rounds": 12,
        "max_tool_calls": 24,
        "max_no_progress_rounds": 4,
        "max_consecutive_failures": 3,
        "max_sub_run_depth": 1,
        "max_duration_seconds": 600,
    },
    "LOCAL_VALIDATION": {
        "max_rounds": 8,
        "max_tool_calls": 16,
        "max_no_progress_rounds": 3,
        "max_consecutive_failures": 3,
        "max_sub_run_depth": 0,
        "max_duration_seconds": 300,
    },
    "PLAN_GENERATION": {
        "max_rounds": 12,
        "max_tool_calls": 24,
        "max_no_progress_rounds": 4,
        "max_consecutive_failures": 3,
        "max_sub_run_depth": 1,
        "max_duration_seconds": 600,
    },
}

BUDGET_SAFETY_CAPS: dict[str, int] = {
    "max_rounds": 60,
    "max_tool_calls": 120,
    "max_no_progress_rounds": 12,
    "max_consecutive_failures": 8,
    "max_sub_run_depth": 3,
    "max_duration_seconds": 3600,
}

ALLOWED_BUDGET_FIELDS = frozenset(RUN_TYPE_BUDGET_DEFAULTS["FULL_ANALYSIS"])


def _merge_allowed(target: dict[str, int], raw: Any) -> None:
    if not isinstance(raw, dict):
        return
    for k, v in raw.items():
        if k not in ALLOWED_BUDGET_FIELDS:
            continue
        try:
            iv = int(v)
        except (TypeError, ValueError):
            continue
        if iv <= 0:
            continue
        # Agent 配置只能收紧或调整到安全上限内；不得突破服务端安全上限。
        target[k] = min(iv, BUDGET_SAFETY_CAPS[k])


def resolve_budget(
    run_type: str,
    *,
    run_params: dict[str, Any] | None = None,
    server_override: dict[str, Any] | None = None,
) -> dict[str, int]:
    """解析并冻结生效预算；用户/LLM 传入的任意放大不会被接受。"""
    if run_type not in RUN_TYPE_BUDGET_DEFAULTS:
        raise ValueError(f"未知 Run 类型: {run_type}")
    budget = dict(RUN_TYPE_BUDGET_DEFAULTS[run_type])
    params = dict(run_params or {})
    _merge_allowed(budget, params.get("default"))
    by_run_type = params.get("by_run_type") or {}
    if isinstance(by_run_type, dict):
        _merge_allowed(budget, by_run_type.get(run_type))
    # 服务端 Dispatcher/模板表覆盖仅允许白名单字段且不得超过安全上限
    _merge_allowed(budget, server_override)
    return budget
