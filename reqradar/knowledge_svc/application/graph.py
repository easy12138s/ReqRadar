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
from reqradar.knowledge_svc.knowledge.registry import CONTEXT_BARRIER_TYPES, NODE_TYPES
from reqradar.knowledge_svc.knowledge.repository import (
    NodeNotFoundError,
    get_node,
    list_embedded_node_ids,
    list_graph_nodes,
)
from reqradar.knowledge_svc.knowledge.schema import MAX_TRAVERSAL_DEPTH

GRAPH_MAX_NODES = 1000
GRAPH_EXPLORER_MAX_NODES = 5000
GRAPH_DEFAULT_LIMIT = 300
CONTENT_PREVIEW_CHARS = 120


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
    """图遍历/上下文节点摘要：保留标题/属性并附带正文预览，避免 MCP summary 为空。"""
    payload = node_to_dict(node, include_content=False)
    payload["content_preview"] = (node.content or "")[:240]
    return payload


def _graph_node(node: KnowledgeNode, *, vector_ready: bool) -> dict[str, Any]:
    """图页节点载荷：摘要 + 正文预览 + 向量就绪标记（不返回全文以控制体积）。"""
    payload = node_to_dict(node, vector_ready=vector_ready, include_content=False)
    payload["content_preview"] = (node.content or "")[:CONTENT_PREVIEW_CHARS]
    return payload


async def graph_overview(
    session: AsyncSession,
    graph_store: GraphStore,
    *,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    node_types: tuple[str, ...] | None = None,
    status: str = "approved",
    freshness: str | None = None,
    q: str | None = None,
    limit: int = GRAPH_DEFAULT_LIMIT,
    offset: int = 0,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """项目级知识图谱节点页：节点 + 选中节点集合内部有向边 + 分页信息。

    - 节点过滤（类型/状态/新鲜度/关键词）在 PG 真相源完成；
    - 边从 AGE 图投影读取，仅返回两端均在当前节点页内的边（避免悬空边）；
    - 返回 vector_ready 与正文预览，供图页渲染/抽屉展示。
    """
    policy.require_project_view(principal, project_id)
    if node_types is not None:
        invalid = set(node_types) - NODE_TYPES
        if invalid:
            raise UserInputError(f"非法节点类型: {sorted(invalid)}")
    limit = max(1, min(int(limit), GRAPH_MAX_NODES))
    offset = max(0, int(offset))
    status_value = None if status in (None, "all") else status
    rows, total = await list_graph_nodes(
        session,
        project_id=project_id,
        node_types=node_types,
        status=status_value,
        freshness=freshness,
        q=(q or "").strip() or None,
        limit=limit,
        offset=offset,
    )
    ids = [row.id for row in rows]
    embedded = await list_embedded_node_ids(session, node_ids=ids) if ids else set()
    edges = await graph_store.subgraph_edges(session, ids) if ids else []
    return {
        "project_id": str(project_id),
        "nodes": [_graph_node(row, vector_ready=row.id in embedded) for row in rows],
        "edges": edges,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(rows) < total,
    }


async def graph_explorer(
    session: AsyncSession,
    graph_store: GraphStore,
    *,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    status: str = "all",
    limit: int = GRAPH_EXPLORER_MAX_NODES,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """Knowledge Graph Explorer 全量轻量图快照（只读）。

    一次返回项目内节点（摘要 + 正文预览 + 向量就绪）与全部真实关系边，
    供前端进行社区聚类、LOD 渲染与局部探索；不改变知识模型/真相源。
    status=all 时包含 approved/archived，由前端筛选；limit 为保护上限。
    """
    policy.require_project_view(principal, project_id)
    limit = max(1, min(int(limit), GRAPH_EXPLORER_MAX_NODES))
    status_value = None if status in (None, "all") else status
    rows, total = await list_graph_nodes(
        session,
        project_id=project_id,
        status=status_value,
        limit=limit,
        offset=0,
    )
    ids = [row.id for row in rows]
    embedded = await list_embedded_node_ids(session, node_ids=ids) if ids else set()
    node_ids = {str(node_id) for node_id in ids}
    all_edges = await graph_store.project_edges(session, project_id)
    edges = [
        edge
        for edge in all_edges
        if str(edge.get("source")) in node_ids and str(edge.get("target")) in node_ids
    ]
    return {
        "project_id": str(project_id),
        "nodes": [_graph_node(row, vector_ready=row.id in embedded) for row in rows],
        "edges": edges,
        "total": total,
        "returned": len(rows),
        "limit": limit,
        "max_nodes": GRAPH_EXPLORER_MAX_NODES,
        "truncated": total > len(rows),
    }


async def graph_tree(
    session: AsyncSession,
    graph_store: GraphStore,
    *,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    status: str = "approved",
    q: str | None = None,
    limit: int = 100,
    offset: int = 0,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """需求中心关系树：以 Requirement 为锚点返回一跳关联资产与关系边。

    - requirements 按需求分页（total 为命中需求总数）；
    - links 为触及当前页需求的一跳边，资产端点随需求全量带回（不受需求分页截断）；
    - 资产以 PG 为真相源（仅 approved 未删除），AGE 悬空边不呈现。
    """
    policy.require_project_view(principal, project_id)
    req_limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    status_value = None if status in (None, "all") else status
    reqs, total = await list_graph_nodes(
        session,
        project_id=project_id,
        node_types=("Requirement",),
        status=status_value,
        q=(q or "").strip() or None,
        limit=req_limit,
        offset=offset,
    )
    req_ids = [r.id for r in reqs]
    if not req_ids:
        return {
            "project_id": str(project_id),
            "requirements": [],
            "assets": [],
            "links": [],
            "total": total,
            "limit": req_limit,
            "offset": offset,
            "has_more": False,
        }
    req_id_strs = {str(r.id) for r in reqs}
    incident = await graph_store.incident_edges(session, req_ids)
    candidate_links: list[dict[str, Any]] = []
    asset_ids: list[uuid.UUID] = []
    seen_assets: set[uuid.UUID] = set()
    for edge in incident:
        src, dst = str(edge.get("source")), str(edge.get("target"))
        candidate_links.append(edge)
        for endpoint in (src, dst):
            if endpoint in req_id_strs:
                continue
            try:
                uid = uuid.UUID(endpoint)
            except ValueError:
                continue
            if uid not in seen_assets:
                seen_assets.add(uid)
                asset_ids.append(uid)
    assets_map = await _hydrate_nodes(session, project_id, asset_ids)
    asset_rows = [n for n in assets_map.values() if n.type != "Requirement"]
    known_ids = req_id_strs | {str(n.id) for n in asset_rows}
    links = [
        link
        for link in candidate_links
        if str(link.get("source")) in known_ids and str(link.get("target")) in known_ids
    ]
    all_ids = [r.id for r in reqs] + [n.id for n in asset_rows]
    embedded = await list_embedded_node_ids(session, node_ids=all_ids)
    return {
        "project_id": str(project_id),
        "requirements": [_graph_node(r, vector_ready=r.id in embedded) for r in reqs],
        "assets": [
            _graph_node(n, vector_ready=n.id in embedded)
            for n in sorted(asset_rows, key=lambda x: (x.type, x.title, str(x.id)))
        ],
        "links": links,
        "total": total,
        "limit": req_limit,
        "offset": offset,
        "has_more": offset + len(reqs) < total,
    }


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
        dicts = await graph_store.neighbors(session, node_id, edge_type=edge_type, depth=depth)
        contexts = [
            {"node": d, "edge_types": [edge_type], "depth": None}
            for d in dicts
            if isinstance(d, dict)
        ]
    else:
        contexts = await graph_store.neighbors_with_context(session, node_id, depth=depth)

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
    qualified = [(nid, ctx) for nid, ctx in ordered if nid in nodes]
    items = []
    for nid, ctx in qualified:
        node = nodes[nid]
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
        "total": len(qualified),
        "truncated": len(qualified) > len(items),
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
        node_list = [_node_summary(hydrated[nid]) for nid in ordered_ids if nid in hydrated]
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
