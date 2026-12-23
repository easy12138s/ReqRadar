"""T4.4 Agent 认知评测脚本报告模板测试。"""

from __future__ import annotations

from scripts.eval_agent_cognition import TaskResult, build_tasks, render_report


def test_eval_script_template_contains_three_tasks_and_manual_scores():
    tasks = build_tasks(
        project_id="p-1",
        module="auth",
        file_path="auth.py",
        requirement_id="req-1",
        task_text="实现邮箱登录",
        budget_tokens=2000,
    )
    results = [task for task, _ in tasks]
    report = render_report(results, project_id="p-1", generated_at="2026-12-23T00:00:00+00:00")
    assert "locate_module" in report
    assert "explain_rules" in report
    assert "assess_requirement_impact" in report
    assert "人工正确性" in report
    assert "人工可读性" in report
    assert "总工具调用" in report


def test_render_report_includes_metrics_and_notes():
    task = TaskResult(
        name="locate_module",
        description="定位模块",
        tool_calls=[
            {"tool": "get_module_context", "arguments": {"module": "auth"}, "response_chars": 400, "error": None}
        ],
        response_chars=400,
        returned_items=3,
        human_readability_score=5,
        human_accuracy_score=4,
        notes="清晰",
    )
    report = render_report([task], project_id="p-1", generated_at="t")
    assert "| locate_module | 1 | 400 | 100 | 3 | 0 | 4 | 5 | 清晰 |" in report
