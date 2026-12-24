"""混合检索应用服务：权限校验 → 查询计划 → 多引擎 RRF/精排 → 出参裁剪。"""

from __future__ import annotations

import logging
import os
import re
import uuid
from typing import Any

from reqradar.knowledge_svc.application.principal import (
    DEFAULT_POLICY,
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.application.serializers import (
    SEARCH_FIELDS,
    iso_utc,
    search_result_to_dict,
)
from reqradar.knowledge_svc.embedding.client import EmbeddingClient
from reqradar.knowledge_svc.errors import UserInputError
from reqradar.knowledge_svc.knowledge.graph_store import GraphStore
from reqradar.knowledge_svc.knowledge.models import KnowledgeNode
from reqradar.knowledge_svc.knowledge.registry import NODE_TYPE_DEFS
from reqradar.knowledge_svc.knowledge.repository import get_node_ids_with_vectors
from reqradar.knowledge_svc.search.filters import FilterSpec
from reqradar.knowledge_svc.search.fusion import hybrid_search
from reqradar.knowledge_svc.search.query_plan import build_query_plan
from reqradar.knowledge_svc.search.tag_expansion import expand_tags_for_project

logger = logging.getLogger("reqradar.knowledge_svc.application.search")

_LEXEME_RE = re.compile(r"'([^']+)'")


def _default_min_score() -> float:
    """纯向量命中的默认最低相似度阈值，过滤明显不相关的 0 分噪声。"""
    try:
        return max(0.0, min(1.0, float(os.environ.get("KNOWLEDGE_SEARCH_MIN_SCORE", "0.2"))))
    except (TypeError, ValueError):
        return 0.2


def build_fulltext_query(query: str, match_mode: str = "all") -> str:
    if match_mode == "all":
        return query
    if match_mode == "any":
        terms = [t for t in query.split() if t]
        return query if len(terms) <= 1 else " OR ".join(terms)
    raise UserInputError(f"非法 match_mode: {match_mode!r}，合法值: all/any")


def parse_tsquery_lexemes(tsquery_text: str) -> list[str]:
    seen: list[str] = []
    for m in _LEXEME_RE.finditer(tsquery_text or ""):
        lex = m.group(1)
        if lex and lex not in seen:
            seen.append(lex)
    return seen


def _default_node_types() -> tuple[str, ...]:
    return tuple(sorted(name for name, d in NODE_TYPE_DEFS.items() if d.searchable))


async def search_knowledge(
    *,
    session_factory: Any,
    embedding_client: EmbeddingClient,
    graph_store: GraphStore,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    query: str,
    node_types: tuple[str, ...] | None = None,
    tags: tuple[str, ...] | None = None,
    tags_op: str = "all",
    freshness: str | None = None,
    confidence_min: float | None = None,
    status: str = "approved",
    top_k: int = 10,
    min_score: float | None = None,
    match_mode: str = "all",
    fields: tuple[str, ...] | None = None,
    semantic_tags: bool = False,
    graph_node_id: uuid.UUID | None = None,
    graph_depth: int = 3,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """项目内混合检索；跨项目直接 403，不返回任何候选。"""
    policy.require_project_view(principal, project_id)
    if not query or not query.strip():
        raise UserInputError("query 不能为空")
    top_k = max(1, min(int(top_k), 200))
    node_types = tuple(node_types) if node_types else _default_node_types()
    if fields is not None:
        unknown = set(fields) - SEARCH_FIELDS
        if unknown:
            raise UserInputError(f"非法 fields: {sorted(unknown)}，可选: {sorted(SEARCH_FIELDS)}")

    effective_tags = tags
    if semantic_tags and tags:
        try:
            async with session_factory() as session:
                expanded = await expand_tags_for_project(
                    embedding_client,
                    session,
                    project_id=project_id,
                    tags=list(tags),
                    node_type=node_types[0] if len(node_types) == 1 else None,
                )
            effective_tags = tuple(expanded)
        except Exception as exc:  # noqa: BLE001 - 标签扩展失败降级为精确标签
            logger.warning("semantic tag expansion failed, fallback: %s", exc)

    filters = FilterSpec(
        project_id=project_id,
        node_types=node_types,
        status=status,
        freshness=freshness,
        confidence_min=confidence_min,
        tags=effective_tags,
        tags_op=tags_op,
    )
    engine_top_k = min(max(top_k, 50), 500)
    effective_min_score = _default_min_score() if min_score is None else float(min_score)
    query_plan = build_query_plan(query, build_fulltext_query(query, match_mode))
    result = await hybrid_search(
        query=query,
        embedding_client=embedding_client,
        graph_store=graph_store,
        top_k=engine_top_k,
        top_n=top_k,
        filters=filters,
        graph_node_id=graph_node_id,
        graph_depth=graph_depth,
        fulltext_query=query_plan.keyword_query,
        min_score=effective_min_score,
        exact_terms=query_plan.exact_terms if "CodeSnippet" in node_types else (),
        session_factory=session_factory,
    )

    fused_raw = result.get("fused", [])
    vector_ready_ids: set[uuid.UUID] = set()
    node_meta: dict[uuid.UUID, tuple[str, Any]] = {}
    if fused_raw:
        from sqlalchemy import select

        async with session_factory() as session:
            ids = [r.node_id for r in fused_raw]
            vector_ready_ids = await get_node_ids_with_vectors(session, ids)
            rows = (
                await session.execute(
                    select(
                        KnowledgeNode.id,
                        KnowledgeNode.freshness,
                        KnowledgeNode.created_at,
                    ).where(KnowledgeNode.id.in_(ids))
                )
            ).all()
            node_meta = {row[0]: (row[1], row[2]) for row in rows}

    fused_pool = result.get("fused_pool") or fused_raw
    degraded_map = result.get("degraded") or {}
    degraded_reason = (
        "; ".join(f"{k}: {v}" for k, v in degraded_map.items())
        if isinstance(degraded_map, dict) and degraded_map
        else None
    )
    fused_payloads: list[dict[str, Any]] = []
    for r in fused_raw:
        payload = search_result_to_dict(
            r, vector_ready=r.node_id in vector_ready_ids, fields=fields
        )
        meta = node_meta.get(r.node_id)
        if meta is not None:
            payload["freshness"] = meta[0] or "active"
            created = iso_utc(meta[1]) or ""
            payload["created_at"] = created
            payload["updated_at"] = created
        else:
            payload.setdefault("freshness", "active")
            payload.setdefault("created_at", "")
            payload.setdefault("updated_at", "")
        fused_payloads.append(payload)
    return {
        "query": query,
        "project_id": str(project_id),
        "fused": fused_payloads,
        "query_terms": parse_tsquery_lexemes(result.get("fulltext_tsquery", "")),
        "candidates_total": len(fused_pool),
        "truncated": len(fused_pool) > len(fused_raw),
        "degraded": bool(degraded_map),
        "degraded_reason": degraded_reason,
        "rerank_status": result.get("rerank_status"),
        "timing_ms": result.get("timing_ms") or {},
    }
