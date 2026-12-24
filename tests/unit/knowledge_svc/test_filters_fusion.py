"""FilterSpec / RRF / 查询计划 / 冲突阈值与归一化单元测试。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from reqradar.knowledge_svc.application.search import (
    build_fulltext_query,
    parse_tsquery_lexemes,
)
from reqradar.knowledge_svc.approval import conflict
from reqradar.knowledge_svc.errors import UserInputError
from reqradar.knowledge_svc.search.filters import FilterSpec, compile_sqlalchemy
from reqradar.knowledge_svc.search.fusion import SearchResult, rrf_fuse
from reqradar.knowledge_svc.search.query_plan import build_query_plan


def _result(node_id, score=0.5, source="vector", **kw):
    return SearchResult(
        node_id=node_id,
        title=kw.get("title", "t"),
        content="c",
        node_type=kw.get("node_type", "Glossary"),
        score=score,
        source=source,
        properties={},
        tags=[],
    )


def test_filter_spec_validation_and_compile():
    pid = uuid.uuid4()
    spec = FilterSpec(
        project_id=pid,
        node_types=("Glossary", "Risk"),
        freshness="active",
        confidence_min=0.6,
        tags=("auth",),
        tags_op="any",
    )
    clauses = compile_sqlalchemy(spec)
    sql = " AND ".join(str(c.compile()) for c in clauses)
    assert "project_id" in sql and "type IN" in sql and "freshness" in sql
    assert "confidence_score" in sql and "tags" in sql

    with pytest.raises(UserInputError):
        FilterSpec(node_types=("Nope",))
    with pytest.raises(UserInputError):
        FilterSpec(tags=("a",), tags_op="xor")
    with pytest.raises(UserInputError):
        FilterSpec(freshness="old")


def test_rrf_fuse_accumulates_scores_and_preserves_rank_fields():
    a, b, c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    l1 = [_result(a, 0.9), _result(b, 0.8)]
    l2 = [_result(b, 0.7, source="fulltext"), _result(c, 0.6, source="exact")]
    fused = rrf_fuse([l1, l2], k=60, top_n=10)
    assert [r.node_id for r in fused] == [b, a, c]
    assert fused[0].rank_score_kind == "rrf"
    assert fused[0].rank_score == pytest.approx(1 / 62 + 1 / 61)
    assert all(r.source == "fused" for r in fused)
    assert rrf_fuse([], top_n=5) == []
    assert len(rrf_fuse([l1, l2], top_n=2)) == 2


def test_fulltext_query_modes_and_lexemes():
    assert build_fulltext_query("用户 登录", "all") == "用户 登录"
    assert build_fulltext_query("用户 登录", "any") == "用户 OR 登录"
    assert build_fulltext_query("single", "any") == "single"
    with pytest.raises(UserInputError):
        build_fulltext_query("x", "bad")
    assert parse_tsquery_lexemes("'扫' <-> '码' & '搜索' & '扫'") == ["扫", "码", "搜索"]


def test_query_plan_extracts_identifiers():
    plan = build_query_plan(
        "看看 src/auth/login.py 里的 LoginService 和 user_repo", "看看 src/auth/login.py"
    )
    assert plan.semantic_query.startswith("看看")
    assert "src/auth/login.py" in plan.exact_terms
    assert "LoginService" in plan.exact_terms
    assert "user_repo" in plan.exact_terms


@pytest.mark.asyncio
async def test_search_knowledge_uses_default_min_score_threshold(monkeypatch):
    from reqradar.knowledge_svc.application import search as search_mod
    from reqradar.knowledge_svc.application.principal import PrincipalContext

    captured: dict = {}

    async def fake_hybrid_search(**kwargs):
        captured.update(kwargs)
        return {"fused": [], "fused_pool": []}

    monkeypatch.setattr(search_mod, "hybrid_search", fake_hybrid_search)
    project_id = uuid.uuid4()
    principal = PrincipalContext(
        actor_id="user-1", role="admin", project_scope=frozenset({project_id})
    )
    result = await search_mod.search_knowledge(
        session_factory=None,
        embedding_client=SimpleNamespace(),
        graph_store=SimpleNamespace(),
        principal=principal,
        project_id=project_id,
        query="绝对不存在的关键字XYZ",
    )
    assert result["fused"] == []
    assert captured["min_score"] == pytest.approx(0.2)


@pytest.mark.asyncio
async def test_rerank_filters_all_candidates_when_best_score_is_noise(monkeypatch):
    from reqradar.knowledge_svc.search import fusion

    class FakeSettings:
        ENABLE_RERANK = True
        RERANK_TOP_K = 10

    class FakeEmbedding:
        async def has_rerank(self):
            return True

        async def rerank(self, query, texts):
            return [0.0023, 0.0011, 0.0004]

    monkeypatch.setattr(fusion, "get_settings", lambda: FakeSettings())
    items = [
        _result(uuid.uuid4(), 0.30, source="vector") for _ in range(3)
    ]
    fused = fusion.rrf_fuse([items], top_n=10)
    filtered = await fusion._apply_rerank(
        fused, FakeEmbedding(), 10, "绝对不存在的关键字XYZ"
    )
    assert filtered == []


def test_conflict_threshold_override_and_identity_normalizer(monkeypatch):
    fake_settings = SimpleNamespace(
        CONFLICT_SIMILARITY_THRESHOLD=0.85,
        CONFLICT_THRESHOLD_BY_TYPE={"Risk": 0.8},
    )
    monkeypatch.setattr(conflict, "get_settings", lambda: fake_settings)
    assert conflict.conflict_threshold_for("Glossary") == 0.85
    assert conflict.conflict_threshold_for("Risk") == 0.8

    assert conflict._match_key_attrs({"term": "  Token "}, {"term": "token"}, "Glossary") == {
        "term": "  Token "
    }
    assert conflict._match_key_attrs({"term": "Token"}, {"term": "other"}, "Glossary") is None
    assert (
        conflict._match_key_attrs(
            {"name": "A", "file_path": "a.py"},
            {"name": "A", "file_path": "b.py"},
            "CodeSnippet",
        )
        is None
    )
