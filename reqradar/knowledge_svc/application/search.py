"""混合检索应用服务：权限校验 → 查询计划 → 多引擎 RRF/精排 → 出参裁剪。"""

from __future__ import annotations

import logging
import os
import re
import uuid
from typing import Any

from sqlalchemy import select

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
from reqradar.knowledge_svc.search.filters import FilterSpec, compile_sqlalchemy
from reqradar.knowledge_svc.search.fusion import SearchResult, _truncate, hybrid_search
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


async def _exact_requirement_results(
    session_factory: Any,
    *,
    query: str,
    filters: FilterSpec,
    top_k: int,
) -> list[SearchResult]:
    """需求主键精确检索：SYS-xxxx 等 requirement_key 命中优先返回本体。

    全文/向量索引不包含 requirement_key 列（仅 title/content/properties），
    因此精确需求号必须走 requirement_key 等值查询，避免被提及该编号的
    Solution/Pitfall 或语义相近的无关需求挤占。
    """
    key = str(query or "").strip()
    if not key or session_factory is None or top_k <= 0:
        return []
    candidates = sorted({key, key.upper()})
    clauses = compile_sqlalchemy(filters)
    stmt = (
        select(KnowledgeNode)
        .where(
            KnowledgeNode.type == "Requirement",
            KnowledgeNode.requirement_key.in_(candidates),
            *clauses,
        )
        .order_by(KnowledgeNode.requirement_key.asc(), KnowledgeNode.created_at.desc())
        .limit(top_k)
    )
    async with session_factory() as session:
        rows = list((await session.execute(stmt)).scalars().all())
    results: list[SearchResult] = []
    for node in rows:
        props = node.properties if isinstance(node.properties, dict) else {}
        source_doc = props.get("source_doc")
        results.append(
            SearchResult(
                node_id=node.id,
                title=node.title,
                content=_truncate(node.content),
                node_type=node.type,
                score=1.0,
                source="exact",
                properties=props,
                tags=node.tags or [],
                requirement_key=node.requirement_key,
                status=node.status,
                source_doc=str(source_doc) if source_doc else None,
                version=node.version,
                confidence_score=node.confidence_score,
                provenance_type=getattr(node, "provenance_type", None),
                trust_level=getattr(node, "trust_level", None),
                impact_level=getattr(node, "impact_level", None),
                score_kind="exact",
                rank_score=1.0,
                rank_score_kind="exact",
            )
        )
    return results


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
    include_full_content: bool = False,
    skip_rerank: bool = False,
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
        strict_min_score=min_score is not None,
        exact_terms=query_plan.exact_terms if "CodeSnippet" in node_types else (),
        session_factory=session_factory,
        skip_rerank=skip_rerank,
    )

    fused_raw = list(result.get("fused", []))
    fused_pool = list(result.get("fused_pool") or fused_raw)

    # 精确需求主键优先：requirement_key 是独立列，不参与全文/向量索引；
    # 命中时把需求本体置于结果首位（score=1.0 / rank_score_kind=exact）。
    if "Requirement" in node_types:
        try:
            exact_requirements = await _exact_requirement_results(
                session_factory, query=query, filters=filters, top_k=top_k
            )
        except Exception as exc:  # noqa: BLE001 - 精确查找失败不阻断混合检索
            logger.warning("exact requirement_key lookup failed: %s", exc)
            exact_requirements = []
        if exact_requirements:
            exact_ids = {item.node_id for item in exact_requirements}
            fused_raw = [
                *exact_requirements,
                *[item for item in fused_raw if item.node_id not in exact_ids],
            ][:top_k]
            fused_pool = [
                *exact_requirements,
                *[item for item in fused_pool if item.node_id not in exact_ids],
            ]

    vector_ready_ids: set[uuid.UUID] = set()
    node_meta: dict[uuid.UUID, tuple[Any, Any, Any]] = {}
    if fused_raw:
        async with session_factory() as session:
            ids = [r.node_id for r in fused_raw]
            vector_ready_ids = await get_node_ids_with_vectors(session, ids)
            rows = (
                await session.execute(
                    select(
                        KnowledgeNode.id,
                        KnowledgeNode.freshness,
                        KnowledgeNode.created_at,
                        KnowledgeNode.source,
                    ).where(KnowledgeNode.id.in_(ids))
                )
            ).all()
            node_meta = {row[0]: (row[1], row[2], row[3]) for row in rows}

    degraded_map = result.get("degraded") or {}
    degraded_reason = (
        "; ".join(f"{k}: {v}" for k, v in degraded_map.items())
        if isinstance(degraded_map, dict) and degraded_map
        else None
    )
    full_contents: dict[uuid.UUID, str] = {}
    if include_full_content and fused_raw:
        try:
            from reqradar.knowledge_svc.search.fusion import _load_full_contents

            full_contents = await _load_full_contents(
                [r.node_id for r in fused_raw],
                session_factory=session_factory,
                status=status,
            )
        except Exception as exc:  # noqa: BLE001 - 全量正文补读失败降级为预览
            logger.warning("full content load failed, fallback to preview: %s", exc)
            full_contents = {}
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
            if len(meta) > 2 and isinstance(meta[2], dict):
                payload["node_source"] = meta[2]
        else:
            payload.setdefault("freshness", "active")
            payload.setdefault("created_at", "")
            payload.setdefault("updated_at", "")
        full_content = full_contents.get(r.node_id)
        content_in_projection = fields is None or "content" in fields
        if "content" in payload and content_in_projection:
            if full_content is not None:
                payload["content_truncated"] = False
                if include_full_content:
                    payload["content"] = full_content
                else:
                    payload["content_truncated"] = full_content != r.content
            else:
                payload["content_truncated"] = bool(
                    len(r.content or "") > 200 and str(r.content or "").endswith("...")
                )
        else:
            payload.pop("content_truncated", None)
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
