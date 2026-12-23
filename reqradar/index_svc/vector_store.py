"""向量存储 — PgVectorStore（统一 embedding 服务 + pgvector vector_ip_ops）。

- PostgreSQL：使用 chunks/code_modules.embedding_vector 的 HNSW 索引
  （vector_ip_ops；查询 `<#>` 返回负内积，归一化向量下等价余弦相似度）；
  写入同时维护 embedding JSON 列（兼容/降级）；查询严格过滤 project_id/is_stale；
- SQLite / PG 降级：应用层余弦相似度计算（读取 embedding JSON 列）；
- 空结果或 pgvector 异常均回退 JSON 余弦路径，避免检索静默为空；
- 所有 SQL 参数化，禁止拼接用户输入。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("reqradar.vector_store")

VECTOR_SEARCH_REQUESTS: Any = None
VECTOR_SEARCH_DURATION: Any = None
try:  # 可选指标：未安装 prometheus_client 时 no-op
    from prometheus_client import Counter, Histogram

    VECTOR_SEARCH_REQUESTS = Counter(
        "reqradar_vector_search_requests_total",
        "PgVectorStore 检索请求次数",
        ["collection", "path"],
    )
    VECTOR_SEARCH_DURATION = Histogram(
        "reqradar_vector_search_duration_seconds",
        "PgVectorStore 检索耗时（秒）",
        ["collection"],
        buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
    )
except Exception:  # pragma: no cover
    pass


def _inc_counter(metric, **labels: str) -> None:
    if metric is None:
        return
    try:
        metric.labels(**labels).inc()
    except Exception:  # noqa: BLE001
        pass


def _observe_histogram(metric, value: float, **labels: str) -> None:
    if metric is None:
        return
    try:
        metric.labels(**labels).observe(value)
    except Exception:  # noqa: BLE001
        pass


@dataclass
class Document:
    """向量存储文档。"""

    id: str
    content: str
    metadata: dict = field(default_factory=dict)


@dataclass
class SearchResult:
    """搜索结果。"""

    id: str
    content: str
    metadata: dict
    distance: float


class VectorStore(ABC):
    """向量存储基类。"""

    @abstractmethod
    async def add_documents(self, docs: list[Document]) -> list[str]:
        """批量添加文档，返回 ID 列表。"""

    @abstractmethod
    async def search(
        self,
        query: str,
        top_k: int = 5,
        *,
        project_id: str | None = None,
        include_stale: bool = False,
    ) -> list[SearchResult]:
        """搜索相似文档。"""


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """计算余弦相似度。"""
    if not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _normalize(vec: list[float]) -> list[float]:
    """L2 归一化，保证 vector_ip_ops 内积等价余弦相似度。"""
    if not vec:
        return []
    norm = math.sqrt(sum(float(x) * float(x) for x in vec))
    if norm == 0:
        return [0.0 for _ in vec]
    return [float(x) / norm for x in vec]


def _vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{float(x):.9g}" for x in vec) + "]"


_COLLECTION_TABLE_MAP = {
    "requirements": (
        "chunks",
        "id",
        "content",
        "embedding",
    ),
    "code": (
        "code_modules",
        "id",
        "COALESCE(signature, qualified_name, short_name)",
        "embedding",
    ),
}


class PgVectorStore(VectorStore):
    """PostgreSQL/SQLite 统一向量存储。

    PostgreSQL 优先使用 `embedding_vector <#>`（vector_ip_ops，归一化内积），
    异常或空结果回退应用层余弦相似度（`embedding` JSON 列）；所有查询都过滤
    `is_stale=false` 与可选 `project_id`。
    """

    def __init__(
        self,
        db_session_factory,
        collection_name: str = "requirements",
        embedding_fn=None,
        embedding_signature: str | None = None,
    ) -> None:
        self._db_session_factory = db_session_factory
        self._collection_name = collection_name
        self._embedding_fn = embedding_fn
        if embedding_signature is None:
            from reqradar.kernel.embedding import current_embedding_signature

            embedding_signature = current_embedding_signature()
        self._embedding_signature = embedding_signature

        table_info = _COLLECTION_TABLE_MAP.get(collection_name)
        if table_info is None:
            raise ValueError(f"未知集合: {collection_name}，可选: {list(_COLLECTION_TABLE_MAP)}")
        self._table_name, self._id_col, self._content_col, self._embedding_col = table_info

    def _get_embedding_fn(self):
        if self._embedding_fn is None:
            from reqradar.kernel.embedding import ReqRadarEmbeddingFunction

            self._embedding_fn = ReqRadarEmbeddingFunction()
        return self._embedding_fn

    def _embed(self, texts: list[str]) -> list[list[float]]:
        fn = self._get_embedding_fn()
        vectors = fn(texts)
        return [self._coerce_vector(v) for v in (vectors or [])]

    @staticmethod
    def _coerce_vector(vec: Any) -> list[float]:
        if isinstance(vec, dict):
            vec = vec.get("v") or []
        if not isinstance(vec, (list, tuple)):
            return []
        return [float(x) for x in vec]

    @staticmethod
    def _dialect_name(session: Any) -> str:
        try:
            bind = session.get_bind()
            return str(getattr(getattr(bind, "dialect", None), "name", ""))
        except Exception:  # noqa: BLE001
            return ""

    async def add_documents(
        self,
        docs: list[Document],
        *,
        project_id: str | None = None,
    ) -> list[str]:
        if not docs:
            return []
        ids = [d.id or str(uuid.uuid4()) for d in docs]
        texts = [d.content for d in docs]
        vectors = await asyncio.to_thread(self._embed, texts)
        if not vectors:
            return ids

        async with self._db_session_factory() as session:
            is_pg = self._dialect_name(session) == "postgresql"
            table = self._table_name
            id_col = self._id_col
            embed_col = self._embedding_col
            for i in range(len(docs)):
                doc_id = ids[i]
                vec = self._coerce_vector(vectors[i]) if i < len(vectors) else []
                if not vec:
                    continue
                normalized = _normalize(vec)
                embed_json = json.dumps({"v": normalized}, ensure_ascii=False)
                bind_id = doc_id if is_pg else str(doc_id).replace("-", "")
                payload: dict[str, Any] = {
                    "embed": embed_json,
                    "id": bind_id,
                    "signature": self._embedding_signature,
                }
                if is_pg:
                    from sqlalchemy import text

                    await session.execute(
                        text(
                            f"UPDATE {table} SET {embed_col} = CAST(:embed AS json), "
                            f"embedding_vector = CAST(:vec AS vector), "
                            f"embedding_signature = :signature WHERE {id_col} = :id"
                        ),
                        {**payload, "vec": _vector_literal(normalized)},
                    )
                else:
                    from sqlalchemy import text

                    await session.execute(
                        text(
                            f"UPDATE {table} SET {embed_col} = :embed, "
                            f"embedding_signature = :signature WHERE {id_col} = :id"
                        ),
                        payload,
                    )
            await session.commit()
        return ids

    async def search(
        self,
        query: str,
        top_k: int = 5,
        *,
        project_id: str | None = None,
        include_stale: bool = False,
    ) -> list[SearchResult]:
        """搜索相似文档：pgvector 优先，空结果/异常回退 JSON 余弦。"""
        import time

        start = time.perf_counter()
        try:
            vectors = await asyncio.to_thread(self._embed, [query])
        except Exception as exc:  # noqa: BLE001 - embedding 不可用降级空
            logger.warning("向量检索 embedding 失败，降级空结果: %s", exc)
            return []
        query_vec = _normalize(vectors[0]) if vectors and vectors[0] else []
        if not query_vec:
            return []

        async with self._db_session_factory() as session:
            results: list[SearchResult] = []
            if self._dialect_name(session) == "postgresql":
                try:
                    results = await self._search_pgvector(
                        session,
                        query_vec,
                        top_k,
                        project_id=project_id,
                        include_stale=include_stale,
                    )
                    if results:
                        _inc_counter(
                            VECTOR_SEARCH_REQUESTS,
                            collection=self._collection_name,
                            path="pgvector",
                        )
                except Exception as exc:  # noqa: BLE001 - 回退 JSON 路径
                    logger.warning("pgvector 检索失败，回退 JSON 余弦: %s", exc)
            if not results:
                results = await self._search_fallback(
                    session,
                    query_vec,
                    top_k,
                    project_id=project_id,
                    include_stale=include_stale,
                )
                _inc_counter(
                    VECTOR_SEARCH_REQUESTS,
                    collection=self._collection_name,
                    path="fallback",
                )
        _observe_histogram(
            VECTOR_SEARCH_DURATION,
            time.perf_counter() - start,
            collection=self._collection_name,
        )
        return results

    async def _search_pgvector(
        self,
        session,
        query_vec: list[float],
        top_k: int,
        *,
        project_id: str | None,
        include_stale: bool,
    ) -> list[SearchResult]:
        """pgvector vector_ip_ops 检索（`<#>` 返回负内积，升序=相似度降序）。"""
        from sqlalchemy import text

        table = self._table_name
        id_col = self._id_col
        content_col = self._content_col

        clauses = ["embedding_vector IS NOT NULL"]
        params: dict[str, Any] = {
            "query_vec": _vector_literal(query_vec),
            "top_k": max(1, int(top_k)),
        }
        if self._embedding_signature:
            clauses.append("embedding_signature = :signature")
            params["signature"] = self._embedding_signature
        if not include_stale:
            clauses.append("is_stale = false")
        if project_id is not None:
            clauses.append("project_id = :project_id")
            params["project_id"] = str(project_id)
        where_sql = " AND ".join(clauses)
        sql = text(
            f"""
            SELECT {id_col} AS id, {content_col} AS content,
                   -(embedding_vector <#> CAST(:query_vec AS vector)) AS similarity
            FROM {table}
            WHERE {where_sql}
            ORDER BY embedding_vector <#> CAST(:query_vec AS vector) ASC
            LIMIT :top_k
            """
        )
        result = await session.execute(sql, params)
        rows = result.fetchall()
        return [
            SearchResult(
                id=self._row_id(row[0]),
                content=str(row[1] or ""),
                metadata={"path": "pgvector"},
                distance=max(0.0, 1.0 - float(row[2] or 0.0)),
            )
            for row in rows
        ]

    @staticmethod
    def _row_id(value: Any) -> str:
        text = str(value)
        if len(text) == 32 and "-" not in text:
            return f"{text[:8]}-{text[8:12]}-{text[12:16]}-{text[16:20]}-{text[20:]}"
        return text

    async def _search_fallback(
        self,
        session,
        query_vec: list[float],
        top_k: int,
        *,
        project_id: str | None,
        include_stale: bool,
    ) -> list[SearchResult]:
        """应用层余弦相似度（SQLite/降级路径），同样过滤 project/is_stale。"""
        from sqlalchemy import text

        table = self._table_name
        id_col = self._id_col
        content_col = self._content_col
        embed_col = self._embedding_col
        is_pg = self._dialect_name(session) == "postgresql"

        clauses = [f"{embed_col} IS NOT NULL"]
        params: dict[str, Any] = {}
        if self._embedding_signature:
            clauses.append("embedding_signature = :signature")
            params["signature"] = self._embedding_signature
        if not include_stale:
            clauses.append("is_stale = false")
        if project_id is not None:
            clauses.append("project_id = :project_id")
            params["project_id"] = str(project_id) if is_pg else str(project_id).replace("-", "")
        where_sql = " AND ".join(clauses)
        sql = text(
            f"""
            SELECT {id_col} AS id, {content_col} AS content, {embed_col} AS embedding
            FROM {table}
            WHERE {where_sql}
            """
        )
        result = await session.execute(sql, params)
        rows = result.fetchall()

        scored: list[tuple[float, SearchResult]] = []
        for row in rows:
            embed_data = row[2]
            if not embed_data:
                continue
            if isinstance(embed_data, str):
                try:
                    embed_data = json.loads(embed_data)
                except ValueError:
                    continue
            vec = embed_data.get("v") if isinstance(embed_data, dict) else embed_data
            if not vec:
                continue
            distance = 1.0 - _cosine_similarity(query_vec, [float(x) for x in vec])
            scored.append(
                (
                    distance,
                    SearchResult(
                        id=self._row_id(row[0]),
                        content=str(row[1] or ""),
                        metadata={"path": "fallback"},
                        distance=distance,
                    ),
                )
            )

        scored.sort(key=lambda x: x[0])
        return [sr for _, sr in scored[: max(1, int(top_k))]]
