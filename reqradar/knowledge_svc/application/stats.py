"""项目知识统计应用服务（替代旧 l3_knowledge COUNT 查询）。"""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.knowledge_svc.application.principal import (
    DEFAULT_POLICY,
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.application.serializers import iso_utc
from reqradar.knowledge_svc.approval.models import ApprovalBatch
from reqradar.knowledge_svc.audit.models import AuditLog
from reqradar.knowledge_svc.knowledge.graph_store import GraphStore
from reqradar.knowledge_svc.knowledge.models import KnowledgeNode
from reqradar.knowledge_svc.knowledge.repository import list_embedded_node_ids


def _empty_module_stats() -> dict[str, int]:
    return {
        "total": 0,
        "business_count": 0,
        "business_without_code_ref": 0,
        "business_with_code_ref": 0,
        "business_stale_count": 0,
        "business_conflicted_count": 0,
        "code_directory_count": 0,
    }


def _empty_extended_metrics() -> dict[str, Any]:
    return {
        "stale_by_type": {},
        "conflicted_by_type": {},
        "module_stats": _empty_module_stats(),
        "data_integration_count": 0,
        "pending_reviews": 0,
        "by_trust": {},
        "by_provenance": {},
        "by_impact": {},
    }


def _empty_stats() -> dict[str, Any]:
    return {
        "total": 0,
        "approved": 0,
        "archived": 0,
        "by_type": {},
        "by_freshness": {},
        "by_trust": {},
        "by_provenance": {},
        "by_impact": {},
        **_empty_extended_metrics(),
    }


def _is_data_integration_tags(tags: Any) -> bool:
    if not isinstance(tags, list):
        return False
    for tag in tags:
        lowered = str(tag).lower()
        if any(token in lowered for token in ("data", "api", "integration")):
            return True
    return False


async def _load_extended_metrics(
    session: AsyncSession, project_ids: list[uuid.UUID]
) -> dict[str, dict[str, Any]]:
    """精确计算 stale/conflict 分类型计数、业务模块统计、数据集成与待审计数。

    只做按类型/项目过滤后的聚合查询，不依赖前 N 条知识列表，避免大项目指标失真。
    """
    result: dict[str, dict[str, Any]] = {
        str(pid): _empty_extended_metrics() for pid in project_ids
    }
    if not project_ids:
        return result

    freshness_type_rows = await session.execute(
        select(
            KnowledgeNode.project_id,
            KnowledgeNode.type,
            KnowledgeNode.freshness,
            func.count(),
        )
        .where(
            KnowledgeNode.project_id.in_(project_ids),
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
            KnowledgeNode.freshness.in_(["stale", "conflicted"]),
        )
        .group_by(KnowledgeNode.project_id, KnowledgeNode.type, KnowledgeNode.freshness)
    )
    for pid, node_type, freshness, count in freshness_type_rows.all():
        entry = result.get(str(pid))
        if entry is None:
            continue
        key = "stale_by_type" if freshness == "stale" else "conflicted_by_type"
        entry[key][str(node_type)] = int(count)

    module_rows = await session.execute(
        select(
            KnowledgeNode.project_id,
            KnowledgeNode.properties,
            KnowledgeNode.source,
            KnowledgeNode.freshness,
        ).where(
            KnowledgeNode.project_id.in_(project_ids),
            KnowledgeNode.type == "ModuleProfile",
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
    )
    for pid, properties, source, freshness in module_rows.all():
        entry = result.get(str(pid))
        if entry is None:
            continue
        module_stats = entry["module_stats"]
        module_stats["total"] += 1
        props = properties if isinstance(properties, dict) else {}
        if props.get("module_kind") == "code_directory":
            module_stats["code_directory_count"] += 1
            continue
        module_stats["business_count"] += 1
        src = source if isinstance(source, dict) else {}
        has_refs = bool(src.get("code_ref")) or bool(src.get("code_refs"))
        if has_refs:
            module_stats["business_with_code_ref"] += 1
        else:
            module_stats["business_without_code_ref"] += 1
        if freshness == "stale":
            module_stats["business_stale_count"] += 1
        elif freshness == "conflicted":
            module_stats["business_conflicted_count"] += 1

    tag_rows = await session.execute(
        select(KnowledgeNode.project_id, KnowledgeNode.tags).where(
            KnowledgeNode.project_id.in_(project_ids),
            KnowledgeNode.type.in_(["Glossary", "Decision"]),
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
    )
    for pid, tags in tag_rows.all():
        entry = result.get(str(pid))
        if entry is not None and _is_data_integration_tags(tags):
            entry["data_integration_count"] += 1

    pending_rows = await session.execute(
        select(ApprovalBatch.project_id, func.count())
        .where(
            ApprovalBatch.project_id.in_(project_ids),
            ApprovalBatch.status == "pending_review",
        )
        .group_by(ApprovalBatch.project_id)
    )
    for pid, count in pending_rows.all():
        entry = result.get(str(pid))
        if entry is not None:
            entry["pending_reviews"] = int(count)

    for field, column in (
        ("by_trust", KnowledgeNode.trust_level),
        ("by_provenance", KnowledgeNode.provenance_type),
        ("by_impact", KnowledgeNode.impact_level),
    ):
        rows = await session.execute(
            select(KnowledgeNode.project_id, column, func.count())
            .where(
                KnowledgeNode.project_id.in_(project_ids),
                KnowledgeNode.status == "approved",
                KnowledgeNode.is_deleted.is_(False),
            )
            .group_by(KnowledgeNode.project_id, column)
        )
        for pid, value, count in rows.all():
            entry = result.get(str(pid))
            if entry is not None:
                entry[field][str(value)] = int(count)
    return result


async def get_project_stats(
    session: AsyncSession,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    *,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    policy.require_project_view(principal, project_id)
    stats = _empty_stats()
    type_rows = await session.execute(
        select(KnowledgeNode.type, func.count())
        .where(
            KnowledgeNode.project_id == project_id,
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
        .group_by(KnowledgeNode.type)
    )
    by_type = {str(t): int(c) for t, c in type_rows.all()}
    freshness_rows = await session.execute(
        select(KnowledgeNode.freshness, func.count())
        .where(
            KnowledgeNode.project_id == project_id,
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
        .group_by(KnowledgeNode.freshness)
    )
    by_freshness = {str(f): int(c) for f, c in freshness_rows.all()}
    trust_rows = await session.execute(
        select(KnowledgeNode.trust_level, func.count())
        .where(
            KnowledgeNode.project_id == project_id,
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
        .group_by(KnowledgeNode.trust_level)
    )
    by_trust = {str(t): int(c) for t, c in trust_rows.all()}
    provenance_rows = await session.execute(
        select(KnowledgeNode.provenance_type, func.count())
        .where(
            KnowledgeNode.project_id == project_id,
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
        .group_by(KnowledgeNode.provenance_type)
    )
    by_provenance = {str(p): int(c) for p, c in provenance_rows.all()}
    impact_rows = await session.execute(
        select(KnowledgeNode.impact_level, func.count())
        .where(
            KnowledgeNode.project_id == project_id,
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
        .group_by(KnowledgeNode.impact_level)
    )
    by_impact = {str(i): int(c) for i, c in impact_rows.all()}
    approved = sum(by_type.values())
    archived = int(
        (
            await session.execute(
                select(func.count())
                .select_from(KnowledgeNode)
                .where(
                    KnowledgeNode.project_id == project_id,
                    KnowledgeNode.status == "archived",
                )
            )
        ).scalar_one()
    )
    extended = (await _load_extended_metrics(session, [project_id])).get(
        str(project_id), _empty_extended_metrics()
    )
    stats.update(
        {
            "project_id": str(project_id),
            "total": approved,
            "approved": approved,
            "archived": archived,
            "by_type": by_type,
            "by_freshness": by_freshness,
            "by_trust": by_trust,
            "by_provenance": by_provenance,
            "by_impact": by_impact,
            **extended,
        }
    )
    return stats


async def get_knowledge_topics(
    session: AsyncSession,
    principal: PrincipalContext,
    project_ids: list[uuid.UUID] | None = None,
    *,
    limit: int = 10,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """按标签（无标签回退 legacy 类型）在 SQL 中聚合热门知识主题。"""
    limit = max(1, min(int(limit), 50))
    accessible: list[uuid.UUID] | None
    if project_ids is not None:
        accessible = [pid for pid in dict.fromkeys(project_ids) if policy.can_view(principal, pid)]
    elif principal.role == "admin" and principal.project_scope is None:
        accessible = None
    else:
        accessible = list(principal.project_scope or ())
    if accessible == []:
        return {"items": []}
    project_clause = ""
    params: dict[str, Any] = {"limit": limit}
    if accessible is not None:
        project_clause = " AND project_id = ANY(:project_ids)"
        params["project_ids"] = accessible
    tag_values = "CASE WHEN jsonb_typeof(tags) = 'array' THEN tags ELSE '[]'::jsonb END"
    has_tags = (
        "jsonb_typeof(tags) = 'array' AND EXISTS ("
        f"SELECT 1 FROM jsonb_array_elements_text({tag_values}) AS t WHERE btrim(t) <> ''"
        ")"
    )
    sql = f"""
        SELECT topic, COUNT(*)::int AS count FROM (
            SELECT jsonb_array_elements_text({tag_values}) AS topic
            FROM knowledge.knowledge_node
            WHERE status = 'approved' AND is_deleted = false
              AND {has_tags}{project_clause}
            UNION ALL
            SELECT CASE type
                WHEN 'Glossary' THEN 'glossary'
                WHEN 'ModuleProfile' THEN 'module_profile'
                WHEN 'Constraint' THEN 'constraint'
                WHEN 'Decision' THEN 'decision'
                WHEN 'Risk' THEN 'risk'
                WHEN 'Requirement' THEN 'requirement'
                WHEN 'Incident' THEN 'incident'
                WHEN 'ProjectProfile' THEN 'project_profile'
                WHEN 'CodeSnippet' THEN 'code_snippet'
                WHEN 'Solution' THEN 'solution'
                WHEN 'DesignIntent' THEN 'design_intent'
                WHEN 'Pitfall' THEN 'pitfall'
                ELSE lower(type)
            END AS topic
            FROM knowledge.knowledge_node
            WHERE status = 'approved' AND is_deleted = false
              AND NOT ({has_tags}){project_clause}
        ) AS topics
        WHERE btrim(topic) <> ''
        GROUP BY topic
        ORDER BY count DESC, topic ASC
        LIMIT :limit
    """
    rows = (await session.execute(text(sql), params)).all()
    return {"items": [{"topic": str(topic), "count": int(count)} for topic, count in rows]}


async def get_projects_stats(
    session: AsyncSession,
    principal: PrincipalContext,
    project_ids: list[uuid.UUID],
    *,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    accessible: list[uuid.UUID] = []
    for pid in dict.fromkeys(project_ids):
        if policy.can_view(principal, pid):
            accessible.append(pid)
    result_map: dict[str, Any] = {
        str(pid): _empty_stats() | {"project_id": str(pid)} for pid in project_ids
    }
    if not accessible:
        return {"stats": result_map}
    type_rows = await session.execute(
        select(KnowledgeNode.project_id, KnowledgeNode.type, func.count())
        .where(
            KnowledgeNode.project_id.in_(accessible),
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
        .group_by(KnowledgeNode.project_id, KnowledgeNode.type)
    )
    freshness_rows = await session.execute(
        select(KnowledgeNode.project_id, KnowledgeNode.freshness, func.count())
        .where(
            KnowledgeNode.project_id.in_(accessible),
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
        )
        .group_by(KnowledgeNode.project_id, KnowledgeNode.freshness)
    )
    archived_rows = await session.execute(
        select(KnowledgeNode.project_id, func.count())
        .where(
            KnowledgeNode.project_id.in_(accessible),
            KnowledgeNode.status == "archived",
        )
        .group_by(KnowledgeNode.project_id)
    )
    by_project_type: dict[uuid.UUID, dict[str, int]] = {}
    for pid, node_type, count in type_rows.all():
        by_project_type.setdefault(pid, {})[str(node_type)] = int(count)
    by_project_freshness: dict[uuid.UUID, dict[str, int]] = {}
    for pid, freshness, count in freshness_rows.all():
        by_project_freshness.setdefault(pid, {})[str(freshness)] = int(count)
    archived_map = {pid: int(count) for pid, count in archived_rows.all()}
    extended_map = await _load_extended_metrics(session, accessible)
    for pid in accessible:
        by_type = by_project_type.get(pid, {})
        approved = sum(by_type.values())
        result_map[str(pid)] = {
            "project_id": str(pid),
            "total": approved,
            "approved": approved,
            "archived": archived_map.get(pid, 0),
            "by_type": by_type,
            "by_freshness": by_project_freshness.get(pid, {}),
            **extended_map.get(str(pid), _empty_extended_metrics()),
        }
    return {"stats": result_map}


def _count_components(node_ids: list[str], edges: list[tuple[str, str]]) -> int:
    """并查集统计连通分量数（无向遍历，孤立节点各自成一个分量）。"""
    parent: dict[str, str] = {nid: nid for nid in node_ids}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for src, dst in edges:
        if src not in parent or dst not in parent:
            continue
        ra, rb = find(src), find(dst)
        if ra != rb:
            parent[ra] = rb
    return len({find(nid) for nid in node_ids})


async def get_project_overview(
    session: AsyncSession,
    principal: PrincipalContext,
    project_id: uuid.UUID,
    *,
    graph_store: GraphStore,
    embedding_health: dict[str, Any] | None = None,
    policy: AuthorizationPolicy = DEFAULT_POLICY,
) -> dict[str, Any]:
    """项目知识可视化总览：节点/边分布、向量就绪、图谱质量、待审与最近变更。

    所有统计严格限定在当前 project 域内（PG 真相源 + AGE 项目边），
    持有只读事务且不修改业务数据。
    """
    stats = await get_project_stats(session, principal, project_id, policy=policy)

    module_expr = KnowledgeNode.properties["module"].astext
    module_rows = await session.execute(
        select(module_expr, func.count())
        .where(
            KnowledgeNode.project_id == project_id,
            KnowledgeNode.status == "approved",
            KnowledgeNode.is_deleted.is_(False),
            module_expr.isnot(None),
            module_expr != "",
        )
        .group_by(module_expr)
        .order_by(func.count().desc())
        .limit(20)
    )
    by_module = {str(name): int(cnt) for name, cnt in module_rows.all() if name}

    node_rows = (
        await session.execute(
            select(KnowledgeNode.id, KnowledgeNode.type, KnowledgeNode.title).where(
                KnowledgeNode.project_id == project_id,
                KnowledgeNode.status == "approved",
                KnowledgeNode.is_deleted.is_(False),
            )
        )
    ).all()
    node_ids = [row[0] for row in node_rows]
    node_id_set = {str(nid) for nid in node_ids}
    ready_ids = await list_embedded_node_ids(session, node_ids=node_ids) if node_ids else set()
    ready_count = len(ready_ids)
    node_total = len(node_ids)

    raw_edges = await graph_store.project_edges(session, project_id)
    valid_edges = [
        edge
        for edge in raw_edges
        if str(edge.get("source")) in node_id_set and str(edge.get("target")) in node_id_set
    ]
    edge_type_counter = Counter(str(edge.get("edge_type") or "unknown") for edge in valid_edges)

    endpoint_ids = {str(e.get("source")) for e in valid_edges} | {
        str(e.get("target")) for e in valid_edges
    }
    orphan_ids = [str(row[0]) for row in node_rows if str(row[0]) not in endpoint_ids]

    title_groups: dict[tuple[str, str], list[str]] = {}
    for nid, node_type, title in node_rows:
        title_groups.setdefault((str(node_type), str(title)), []).append(str(nid))
    duplicate_groups: list[dict[str, Any]] = [
        {
            "type": key[0],
            "title": key[1],
            "node_ids": ids,
            "count": len(ids),
        }
        for key, ids in title_groups.items()
        if len(ids) > 1
    ]
    duplicate_groups.sort(key=lambda g: (-int(g["count"]), g["type"], g["title"]))
    duplicate_node_count = sum(int(g["count"]) for g in duplicate_groups)

    components = _count_components(
        sorted(node_id_set),
        [
            (str(e.get("source")), str(e.get("target")))
            for e in valid_edges
            if str(e.get("source")) in node_id_set and str(e.get("target")) in node_id_set
        ],
    )

    pending_rows = (
        await session.execute(
            select(ApprovalBatch.batch_type, func.count())
            .where(
                ApprovalBatch.project_id == project_id,
                ApprovalBatch.status == "pending_review",
            )
            .group_by(ApprovalBatch.batch_type)
        )
    ).all()
    pending_by_type = {str(bt): int(cnt) for bt, cnt in pending_rows}
    pending_total = sum(pending_by_type.values())

    # 最近变更：过滤纯向量重建触发的 update 噪声，保留业务意义的提交/审批/写入/验证/归档等事件
    audit_rows = (
        (
            await session.execute(
                select(AuditLog)
                .where(
                    AuditLog.project_id == project_id,
                    ~(
                        (AuditLog.action == "update")
                        & (AuditLog.detail["trigger"].astext == "reindex")
                    ),
                )
                .order_by(AuditLog.created_at.desc(), AuditLog.id.asc())
                .limit(8)
            )
        )
        .scalars()
        .all()
    )
    recent_changes = [
        {
            "id": str(log.id),
            "actor": log.actor,
            "action": log.action,
            "target_type": log.target_type,
            "target_id": str(log.target_id) if log.target_id else None,
            "operation_id": log.operation_id,
            "detail": log.detail or {},
            "created_at": iso_utc(log.created_at),
        }
        for log in audit_rows
    ]

    return {
        "project_id": str(project_id),
        "nodes": {
            "total": stats["approved"],
            "approved": stats["approved"],
            "archived": stats["archived"],
            "by_type": stats["by_type"],
            "by_freshness": stats["by_freshness"],
            "by_module": by_module,
        },
        "edges": {
            "total": len(valid_edges),
            "by_type": dict(sorted(edge_type_counter.items())),
        },
        "embeddings": {
            "ready": ready_count,
            "missing": max(0, node_total - ready_count),
            "total": node_total,
            "ready_ratio": round(ready_count / node_total, 4) if node_total else 1.0,
        },
        "quality": {
            "total_nodes": node_total,
            "total_edges": len(valid_edges),
            "orphan_nodes": len(orphan_ids),
            "orphan_node_ids": orphan_ids[:50],
            "duplicate_groups_count": len(duplicate_groups),
            "duplicate_node_count": duplicate_node_count,
            "duplicate_groups": duplicate_groups[:20],
            "connected_components": components,
        },
        "pending": {
            "batches": pending_total,
            "by_batch_type": pending_by_type,
        },
        "health": {
            "database": True,
            "embedding": embedding_health or {"ok": None},
        },
        "recent_changes": recent_changes,
    }
