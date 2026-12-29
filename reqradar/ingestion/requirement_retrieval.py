"""需求文档 chunk 混合检索（向量 + 关键词），供分析上下文与测试使用。"""

from __future__ import annotations

import math
import re
import uuid as _uuid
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


def _uuid_list(values: list[str] | None) -> list[_uuid.UUID] | None:
    if values is None:
        return None
    out: list[_uuid.UUID] = []
    for item in values:
        try:
            parsed = _uuid.UUID(str(item))
        except (ValueError, TypeError):
            continue
        if parsed not in out:
            out.append(parsed)
    return out


def _score_rows(
    rows: list[Any],
    *,
    terms: list[str],
    query_vector: list[float] | None,
    limit: int,
) -> list[dict[str, Any]]:
    scored: list[tuple[float, Chunk, str]] = []
    for chunk, content_hash in rows:
        content = str(chunk.content or "")
        searchable = f"{chunk.section_path or ''}\n{content}".lower()
        keyword_score = sum(searchable.count(term) for term in terms) if terms else 0.0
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


def _build_stmt(
    project_id: str,
    raw_context_ids: list[str] | None,
):
    try:
        project_uuid = _uuid.UUID(str(project_id))
    except (ValueError, TypeError):
        return None, []
    bound = _uuid_list(raw_context_ids)
    stmt = (
        select(Chunk, RawContext.content_hash)
        .join(RawContext, RawContext.id == Chunk.raw_context_id)
        .where(Chunk.project_id == project_uuid, Chunk.is_stale.is_(False))
    )
    if raw_context_ids is not None:
        if not bound:
            # 显式传入空/非法绑定范围时返回空结果，避免退化为全项目检索
            return None, []
        stmt = stmt.where(Chunk.raw_context_id.in_(bound))
    return stmt, bound or []


async def retrieve_requirement_chunks(
    session: AsyncSession,
    *,
    project_id: str,
    raw_context_ids: list[str] | None = None,
    query: str = "",
    query_vector: list[float] | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """在绑定需求文档范围内检索 chunks，返回可追溯证据字段。"""
    stmt, _bound = _build_stmt(project_id, raw_context_ids)
    if stmt is None:
        return []
    rows = (await session.execute(stmt.limit(4000))).all()
    return _score_rows(
        list(rows),
        terms=_query_terms(query),
        query_vector=query_vector,
        limit=limit,
    )


def retrieve_requirement_chunks_sync(
    session: Any,
    *,
    project_id: str,
    raw_context_ids: list[str] | None = None,
    query: str = "",
    query_vector: list[float] | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """同步会话版本的需求 chunk 混合检索（供 session 上下文组装线程使用）。"""
    stmt, _bound = _build_stmt(project_id, raw_context_ids)
    if stmt is None:
        return []
    rows = session.execute(stmt.limit(4000)).all()
    return _score_rows(
        list(rows),
        terms=_query_terms(query),
        query_vector=query_vector,
        limit=limit,
    )
