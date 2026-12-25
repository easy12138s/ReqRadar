"""知识治理规则单测（初始置信度/quality 规则）。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from reqradar.knowledge_svc.application import governance as governance_module
from reqradar.knowledge_svc.application.governance import (
    _match_source_revision,
    build_initial_quality,
    compute_governance_profile,
    impact_level_for_node,
    initial_confidence_for_source,
    reconcile_source_freshness,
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


def test_governance_profile_requires_evidence_for_important_nodes():
    profile = compute_governance_profile(
        node_type="Requirement",
        source={"origin": "import", "source_ref": "reqradar://requirements/a"},
        quality={"human_verified": False},
        properties={"priority": "P0", "module": "core"},
    )
    assert profile == {
        "provenance_type": "document_fact",
        "trust_level": "needs_review",
        "impact_level": "important",
    }


def test_governance_profile_marks_sourced_with_doc_ref():
    profile = compute_governance_profile(
        node_type="Requirement",
        source={
            "origin": "import",
            "doc_ref": {"raw_context_id": "r1", "content_hash": "abc"},
        },
        quality={"human_verified": False},
        properties={"priority": "P1", "module": "core"},
    )
    assert profile == {
        "provenance_type": "document_fact",
        "trust_level": "sourced",
        "impact_level": "important",
    }


def test_governance_profile_ai_inferred_is_candidate():
    profile = compute_governance_profile(
        node_type="Requirement",
        source={"origin": "analysis", "evidence": [{"kind": "code", "excerpt": "x"}]},
        quality={"human_verified": False},
        properties={"priority": "P2", "module": "core"},
    )
    assert profile["provenance_type"] == "ai_inferred"
    assert profile["trust_level"] == "candidate"
    assert profile["impact_level"] == "normal"


def test_governance_profile_verified_human_not_downgraded():
    profile = compute_governance_profile(
        node_type="Constraint",
        source={"origin": "import"},
        quality={"human_verified": True, "verification_count": 1, "last_verified_by": "u1"},
        properties={},
    )
    assert profile["provenance_type"] == "human_confirmed"
    assert profile["trust_level"] == "verified"
    assert profile["impact_level"] == "critical"


def test_governance_profile_legacy_import_human_verified_flag_not_trusted():
    profile = compute_governance_profile(
        node_type="Constraint",
        source={"origin": "import"},
        quality={"human_verified": True, "verification_count": 0},
        properties={},
    )
    assert profile["provenance_type"] == "document_fact"
    assert profile["trust_level"] == "needs_review"


def test_impact_level_for_node_types():
    assert impact_level_for_node("Constraint", {}) == "critical"
    assert impact_level_for_node("Decision", {}) == "critical"
    assert impact_level_for_node("Requirement", {"priority": "P0"}) == "important"
    assert impact_level_for_node("Requirement", {"priority": "P3"}) == "normal"
    assert impact_level_for_node("Risk", {"severity": "high"}) == "important"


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


def _stale_candidate_node(**source_overrides):
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        type="CodeSnippet",
        title="代码",
        content="内容",
        properties={},
        tags=[],
        freshness="active",
        status="approved",
        confidence_score=0.7,
        quality={"human_verified": False},
        version=1,
        source=source_overrides or {"code_ref": {"source_id": "repo:p1", "repo_revision": "old"}},
    )


def test_match_source_revision_rules():
    node = _stale_candidate_node(
        code_ref={"source_id": "repo:p1", "repo_revision": "rev-old"},
        doc_ref={"raw_context_id": "rc-1", "content_hash": "hash-old"},
        source_id="generic:p1",
        source_revision="g-old",
    )
    assert _match_source_revision(node, {"repo:p1": "rev-new"}) == (
        "repo:p1",
        "rev-old",
        "rev-new",
    )
    assert _match_source_revision(node, {"repo:p1": "rev-old"}) is None
    assert _match_source_revision(
        _stale_candidate_node(doc_ref={"raw_context_id": "rc-1", "content_hash": "h1"}),
        {"doc:rc-1": "h2"},
    ) == ("doc:rc-1", "h1", "h2")
    assert _match_source_revision(
        _stale_candidate_node(source_id="src:1", source_revision="v1"),
        {"src:1": "v2"},
    ) == ("src:1", "v1", "v2")
    stable_doc = _stale_candidate_node(
        doc_ref={
            "raw_context_id": "rc-new",
            "source_id": "doc:p1:req.md",
            "content_hash": "h1",
        }
    )
    assert _match_source_revision(stable_doc, {"doc:p1:req.md": "h2"}) == (
        "doc:p1:req.md",
        "h1",
        "h2",
    )
    assert _match_source_revision(stable_doc, {"doc:p1:req.md": "h1"}) is None
    assert _match_source_revision(stable_doc, {"doc:rc-old": "h2"}) is None
    legacy_doc = _stale_candidate_node(
        doc_ref={"raw_context_id": "rc-old", "content_hash": "h1"}
    )
    assert _match_source_revision(legacy_doc, {"doc:rc-old": "h2"}) == (
        "doc:rc-old",
        "h1",
        "h2",
    )
    assert _match_source_revision(_stale_candidate_node(), {"other": "x"}) is None
    assert _match_source_revision(
        _stale_candidate_node(code_ref={"source_id": "repo:p1"}),
        {"repo:p1": "rev-new"},
    ) is None


class _ScalarsResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _ReconcileSession:
    def __init__(self, rows):
        self.rows = rows
        self.flushed = 0

    async def execute(self, stmt):
        return _ScalarsResult(self.rows)

    async def flush(self):
        self.flushed += 1


@pytest.mark.asyncio
async def test_reconcile_source_freshness_marks_stale_with_revision_and_audit(monkeypatch):
    stale_node = _stale_candidate_node()
    same_node = _stale_candidate_node(
        code_ref={"source_id": "repo:p1", "repo_revision": "rev-new"}
    )
    no_ref_node = _stale_candidate_node(source={"origin": "user"})
    session = _ReconcileSession([stale_node, same_node, no_ref_node])
    revision_mock = AsyncMock()
    audit_mock = AsyncMock()
    monkeypatch.setattr(governance_module, "record_revisions_bulk", revision_mock)
    monkeypatch.setattr(governance_module, "write_audit_log", audit_mock)

    result = await reconcile_source_freshness(
        session,
        project_id=stale_node.project_id,
        source_revisions={"repo:p1": "rev-new"},
    )

    assert result["checked"] == 3
    assert result["marked"] == 1
    assert result["node_ids"] == [str(stale_node.id)]
    assert result["dry_run"] is False
    assert stale_node.freshness == "stale"
    assert stale_node.version == 2
    assert stale_node.status == "approved"
    assert stale_node.confidence_score == 0.7
    assert stale_node.quality == {"human_verified": False}
    assert same_node.freshness == "active" and same_node.version == 1
    assert no_ref_node.freshness == "active" and no_ref_node.version == 1
    revision_mock.assert_awaited_once()
    assert revision_mock.call_args.kwargs["action"] == "mark_stale_source"
    audit_mock.assert_awaited_once()
    audit_kwargs = audit_mock.call_args.kwargs
    assert audit_kwargs["action"] == "mark_stale"
    assert audit_kwargs["detail"] == {
        "reason": "source_revision_changed",
        "source_id": "repo:p1",
        "recorded_revision": "old",
        "current_revision": "rev-new",
    }


class _PagedReconcileSession:
    def __init__(self, pages):
        self.pages = list(pages)
        self.execute_calls = 0
        self.flushed = 0

    async def execute(self, stmt):
        self.execute_calls += 1
        rows = self.pages.pop(0) if self.pages else []
        return _ScalarsResult(rows)

    async def flush(self):
        self.flushed += 1


@pytest.mark.asyncio
async def test_reconcile_source_freshness_scans_all_pages_beyond_limit(monkeypatch):
    from datetime import UTC, datetime

    first = _stale_candidate_node(
        code_ref={"source_id": "repo:p1", "repo_revision": "rev-new"}
    )
    second = _stale_candidate_node(
        code_ref={"source_id": "repo:p1", "repo_revision": "rev-new"}
    )
    stale_last = _stale_candidate_node(
        code_ref={"source_id": "repo:p1", "repo_revision": "rev-old"}
    )
    for idx, node in enumerate((first, second, stale_last), start=1):
        node.created_at = datetime(2026, 1, 1, 0, 0, idx, tzinfo=UTC)
    session = _PagedReconcileSession([[first, second], [stale_last], []])
    monkeypatch.setattr(governance_module, "record_revisions_bulk", AsyncMock())
    monkeypatch.setattr(governance_module, "write_audit_log", AsyncMock())

    result = await reconcile_source_freshness(
        session,
        project_id=first.project_id,
        source_revisions={"repo:p1": "rev-new"},
        limit=2,
    )
    assert session.execute_calls == 2
    assert result["checked"] == 3
    assert result["marked"] == 1
    assert result["node_ids"] == [str(stale_last.id)]
    assert result["has_more"] is False
    assert stale_last.freshness == "stale"
    assert first.freshness == "active" and second.freshness == "active"


@pytest.mark.asyncio
async def test_reconcile_source_freshness_dry_run_does_not_mutate(monkeypatch):
    stale_node = _stale_candidate_node()
    session = _ReconcileSession([stale_node])
    revision_mock = AsyncMock()
    audit_mock = AsyncMock()
    monkeypatch.setattr(governance_module, "record_revisions_bulk", revision_mock)
    monkeypatch.setattr(governance_module, "write_audit_log", audit_mock)

    result = await reconcile_source_freshness(
        session,
        project_id=stale_node.project_id,
        source_revisions={"repo:p1": "rev-new"},
        dry_run=True,
    )

    assert result["marked"] == 1
    assert result["dry_run"] is True
    assert stale_node.freshness == "active"
    assert stale_node.version == 1
    revision_mock.assert_not_awaited()
    audit_mock.assert_not_awaited()
