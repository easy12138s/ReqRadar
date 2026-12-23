"""Context Sources（knowledge-service 适配）与 Context Pipeline 接入单元测试。"""

from __future__ import annotations

import uuid

import pytest

from reqradar.cognitive_rt.cognition.context_pipeline import ContextPipeline
from reqradar.cognitive_rt.cognition.context_sources import (
    ArchitectureDocSource,
    ContextItem,
    ProjectMemorySource,
)
from reqradar.cognitive_rt.cognition.runner import create_pipeline
from reqradar.infrastructure.knowledge import KnowledgeServiceError
from reqradar.kernel.types import ContextKind


class FakeKnowledgeClient:
    def __init__(self, *, fail=False, items=None):
        self.fail = fail
        self.calls: list[dict] = []
        self.items = (
            items
            if items is not None
            else [
                {
                    "node_id": "11111111-1111-1111-1111-111111111111",
                    "title": "访问令牌",
                    "content": "用于身份认证的短期令牌",
                    "node_type": "Glossary",
                    "score": 0.88,
                    "rank_score": 0.03,
                    "rank_score_kind": "rrf",
                    "score_kind": "vector",
                    "vector_ready": True,
                    "confidence_score": 0.85,
                    "properties": {"term": "访问令牌"},
                    "tags": ["auth"],
                }
            ]
        )

    async def search(self, principal, project_id, query, **kwargs):
        self.calls.append(
            {"principal": principal, "project_id": project_id, "query": query, **kwargs}
        )
        if self.fail:
            raise KnowledgeServiceError("down", status_code=503, code="KNOWLEDGE_UNAVAILABLE")
        return {"fused": self.items, "degraded": False, "query_terms": ["访问"]}

    async def close(self):
        return None


@pytest.mark.asyncio
async def test_project_memory_source_maps_knowledge_search_results():
    client = FakeKnowledgeClient()
    pid = uuid.uuid4()
    source = ProjectMemorySource(client=client)
    items = await source.collect(
        session_id="s-1", project_id=str(pid), query="登录鉴权", max_items=5
    )
    assert len(items) == 1
    item = items[0]
    assert isinstance(item, ContextItem)
    assert item.context_kind == ContextKind.MEMORY
    assert item.source_name == "ProjectMemorySource"
    assert "访问令牌" in item.content and "Glossary" in item.content
    assert item.l3_confidence == pytest.approx(0.85)
    assert item.token_count > 0
    assert item.metadata["node_id"].endswith("1111")
    assert item.metadata["node_type"] == "Glossary"
    assert item.metadata["retrieval_score"] == pytest.approx(0.88)
    assert item.metadata["score_kind"] == "vector"
    call = client.calls[0]
    assert call["project_id"] == str(pid)
    assert call["query"] == "登录鉴权"
    assert call["freshness"] == "active"
    assert call["confidence_min"] == 0.6
    assert "ProjectProfile" in call["node_types"] and "Risk" in call["node_types"]
    assert call["principal"].role == "service"


@pytest.mark.asyncio
async def test_source_degrades_empty_on_service_error_or_invalid_project():
    pid = uuid.uuid4()
    failing = ProjectMemorySource(client=FakeKnowledgeClient(fail=True))
    assert await failing.collect("s", str(pid), "query") == []

    ok_client = FakeKnowledgeClient()
    invalid = ArchitectureDocSource(client=ok_client)
    assert await invalid.collect("s", "not-a-uuid", "query") == []
    assert ok_client.calls == []


@pytest.mark.asyncio
async def test_create_pipeline_executes_with_knowledge_source():
    client = FakeKnowledgeClient()
    pid = str(uuid.uuid4())
    pipeline = create_pipeline(client=client)
    assert pipeline is not None and isinstance(pipeline, ContextPipeline)
    assert len(pipeline.sources) == 5
    result = await pipeline.execute(
        session_id="session-1",
        project_id=pid,
        query="登录鉴权",
        context_budget=8000,
    )
    assert result.items_count >= 1
    assert "访问令牌" in result.context
    assert "UNTRUSTED_CONTEXT_BEGIN:" in result.context
    # 5 个 knowledge 来源合并为一次混合检索（避免 5 路重复请求）
    assert len(client.calls) == 1
    assert all(c["project_id"] == pid for c in client.calls)
