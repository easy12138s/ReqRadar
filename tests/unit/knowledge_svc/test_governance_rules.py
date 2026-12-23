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
    assert initial_confidence_for_source({"origin": "scan"}) == (0.6, "scan_generated")


def test_analysis_confidence_depends_on_evidence():
    conf, basis = initial_confidence_for_source({"origin": "analysis", "evidence_id": "ev-1"})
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

    q_scan = build_initial_quality({"origin": "scan"}, 0.6, "scan_generated", now=now)
    assert q_scan["human_verified"] is False
    assert "last_verified_at" not in q_scan
    assert q_scan["confidence_basis"] == "scan_generated"


def test_conflict_threshold_default_and_type_override(monkeypatch):
    import json

    from reqradar.knowledge_svc.approval.conflict import conflict_threshold_for
    from reqradar.knowledge_svc.config import get_settings

    get_settings.cache_clear()
    try:
        monkeypatch.setenv("CONFLICT_SIMILARITY_THRESHOLD", "0.85")
        monkeypatch.setenv("CONFLICT_THRESHOLD_BY_TYPE", json.dumps({"Risk": 0.82}))
        get_settings.cache_clear()
        assert conflict_threshold_for("Glossary") == 0.85
        assert conflict_threshold_for("Risk") == 0.82
    finally:
        monkeypatch.delenv("CONFLICT_SIMILARITY_THRESHOLD", raising=False)
        monkeypatch.delenv("CONFLICT_THRESHOLD_BY_TYPE", raising=False)
        get_settings.cache_clear()
