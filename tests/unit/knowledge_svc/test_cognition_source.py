"""T0.5 source.evidence 规范化测试。"""

from __future__ import annotations

from reqradar.knowledge_svc.application.cognition import (
    EVIDENCE_EXCERPT_MAX,
    EVIDENCE_MAX_ITEMS,
    normalize_source,
)


def test_normalize_source_cleans_whitelist_and_truncates():
    raw = {
        "origin": "analysis",
        "evidence_id": "ev-legacy",
        "source_ref": "evidence:ev-legacy",
        "evidence": [
            {
                "evidence_id": "ev-1",
                "kind": "session_evidence",
                "type": "code",
                "source_uri": "src/a.py",
                "source_display_name": "a.py",
                "excerpt": "x" * 600,
                "observed_at": "2026-12-23T00:00:00+00:00",
                "session_id": "s-1",
                "confidence": 0.8,
                "unexpected": "drop-me",
                "secret": "drop-me-too",
            }
        ],
    }
    out = normalize_source(raw)
    assert out["origin"] == "analysis"
    assert out["evidence_id"] == "ev-legacy"
    assert out["source_ref"] == "evidence:ev-legacy"
    entry = out["evidence"][0]
    assert "unexpected" not in entry and "secret" not in entry
    assert entry["evidence_id"] == "ev-1"
    assert entry["source_uri"] == "src/a.py"
    assert entry["confidence"] == 0.8
    assert len(entry["excerpt"]) == EVIDENCE_EXCERPT_MAX
    # 不修改入参
    assert len(raw["evidence"][0]["excerpt"]) == 600


def test_normalize_source_drops_invalid_and_all_empty_entries():
    raw = {
        "origin": "analysis",
        "evidence": [
            "not-a-dict",
            {},
            {"evidence_id": "", "excerpt": ""},
            {"evidence_id": "ev-ok", "excerpt": "有效"},
        ],
    }
    out = normalize_source(raw)
    assert out["evidence"] == [{"evidence_id": "ev-ok", "excerpt": "有效"}]


def test_normalize_source_caps_items_at_max():
    raw = {
        "evidence": [
            {"evidence_id": f"ev-{i}", "excerpt": f"content-{i}"}
            for i in range(EVIDENCE_MAX_ITEMS + 5)
        ]
    }
    out = normalize_source(raw)
    assert len(out["evidence"]) == EVIDENCE_MAX_ITEMS


def test_normalize_source_non_list_evidence_dropped_and_legacy_kept():
    raw = {
        "origin": "analysis",
        "evidence_id": "ev-1",
        "source_ref": "evidence:ev-1",
        "evidence": "bad-value",
    }
    out = normalize_source(raw)
    assert "evidence" not in out
    assert out["evidence_id"] == "ev-1"
    assert out["source_ref"] == "evidence:ev-1"


def test_normalize_source_handles_none_and_non_dict():
    assert normalize_source(None) == {}
    assert normalize_source({"origin": "user"}) == {"origin": "user"}
