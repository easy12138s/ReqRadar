"""知识治理规则单测（初始置信度/quality 规则）。"""

from __future__ import annotations

from datetime import UTC, datetime

from reqradar.knowledge_svc.application.governance import (
    build_initial_quality,
    initial_confidence_for_source,
)


def test_initial_confidence_by_origin():
    assert initial_confidence_for_source({"origin": "user"}) == (0.9, "human_confirmed")
    assert initial_confidence_for_source({"origin": "import"})[0] == 0.85
    assert initial_confidence_for_source({"origin": "mcp"})[0] == 0.75


def test_analysis_confidence_depends_on_evidence():
    conf, basis = initial_confidence_for_source(
        {"origin": "analysis", "evidence_id": "ev-1"}
    )
    assert conf == 0.7
    assert basis == "analysis_with_evidence"
    low, low_basis = initial_confidence_for_source({"origin": "analysis"})
    assert low == 0.45
    assert low_basis == "analysis_without_evidence"
    # 低于默认上下文注入阈值 0.6
    assert low < 0.6 <= conf


def test_initial_quality_marks_human_verified():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    q = build_initial_quality({"origin": "user"}, 0.9, "human_confirmed", now=now)
    assert q["verification_count"] == 0
    assert q["human_verified"] is True
    assert q["confidence_basis"] == "human_confirmed"
    assert q["last_verified_at"].startswith("2026-01-01")

    q_agent = build_initial_quality(
        {"origin": "analysis", "evidence_id": "ev-1"},
        0.7,
        "analysis_with_evidence",
        now=now,
    )
    assert q_agent["human_verified"] is False
    assert "last_verified_at" not in q_agent
    assert q_agent["initial_confidence"] == 0.7
