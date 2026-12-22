"""PgVectorStore 单元测试（SQLite fallback 路径 + project/is_stale 过滤 + embedding 写入）。"""

from __future__ import annotations

import math
import uuid

import pytest
from sqlalchemy import select

from reqradar.index_svc.vector_store import Document, PgVectorStore, _cosine_similarity
from reqradar.kernel.models import Chunk


class FakeEmbedding:
    def __init__(self):
        self.calls: list[list[str]] = []
        self._table = {
            "alpha": [1.0, 0.0, 0.0, 0.0],
            "beta": [0.0, 1.0, 0.0, 0.0],
            "query-alpha": [0.8, 0.6, 0.0, 0.0],
        }

    def __call__(self, texts):
        self.calls.append(list(texts))
        result = []
        for text in texts:
            vec = self._table.get(text)
            if vec is None:
                # 根据字符 hash 生成确定性归一化向量
                seed = sum(ord(c) for c in text) % 4
                vec = [1.0 if i == seed else 0.0 for i in range(4)]
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            result.append([v / norm for v in vec])
        return result


async def _seed_chunks(factory, project_id: str, other_project_id: str):
    rows = [
        Chunk(
            id=uuid.uuid4(),
            project_id=uuid.UUID(project_id),
            chunk_type="paragraph",
            content="alpha",
            position=0,
        ),
        Chunk(
            id=uuid.uuid4(),
            project_id=uuid.UUID(project_id),
            chunk_type="paragraph",
            content="beta",
            position=1,
        ),
        Chunk(
            id=uuid.uuid4(),
            project_id=uuid.UUID(project_id),
            chunk_type="paragraph",
            content="alpha",
            position=2,
            is_stale=True,
        ),
        Chunk(
            id=uuid.uuid4(),
            project_id=uuid.UUID(other_project_id),
            chunk_type="paragraph",
            content="alpha",
            position=0,
        ),
    ]
    async with factory() as session:
        session.add_all(rows)
        await session.commit()
    return rows


@pytest.mark.asyncio
async def test_add_documents_and_search_filters_project_and_stale(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="vec-a")
    other_project_id = await seed_project(factory, name="vec-b")
    rows = await _seed_chunks(factory, project_id, other_project_id)
    alpha_id = str(rows[0].id)
    other_id = str(rows[3].id)

    embed = FakeEmbedding()
    store = PgVectorStore(factory, collection_name="requirements", embedding_fn=embed)
    # add_documents 更新指定行 embedding JSON
    await store.add_documents([Document(id=alpha_id, content="alpha")])
    async with factory() as session:
        chunk = await session.get(Chunk, rows[0].id)
        assert chunk.embedding and chunk.embedding["v"][0] == 1.0

    # 只对 alpha/beta/other 写入向量（stale 行不写，但即便写也应被过滤）
    await store.add_documents(
        [
            Document(id=str(rows[1].id), content="beta"),
            Document(id=other_id, content="alpha"),
        ]
    )
    results = await store.search("alpha", top_k=5, project_id=project_id)
    assert results
    assert results[0].id == alpha_id
    assert results[0].distance == pytest.approx(0.0, abs=1e-6)
    ids = {r.id for r in results}
    assert other_id not in ids
    assert str(rows[2].id) not in ids  # stale

    # 其他项目过滤
    other_results = await store.search("alpha", top_k=5, project_id=other_project_id)
    assert [r.id for r in other_results] == [other_id]

    # 语义近似：query-alpha 与 alpha 余弦 0.8
    approx = await store.search("query-alpha", top_k=5, project_id=project_id)
    assert approx[0].id == alpha_id
    assert approx[0].distance == pytest.approx(1.0 - 0.8, abs=1e-6)


@pytest.mark.asyncio
async def test_search_empty_or_embedding_failure_degrades_safely(
    runtime_pg, seed_project
):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    store = PgVectorStore(factory, collection_name="requirements", embedding_fn=FakeEmbedding())
    # 空库返回空列表
    assert await store.search("alpha", top_k=5, project_id=project_id) == []

    class BrokenEmbedding:
        def __call__(self, texts):
            raise RuntimeError("embedding unavailable")

    broken = PgVectorStore(
        factory, collection_name="requirements", embedding_fn=BrokenEmbedding()
    )
    assert await broken.search("alpha", top_k=5, project_id=project_id) == []


def test_cosine_similarity_normalized_matches_dot():
    a = [0.6, 0.8, 0.0]
    b = [0.8, 0.6, 0.0]
    assert _cosine_similarity(a, b) == pytest.approx(0.96, abs=1e-9)
    assert _cosine_similarity(a, a) == pytest.approx(1.0, abs=1e-9)
    assert _cosine_similarity([], a) == 0.0
