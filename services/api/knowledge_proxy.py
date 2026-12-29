"""BFF 知识域代理：/api/v2/** 知识/图谱/画像 → knowledge-service 内部 API。

- 身份：由 BFF 已认证用户构造 PrincipalContext（项目范围收窄到目标项目），经
  KnowledgeServiceClient 服务级签名调用 knowledge-service；
- 响应：保留前端兼容字段（knowledge_id/knowledge_type/topic/content/confidence/
  freshness）并附加 canonical node_type/rank 字段；
- 权限：knowledge-service 独立做项目/角色校验，BFF 不绕过。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
import uuid
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.infrastructure.knowledge import (
    KnowledgeServiceClient,
    KnowledgeServiceError,
    build_user_principal,
)
from reqradar.knowledge_svc.application.principal import PrincipalContext
from reqradar.knowledge_svc.knowledge.registry import canonical_node_type, legacy_node_type
from services.api import authz

logger = logging.getLogger("reqradar.api.knowledge_proxy")

knowledge_client = KnowledgeServiceClient(service_id="api-service")


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def legacy_type(canonical: str | None) -> str:
    return legacy_node_type(canonical)


def canonical_type(value: str) -> str:
    if not value:
        return value
    return canonical_node_type(value.strip())


def canonical_types(values: str | list[str] | None) -> list[str] | None:
    if values is None:
        return None
    if isinstance(values, str):
        raw = [v.strip() for v in values.split(",") if v.strip()]
    else:
        raw = [str(v).strip() for v in values if str(v).strip()]
    if not raw:
        return None
    return list(dict.fromkeys(canonical_type(v) for v in raw))


def user_principal(
    user: dict[str, Any] | None,
    *,
    project_id: str | None = None,
    project_scope: set[str] | list[str] | None = None,
) -> PrincipalContext:
    u = user or {}
    is_admin = authz.is_admin_user(u)
    actor_id = str(u.get("user_id") or u.get("username") or "unknown")
    lax_mode = False
    if project_id is not None:
        try:
            uuid.UUID(str(project_id))
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
        # BFF 必须依据真实项目成员关系映射角色，不能把请求 project_id 直接当作 scope 放行
        role = "admin" if is_admin else authz.knowledge_role_for_project(u, project_id)
        scope: set[str] | None = {str(project_id)}
    elif project_scope is not None:
        requested = {str(p) for p in project_scope}
        if is_admin:
            role = "admin"
            scope = requested
        else:
            allowed = authz.allowed_project_ids(u) or set()
            scope = requested & allowed
            mapped = [authz.knowledge_role_for_project(u, p) for p in scope]
            if "pm" in mapped:
                role = "pm"
            elif "dev" in mapped:
                role = "dev"
            elif mapped:
                role = "viewer"
            else:
                role = "viewer"
    else:
        if is_admin:
            role = "admin"
            scope = None
        else:
            allowed = authz.allowed_project_ids(u) or set()
            mapped = [authz.knowledge_role_for_project(u, p) for p in allowed]
            role = "pm" if "pm" in mapped else ("dev" if "dev" in mapped else "viewer")
            scope = allowed
    lax_mode = role in {"admin", "pm"}
    return build_user_principal(
        actor_id=actor_id,
        role=role,
        project_id=project_id,
        project_scope=scope,
        lax_mode=lax_mode,
        display_name=u.get("username"),
        key_id=u.get("key_id"),
    )


def _http_error(exc: KnowledgeServiceError) -> HTTPException:
    detail: dict[str, Any] = {"error": {"code": exc.code, "message": exc.message}}
    if exc.details:
        detail["error"]["details"] = exc.details
    return HTTPException(status_code=exc.status_code, detail=detail)


def node_to_entry(node: dict[str, Any], *, project_id: str | None = None) -> dict[str, Any]:
    source = node.get("source") or {}
    evidence_ids = []
    if isinstance(source, dict) and source.get("evidence_id"):
        evidence_ids.append(source["evidence_id"])
    created_at = node.get("created_at") or ""
    return {
        "knowledge_id": node.get("node_id"),
        "id": node.get("node_id"),
        "project_id": node.get("project_id") or project_id,
        "knowledge_type": node.get("type") or legacy_type(node.get("type")),
        "legacy_knowledge_type": legacy_type(node.get("type")),
        "node_type": node.get("type"),
        "topic": node.get("title") or "",
        "title": node.get("title") or "",
        "content": node.get("content") or "",
        "confidence": node.get("confidence_score", 1.0),
        "confidence_score": node.get("confidence_score", 1.0),
        "freshness": node.get("freshness") or "active",
        "provenance_type": node.get("provenance_type"),
        "trust_level": node.get("trust_level"),
        "impact_level": node.get("impact_level"),
        "status": node.get("status"),
        "version": node.get("version"),
        "requirement_key": node.get("requirement_key"),
        "evidence_ids": evidence_ids,
        "source": source,
        "properties": node.get("properties") or {},
        "tags": node.get("tags") or [],
        "quality": node.get("quality") or {},
        "created_at": created_at,
        "updated_at": created_at,
        "vector_ready": node.get("vector_ready"),
    }


def search_item_to_entry(item: dict[str, Any], *, project_id: str) -> dict[str, Any]:
    title = item.get("title") or ""
    content = item.get("content") or ""
    confidence = item.get("confidence_score")
    if not isinstance(confidence, (int, float)):
        confidence = 0.7
    return {
        "knowledge_id": item.get("node_id"),
        "id": item.get("node_id"),
        "project_id": project_id,
        "knowledge_type": item.get("node_type") or legacy_type(item.get("node_type")),
        "legacy_knowledge_type": legacy_type(item.get("node_type")),
        "node_type": item.get("node_type"),
        "topic": title,
        "title": title,
        "content": content,
        "confidence": confidence,
        "confidence_score": confidence,
        "freshness": item.get("freshness") or "active",
        "provenance_type": item.get("provenance_type"),
        "trust_level": item.get("trust_level"),
        "impact_level": item.get("impact_level"),
        "status": item.get("status"),
        "requirement_key": item.get("requirement_key"),
        "source_doc": item.get("source_doc"),
        "score": item.get("score"),
        "vector_score": item.get("vector_score"),
        "rank_score": item.get("rank_score"),
        "rank_score_kind": item.get("rank_score_kind"),
        "score_kind": item.get("score_kind"),
        "vector_ready": item.get("vector_ready"),
        "source": item.get("source"),
        "properties": item.get("properties") or {},
        "tags": item.get("tags") or [],
        "created_at": item.get("created_at") or "",
        "updated_at": item.get("updated_at") or item.get("created_at") or "",
    }


async def hydrate_code_bindings(
    db: Any, project_id: str, items: list[dict[str, Any]]
) -> None:
    """为知识条目附加只读代码绑定状态（不修改节点 freshness）。"""
    if db is None:
        return
    try:
        pid = uuid.UUID(str(project_id))
    except (ValueError, TypeError):
        return
    refs: list[Any] = []
    targets: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        source = item.get("source")
        raw_ref = source.get("code_ref") if isinstance(source, dict) else None
        if raw_ref is None:
            continue
        targets.append(item)
        refs.append(raw_ref)
    if not refs:
        return
    from reqradar.ingestion.code_asset_binding import compute_asset_binding_states

    try:
        states = await db.run_sync(
            lambda sync_session: compute_asset_binding_states(sync_session, pid, refs)
        )
    except Exception:  # noqa: BLE001 - 附加信息失败不阻断知识读取
        return
    for item, state in zip(targets, states):
        item["code_binding"] = state
        item["code_stale"] = bool(state.get("stale"))


async def list_project_knowledge(
    user: dict[str, Any],
    project_id: str,
    *,
    freshness: str = "all",
    min_confidence: float = 0.0,
    knowledge_types: str | list[str] | None = None,
    limit: int = 200,
    offset: int = 0,
    db: Any = None,
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    page_limit = max(1, min(int(limit), 200))
    page_offset = max(0, int(offset))
    params: dict[str, Any] = {
        "project_id": project_id,
        "status": "approved",
        "limit": page_limit,
        "offset": page_offset,
        "order_by": "created_at",
        "order": "desc",
    }
    if freshness and freshness != "all":
        params["freshness"] = freshness
    if min_confidence and min_confidence > 0:
        params["confidence_min"] = min_confidence
    types = canonical_types(knowledge_types)
    if types:
        params["node_types"] = types
    try:
        data = await knowledge_client.list_nodes(principal, params=params)
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    items = [node_to_entry(n, project_id=project_id) for n in data.get("items") or []]
    await hydrate_code_bindings(db, project_id, items)
    # 类型/新鲜度汇总取全项目统计（分页后不能只统计当前页）
    summaries: dict[str, int] = {}
    freshness_summary: dict[str, int] = {}
    try:
        stats = await knowledge_client.stats(principal, project_id)
        by_type = stats.get("by_type") or {}
        for canonical, count in by_type.items():
            summaries[str(canonical)] = int(count)
        by_freshness = stats.get("by_freshness") or {}
        freshness_summary = {str(k): int(v) for k, v in by_freshness.items()}
    except Exception:  # noqa: BLE001 - 统计失败降级为当前页统计
        for item in items:
            key = item["knowledge_type"]
            summaries[key] = summaries.get(key, 0) + 1
            fresh = str(item.get("freshness") or "active")
            freshness_summary[fresh] = freshness_summary.get(fresh, 0) + 1
    return {
        "project_id": project_id,
        "items": items,
        "total": data.get("total", len(items)),
        "limit": page_limit,
        "offset": page_offset,
        "summaries": summaries,
        "freshness_summary": freshness_summary,
        "has_more": data.get("has_more", False),
    }


async def search_project_knowledge(
    user: dict[str, Any], project_id: str, body: dict[str, Any], *, db: Any = None
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    query = str(body.get("query") or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="query 不能为空")
    types = canonical_types(body.get("knowledge_types"))
    try:
        data = await knowledge_client.search(
            principal,
            project_id,
            query,
            node_types=types,
            freshness=body.get("freshness"),
            confidence_min=(
                float(body["min_confidence"])
                if isinstance(body.get("min_confidence"), (int, float))
                else None
            ),
            min_score=(
                float(body["min_score"])
                if isinstance(body.get("min_score"), (int, float))
                else None
            ),
            top_k=int(body.get("top_k") or 10),
            tags=body.get("tags") if isinstance(body.get("tags"), list) else None,
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    fused = data.get("fused") or []
    items = [search_item_to_entry(item, project_id=project_id) for item in fused]
    await hydrate_code_bindings(db, project_id, items)
    return {
        "project_id": project_id,
        "items": items,
        "total": len(items),
        "fused": fused,
        "degraded": data.get("degraded", False),
        "degraded_reason": data.get("degraded_reason"),
        "query_terms": data.get("query_terms") or [],
        "candidates_total": data.get("candidates_total", len(items)),
    }


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


async def search_global_knowledge(
    user: dict[str, Any],
    query: str,
    project_ids: list[str],
    *,
    node_types: str | list[str] | None = None,
    freshness: str | None = None,
    top_k_per_project: int = 5,
    limit: int = 50,
    project_names: dict[str, str] | None = None,
) -> dict[str, Any]:
    """跨可访问项目检索知识。

    knowledge-service 的 /search 仍是项目级接口；BFF 仅按用户真实可访问项目逐个
    调用并聚合，不扩大 project_scope。项目数较多时限制扫描上限，避免一次搜索
    放大成无界请求。

    性能说明（2026-12-28 取证）：9 个项目并发时每个项目都会重复执行一次查询向量
    化与 CPU cross-encoder 精排，embedding 服务串行处理导致 5/9 项目超过 8s 超时，
    搜索耗时 12.2s 且 degraded。跨项目聚合默认关闭逐项目精排（GLOBAL_SEARCH_SKIP_RERANK，
    可设 0 回滚），保留全部项目扫描与 RRF 融合，并由 knowledge-service 查询向量缓存
    复用同一 query 的向量；降级语义与 8s 单项目超时保持不变。
    """
    started_at = time.perf_counter()
    text = str(query or "").strip()
    if not text:
        return {"items": [], "total": 0, "projects_searched": 0, "degraded": False}

    types = canonical_types(node_types)
    names = project_names or {}
    items: list[dict[str, Any]] = []
    searched = 0
    degraded_projects = 0
    targets = project_ids[:100]
    semaphore = asyncio.Semaphore(6)
    skip_rerank = _env_bool("GLOBAL_SEARCH_SKIP_RERANK", True)
    phase_totals: dict[str, float] = {}
    phase_counts: dict[str, int] = {}

    async def search_one(project_id: str) -> tuple[str, dict[str, Any] | None, bool]:
        principal = user_principal(user, project_id=project_id)
        try:
            async with semaphore:
                data = await asyncio.wait_for(
                    knowledge_client.search(
                        principal,
                        project_id,
                        text,
                        node_types=types,
                        freshness=freshness or None,
                        top_k=max(1, min(int(top_k_per_project), 20)),
                        skip_rerank=skip_rerank,
                    ),
                    timeout=8.0,
                )
            return project_id, data, bool(data.get("degraded"))
        except (KnowledgeServiceError, TimeoutError, Exception) as exc:  # noqa: BLE001
            logger.warning("global knowledge search project degraded: %s: %s", project_id, exc)
            return project_id, None, True

    results = await asyncio.gather(*(search_one(project_id) for project_id in targets))
    for project_id, data, degraded in results:
        if data is None:
            degraded_projects += 1
            continue
        searched += 1
        if degraded:
            degraded_projects += 1
        timing = data.get("timing_ms")
        if isinstance(timing, dict):
            for phase, value in timing.items():
                if isinstance(value, (int, float)):
                    phase_totals[phase] = phase_totals.get(phase, 0.0) + float(value)
                    phase_counts[phase] = phase_counts.get(phase, 0) + 1
        for item in data.get("fused") or []:
            if not isinstance(item, dict):
                continue
            entry = search_item_to_entry(item, project_id=project_id)
            entry["project_name"] = names.get(project_id)
            items.append(entry)

    def _score(item: dict[str, Any]) -> float:
        value = item.get("rank_score")
        if value is None:
            value = item.get("score")
        try:
            return float(value or 0.0)
        except (TypeError, ValueError):
            return 0.0

    items.sort(key=_score, reverse=True)
    capped = items[: max(1, min(int(limit), 100))]
    avg_phases = {
        phase: round(phase_totals[phase] / max(1, phase_counts[phase]), 2)
        for phase in sorted(phase_totals)
    }
    logger.info(
        "global_search_knowledge_timing targets=%d searched=%d degraded=%d skip_rerank=%s "
        "elapsed_ms=%.1f candidates=%d avg_phase_ms=%s",
        len(targets),
        searched,
        degraded_projects,
        skip_rerank,
        (time.perf_counter() - started_at) * 1000,
        len(items),
        avg_phases,
    )
    return {
        "items": capped,
        "total": len(capped),
        "candidates_total": len(items),
        "projects_searched": searched,
        "degraded": degraded_projects > 0,
        "degraded_reason": f"{degraded_projects} 个项目检索失败或降级" if degraded_projects else None,
    }


async def get_knowledge_detail(
    user: dict[str, Any], project_id: str, knowledge_id: str
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        node = await knowledge_client.get_node(principal, knowledge_id)
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    if str(node.get("project_id")) != str(project_id):
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "KNOWLEDGE_NOT_FOUND", "message": "知识不存在"}},
        )
    entry = node_to_entry(node, project_id=project_id)
    entry["data"] = entry["properties"]
    entry["payload"] = {
        "topic": entry["topic"],
        "content": entry["content"],
        **entry["properties"],
    }
    return entry


async def _get_owned_node(
    user: dict[str, Any], project_id: str, node_id: str
) -> tuple[PrincipalContext, dict[str, Any]]:
    principal = user_principal(user, project_id=project_id)
    try:
        node = await knowledge_client.get_node(principal, node_id)
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    if str(node.get("project_id")) != str(project_id):
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "KNOWLEDGE_NOT_FOUND", "message": "知识不存在"}},
        )
    return principal, node


async def list_node_revisions(
    user: dict[str, Any],
    project_id: str,
    node_id: str,
    *,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    principal, _ = await _get_owned_node(user, project_id, node_id)
    try:
        return await knowledge_client.list_node_revisions(
            principal, node_id, limit=limit, offset=offset
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def get_node_revision(
    user: dict[str, Any], project_id: str, node_id: str, version: int
) -> dict[str, Any]:
    principal, _ = await _get_owned_node(user, project_id, node_id)
    try:
        return await knowledge_client.get_node_revision(principal, node_id, version)
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def restore_node_revision(
    user: dict[str, Any],
    project_id: str,
    node_id: str,
    *,
    version: int,
    operation_id: str | None = None,
) -> dict[str, Any]:
    principal, _ = await _get_owned_node(user, project_id, node_id)
    try:
        return await knowledge_client.restore_node_revision(
            principal, node_id, version=version, operation_id=operation_id
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def submit_node_create(
    user: dict[str, Any],
    project_id: str,
    body: dict[str, Any],
    operation_id: str | None = None,
) -> dict[str, Any]:
    """提交新建节点候选（如业务 ModuleProfile），走 submit_knowledge 审批流。"""
    principal = user_principal(user, project_id=project_id)
    properties = _as_dict(body.get("properties"))
    title = str(body.get("title") or properties.get("module_name") or properties.get("name") or "").strip()
    content = str(body.get("content") or properties.get("responsibility") or title)
    if not title:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_INPUT", "message": "title 不能为空"}},
        )
    entity_type = str(body.get("entity_type") or "ModuleProfile")
    props = dict(properties)
    fallback = content or title
    if entity_type == "Glossary":
        props.setdefault("term", title)
        props.setdefault("definition", fallback)
    elif entity_type == "ModuleProfile":
        props.setdefault("module_name", title)
        props.setdefault("responsibility", fallback)
    elif entity_type == "Constraint":
        props.setdefault("constraint_type", title)
        props.setdefault("description", fallback)
    elif entity_type == "Decision":
        props.setdefault("decision_id", f"DEC-{uuid.uuid4().hex[:10]}")
        props.setdefault("decision", title)
    elif entity_type == "DesignIntent":
        props.setdefault("rationale", fallback)
        props.setdefault("trade_offs", "待补充")
    elif entity_type == "Pitfall":
        props.setdefault("symptom", title)
        props.setdefault("root_cause", fallback)
        props.setdefault("solution", "待补充")
    elif entity_type == "Risk":
        props.setdefault("risk_description", fallback)
        props.setdefault("severity", "medium")
    elif entity_type == "Solution":
        props.setdefault("approach", fallback)
        props.setdefault("version", "v1")
    elif entity_type == "Requirement":
        props.setdefault("priority", "P2")
        props.setdefault("module", "general")
    properties = props
    items = [
        {
            "item_type": "node",
            "action": "create",
            "entity_type": entity_type,
            "payload": {
                "title": title,
                "content": content,
                "properties": properties,
                "tags": body.get("tags") if isinstance(body.get("tags"), list) else [],
                "source": body.get("source") if isinstance(body.get("source"), dict) else {},
            },
        }
    ]
    effective_operation_id = operation_id or f"api-create-node:{project_id}:{uuid.uuid4().hex}"
    try:
        result = await knowledge_client.submit(
            principal,
            project_id=project_id,
            operation_id=effective_operation_id,
            items=items,
            batch_type="submit_knowledge",
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    return {
        "project_id": project_id,
        "batch_id": result.get("batch_id"),
        "status": result.get("status"),
        "decision": result.get("decision"),
        "items": result.get("items") or [],
    }


async def submit_edge_create(
    user: dict[str, Any],
    project_id: str,
    body: dict[str, Any],
    operation_id: str | None = None,
) -> dict[str, Any]:
    """提交知识关系候选（edge+create），走现有审批流。"""
    principal = user_principal(user, project_id=project_id)
    from_ref = str(body.get("from_ref") or body.get("from_id") or "").strip()
    to_ref = str(body.get("to_ref") or body.get("to_id") or "").strip()
    edge_type = str(body.get("edge_type") or body.get("relation_type") or "").strip()
    if not from_ref or not to_ref or not edge_type:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_INPUT", "message": "from_ref/to_ref/edge_type 必填"}},
        )
    if from_ref == to_ref:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_INPUT", "message": "关系两端不能相同"}},
        )
    items = [
        {
            "item_type": "edge",
            "action": "create",
            "entity_type": edge_type,
            "payload": {
                "from_ref": from_ref,
                "to_ref": to_ref,
                "edge_type": edge_type,
                "properties": body.get("properties")
                if isinstance(body.get("properties"), dict)
                else {},
            },
        }
    ]
    effective_operation_id = operation_id or f"api-create-edge:{project_id}:{uuid.uuid4().hex}"
    try:
        result = await knowledge_client.submit(
            principal,
            project_id=project_id,
            operation_id=effective_operation_id,
            items=items,
            batch_type="submit_knowledge",
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    return {
        "project_id": project_id,
        "batch_id": result.get("batch_id"),
        "status": result.get("status"),
        "decision": result.get("decision"),
        "items": result.get("items") or [],
    }


async def submit_node_update(
    user: dict[str, Any],
    project_id: str,
    node_id: str,
    patch: dict[str, Any],
    operation_id: str | None = None,
) -> dict[str, Any]:
    """提交节点更新候选（node+update，带 base_version 乐观并发保护）。"""
    principal, node = await _get_owned_node(user, project_id, node_id)
    node_type = str(node.get("type") or "")
    current_version = int(node.get("version") or 0)
    raw_base_version = patch.get("base_version")
    try:
        if raw_base_version is None:
            raise TypeError("base_version missing")
        base_version = int(raw_base_version)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=400,
            detail={"error": {"code": "INVALID_INPUT", "message": "base_version 必须为正整数"}},
        ) from exc
    if base_version != current_version:
        raise HTTPException(
            status_code=409,
            detail={
                "error": {
                    "code": "VERSION_CONFLICT",
                    "message": "节点版本已变化，请重新读取后重试",
                    "details": {
                        "expected_version": base_version,
                        "current_version": current_version,
                    },
                }
            },
        )

    existing_props = _as_dict(node.get("properties"))
    patch_props_raw = patch.get("properties")
    patch_props = patch_props_raw if isinstance(patch_props_raw, dict) else None
    target_props = patch_props if patch_props is not None else existing_props
    if node_type == "ModuleProfile" and target_props.get("module_kind") == "business":
        module_name = str(target_props.get("module_name") or "").strip()
        if module_name:
            try:
                data = await knowledge_client.list_nodes(
                    principal,
                    params={
                        "project_id": project_id,
                        "node_type": "ModuleProfile",
                        "status": "approved",
                        "module_name": module_name,
                        "module_kind": "code_directory",
                        "limit": 200,
                    },
                )
            except KnowledgeServiceError as exc:
                raise _http_error(exc) from exc
            items = data.get("items") if isinstance(data, dict) else []
            for candidate in items or []:
                if not isinstance(candidate, dict):
                    continue
                if str(candidate.get("node_id") or "") == str(node_id):
                    continue
                props = _as_dict(candidate.get("properties"))
                if props.get("module_kind") != "code_directory":
                    continue
                if str(props.get("module_name") or "").strip() == module_name:
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "error": {
                                "code": "MODULE_KIND_CONFLICT",
                                "message": (
                                    f"模块名 {module_name} 已被代码目录型模块占用，请修改业务模块名称"
                                ),
                                "details": {
                                    "module_name": module_name,
                                    "conflicting_node_id": str(candidate.get("node_id")),
                                },
                            }
                        },
                    )

    payload: dict[str, Any] = {
        "node_id": node_id,
        "base_version": base_version,
    }
    for key in ("title", "content", "properties", "tags"):
        if key in patch and patch[key] is not None:
            payload[key] = patch[key]
    if isinstance(patch.get("source"), dict):
        payload["source"] = patch["source"]
    elif isinstance(node.get("source"), dict) and node.get("source"):
        payload["source"] = node["source"]

    items = [
        {
            "item_type": "node",
            "action": "update",
            "entity_type": node_type,
            "payload": payload,
        }
    ]
    effective_operation_id = operation_id or f"api-update-node:{node_id}:{uuid.uuid4().hex}"
    try:
        result = await knowledge_client.submit(
            principal,
            project_id=project_id,
            operation_id=effective_operation_id,
            items=items,
            batch_type="update_node",
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    return {
        "project_id": project_id,
        "node_id": node_id,
        "batch_id": result.get("batch_id"),
        "status": result.get("status"),
        "decision": result.get("decision"),
        "items": result.get("items") or [],
    }


async def update_knowledge(
    user: dict[str, Any], project_id: str, knowledge_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    """知识修订走候选审批：提交 node+update 候选（返回 pending_review 批次）。"""
    principal = user_principal(user, project_id=project_id)
    try:
        node = await knowledge_client.get_node(principal, knowledge_id)
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    if str(node.get("project_id")) != str(project_id):
        raise HTTPException(status_code=404, detail="知识不存在")
    patch_raw = body.get("patch")
    patch: dict[str, Any] = dict(patch_raw) if isinstance(patch_raw, dict) else {}
    node_props_raw = node.get("properties")
    node_props: dict[str, Any] = dict(node_props_raw) if isinstance(node_props_raw, dict) else {}
    # 顶层字段（标题/正文/标签）与领域属性分流：避免 content/title/tags 等落入 properties
    # 触发 knowledge-service schema 未知字段校验失败（候选提交成功但审批时报错）。
    reserved_keys = {
        "title",
        "topic",
        "content",
        "tags",
        "properties",
        "properties_patch",
        "node_id",
        "id",
        "knowledge_type",
        "freshness",
        "status",
        "reason",
        "source",
        "base_version",
    }
    properties: dict[str, Any] = dict(node_props)
    for nested_key in ("properties", "properties_patch"):
        nested = patch.get(nested_key)
        if isinstance(nested, dict):
            properties.update(nested)
    for key, value in patch.items():
        if key not in reserved_keys:
            properties[key] = value
    title = str(patch.get("title") or patch.get("topic") or node.get("title") or "")
    content_value = patch.get("content")
    content = str(content_value) if content_value is not None else str(node.get("content") or "")
    tags_value = patch.get("tags")
    tags = list(tags_value) if isinstance(tags_value, list) else list(node.get("tags") or [])
    operation_id = str(body.get("operation_id") or f"api-update:{knowledge_id}:{uuid.uuid4().hex}")
    items = [
        {
            "item_type": "node",
            "action": "update",
            "entity_type": node.get("type"),
            "payload": {
                "node_id": knowledge_id,
                "title": title,
                "content": content,
                "properties": properties,
                "tags": tags,
                "source": {
                    "origin": "user",
                    "source_ref": f"api://knowledge/{knowledge_id}/update",
                },
            },
        }
    ]
    try:
        result = await knowledge_client.submit(
            principal,
            project_id=project_id,
            operation_id=operation_id,
            items=items,
            batch_type="submit_knowledge",
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    return {
        "id": knowledge_id,
        "knowledge_id": knowledge_id,
        "status": result.get("status"),
        "decision": result.get("decision"),
        "batch_id": result.get("batch_id"),
        "data": properties,
    }


async def deprecate_knowledge(
    user: dict[str, Any], project_id: str, knowledge_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    reason = str(body.get("reason") or "deprecated")
    try:
        node = await knowledge_client.archive_node(
            principal, knowledge_id, reason=reason, freshness="deprecated"
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    return {
        "id": knowledge_id,
        "knowledge_id": knowledge_id,
        "freshness": node.get("freshness", "deprecated"),
        "status": node.get("status", "archived"),
    }


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def graph_node_to_entry(node: dict[str, Any], *, project_id: str) -> dict[str, Any]:
    """图/树接口节点统一为前端 KnowledgeEntry（保留预览与图元字段）。"""
    entry = node_to_entry(node, project_id=project_id)
    entry["content"] = node.get("content") or entry["content"]
    entry["content_preview"] = node.get("content_preview") or ""
    entry["requirement_key"] = node.get("requirement_key")
    entry["is_deleted"] = node.get("is_deleted")
    return entry


async def get_project_overview(user: dict[str, Any], project_id: str) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        return await knowledge_client.get_overview(principal, project_id)
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def graph_overview(
    user: dict[str, Any],
    project_id: str,
    *,
    node_types: str | list[str] | None = None,
    status: str = "approved",
    freshness: str | None = None,
    q: str | None = None,
    limit: int = 300,
    offset: int = 0,
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    types = canonical_types(node_types)
    try:
        data = await knowledge_client.graph_overview(
            principal,
            project_id=project_id,
            node_types=types,
            status=status,
            freshness=freshness,
            q=q,
            limit=max(1, min(int(limit), 1000)),
            offset=max(0, int(offset)),
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    nodes = [graph_node_to_entry(n, project_id=project_id) for n in data.get("nodes") or []]
    edges = data.get("edges") or []
    return {
        "project_id": project_id,
        "nodes": nodes,
        "edges": edges,
        "total": int(data.get("total") or len(nodes)),
        "limit": int(data.get("limit") or limit),
        "offset": int(data.get("offset") or offset),
        "has_more": bool(data.get("has_more", False)),
        "node_count": len(nodes),
        "edge_count": len(edges),
    }


async def graph_explorer(
    user: dict[str, Any],
    project_id: str,
    *,
    status: str = "all",
    limit: int = 5000,
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        data = await knowledge_client.graph_explorer(
            principal,
            project_id=project_id,
            status=status,
            limit=max(1, min(int(limit), 5000)),
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    nodes = [graph_node_to_entry(n, project_id=project_id) for n in data.get("nodes") or []]
    edges = data.get("edges") or []
    return {
        "project_id": project_id,
        "nodes": nodes,
        "edges": edges,
        "total": int(data.get("total") or len(nodes)),
        "returned": int(data.get("returned") or len(nodes)),
        "limit": int(data.get("limit") or limit),
        "max_nodes": int(data.get("max_nodes") or 5000),
        "truncated": bool(data.get("truncated", False)),
        "node_count": len(nodes),
        "edge_count": len(edges),
    }


async def graph_tree(
    user: dict[str, Any],
    project_id: str,
    *,
    status: str = "approved",
    q: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        data = await knowledge_client.graph_tree(
            principal,
            project_id=project_id,
            status=status,
            q=q,
            limit=max(1, min(int(limit), 200)),
            offset=max(0, int(offset)),
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    return {
        "project_id": project_id,
        "requirements": [
            graph_node_to_entry(n, project_id=project_id) for n in data.get("requirements") or []
        ],
        "assets": [graph_node_to_entry(n, project_id=project_id) for n in data.get("assets") or []],
        "links": data.get("links") or [],
        "total": int(data.get("total") or 0),
        "limit": int(data.get("limit") or limit),
        "offset": int(data.get("offset") or offset),
        "has_more": bool(data.get("has_more", False)),
    }


async def list_reindex_tasks(
    user: dict[str, Any], project_id: str, *, limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        return await knowledge_client.list_reindex(
            principal,
            params={
                "project_id": project_id,
                "limit": max(1, min(int(limit), 200)),
                "offset": max(0, int(offset)),
            },
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def create_reindex_task(
    user: dict[str, Any], project_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    node_ids = body.get("node_ids")
    if node_ids is not None and (
        not isinstance(node_ids, list) or not all(isinstance(i, str) and i for i in node_ids)
    ):
        raise HTTPException(status_code=400, detail="node_ids 必须为字符串数组")
    batch_size = body.get("batch_size")
    try:
        return await knowledge_client.create_reindex(
            principal,
            project_id=project_id,
            node_ids=node_ids if isinstance(node_ids, list) and node_ids else None,
            batch_size=int(batch_size) if isinstance(batch_size, int) else None,
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def get_knowledge_changelog(
    user: dict[str, Any], project_id: str, params: dict[str, Any]
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    limit = max(1, min(int(params.get("limit") or 50), 200))
    scope = str(params.get("scope") or "node")
    query_params: dict[str, Any] = {
        "project_id": project_id,
        "limit": limit,
    }
    if scope != "all":
        query_params["target_type"] = "node"
    if params.get("knowledge_id"):
        query_params["target_id"] = params["knowledge_id"]
    if params.get("actor"):
        query_params["actor"] = params["actor"]
    if params.get("change_type"):
        query_params["action"] = params["change_type"]
    if params.get("knowledge_type"):
        query_params["node_type"] = canonical_type(
            str(params.get("knowledge_type")).strip()
        )
    start_time = _parse_dt(params.get("since"))
    end_time = _parse_dt(params.get("until"))
    if start_time:
        query_params["start_time"] = start_time.isoformat()
    if end_time:
        query_params["end_time"] = end_time.isoformat()
    try:
        data = await knowledge_client.query_audit(principal, params=query_params)
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    items: list[dict[str, Any]] = []
    for log in data.get("items") or []:
        detail = log.get("detail") or {}
        node_type = detail.get("node_type") or ""
        legacy = legacy_type(node_type)
        items.append(
            {
                "id": log.get("id"),
                "knowledge_id": log.get("target_id"),
                "target_type": log.get("target_type"),
                "target_id": log.get("target_id"),
                "knowledge_type": legacy,
                "node_type": node_type,
                "change_type": log.get("action"),
                "action": log.get("action"),
                "actor": log.get("actor"),
                "operation_id": log.get("operation_id"),
                "created_at": log.get("created_at"),
                "timestamp": log.get("created_at"),
                "reason": detail.get("reason") or detail.get("review_comment"),
                "detail": detail,
            }
        )
    total_value = data.get("total")
    return {
        "project_id": project_id,
        "items": items,
        "total": int(total_value) if total_value is not None else len(items),
        "limit": limit,
    }


async def recent_knowledge(
    user: dict[str, Any],
    *,
    limit: int = 4,
    project_scope: set[str] | list[str] | None = None,
) -> dict[str, Any]:
    principal = user_principal(user, project_scope=project_scope)
    try:
        data = await knowledge_client.list_nodes(
            principal,
            params={
                "status": "approved",
                "limit": min(max(limit, 1), 50),
                "order_by": "created_at",
                "order": "desc",
            },
        )
    except KnowledgeServiceError as exc:
        logger.warning("recent knowledge degraded: %s", exc)
        return {"items": []}
    items = []
    for node in data.get("items") or []:
        entry = node_to_entry(node)
        items.append(
            {
                "id": entry["knowledge_id"],
                "knowledge_id": entry["knowledge_id"],
                "project_id": entry["project_id"],
                "knowledge_type": entry["knowledge_type"],
                "node_type": entry["node_type"],
                "freshness": entry["freshness"],
                "updated_at": entry["updated_at"],
                "topic": entry["topic"],
                "payload": {
                    "title": entry["topic"],
                    "name": entry["topic"],
                    "topic": entry["topic"],
                    "content": entry["content"],
                    **entry["properties"],
                },
            }
        )
    return {"items": items[:limit]}


async def knowledge_topics(
    user: dict[str, Any],
    *,
    limit: int = 10,
    project_scope: set[str] | list[str] | None = None,
) -> dict[str, Any]:
    principal = user_principal(user, project_scope=project_scope)
    scoped_ids = list(project_scope) if project_scope is not None else None
    try:
        data = await knowledge_client.knowledge_topics(
            principal, project_ids=scoped_ids, limit=limit
        )
    except KnowledgeServiceError as exc:
        logger.warning("knowledge topics degraded: %s", exc)
        return {"items": []}
    return {"items": list(data.get("items") or [])[:limit]}


async def submit_profile_rebuild(
    user: dict[str, Any],
    project_id: str,
    *,
    project_name: str,
    profile: dict[str, Any],
) -> dict[str, Any]:
    """把项目画像重建结果作为知识候选批次提交 knowledge-service（不再直写 L3）。

    - ProjectProfile 候选：已存在画像时走 update + base_version；
    - 扫描发现的代码模块生成 code_directory 型 ModuleProfile 候选（已存在同名模块跳过）；
    - 批次类型为 profile_rebuild（knowledge-service 强制 origin=scan 并保护人工确认节点）。
    """
    principal = user_principal(user, project_id=project_id)
    try:
        existing_data = await knowledge_client.get_profile(principal, project_id)
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    existing = existing_data.get("profile") if isinstance(existing_data, dict) else None
    if not isinstance(existing, dict) or not existing.get("node_id"):
        existing = None

    description = str(profile.get("description") or project_name)
    tech_stack = profile.get("tech_stack")
    if isinstance(tech_stack, dict):
        tech_stack_list: list[str] = []
        for values in tech_stack.values():
            if isinstance(values, list):
                tech_stack_list.extend(str(v) for v in values if v)
        tech_stack = tech_stack_list or [str(k) for k in tech_stack]
    architecture = str(
        profile.get("architecture_style") or profile.get("architecture") or "未识别架构风格"
    )
    scan_meta = _as_dict(profile.get("scan_meta"))
    title = f"项目知识画像: {project_name}"
    properties = {
        "name": project_name,
        "description": description,
        "tech_stack": tech_stack or [],
        "architecture": architecture,
    }
    source = {
        "source_ref": "profile:rebuild",
        "generated_by": scan_meta.get("scanner_version"),
        "repo_revision": scan_meta.get("source_revision"),
    }
    base_payload: dict[str, Any] = {
        "title": title,
        "content": description,
        "properties": properties,
        "tags": ["project_profile", "rebuild"],
        "source": source,
    }

    profile_item: dict[str, Any] | None
    if existing is not None:
        existing_props = existing.get("properties")
        if (
            existing.get("title") == title
            and existing.get("content") == description
            and isinstance(existing_props, dict)
            and existing_props == properties
        ):
            profile_item = None
        else:
            profile_item = {
                "item_type": "node",
                "action": "update",
                "entity_type": "ProjectProfile",
                "payload": {
                    **base_payload,
                    "node_id": str(existing.get("node_id")),
                    "base_version": int(existing.get("version") or 1),
                },
            }
    else:
        profile_item = {
            "item_type": "node",
            "action": "create",
            "entity_type": "ProjectProfile",
            "payload": base_payload,
        }

    # 扫描目录 -> code_directory ModuleProfile 候选（跳过已存在同名模块，避免重建重复）
    existing_module_names: set[str] = set()
    try:
        existing_modules = await knowledge_client.list_nodes(
            principal,
            params={
                "project_id": project_id,
                "node_type": "ModuleProfile",
                "status": "approved",
                "limit": 200,
            },
        )
        if isinstance(existing_modules, dict):
            for node in existing_modules.get("items") or []:
                if not isinstance(node, dict):
                    continue
                props = _as_dict(node.get("properties"))
                module_name = str(props.get("module_name") or node.get("title") or "").strip()
                if module_name:
                    existing_module_names.add(module_name)
    except Exception:  # noqa: BLE001 - 旧数据查询失败不阻断画像候选生成
        existing_module_names = set()

    revision = scan_meta.get("source_revision")
    module_items: list[dict[str, Any]] = []
    raw_modules = _as_list(profile.get("modules"))
    for raw_module in raw_modules:
        if not isinstance(raw_module, dict):
            continue
        module_name = str(
            raw_module.get("name") or raw_module.get("module_name") or ""
        ).strip()
        if not module_name or module_name in existing_module_names:
            continue
        existing_module_names.add(module_name)
        code_path = str(raw_module.get("code_path") or raw_module.get("path") or "").strip()
        responsibility = str(
            raw_module.get("description") or f"代码目录模块 {module_name}"
        ).strip()
        module_props: dict[str, Any] = {
            "module_name": module_name,
            "responsibility": responsibility,
            "module_kind": "code_directory",
        }
        if code_path:
            module_props["paths"] = [code_path]
        module_source: dict[str, Any] = {
            "source_ref": "profile:rebuild",
            "generated_by": scan_meta.get("scanner_version"),
        }
        if revision:
            module_source["repo_revision"] = revision
        if code_path:
            code_ref: dict[str, Any] = {
                "source_id": f"repo:{project_id}",
                "file_path": code_path,
                "symbol_kind": "directory",
            }
            if revision:
                code_ref["repo_revision"] = revision
            module_source["code_refs"] = [code_ref]
        module_items.append(
            {
                "item_type": "node",
                "action": "create",
                "entity_type": "ModuleProfile",
                "payload": {
                    "title": module_name,
                    "content": responsibility,
                    "properties": module_props,
                    "tags": ["module", "code_directory"],
                    "source": module_source,
                },
            }
        )

    items = ([profile_item] if profile_item is not None else []) + module_items
    if not items:
        return {
            "project_id": project_id,
            "created": 0,
            "considered": 0,
            "total": 0,
            "pending": 0,
            "batch_id": None,
            "status": "noop",
            "decision": None,
        }
    digest = hashlib.sha256(
        json.dumps(items, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    operation_id = f"profile-rebuild:{project_id}:{digest}"
    try:
        result = await knowledge_client.submit(
            principal,
            project_id=project_id,
            operation_id=operation_id,
            items=items,
            batch_type="profile_rebuild",
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    return {
        "project_id": project_id,
        "created": len(result.get("created") or []),
        "considered": len(items),
        "total": len(items),
        "pending": len(items) if result.get("status") == "pending_review" else 0,
        "module_candidates": len(module_items),
        "batch_id": result.get("batch_id"),
        "status": result.get("status"),
        "decision": result.get("decision"),
    }


async def create_watermark(
    user: dict[str, Any], project_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        return await knowledge_client.create_watermark(
            principal,
            project_id,
            label=str(body.get("label") or "").strip(),
            source_revisions=body.get("source_revisions")
            if isinstance(body.get("source_revisions"), dict)
            else {},
            indexed_revision=body.get("indexed_revision"),
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def list_watermarks(
    user: dict[str, Any], project_id: str, *, limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        return await knowledge_client.list_watermarks(
            principal, project_id, limit=limit, offset=offset
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def diff_watermarks(
    user: dict[str, Any], project_id: str, *, from_id: str, to_id: str | None = "latest"
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        return await knowledge_client.diff_watermarks(
            principal, project_id, from_id=from_id, to_id=to_id or "latest"
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def reconcile_source_freshness(
    user: dict[str, Any],
    project_id: str,
    source_revisions: dict[str, str],
) -> dict[str, Any]:
    """按数据源版本差异标记 stale（best-effort：异常仅日志降级）。"""
    try:
        principal = user_principal(user, project_id=project_id)
        return await knowledge_client.reconcile_freshness(
            principal, project_id, source_revisions
        )
    except Exception as exc:  # noqa: BLE001 - freshness 同步失败不影响主流程
        logger.warning("reconcile source freshness degraded: %s", exc)
        return {"degraded": True, "error": type(exc).__name__}


async def recompute_governance(
    user: dict[str, Any],
    project_id: str,
    *,
    dry_run: bool = False,
    limit: int = 500,
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        return await knowledge_client.recompute_governance(
            principal, project_id, dry_run=dry_run, limit=limit
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def project_knowledge_stats(user: dict[str, Any], project_id: str) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        return await knowledge_client.stats(principal, project_id)
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def projects_knowledge_stats(
    user: dict[str, Any], project_ids: list[str]
) -> dict[str, dict[str, Any]]:
    if not project_ids:
        return {}
    principal = user_principal(user, project_scope=set(project_ids))
    merged: dict[str, dict[str, Any]] = {}
    try:
        for start in range(0, len(project_ids), 200):
            chunk = project_ids[start : start + 200]
            data = await knowledge_client.stats_batch(principal, chunk)
            merged.update(data.get("stats") or {})
    except KnowledgeServiceError as exc:
        logger.warning("batch knowledge stats degraded: %s", exc)
        return {}
    return merged


async def get_profiles_batch(
    user: dict[str, Any], project_ids: list[str]
) -> dict[str, dict[str, Any] | None]:
    if not project_ids:
        return {}
    principal = user_principal(user, project_scope=set(project_ids))
    merged: dict[str, dict[str, Any] | None] = {}
    try:
        for start in range(0, len(project_ids), 200):
            chunk = project_ids[start : start + 200]
            data = await knowledge_client.get_profiles_batch(principal, chunk)
            items = data.get("items") if isinstance(data, dict) else {}
            if isinstance(items, dict):
                merged.update(items)
    except KnowledgeServiceError as exc:
        logger.warning("batch knowledge profiles degraded: %s", exc)
        return {}
    return merged


async def graph_neighbors(
    user: dict[str, Any],
    project_id: str,
    *,
    node_id: str,
    edge_type: str | None = None,
    depth: int = 1,
    limit: int = 50,
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        data = await knowledge_client.graph_neighbors(
            principal,
            project_id=project_id,
            node_id=node_id,
            edge_type=edge_type,
            depth=depth,
            limit=limit,
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    data["neighbors"] = [
        {
            "id": item.get("node_id"),
            "name": item.get("title"),
            "type": legacy_type(item.get("type")),
            "node_type": item.get("type"),
            "edge_types": item.get("edge_types") or [],
            "depth": item.get("depth"),
        }
        for item in data.get("items") or []
    ]
    data["total"] = len(data.get("items") or [])
    return data


async def graph_path(
    user: dict[str, Any],
    project_id: str,
    *,
    from_id: str,
    to_id: str,
    max_depth: int = 5,
    limit: int = 5,
    edge_type: str | None = None,
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        data = await knowledge_client.graph_path(
            principal,
            project_id=project_id,
            from_id=from_id,
            to_id=to_id,
            max_depth=max_depth,
            limit=limit,
            edge_type=edge_type,
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    data["found"] = bool(data.get("paths"))
    return data


async def graph_subgraph(
    user: dict[str, Any],
    project_id: str,
    *,
    node_id: str,
    depth: int = 2,
    max_nodes: int = 200,
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        data = await knowledge_client.graph_subgraph(
            principal,
            project_id=project_id,
            node_id=node_id,
            depth=depth,
            max_nodes=max_nodes,
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    raw_nodes = data.get("nodes") or []
    data["nodes"] = [
        graph_node_to_entry(n, project_id=project_id) if isinstance(n, dict) else n
        for n in raw_nodes
    ]
    data["edges"] = data.get("edges") or []
    data["total_nodes"] = len(data["nodes"])
    data["total_edges"] = len(data["edges"])
    return data


async def module_knowledge_counts(user: dict[str, Any], project_id: str) -> dict[str, int]:
    principal = user_principal(user, project_id=project_id)
    try:
        data = await knowledge_client.list_nodes(
            principal,
            params={
                "project_id": project_id,
                "node_type": "ModuleProfile",
                "status": "approved",
                "limit": 200,
            },
        )
    except KnowledgeServiceError:
        return {}
    counts: dict[str, int] = {}
    for node in data.get("items") or []:
        props = node.get("properties") or {}
        name = str(props.get("module_name") or node.get("title") or "")
        if name:
            counts[name] = counts.get(name, 0) + 1
    return counts


async def verify_knowledge(
    user: dict[str, Any], project_id: str, knowledge_id: str, body: dict[str, Any]
) -> dict[str, Any]:
    """人工验证知识节点：提升置信度/刷新 last_verified_at（stale 恢复 active）。"""
    principal = user_principal(user, project_id=project_id)
    try:
        node = await knowledge_client.verify_node(principal, knowledge_id, note=body.get("note"))
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    if str(node.get("project_id")) != str(project_id):
        raise HTTPException(status_code=404, detail="知识不存在")
    entry = node_to_entry(node, project_id=project_id)
    return entry


async def _attach_actor_names(
    session: AsyncSession | None, payload: dict[str, Any]
) -> dict[str, Any]:
    """把审批批次中的用户 UUID 补充为可读用户名（保留原始 actor_id）。"""
    if session is None:
        return payload
    batches = payload.get("batches")
    targets = batches if isinstance(batches, list) else [payload]
    raw_ids: set[uuid.UUID] = set()
    for batch in targets:
        if not isinstance(batch, dict):
            continue
        for key in ("submitted_by", "reviewed_by"):
            try:
                raw_ids.add(uuid.UUID(str(batch.get(key) or "")))
            except (ValueError, TypeError, AttributeError):
                continue
    if not raw_ids:
        return payload
    from reqradar.kernel.models import User

    rows = (
        await session.execute(select(User.id, User.username).where(User.id.in_(raw_ids)))
    ).all()
    names = {str(row.id): row.username for row in rows}
    for batch in targets:
        if not isinstance(batch, dict):
            continue
        for key in ("submitted_by", "reviewed_by"):
            resolved = names.get(str(batch.get(key) or ""))
            if resolved:
                batch[f"{key}_name"] = resolved
    return payload


async def list_pending_batches(
    user: dict[str, Any],
    project_id: str,
    *,
    batch_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
    session: AsyncSession | None = None,
) -> dict[str, Any]:
    """待审队列（含 conflict 摘要/重复标记/队列汇总，透传 knowledge-service）。"""
    principal = user_principal(user, project_id=project_id)
    params: dict[str, Any] = {
        "project_id": project_id,
        "limit": max(1, min(int(limit), 200)),
        "offset": max(0, int(offset)),
    }
    if batch_type:
        params["batch_type"] = batch_type
    try:
        payload = await knowledge_client.list_pending(principal, params=params)
        return await _attach_actor_names(session, payload)
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def get_batch_detail(
    user: dict[str, Any],
    project_id: str,
    batch_id: str,
    *,
    session: AsyncSession | None = None,
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        batch = await knowledge_client.get_batch(principal, batch_id)
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    if str(batch.get("project_id")) != str(project_id):
        raise HTTPException(
            status_code=404,
            detail={"error": {"code": "BATCH_NOT_FOUND", "message": "审批批次不存在"}},
        )
    return await _attach_actor_names(session, batch)


async def approve_batch(
    user: dict[str, Any],
    project_id: str,
    batch_id: str,
    *,
    review_comment: str | None = None,
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    try:
        return await knowledge_client.approve(principal, batch_id, review_comment=review_comment)
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def reject_batch(
    user: dict[str, Any],
    project_id: str,
    batch_id: str,
    *,
    review_comment: str,
) -> dict[str, Any]:
    if not review_comment or not review_comment.strip():
        raise HTTPException(status_code=400, detail="review_comment 不能为空")
    principal = user_principal(user, project_id=project_id)
    try:
        return await knowledge_client.reject(principal, batch_id, review_comment=review_comment)
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def process_batches(
    user: dict[str, Any],
    project_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    action = str(body.get("action") or "")
    review_comment = body.get("review_comment")
    batch_ids = body.get("batch_ids")
    limit = int(body.get("limit") or 200)
    try:
        if body.get("submission_id"):
            return await knowledge_client.process_submission(
                principal,
                str(body["submission_id"]),
                action=action,
                review_comment=review_comment,
                batch_ids=batch_ids if isinstance(batch_ids, list) else None,
                limit=limit,
            )
        if not batch_ids:
            raise HTTPException(status_code=400, detail="batch_ids 不能为空")
        return await knowledge_client.process_batch_ids(
            principal,
            action=action,
            batch_ids=batch_ids,
            review_comment=review_comment,
            limit=limit,
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def archive_project_knowledge(
    user: dict[str, Any],
    project_id: str,
    *,
    reason: str = "project_deleted",
) -> dict[str, Any]:
    """项目删除前归档该项目知识节点（软删除，保留审计/关系）。"""
    principal = user_principal(user, project_id=project_id)
    try:
        return await knowledge_client.archive_project_knowledge(
            principal, project_id, reason=reason
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc


async def get_knowledge_profile(user: dict[str, Any], project_id: str) -> dict[str, Any] | None:
    raw = await get_knowledge_profile_raw(user, project_id)
    return node_to_entry(raw, project_id=project_id) if isinstance(raw, dict) else None


async def get_knowledge_profile_raw(
    user: dict[str, Any], project_id: str
) -> dict[str, Any] | None:
    """读取 ProjectProfile 原始节点（含 node_id/version/quality/source）。"""
    principal = user_principal(user, project_id=project_id)
    try:
        data = await knowledge_client.get_profile(principal, project_id)
    except KnowledgeServiceError as exc:
        logger.warning("knowledge profile unavailable: %s", exc)
        return None
    profile = data.get("profile")
    return profile if isinstance(profile, dict) else None


async def put_knowledge_profile(
    user: dict[str, Any],
    project_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    principal = user_principal(user, project_id=project_id)
    operation_id = str(body.get("operation_id") or f"profile:{project_id}:{uuid.uuid4().hex}")
    profile_raw = body.get("profile")
    profile: dict[str, Any] = dict(profile_raw) if isinstance(profile_raw, dict) else dict(body)
    try:
        result = await knowledge_client.put_profile(
            principal,
            project_id=project_id,
            operation_id=operation_id,
            profile=profile,
            tags=body.get("tags") if isinstance(body.get("tags"), list) else None,
            title=body.get("title"),
            content=body.get("content"),
            source=body.get("source") if isinstance(body.get("source"), dict) else None,
        )
    except KnowledgeServiceError as exc:
        raise _http_error(exc) from exc
    return {
        "project_id": project_id,
        "batch_id": result.get("batch_id"),
        "status": result.get("status"),
        "decision": result.get("decision"),
    }


def build_release_sync_payload(
    release: Any,
    user: dict[str, Any] | None,
    *,
    supersedes_external_id: str | None = None,
) -> dict[str, Any]:
    """构造 Requirement 投影同步的 outbox payload（由 outbox 走 /requirements/sync）。"""
    user_id = str((user or {}).get("user_id") or "system")
    external_id = str(release.id)
    release_code = str(getattr(release, "release_code", "") or "").strip()
    version = str(getattr(release, "version", 1))
    # 稳定需求身份 = source.document_id（release_code，跨版本共享）；
    # requirement_key = "{release_code}:v{version}" 作为版本身份且项目内唯一。
    document_id = release_code or f"release:{external_id}"
    requirement_key = (
        f"{release_code}:v{version}" if release_code else f"release:{external_id}:v{version}"
    )
    title = str(getattr(release, "title", "") or release_code or f"需求 {external_id}")
    content = str(getattr(release, "content", "") or getattr(release, "title", "") or release_code)
    context = getattr(release, "context_json", None)
    context_map = context if isinstance(context, dict) else {}
    priority = str(context_map.get("priority") or "P2")
    module = str(context_map.get("module") or "general")
    source_doc = str(context_map.get("source_doc") or release_code)
    doc_ref: dict[str, Any] | None = None
    if context_map.get("doc_ref") and isinstance(context_map["doc_ref"], dict):
        doc_ref = dict(context_map["doc_ref"])
    elif context_map.get("raw_context_id") and context_map.get("content_hash"):
        doc_ref = {
            "raw_context_id": str(context_map["raw_context_id"]),
            "content_hash": str(context_map["content_hash"]),
            "document_id": str(context_map.get("document_id") or document_id),
            "source_id": str(context_map.get("source_id") or ""),
        }
        if context_map.get("relative_path"):
            doc_ref["section_path"] = str(context_map["relative_path"])
    doc_refs = [
        dict(item)
        for item in (context_map.get("doc_refs") or [])
        if isinstance(item, dict)
    ]
    if doc_ref is None and doc_refs:
        doc_ref = dict(doc_refs[0])
    evidence = [
        dict(item)
        for item in (context_map.get("evidence") or [])
        if isinstance(item, dict)
    ]
    related_relations = [
        dict(item)
        for item in (context_map.get("related_relations") or [])
        if isinstance(item, dict)
    ]
    acceptance_criteria = context_map.get("acceptance_criteria")
    properties: dict[str, Any] = {
        "priority": priority,
        "module": module,
        "external_id": external_id,
        "source_doc": source_doc,
        "version": version,
    }
    if context_map.get("requirement_document_id"):
        properties["source_document_id"] = str(context_map["requirement_document_id"])
    source: dict[str, Any] = {
        "origin": "import",
        "release_id": external_id,
        "document_id": document_id,
        "source_ref": f"reqradar://releases/{external_id}",
        "created_by": user_id,
    }
    if doc_ref:
        source["doc_ref"] = doc_ref
    if doc_refs:
        source["doc_refs"] = doc_refs
    if evidence:
        source["evidence"] = evidence
    if context_map.get("analysis_session_id"):
        source["analysis_session_id"] = str(context_map["analysis_session_id"])
    if context_map.get("relative_path"):
        source["source_path"] = str(context_map["relative_path"])
    if supersedes_external_id:
        properties["supersedes_external_id"] = str(supersedes_external_id)
        source["supersedes_external_id"] = str(supersedes_external_id)
    requirement_sync: dict[str, Any] = {
        "external_id": external_id,
        "title": title,
        "content": content,
        "priority": priority,
        "module": module,
        "source_doc": source_doc,
        "version": version,
        "tags": ["requirement", "release"],
        "release_id": external_id,
        "document_id": document_id,
        "source_ref": f"reqradar://releases/{external_id}",
        "requirement_key": requirement_key,
    }
    if doc_ref:
        requirement_sync["doc_ref"] = doc_ref
    if doc_refs:
        requirement_sync["doc_refs"] = doc_refs
    if evidence:
        requirement_sync["evidence"] = evidence
    if context_map.get("requirement_document_id"):
        requirement_sync["source_document_id"] = str(context_map["requirement_document_id"])
    if acceptance_criteria not in (None, ""):
        requirement_sync["acceptance_criteria"] = str(acceptance_criteria)
    if related_relations:
        requirement_sync["related_relations"] = related_relations
    if context_map.get("analysis_session_id"):
        requirement_sync["analysis_session_id"] = str(context_map["analysis_session_id"])
    if supersedes_external_id:
        requirement_sync["supersedes_external_id"] = str(supersedes_external_id)
    return {
        "batch_type": "sync_requirement",
        "requirement_sync": requirement_sync,
        "items": [
            {
                "item_type": "node",
                "action": "create",
                "entity_type": "Requirement",
                "payload": {
                    "title": title,
                    "content": content,
                    "properties": properties,
                    "tags": ["requirement", "release"],
                    "requirement_key": requirement_key,
                    "source": source,
                },
            }
        ],
    }
