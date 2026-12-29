"""T0.5 source.evidence 规范化测试。"""

from __future__ import annotations

import pytest

from reqradar.knowledge_svc.application.cognition import (
    CODE_REFS_MAX_ITEMS,
    EVIDENCE_EXCERPT_MAX,
    EVIDENCE_MAX_ITEMS,
    normalize_code_ref,
    normalize_doc_ref,
    normalize_source,
)
from reqradar.knowledge_svc.errors import UserInputError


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


def test_normalize_code_ref_valid_and_normalizes_path():
    ref = {
        "source_id": "repo:p1",
        "repo_revision": "abc123",
        "file_path": ".\\src\\modules\\auth.py",
        "qualified_name": "AuthService.login",
        "symbol_kind": "method",
        "line_start": 10,
        "line_end": 30,
        "code_module_id": "m-1",
        "unknown_key": "dropped",
    }
    out = normalize_code_ref(ref)
    assert out == {
        "source_id": "repo:p1",
        "repo_revision": "abc123",
        "file_path": "src/modules/auth.py",
        "qualified_name": "AuthService.login",
        "symbol_kind": "method",
        "line_start": 10,
        "line_end": 30,
        "code_module_id": "m-1",
    }


@pytest.mark.parametrize(
    "bad",
    [
        "not-dict",
        {},
        {"source_id": "", "file_path": "a.py", "symbol_kind": "file"},
        {"source_id": "repo:p1", "file_path": "./", "symbol_kind": "file"},
        {"source_id": "repo:p1", "file_path": "a.py", "symbol_kind": "unknown"},
        {"source_id": "repo:p1", "file_path": "a.py", "symbol_kind": "file", "line_start": -1},
        {
            "source_id": "repo:p1",
            "file_path": "a.py",
            "symbol_kind": "file",
            "line_start": 10,
            "line_end": 5,
        },
        {"source_id": "repo:p1", "file_path": "a.py", "symbol_kind": "file", "line_start": "1"},
    ],
)
def test_normalize_code_ref_rejects_invalid(bad):
    with pytest.raises(UserInputError):
        normalize_code_ref(bad)


def test_normalize_source_code_ref_and_code_refs_dedupe_and_cap():
    base = {
        "source_id": "repo:p1",
        "file_path": "src/a.py",
        "qualified_name": "A.fn",
        "symbol_kind": "function",
    }
    refs = [
        dict(base, file_path=f"src/a{i}.py", line_start=i)
        for i in range(CODE_REFS_MAX_ITEMS + 5)
    ]
    refs.insert(1, dict(base, file_path="src/a0.py"))  # 去重
    out = normalize_source({"code_ref": base, "code_refs": refs})
    assert out["code_ref"]["file_path"] == "src/a.py"
    assert len(out["code_refs"]) == CODE_REFS_MAX_ITEMS
    assert out["code_refs"][0]["line_start"] == 0

    # 不完整绑定允许缺 source_id/symbol_kind，保留仍可用于代码绑定的字段
    partial = normalize_source({"code_ref": {"source_id": "repo:p1", "file_path": "a.py"}})
    assert partial["code_ref"] == {"source_id": "repo:p1", "file_path": "a.py"}
    assert normalize_source({"code_ref": {"file_path": "a.py"}})["code_ref"] == {"file_path": "a.py"}
    with pytest.raises(UserInputError):
        normalize_source({"code_ref": {"line_start": 1}})
    with pytest.raises(UserInputError):
        normalize_source({"code_refs": "not-a-list"})
    with pytest.raises(UserInputError):
        normalize_source({"code_refs": [{"source_id": "repo:p1"}]})


def test_normalize_doc_ref_valid_and_invalid():
    ref = {
        "raw_context_id": "rc-1",
        "source_id": "doc:p1:req.md",
        "document_id": "p1:req.md",
        "chunk_id": "c-1",
        "content_hash": "hash-1",
        "section_path": "1.2 架构",
        "page_number": 3,
        "unknown": "drop",
    }
    normalized = normalize_doc_ref(ref)
    assert normalized == {
        "raw_context_id": "rc-1",
        "source_id": "doc:p1:req.md",
        "document_id": "p1:req.md",
        "chunk_id": "c-1",
        "content_hash": "hash-1",
        "section_path": "1.2 架构",
        "page_number": 3,
    }
    # 兼容旧数据：仅 raw_context_id + content_hash 仍合法
    assert normalize_doc_ref({"raw_context_id": "rc-old", "content_hash": "h"}) == {
        "raw_context_id": "rc-old",
        "content_hash": "h",
    }
    for bad in (
        "not-dict",
        {},
        {"raw_context_id": "rc-1"},
        {"content_hash": "h"},
        {"raw_context_id": "rc-1", "content_hash": "h", "page_number": -1},
        {"raw_context_id": "rc-1", "content_hash": "h", "page_number": "x"},
    ):
        with pytest.raises(UserInputError):
            normalize_doc_ref(bad)


def test_normalize_source_doc_ref_and_doc_refs_dedupe_cap():
    base = {"raw_context_id": "rc-1", "content_hash": "hash-1"}
    refs = [dict(base, chunk_id=f"c-{i}", content_hash=f"h-{i}") for i in range(55)]
    refs.insert(1, dict(base, chunk_id="c-0", content_hash="h-0"))
    out = normalize_source({"doc_ref": base, "doc_refs": refs})
    assert out["doc_ref"]["raw_context_id"] == "rc-1"
    assert len(out["doc_refs"]) == 50
    with pytest.raises(UserInputError):
        normalize_source({"doc_refs": "bad"})
    with pytest.raises(UserInputError):
        normalize_source({"doc_ref": {"raw_context_id": "rc-1"}})
