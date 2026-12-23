"""P4 向量链路集成测试（真实 PG17 + pgvector vector_ip_ops）。

验证：
- ingestion 写路径（embedding JSON + embedding_vector + profile 元数据）；
- PgVectorStore pgvector 检索（project_id/is_stale 过滤、归一化内积=余弦距离）；
- vector_ip_ops 与归一化余弦一致性。
"""

from __future__ import annotations

import math
import os
import uuid
from types import SimpleNamespace

import pytest

DEFAULT_ADMIN_DSN = "postgresql+psycopg_async://reqradar:reqradar_dev@127.0.0.1:5433/reqradar_test"
ADMIN_DSN = os.environ.get("TEST_ADMIN_DATABASE_URL", DEFAULT_ADMIN_DSN)


class FakeEmbedding1024:
    def __init__(self) -> None:
        self._table = {
            "alpha": [1.0, 0.0],
            "beta": [0.0, 1.0],
            "query-alpha": [0.8, 0.6],
        }

    def _vec(self, text: str) -> list[float]:
        pair = self._table.get(text) or [0.6, 0.8]
        raw = [0.0] * 1024
        raw[0], raw[1] = pair
        norm = math.sqrt(sum(v * v for v in raw)) or 1.0
        return [v / norm for v in raw]

    def __call__(self, texts):
        return [self._vec(t) for t in texts]


@pytest.fixture()
async def pg_factory():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    if "reqradar_test" not in ADMIN_DSN:
        pytest.skip("测试库名必须以 _test 结尾")
    engine = create_async_engine(ADMIN_DSN, pool_pre_ping=True)
    try:
        async with engine.connect() as conn:
            from sqlalchemy import text

            await conn.execute(text("SELECT 1"))
            await conn.execute(text("SELECT embedding_vector FROM chunks LIMIT 0"))
    except Exception as exc:  # noqa: BLE001
        await engine.dispose()
        pytest.skip(f"PostgreSQL 测试库不可用/未迁移: {exc}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def _seed(factory):
    from reqradar.kernel.models import Chunk, Project

    project_a = uuid.uuid4()
    project_b = uuid.uuid4()
    async with factory() as session:
        session.add_all(
            [
                Project(
                    id=project_a,
                    name=f"vec-int-a-{uuid.uuid4().hex[:6]}",
                    source_type="empty",
                    status="ready",
                ),
                Project(
                    id=project_b,
                    name=f"vec-int-b-{uuid.uuid4().hex[:6]}",
                    source_type="empty",
                    status="ready",
                ),
            ]
        )
        await session.flush()
        rows = [
            Chunk(
                id=uuid.uuid4(),
                project_id=project_a,
                chunk_type="paragraph",
                content="alpha",
                position=0,
            ),
            Chunk(
                id=uuid.uuid4(),
                project_id=project_a,
                chunk_type="paragraph",
                content="beta",
                position=1,
            ),
            Chunk(
                id=uuid.uuid4(),
                project_id=project_a,
                chunk_type="paragraph",
                content="alpha",
                position=2,
                is_stale=True,
            ),
            Chunk(
                id=uuid.uuid4(),
                project_id=project_b,
                chunk_type="paragraph",
                content="alpha",
                position=0,
            ),
        ]
        session.add_all(rows)
        await session.commit()
    return project_a, project_b, rows


@pytest.mark.asyncio
async def test_ingestion_embedding_vector_and_pgvector_search(pg_factory):
    from reqradar.index_svc.vector_store import PgVectorStore
    from services.ingestion.app import _apply_pg_vectors

    project_a, project_b, rows = await _seed(pg_factory)
    embed = FakeEmbedding1024()
    vectors = {
        str(rows[0].id): embed._vec("alpha"),
        str(rows[1].id): embed._vec("beta"),
        str(rows[3].id): embed._vec("alpha"),
    }
    # 模拟 ingestion 写路径：embedding JSON + metadata + PG embedding_vector
    async with pg_factory() as session:
        from sqlalchemy import select

        from reqradar.kernel.models import Chunk

        db_rows = (
            (
                await session.execute(
                    select(Chunk).where(Chunk.project_id.in_([project_a, project_b]))
                )
            )
            .scalars()
            .all()
        )
        row_map = {str(r.id): r for r in db_rows}
        # 逐行赋值（rows[2] stale 故意不写向量）
        for idx in (0, 1, 3):
            row = row_map[str(rows[idx].id)]
            row.embedding = {"v": vectors[str(row.id)], "signature": "p:1024"}
            row.embedding_model = "test_profile"
            row.embedding_signature = "test_profile:1024"
        await session.commit()

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(is_postgres=True)))
    async with pg_factory() as session:
        await _apply_pg_vectors(session, request, "chunks", vectors)
        await session.commit()

    async with pg_factory() as session:
        from sqlalchemy import text

        non_null = (
            await session.execute(
                text(
                    "SELECT count(*) FROM chunks WHERE id = ANY(:ids) "
                    "AND embedding_vector IS NOT NULL"
                ),
                {"ids": [rows[0].id, rows[1].id, rows[3].id]},
            )
        ).scalar_one()
        assert non_null == 3
        sig = (
            await session.execute(
                text("SELECT embedding_signature FROM chunks WHERE id = :id"),
                {"id": rows[0].id},
            )
        ).scalar_one()
        assert sig == "test_profile:1024"

    store = PgVectorStore(
        pg_factory,
        collection_name="requirements",
        embedding_fn=embed,
        embedding_signature="test_profile:1024",
    )
    results = await store.search("alpha", top_k=5, project_id=str(project_a))
    assert results
    assert results[0].id == str(rows[0].id)
    assert results[0].metadata["path"] == "pgvector"
    # 归一化 alpha 与 alpha 距离≈0
    assert results[0].distance == pytest.approx(0.0, abs=1e-5)
    ids = {r.id for r in results}
    assert str(rows[2].id) not in ids  # stale 过滤
    assert str(rows[3].id) not in ids  # 跨项目过滤

    # query-alpha [0.8, 0.6] vs alpha [1, 0] => cosine 0.8 => distance 0.2
    approx = await store.search("query-alpha", top_k=5, project_id=str(project_a))
    assert approx[0].id == str(rows[0].id)
    assert approx[0].distance == pytest.approx(0.2, abs=1e-4)

    other = await store.search("alpha", top_k=5, project_id=str(project_b))
    assert [r.id for r in other] == [str(rows[3].id)]

    # 模型签名不一致的旧向量不得参与检索
    async with pg_factory() as session:
        from sqlalchemy import update

        from reqradar.kernel.models import Chunk

        await session.execute(
            update(Chunk).where(Chunk.id == rows[1].id).values(embedding_signature="old_model:1024")
        )
        await session.commit()
    stale_sig = await store.search("beta", top_k=5, project_id=str(project_a))
    assert all(r.id != str(rows[1].id) for r in stale_sig)

    # 清理
    async with pg_factory() as session:
        from sqlalchemy import delete

        from reqradar.kernel.models import Chunk, Project

        await session.execute(delete(Chunk).where(Chunk.project_id.in_([project_a, project_b])))
        await session.execute(delete(Project).where(Project.id.in_([project_a, project_b])))
        await session.commit()
