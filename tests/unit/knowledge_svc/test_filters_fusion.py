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


def test_apply_min_score_filters_vector_hits_even_with_fulltext_overlap():
    from reqradar.knowledge_svc.search import fusion

    vector_hit = uuid.uuid4()
    fulltext_only = uuid.uuid4()
    exact_hit = uuid.uuid4()
    fused = [
        _result(vector_hit, 0.674, source="fused"),
        _result(fulltext_only, 0.016, source="fused"),
        _result(exact_hit, 1.0, source="fused"),
    ]
    fused[0].score_kind = "vector"
    fused[1].score_kind = "fulltext"
    fused[2].score_kind = "exact"
    # 即使 vector_hit 同时出现在 fulltext_results 中，只要有向量分（score_kind=vector）
    # 就必须按 min_score 阈值过滤；纯全文与 Exact 才豁免。
    filtered = fusion._apply_min_score(
        fused,
        fulltext_results=[fused[0], fused[1]],
        min_score=0.95,
        exact_results=[fused[2]],
    )
    assert [item.node_id for item in filtered] == [fulltext_only, exact_hit]

    # 显式 min_score（strict）时全文命中也按返回 score 过滤，仅 Exact 豁免
    strict = fusion._apply_min_score(
        fused,
        fulltext_results=[fused[0], fused[1]],
        min_score=0.95,
        exact_results=[fused[2]],
        include_fulltext=True,
    )
    assert [item.node_id for item in strict] == [exact_hit]


def test_graph_node_summary_includes_content_preview():
    from datetime import UTC, datetime

    from reqradar.knowledge_svc.application.graph import _node_summary

    node = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        type="Requirement",
        title="限价回写",
        content="需求正文" * 100,
        properties={"priority": "P1", "module": "医保"},
        tags=[],
        source={},
        quality={},
        status="approved",
        freshness="active",
        confidence_score=1.0,
        version=1,
        requirement_key="SYS-1795",
        created_by="tester",
        created_at=datetime.now(UTC),
        is_deleted=False,
    )
    summary = _node_summary(node)
    assert summary["content_preview"] == ("需求正文" * 100)[:240]
    assert summary["title"] == "限价回写"


def test_apply_vector_scores_uses_one_for_exact_hits():
    from reqradar.knowledge_svc.search import fusion

    exact = _result(uuid.uuid4(), 0.016, source="fused")
    scored = fusion._apply_vector_scores([exact], vector_results=[], exact_results=[exact])
    assert scored[0].score_kind == "exact"
    assert scored[0].score == 1.0


@pytest.mark.asyncio
async def test_search_knowledge_prioritizes_exact_requirement_key(monkeypatch):
    from datetime import UTC, datetime

    from reqradar.knowledge_svc.application import search as search_mod
    from reqradar.knowledge_svc.application.principal import PrincipalContext

    project_id = uuid.uuid4()
    principal = PrincipalContext(
        actor_id="user-1", role="admin", project_scope=frozenset({project_id})
    )
    exact_node_id = uuid.uuid4()
    other_node_id = uuid.uuid4()
    exact_result = search_mod.SearchResult(
        node_id=exact_node_id,
        title="限价回写需求",
        content="需求正文",
        node_type="Requirement",
        score=1.0,
        source="exact",
        properties={"module": "医保", "priority": "P1"},
        tags=[],
        requirement_key="SYS-1795",
        score_kind="exact",
        rank_score=1.0,
        rank_score_kind="exact",
    )
    other_result = search_mod.SearchResult(
        node_id=other_node_id,
        title="提及 SYS-1795 的方案",
        content="方案",
        node_type="Solution",
        score=0.016,
        source="fulltext",
        properties={},
        tags=[],
        score_kind="fulltext",
        rank_score=0.016,
        rank_score_kind="rrf",
    )

    async def fake_hybrid_search(**kwargs):
        return {"fused": [other_result], "fused_pool": [other_result]}

    async def fake_exact(session_factory, *, query, filters, top_k):
        assert query == "SYS-1795"
        return [exact_result]

    async def fake_ready_ids(session, ids):
        return set(ids)

    class FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

    class FakeSession:
        async def execute(self, stmt):
            return FakeResult(
                [
                    (exact_node_id, "active", datetime.now(UTC), {"origin": "import"}),
                    (other_node_id, "active", datetime.now(UTC), {"origin": "import"}),
                ]
            )

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    def fake_session_factory():
        return FakeSession()

    monkeypatch.setattr(search_mod, "hybrid_search", fake_hybrid_search)
    monkeypatch.setattr(search_mod, "_exact_requirement_results", fake_exact)
    monkeypatch.setattr(search_mod, "get_node_ids_with_vectors", fake_ready_ids)
    result = await search_mod.search_knowledge(
        session_factory=fake_session_factory,
        embedding_client=SimpleNamespace(),
        graph_store=SimpleNamespace(),
        principal=principal,
        project_id=project_id,
        query="SYS-1795",
        top_k=5,
    )
    assert result["fused"][0]["node_id"] == str(exact_node_id)
    assert result["fused"][0]["requirement_key"] == "SYS-1795"
    assert result["fused"][0]["score"] == 1.0
    assert result["fused"][0]["score_kind"] == "exact"
    assert result["fused"][1]["node_id"] == str(other_node_id)


@pytest.mark.asyncio
async def test_search_knowledge_include_full_content_and_skip_rerank(monkeypatch):
    from datetime import UTC, datetime

    from reqradar.knowledge_svc.application import search as search_mod
    from reqradar.knowledge_svc.application.principal import PrincipalContext
    from reqradar.knowledge_svc.search import fusion

    project_id = uuid.uuid4()
    principal = PrincipalContext(
        actor_id="user-1", role="admin", project_scope=frozenset({project_id})
    )
    node_id = uuid.uuid4()
    full_text = "完整需求正文" * 100
    result_item = search_mod.SearchResult(
        node_id=node_id,
        title="限价助手",
        content=full_text[:200] + "...",
        node_type="Requirement",
        score=0.9,
        source="vector",
        properties={},
        tags=[],
        score_kind="vector",
        rank_score=0.9,
        rank_score_kind="rrf",
    )
    captured: dict = {}

    async def fake_hybrid_search(**kwargs):
        captured.update(kwargs)
        return {"fused": [result_item], "fused_pool": [result_item]}

    async def fake_exact(session_factory, *, query, filters, top_k):
        return []

    async def fake_ready_ids(session, ids):
        return {node_id}

    async def fake_load_full_contents(node_ids, *, session_factory=None, status="approved"):
        assert status == "approved"
        return {node_id: full_text}

    class FakeResult:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

    class FakeSession:
        async def execute(self, stmt):
            return FakeResult(
                [(node_id, "active", datetime.now(UTC), {"origin": "import"})]
            )

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    def fake_session_factory():
        return FakeSession()

    monkeypatch.setattr(search_mod, "hybrid_search", fake_hybrid_search)
    monkeypatch.setattr(search_mod, "_exact_requirement_results", fake_exact)
    monkeypatch.setattr(search_mod, "get_node_ids_with_vectors", fake_ready_ids)
    monkeypatch.setattr(fusion, "_load_full_contents", fake_load_full_contents)
    result = await search_mod.search_knowledge(
        session_factory=fake_session_factory,
        embedding_client=SimpleNamespace(),
        graph_store=SimpleNamespace(),
        principal=principal,
        project_id=project_id,
        query="限价助手",
        node_types=("Requirement",),
        top_k=5,
        include_full_content=True,
        skip_rerank=True,
    )
    assert captured["skip_rerank"] is True
    assert result["fused"][0]["content"] == full_text
    assert result["fused"][0]["content_truncated"] is False

    preview = await search_mod.search_knowledge(
        session_factory=fake_session_factory,
        embedding_client=SimpleNamespace(),
        graph_store=SimpleNamespace(),
        principal=principal,
        project_id=project_id,
        query="限价助手",
        node_types=("Requirement",),
        top_k=5,
        include_full_content=False,
        skip_rerank=False,
    )
    assert captured["skip_rerank"] is False
    assert preview["fused"][0]["content"].endswith("...")
    assert preview["fused"][0]["content_truncated"] is True


@pytest.mark.asyncio
async def test_hybrid_search_skip_rerank_skips_cross_encoder(monkeypatch):
    from reqradar.knowledge_svc.search import fusion

    node_id = uuid.uuid4()
    item = fusion.SearchResult(
        node_id=node_id,
        title="限价助手",
        content="正文",
        node_type="Requirement",
        score=0.9,
        source="vector",
        properties={},
        tags=[],
        score_kind="vector",
    )

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class FakeVectorSearcher:
        def __init__(self, client):
            pass

        async def search_by_vector(self, session, vector, *, top_k=50, filters=None):
            return [item]

    class FakeFullTextSearcher:
        async def search(self, session, query, top_k=50, filters=None):
            return []

        async def explain(self, session, query):
            return ""

    class FakeGraphSearcher:
        def __init__(self, store):
            pass

        async def traverse(self, *args, **kwargs):
            return []

    class FakeEmbedding:
        async def embed_one(self, query, prompt_name="query"):
            return [0.1, 0.2]

        async def has_rerank(self):
            raise AssertionError("skip_rerank=True 不应调用 reranker")

    monkeypatch.setattr(
        "reqradar.knowledge_svc.search.vector.VectorSearcher", FakeVectorSearcher
    )
    monkeypatch.setattr(
        "reqradar.knowledge_svc.search.fulltext.FullTextSearcher",
        FakeFullTextSearcher,
    )
    monkeypatch.setattr(
        "reqradar.knowledge_svc.search.graph.GraphSearcher", FakeGraphSearcher
    )
    result = await fusion.hybrid_search(
        query="限价助手",
        embedding_client=FakeEmbedding(),
        graph_store=SimpleNamespace(),
        top_k=5,
        top_n=1,
        session_factory=FakeSession,
        skip_rerank=True,
    )
    assert len(result["fused"]) == 1
    assert result["fused"][0].node_id == node_id
    assert result["rerank_status"] == "skipped"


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
