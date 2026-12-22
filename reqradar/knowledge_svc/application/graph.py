"""通用知识图谱查询应用服务（neighbors/path/subgraph/traverse）。

职责边界：只提供通用图查询原语，不实现 ReqRadar 需求影响分析/风险判断等业务语义
（由 cognitive-rt / ReqRadar 领域服务组合这些原语与业务数据完成）。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.principal import (
    DEFAULT_POLICY,
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.application.serializers import node_to_dict
from reqradar.knowledge_svc.errors import NotFoundError, UserInputError
from reqradar.knowledge_svc.knowledge.graph_store import GraphStore
from reqradar.knowledge_svc.knowledge.models import KnowledgeNode
from reqradar.knowledge_svc.knowledge.registry import NODE_TYPES, CONTEXT_BARRIER_TYPES
from reqradar.knowledge_svc.knowledge.repository import NodeNotFoundError, get_node
from reqradar.knowledge_svc.knowledge.schema import MAX_TRAVERSAL_DEPTH


def _extract_node_id(agtype_node: Any) -> uuid.UUID | None:
    if not isinstance(agtype_node, dict):
        return None
    raw = (agtype_node.get("properties") or {}).get("id")
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError):
        return None


async def _hydrate_nodes(
    session: AsyncSession,
    project_id: uuid.UUID,
    ids: list[uuid.UUID],
    *,
    node_types: tuple[str, ...] | None = None,
) -> dict[uuid.UUID, KnowledgeNode]:
    if not ids:
        return {}
    stmt = select(KnowledgeNode).where(
        KnowledgeNode.id.in_(ids),
        KnowledgeNode.project_id == project_id,
        KnowledgeNode.status == "approved",
        KnowledgeNode.is_deleted.is_(False),
    )
    if node_types:
        stmt = stmt.where(KnowledgeNode.type.in_(node_types))
    rows = list((await session.execute(stmt)).scalars().all())
    return {n.id: n for n in rows}


async def _require_project_node(
    session: AsyncSession, project_id: uuid.UUID, node_id: uuid.UUID
) -> KnowledgeNode:
    try:
        node = await get_node(session, node_id, include_deleted=True)
    except NodeNotFoundError as exc:
        raise NotFoundError("知识节点不存在", code="NODE_NOT_FOUND") from exc
    if node.project_id != project_id:
        raise NotFoundError("知识节点不存在", code="NODE_NOT_FOUND")
    return node


def _node_summary(node: KnowledgeNode) -> dict[str, Any]:
    return node_to_dict(node, include_content=False)


async def graph_neighbors(
    session: AsyncSession,
    graph_store: GraphStore,
    *,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    node_id: uuid.UUID,
    edge_type: str | None = None,
    depth: int = 1,
    limit: int = 100,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    policy.require_project_view(principal, project_id)
    await _require_project_node(session, project_id, node_id)
    depth = min(max(int(depth), 1), MAX_TRAVERSAL_DEPTH)
    limit = max(1, min(int(limit), 500))

    if edge_type is not None:
        dicts = await graph_store.neighbors(
            session, node_id, edge_type=edge_type, depth=depth
        )
        contexts = [
            {"node": d, "edge_types": [edge_type], "depth": None}
            for d in dicts
            if isinstance(d, dict)
        ]
    else:
        contexts = await graph_store.neighbors_with_context(
            session, node_id, depth=depth
        )

    ordered: list[tuple[uuid.UUID, dict[str, Any]]] = []
    seen: set[uuid.UUID] = set()
    for ctx in contexts:
        nid = _extract_node_id(ctx.get("node"))
        if nid is None or nid == node_id or nid in seen:
            continue
        seen.add(nid)
        ordered.append((nid, ctx))
    ids = [nid for nid, _ in ordered]
    nodes = await _hydrate_nodes(session, project_id, ids)
    items = []
    for nid, ctx in ordered:
        node = nodes.get(nid)
        if node is None:
            continue
        items.append(
            {
                **_node_summary(node),
                "edge_types": ctx.get("edge_types") or [],
                "depth": ctx.get("depth"),
            }
        )
        if len(items) >= limit:
            break
    return {
        "project_id": str(project_id),
        "node_id": str(node_id),
        "items": items,
        "total": len(items),
    }


async def graph_traverse(
    session: AsyncSession,
    graph_store: GraphStore,
    *,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    node_id: uuid.UUID,
    edge_types: tuple[str, ...] | None = None,
    node_types: tuple[str, ...] | None = None,
    depth: int = 2,
    limit: int = 100,
    barrier_node_types: tuple[str, ...] | None = None,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """通用图遍历原语：按关系类型/目标节点类型/深度查询。"""
    policy.require_project_view(principal, project_id)
    await _require_project_node(session, project_id, node_id)
    depth = min(max(int(depth), 1), MAX_TRAVERSAL_DEPTH)
    limit = max(1, min(int(limit), 500))
    if node_types is not None:
        invalid = set(node_types) - NODE_TYPES
        if invalid:
            raise UserInputError(f"非法节点类型: {sorted(invalid)}")
    if barrier_node_types:
        invalid = set(barrier_node_types) - NODE_TYPES
        if invalid:
            raise UserInputError(f"非法屏障节点类型: {sorted(invalid)}")
        barrier = frozenset(barrier_node_types)
    else:
        barrier = CONTEXT_BARRIER_TYPES

    contexts = await graph_store.neighbors_with_context(
        session, node_id, depth=depth, barrier_node_types=barrier or None
    )
    allowed_edges = set(edge_types) if edge_types else None
    if allowed_edges:
        filtered_ctx = []
        for ctx in contexts:
            path_edges = ctx.get("edge_types") or []
            if path_edges and all(e in allowed_edges for e in path_edges):
                filtered_ctx.append(ctx)
        contexts = filtered_ctx

    ordered: list[tuple[uuid.UUID, dict[str, Any]]] = []
    seen: set[uuid.UUID] = set()
    for ctx in contexts:
        nid = _extract_node_id(ctx.get("node"))
        if nid is None or nid == node_id or nid in seen:
            continue
        seen.add(nid)
        ordered.append((nid, ctx))
    ids = [nid for nid, _ in ordered]
    nodes = await _hydrate_nodes(session, project_id, ids, node_types=node_types)
    items = []
    for nid, ctx in ordered:
        node = nodes.get(nid)
        if node is None:
            continue
        items.append(
            {
                **_node_summary(node),
                "edge_types": ctx.get("edge_types") or [],
                "depth": ctx.get("depth"),
            }
        )
        if len(items) >= limit:
            break
    return {
        "project_id": str(project_id),
        "node_id": str(node_id),
        "items": items,
        "total": len(items),
        "truncated": len(seen) > len(items),
    }


async def graph_subgraph(
    session: AsyncSession,
    graph_store: GraphStore,
    *,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    node_id: uuid.UUID,
    depth: int = 2,
    max_nodes: int = 200,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    policy.require_project_view(principal, project_id)
    await _require_project_node(session, project_id, node_id)
    depth = min(max(int(depth), 1), MAX_TRAVERSAL_DEPTH)
    max_nodes = max(1, min(int(max_nodes), 1000))
    contexts = await graph_store.neighbors_with_context(
        session, node_id, depth=depth, barrier_node_types=CONTEXT_BARRIER_TYPES or None
    )
    neighbor_ids: list[uuid.UUID] = []
    seen: set[uuid.UUID] = {node_id}
    for ctx in contexts:
        nid = _extract_node_id(ctx.get("node"))
        if nid is not None and nid not in seen:
            seen.add(nid)
            neighbor_ids.append(nid)
    candidate_ids = [node_id, *neighbor_ids[: max_nodes - 1]]
    nodes = await _hydrate_nodes(session, project_id, candidate_ids)
    # 起点自身即使 archived 也返回（调用方已确认访问权），这里按 PG 实际状态纳入
    center = await _require_project_node(session, project_id, node_id)
    nodes[node_id] = center
    final_ids = list(nodes.keys())
    edges = await graph_store.subgraph_edges(session, final_ids)
    return {
        "project_id": str(project_id),
        "node_id": str(node_id),
        "nodes": [_node_summary(n) for n in nodes.values()],
        "edges": edges,
        "truncated": len(seen) > len(candidate_ids),
    }


async def graph_path(
    session: AsyncSession,
    graph_store: GraphStore,
    *,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    from_id: uuid.UUID,
    to_id: uuid.UUID,
    max_depth: int = 5,
    limit: int = 5,
    edge_type: str | None = None,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    policy.require_project_view(principal, project_id)
    await _require_project_node(session, project_id, from_id)
    await _require_project_node(session, project_id, to_id)
    raw_paths = await graph_store.shortest_paths(
        session, from_id, to_id, max_depth=max_depth, limit=limit, edge_type=edge_type
    )
    paths: list[dict[str, Any]] = []
    for raw in raw_paths:
        raw_nodes = raw.get("nodes") or []
        id_by_graphid: dict[str, str] = {}
        ordered_ids: list[uuid.UUID] = []
        for rn in raw_nodes:
            nid = _extract_node_id(rn)
            if nid is not None:
                ordered_ids.append(nid)
                if isinstance(rn, dict) and rn.get("id") is not None:
                    id_by_graphid[str(rn.get("id"))] = str(nid)
        hydrated = await _hydrate_nodes(session, project_id, ordered_ids)
        node_list = [
            _node_summary(hydrated[nid]) for nid in ordered_ids if nid in hydrated
        ]
        edge_list = []
        for e in raw.get("edges") or []:
            if not isinstance(e, dict):
                continue
            edge_list.append(
                {
                    "edge_type": e.get("label"),
                    "source": id_by_graphid.get(str(e.get("start_id"))),
                    "target": id_by_graphid.get(str(e.get("end_id"))),
                    "properties": e.get("properties") or {},
                }
            )
        paths.append(
            {
                "length": raw.get("length"),
                "nodes": node_list,
                "edges": edge_list,
            }
        )
    return {
        "project_id": str(project_id),
        "from_id": str(from_id),
        "to_id": str(to_id),
        "paths": paths,
        "total": len(paths),
    }
