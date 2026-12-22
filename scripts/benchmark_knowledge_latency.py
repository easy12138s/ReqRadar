#!/usr/bin/env python3
"""P4/P5 性能基线脚本：向量检索 / AGE 查询 / embedding 服务延迟采样。

输出 JSON（p50/p95/avg ms）供 P5 验收归档；依赖环境：
- TEST_ADMIN_DATABASE_URL 默认 postgresql+psycopg_async://reqradar:reqradar_dev@127.0.0.1:5433/reqradar_test；
- 可选 EMBEDDING_SERVICE_URL（可达时采样 /embed 延迟；不可达跳过）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import statistics
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

DEFAULT_ADMIN_DSN = (
    "postgresql+psycopg_async://reqradar:reqradar_dev@127.0.0.1:5433/reqradar_test"
)


def _p(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(math.ceil(q * len(ordered))) - 1))
    return round(ordered[idx], 3)


def _stats(values: list[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "avg_ms": 0.0, "p50_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0}
    return {
        "count": len(values),
        "avg_ms": round(statistics.mean(values), 3),
        "p50_ms": _p(values, 0.5),
        "p95_ms": _p(values, 0.95),
        "max_ms": round(max(values), 3),
    }


class _FakeEmbedding:
    def _vec(self, text: str) -> list[float]:
        seed = sum(ord(c) for c in text) % 128
        vec = [0.0] * 1024
        vec[seed] = 1.0
        return vec

    def __call__(self, texts):
        return [self._vec(t) for t in texts]


async def _bench_vector(dsn: str, *, queries: int) -> dict[str, Any]:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from reqradar.index_svc.vector_store import PgVectorStore
    from reqradar.kernel.models import Chunk, Project

    engine = create_async_engine(dsn)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    project_id = uuid.uuid4()
    latencies: list[float] = []
    try:
        async with factory() as session:
            session.add(
                Project(
                    id=project_id,
                    name=f"bench-{uuid.uuid4().hex[:8]}",
                    source_type="empty",
                    status="ready",
                )
            )
            await session.flush()
            rows = []
            for i in range(100):
                rows.append(
                    Chunk(
                        id=uuid.uuid4(),
                        project_id=project_id,
                        chunk_type="paragraph",
                        content=f"bench-doc-{i}",
                        position=i,
                    )
                )
            session.add_all(rows)
            await session.commit()
        store = PgVectorStore(factory, collection_name="requirements", embedding_fn=_FakeEmbedding())
        from reqradar.index_svc.vector_store import Document

        await store.add_documents(
            [Document(id=str(r.id), content=f"bench-doc-{i}") for i, r in enumerate(rows)]
        )
        for i in range(queries):
            start = time.perf_counter()
            await store.search(f"bench-doc-{i % 100}", top_k=10, project_id=str(project_id))
            latencies.append((time.perf_counter() - start) * 1000)
    finally:
        async with factory() as session:
            from sqlalchemy import delete

            await session.execute(delete(Chunk).where(Chunk.project_id == project_id))
            await session.execute(delete(Project).where(Project.id == project_id))
            await session.commit()
        await engine.dispose()
    return {"seeded_chunks": 100, "search": _stats(latencies)}


def _bench_age(dsn: str, *, iterations: int) -> dict[str, Any]:
    import psycopg

    sync_dsn = (
        dsn.replace("postgresql+psycopg_async://", "postgresql://")
        .replace("postgresql+asyncpg://", "postgresql://")
    )
    latencies: list[float] = []
    try:
        with psycopg.connect(sync_dsn) as conn:
            with conn.cursor() as cur:
                cur.execute("SET search_path = ag_catalog, public, knowledge")
                # 首连预热（AGE 扩展首次 cypher 调用会触发加载，不计入基线）
                try:
                    cur.execute(
                        "SELECT * FROM ag_catalog.cypher('reqradar_knowledge', $$ "
                        "MATCH (n:Glossary) RETURN n LIMIT 1 $$) AS (n agtype)"
                    )
                    cur.fetchall()
                except Exception:  # noqa: BLE001
                    conn.rollback()
                    cur.execute("SET search_path = ag_catalog, public, knowledge")
                    cur.execute(
                        "SELECT * FROM ag_catalog.cypher('reqradar_knowledge', $$ "
                        "MATCH (n:Glossary) RETURN n LIMIT 1 $$) AS (n agtype)"
                    )
                    cur.fetchall()
                for _ in range(iterations):
                    start = time.perf_counter()
                    cur.execute(
                        "SELECT * FROM ag_catalog.cypher('reqradar_knowledge', $$ "
                        "MATCH (n:Glossary) RETURN n LIMIT 20 $$) AS (n agtype)"
                    )
                    cur.fetchall()
                    latencies.append((time.perf_counter() - start) * 1000)
    except Exception as exc:  # noqa: BLE001
        return {"skipped": True, "reason": f"{type(exc).__name__}: {str(exc)[:120]}"}
    return {"cypher_glossary_limit20": _stats(latencies)}


def _bench_embedding(*, count: int) -> dict[str, Any]:
    base = os.environ.get("EMBEDDING_SERVICE_URL")
    if not base:
        host = os.environ.get("EMBEDDING_HOST", "localhost")
        port = os.environ.get("EMBEDDING_PORT", "8001")
        base = f"http://{host}:{port}"
    try:
        import httpx

        latencies: list[float] = []
        with httpx.Client(base_url=base.rstrip("/"), timeout=10.0) as client:
            health = client.get("/health")
            health.raise_for_status()
            for i in range(count):
                start = time.perf_counter()
                resp = client.post("/embed", json={"texts": [f"benchmark text {i}"]})
                resp.raise_for_status()
                latencies.append((time.perf_counter() - start) * 1000)
        return {"base_url": base, "embed_one": _stats(latencies)}
    except Exception as exc:  # noqa: BLE001
        return {"skipped": True, "base_url": base, "reason": type(exc).__name__}


def main() -> int:
    parser = argparse.ArgumentParser(description="知识/向量链路性能基线采样")
    parser.add_argument(
        "--dsn", default=os.environ.get("TEST_ADMIN_DATABASE_URL", DEFAULT_ADMIN_DSN)
    )
    parser.add_argument("--queries", type=int, default=30)
    parser.add_argument("--age-iterations", type=int, default=20)
    parser.add_argument("--embedding-count", type=int, default=5)
    args = parser.parse_args()
    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "database": args.dsn.rsplit("@", 1)[-1] if "@" in args.dsn else args.dsn,
        "vector_search": asyncio.run(_bench_vector(args.dsn, queries=args.queries)),
        "age_graph": _bench_age(args.dsn, iterations=args.age_iterations),
        "embedding_service": _bench_embedding(count=args.embedding_count),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
