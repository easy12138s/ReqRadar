"""knowledge-service 集成测试 fixtures。

要求：
- 真实 PG17 + AGE + knowledge 迁移已执行；
- 测试库名必须以 `_test` 结尾（默认 reqradar_test@127.0.0.1:5433，运行时角色 knowledge_runtime）；
- embedding 使用确定性 FakeEmbedding（不依赖真实模型）。
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import os
import sys
import uuid

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import pytest

DEFAULT_TEST_DSN = "postgresql+psycopg_async://knowledge_runtime:knowledge_runtime_dev@127.0.0.1:5433/reqradar_test"
TEST_KNOWLEDGE_DSN = os.environ.get("TEST_KNOWLEDGE_DATABASE_URL", DEFAULT_TEST_DSN)
os.environ.setdefault("KNOWLEDGE_DATABASE_URL", TEST_KNOWLEDGE_DSN)


class FakeEmbedding:
    """确定性 1024 维归一化向量（按文本 hash 生成），接口对齐 EmbeddingClient。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def _vector(self, text: str) -> list[float]:
        # 基于字符哈希的确定性 bag-of-chars 向量：共享字符的文本余弦相似度更高，
        # 足以覆盖搜索/阈值路径，同时保持完全离线确定性。
        values = [0.0] * 1024
        for ch in str(text):
            if ch.isspace():
                continue
            digest = hashlib.sha256(ch.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % len(values)
            values[idx] += 1.0 if digest[4] & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in values)) or 1.0
        return [v / norm for v in values]

    async def embed(self, texts, prompt=None, prompt_name=None):
        self.calls.extend(texts)
        return [self._vector(t) for t in texts]

    async def embed_one(self, text, prompt=None, prompt_name=None):
        return (await self.embed([text]))[0]

    async def has_rerank(self):
        return False

    async def rerank(self, query, texts):
        return [0.0 for _ in texts]

    async def health(self):
        return {
            "status": "ok",
            "profile": "knowledge_default",
            "dimension": 1024,
            "has_rerank": False,
        }

    async def close(self):
        return None


@pytest.fixture(scope="session")
def test_dsn() -> str:
    db_name = TEST_KNOWLEDGE_DSN.rsplit("/", 1)[-1].split("?", 1)[0]
    if not db_name.endswith("_test"):
        pytest.fail(f"测试库名必须以 _test 结尾: {db_name}")
    return TEST_KNOWLEDGE_DSN


@pytest.fixture(scope="session", autouse=True)
def _require_pg_test_database() -> None:
    """目录级前置探测：测试库不可用/未迁移时跳过全部集成测试（CI 无 PG 也能通过）。"""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    async def _probe() -> None:
        engine = create_async_engine(TEST_KNOWLEDGE_DSN)
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
                await conn.execute(text("SELECT 1 FROM knowledge.alembic_version LIMIT 1"))
        finally:
            await engine.dispose()

    try:
        asyncio.run(_probe())
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 测试库不可用/未迁移: {exc}")


@pytest.fixture()
def engine(test_dsn):
    from sqlalchemy.ext.asyncio import create_async_engine

    eng = create_async_engine(test_dsn, pool_pre_ping=True)
    yield eng
    try:
        asyncio.run(eng.dispose())
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture()
def session_factory(engine):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture()
def fake_embedding() -> FakeEmbedding:
    return FakeEmbedding()


@pytest.fixture()
def settings(test_dsn):
    from reqradar.knowledge_svc.config import Settings

    return Settings(
        KNOWLEDGE_DATABASE_URL=test_dsn,
        EMBEDDING_PROFILE="knowledge_default",
        EMBEDDING_DIMENSION=1024,
        HEALTH_REQUIRE_EMBEDDING=False,
        KNOWLEDGE_SERVICE_CREDENTIALS={
            "api-service": "api-secret",
            "cognitive-rt": "cognitive-secret",
            "integration-service": "integration-secret",
            "ingestion-service": "ingestion-secret",
        },
        KNOWLEDGE_TRUSTED_SERVICES=[
            "api-service",
            "cognitive-rt",
            "integration-service",
            "ingestion-service",
        ],
    )


@pytest.fixture()
def project_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture()
def app(session_factory, settings, fake_embedding, test_dsn):
    from sqlalchemy.ext.asyncio import create_async_engine

    from services.knowledge.app import create_app
    from services.knowledge.dependencies import get_embedding_client_dep

    # 检查测试库可连接；不可用时跳过全部集成测试
    async def _probe():
        engine = create_async_engine(test_dsn)
        try:
            async with engine.connect() as conn:
                from sqlalchemy import text

                await conn.execute(text("SELECT 1"))
                await conn.execute(text("SELECT 1 FROM knowledge.alembic_version LIMIT 1"))
        finally:
            await engine.dispose()

    try:
        asyncio.run(_probe())
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL 测试库不可用/未迁移: {exc}")

    application = create_app(session_factory=session_factory, settings=settings)
    application.dependency_overrides[get_embedding_client_dep] = lambda: fake_embedding
    return application


@pytest.fixture()
def client(app):
    from fastapi.testclient import TestClient

    # 某些 pytest-asyncio 配置下 loop policy 会被重置，TestClient 前再次确保 Selector
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    with TestClient(app) as c:
        yield c
