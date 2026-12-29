"""需求文档 chunk 混合检索（向量 + 关键词），供分析上下文与测试使用。"""

from __future__ import annotations

import math
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.kernel.models import Chunk, RawContext

_ASCII_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{1,}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]{2,}")


def _query_terms(query: str) -> list[str]:
    text = str(query or "").strip().lower()
    if not text:
        return []
    terms: list[str] = []
    for token in _ASCII_RE.findall(text):
        if token not in terms:
            terms.append(token)
    for run in _CJK_RE.findall(text):
        if run not in terms:
            terms.append(run)
        for n in (4, 3, 2):
            for idx in range(0, max(0, len(run) - n + 1)):
                gram = run[idx : idx + n]
                if gram not in terms:
                    terms.append(gram)
    return terms[:24]


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


async def retrieve_requirement_chunks(
    session: AsyncSession,
    *,
    project_id: str,
    raw_context_ids: list[str] | None = None,
    query: str = "",
    query_vector: list[float] | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """在绑定需求文档范围内检索 chunks，返回可追溯证据字段。

    使用向量相似度（提供 query_vector 时）与关键词匹配加权；仅查询当前项目
    且未 stale 的 chunks，结果附带 raw_context 级 content_hash。
    """
    import uuid as _uuid

    try:
        project_uuid = _uuid.UUID(str(project_id))
    except (ValueError, TypeError):
        return []
    bound: list[_uuid.UUID] = []
    for item in raw_context_ids or []:
        try:
            bound.append(_uuid.UUID(str(item)))
        except (ValueError, TypeError):
            continue
    stmt = select(Chunk, RawContext.content_hash).join(
        RawContext, RawContext.id == Chunk.raw_context_id
    ).where(Chunk.project_id == project_uuid, Chunk.is_stale.is_(False))
    if raw_context_ids:
        if not bound:
            return []
        stmt = stmt.where(Chunk.raw_context_id.in_(bound))
    rows = (await session.execute(stmt.limit(4000))).all()
    terms = _query_terms(query)
    scored: list[tuple[float, Chunk, str]] = []
    for chunk, content_hash in rows:
        content = str(chunk.content or "")
        lowered = content.lower()
        keyword_score = sum(lowered.count(term) for term in terms) if terms else 0.0
        vector_score = 0.0
        if query_vector and isinstance(chunk.embedding, dict):
            raw_vec = chunk.embedding.get("v")
            if isinstance(raw_vec, list):
                try:
                    vector_score = _cosine(
                        [float(x) for x in query_vector], [float(x) for x in raw_vec]
                    )
                except (TypeError, ValueError):
                    vector_score = 0.0
        score = vector_score * 4.0 + keyword_score * 0.5
        if terms or query_vector:
            if score <= 0:
                continue
        else:
            score = 1.0 / (1.0 + int(chunk.position or 0))
        scored.append((score, chunk, str(content_hash or "")))
    scored.sort(key=lambda item: (-item[0], int(item[1].position or 0), str(item[1].id)))
    return [
        {
            "chunk_id": str(chunk.id),
            "content": str(chunk.content or ""),
            "raw_context_id": str(chunk.raw_context_id) if chunk.raw_context_id else None,
            "section_path": chunk.section_path,
            "page_number": chunk.page_number,
            "content_hash": content_hash,
            "position": int(chunk.position or 0),
            "score": round(float(score), 4),
        }
        for score, chunk, content_hash in scored[: max(1, min(int(limit), 50))]
    ]
