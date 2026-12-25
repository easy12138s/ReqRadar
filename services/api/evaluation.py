"""基准评测中心读模型与报告聚合（隔离于知识库）。"""

from __future__ import annotations

from typing import Any

from reqradar.kernel.models import EvaluationRun, EvaluationTask


def task_to_dict(task: EvaluationTask) -> dict[str, Any]:
    return {
        "id": str(task.id),
        "project_id": str(task.project_id),
        "task_key": task.task_key,
        "category": task.category,
        "difficulty": task.difficulty,
        "split": task.split,
        "status": task.status,
        "title": task.title,
        "prompt": task.prompt,
        "repo_scope": list(task.repo_scope or []),
        "snapshot_ref": dict(task.snapshot_ref or {}),
        "source_provenance": dict(task.source_provenance or {}),
        "gold_items": list(task.gold_items or []),
        "negative_examples": list(task.negative_examples or []),
        "rubric": dict(task.rubric or {}),
        "exclusion_list": list(task.exclusion_list or []),
        "created_by": task.created_by,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "updated_at": task.updated_at.isoformat() if task.updated_at else None,
    }


def run_to_dict(run: EvaluationRun) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "project_id": str(run.project_id),
        "task_id": str(run.task_id),
        "arm": run.arm,
        "repeat_index": run.repeat_index,
        "status": run.status,
        "model": run.model,
        "harness_version": run.harness_version,
        "config": dict(run.config or {}),
        "output": dict(run.output or {}),
        "trace": dict(run.trace or {}),
        "tokens": run.tokens,
        "duration_ms": run.duration_ms,
        "score": dict(run.score or {}),
        "created_by": run.created_by,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }


def filter_report_rows(
    pairs: list[tuple[EvaluationRun, EvaluationTask]],
    *,
    can_manage: bool,
    include_holdout: bool,
    harness_version: str | None = None,
) -> tuple[list[tuple[EvaluationRun, EvaluationTask]], list[str]]:
    """按 holdout 权限与运行批次过滤报告数据；批次列表只基于可见记录。"""
    visible = [
        (run, task)
        for run, task in pairs
        if task.split != "holdout" or (can_manage and include_holdout)
    ]
    versions = sorted({str(run.harness_version) for run, _task in visible if run.harness_version})
    if harness_version:
        visible = [
            (run, task) for run, task in visible if run.harness_version == harness_version
        ]
    return visible, versions


def aggregate_report(
    pairs: list[tuple[EvaluationRun, EvaluationTask]],
) -> dict[str, Any]:
    """按组别聚合运行记录中的数值评分（题级/条目级口径由 runner 固化到 score）。"""
    arms: dict[str, dict[str, Any]] = {}
    for arm in ("A", "B", "C"):
        arm_runs = [(run, task) for run, task in pairs if run.arm == arm]
        metric_sums: dict[str, float] = {}
        metric_counts: dict[str, int] = {}
        for run, _task in arm_runs:
            for key, value in (run.score or {}).items():
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    continue
                metric_sums[key] = metric_sums.get(key, 0.0) + float(value)
                metric_counts[key] = metric_counts.get(key, 0) + 1
        arms[arm] = {
            "runs": len(arm_runs),
            "tasks": len({str(task.id) for _run, task in arm_runs}),
            "metrics": {
                key: round(metric_sums[key] / metric_counts[key], 6)
                for key in sorted(metric_sums)
                if metric_counts[key] > 0
            },
            "avg_tokens": round(
                sum(run.tokens for run, _ in arm_runs) / len(arm_runs), 2
            )
            if arm_runs
            else 0,
            "avg_duration_ms": round(
                sum(run.duration_ms for run, _ in arm_runs) / len(arm_runs), 2
            )
            if arm_runs
            else 0,
        }
    return {
        "total_runs": len(pairs),
        "arms": arms,
    }
