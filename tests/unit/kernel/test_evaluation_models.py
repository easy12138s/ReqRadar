"""评测中心读模型测试。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from reqradar.kernel.models import EvaluationRun, EvaluationTask
from services.api.evaluation import aggregate_report, run_to_dict, task_to_dict


def test_evaluation_task_and_run_serializers():
    task = EvaluationTask(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        task_key="T-001",
        category="rule",
        difficulty="hard",
        split="dev",
        status="draft",
        title="医保撤销流程",
        prompt="变更题面",
        gold_items=[{"layer": "direct_code", "severity": "critical"}],
        rubric={"weights": {"critical": 0.5}},
        created_by="tester",
    )
    data = task_to_dict(task)
    assert data["task_key"] == "T-001"
    assert data["gold_items"][0]["severity"] == "critical"
    assert data["split"] == "dev"

    run = EvaluationRun(
        id=uuid.uuid4(),
        project_id=task.project_id,
        task_id=task.id,
        arm="C",
        repeat_index=1,
        status="succeeded",
        output={"claims": []},
        trace={"tool_calls": []},
        tokens=100,
        duration_ms=1200,
        score={"severe_miss": 0.0, "evidence_valid_rate": 0.9},
        created_by="tester",
        created_at=datetime.now(UTC),
    )
    run_data = run_to_dict(run)
    assert run_data["arm"] == "C"
    assert run_data["score"]["evidence_valid_rate"] == 0.9


def test_aggregate_report_averages_metrics_by_arm():
    project_id = uuid.uuid4()
    task = EvaluationTask(
        id=uuid.uuid4(),
        project_id=project_id,
        task_key="T-001",
        category="rule",
        difficulty="medium",
        split="dev",
        status="locked",
        title="t",
        prompt="p",
        created_by="tester",
    )
    runs = [
        EvaluationRun(
            id=uuid.uuid4(),
            project_id=project_id,
            task_id=task.id,
            arm="A",
            repeat_index=1,
            tokens=100,
            duration_ms=100,
            score={"severe_miss": 1.0},
            created_by="tester",
        ),
        EvaluationRun(
            id=uuid.uuid4(),
            project_id=project_id,
            task_id=task.id,
            arm="C",
            repeat_index=1,
            tokens=200,
            duration_ms=300,
            score={"severe_miss": 0.0, "evidence_valid_rate": 0.8},
            created_by="tester",
        ),
    ]
    report = aggregate_report([(r, task) for r in runs])
    assert report["total_runs"] == 2
    assert report["arms"]["A"]["runs"] == 1
    assert report["arms"]["A"]["metrics"]["severe_miss"] == 1.0
    assert report["arms"]["C"]["metrics"] == {"evidence_valid_rate": 0.8, "severe_miss": 0.0}
    assert report["arms"]["C"]["avg_tokens"] == 200
