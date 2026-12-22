"""MCP 工具定义 — 统一身份/scope/项目归属校验 + knowledge-service 内部 API。

身份闭环（P3）：
- 每个工具先 `require_tool_access(tool_name, project_id=...)` 校验当前 MCP Key 的
  scope/角色/绑定项目；project_id 缺省取 Key 绑定项目，显式传入必须一致；
- 传给 knowledge-service 的 PrincipalContext 由 Key 绑定身份构造（user_id/key_id/
  role/project_scope/request_id），不接受工具参数伪造；
- 运行时 Session/报告/证据工具先校验 Session 归属 Key 绑定项目；
- 所有调用（成功/拒绝/失败）写审计，记录 key_id/request_id/耗时/结果摘要；
- 工具列表由 FastMCP 中间件按 scope/role 裁剪（见 mcp_policy.py）。
"""

from __future__ import annotations

import logging
import time
from typing import Any

from services.integration.mcp_identity import (
    MCPIdentityError,
    build_principal_for_key,
    get_current_access_key,
    get_current_request_id,
    require_tool_access,
    resolve_project_id,
)

logger = logging.getLogger(__name__)

_LEGACY_BY_CANONICAL = {
    "Glossary": "glossary",
    "ModuleProfile": "module_profile",
    "Constraint": "constraint",
    "Decision": "decision",
    "Risk": "risk",
    "Requirement": "requirement",
    "Incident": "incident",
    "ProjectProfile": "project_profile",
    "CodeSnippet": "code_snippet",
    "Solution": "solution",
    "DesignIntent": "design_intent",
    "Pitfall": "pitfall",
}


def _format_knowledge_items(result: dict) -> list[dict]:
    items: list[dict] = []
    for entry in result.get("fused") or []:
        if not isinstance(entry, dict):
            continue
        node_type = str(entry.get("node_type") or "")
        content = entry.get("content") or ""
        title = entry.get("title") or ""
        items.append(
            {
                "id": entry.get("node_id"),
                "knowledge_id": entry.get("node_id"),
                "knowledge_type": _LEGACY_BY_CANONICAL.get(node_type, node_type.lower()),
                "node_type": node_type,
                "topic": title,
                "title": title,
                "content": content,
                "score": entry.get("score"),
                "vector_score": entry.get("vector_score"),
                "rank_score": entry.get("rank_score"),
                "rank_score_kind": entry.get("rank_score_kind"),
                "score_kind": entry.get("score_kind"),
                "vector_ready": entry.get("vector_ready"),
                "source": entry.get("source"),
                "confidence_score": entry.get("confidence_score"),
                "properties": entry.get("properties") or {},
                "tags": entry.get("tags") or [],
            }
        )
    return items


def _format_node_list_item(node: dict) -> dict:
    node_type = str(node.get("type") or "")
    title = str(node.get("title") or "")
    return {
        "id": node.get("node_id"),
        "knowledge_id": node.get("node_id"),
        "knowledge_type": _LEGACY_BY_CANONICAL.get(node_type, node_type.lower()),
        "node_type": node_type,
        "topic": title,
        "title": title,
        "content": node.get("content") or "",
        "status": node.get("status"),
        "freshness": node.get("freshness"),
        "confidence_score": node.get("confidence_score"),
        "version": node.get("version"),
        "source": node.get("source") or {},
        "properties": node.get("properties") or {},
        "tags": node.get("tags") or [],
        "vector_ready": node.get("vector_ready"),
        "created_at": node.get("created_at"),
    }


def _error_code(exc: Exception) -> str:
    if isinstance(exc, MCPIdentityError):
        return exc.code
    return type(exc).__name__


def _error_message(exc: Exception) -> str:
    if isinstance(exc, MCPIdentityError):
        return exc.message
    return str(exc)


def _audit_identity() -> dict[str, str]:
    key = get_current_access_key()
    return {
        "key_id": key.key_id if key else "",
        "key_name": key.name if key else "",
        "request_id": get_current_request_id(),
    }


def register_tools(mcp_server, service_client, audit_log, key_manager) -> None:
    """在 FastMCP 实例上注册所有 MCP 工具。"""

    async def _search_knowledge_impl(
        tool_name: str,
        project_id: str | None,
        query: str,
        knowledge_types: str | list[str] | None,
        top_k: int,
        *,
        list_shape: bool = True,
    ) -> Any:
        start = time.monotonic()
        args = {
            "project_id": project_id,
            "query": query,
            "knowledge_types": knowledge_types,
            "top_k": top_k,
        }
        key = None
        try:
            key = require_tool_access(tool_name, project_id=project_id)
            effective_project = resolve_project_id(key, project_id)
            principal = build_principal_for_key(key, project_id=effective_project)
            result = await service_client.query_knowledge(
                effective_project,
                query,
                knowledge_types=knowledge_types,
                top_k=top_k,
                principal=principal,
            )
            duration_ms = int((time.monotonic() - start) * 1000)
            items = _format_knowledge_items(result)
            audit_log.record(
                tool_name=tool_name,
                arguments={**args, "project_id": effective_project},
                result_summary=f"Found {len(items)} results",
                duration_ms=duration_ms,
                **_audit_identity(),
            )
            if list_shape:
                return items
            return {
                "project_id": effective_project,
                "items": items,
                "total": len(items),
                "degraded": result.get("degraded", False),
                "query_terms": result.get("query_terms") or [],
            }
        except Exception as exc:  # noqa: BLE001 - 工具错误回传并审计
            duration_ms = int((time.monotonic() - start) * 1000)
            code = _error_code(exc)
            msg = _error_message(exc)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="error",
                duration_ms=duration_ms,
                success=False,
                error=f"{code}: {msg}",
                **_audit_identity(),
            )
            if list_shape:
                return [{"error": msg, "code": code}]
            return {"error": msg, "code": code}

    @mcp_server.tool()
    async def search_requirements(
        project_id: str | None = None,
        query: str = "",
        limit: int = 10,
    ) -> list[dict]:
        """搜索项目需求（knowledge-service Requirement 投影）。"""
        return await _search_knowledge_impl(
            "search_requirements",
            project_id,
            query,
            ["Requirement"],
            limit,
            list_shape=True,
        )

    @mcp_server.tool()
    async def get_project_knowledge(
        project_id: str | None = None,
        knowledge_types: str | None = None,
        topics: str | None = None,
    ) -> dict | list:
        """获取项目持久化知识库（术语/模块画像/约束/决策等）。"""
        return await _search_knowledge_impl(
            "get_project_knowledge",
            project_id,
            topics or "project knowledge",
            knowledge_types,
            20,
            list_shape=False,
        )

    @mcp_server.tool()
    async def search_knowledge(
        project_id: str | None = None,
        query: str = "",
        knowledge_types: list[str] | None = None,
        top_k: int = 10,
    ) -> list[dict]:
        """语义检索项目长期知识（支持类型过滤与 rank 字段）。"""
        return await _search_knowledge_impl(
            "search_knowledge", project_id, query, knowledge_types, top_k, list_shape=True
        )

    @mcp_server.tool()
    async def search_project_knowledge(
        project_id: str | None = None,
        query: str = "",
        knowledge_types: list[str] | None = None,
        top_k: int = 10,
    ) -> list[dict]:
        """语义检索项目长期知识（search_knowledge 新名称，兼容别名）。"""
        return await _search_knowledge_impl(
            "search_project_knowledge",
            project_id,
            query,
            knowledge_types,
            top_k,
            list_shape=True,
        )

    @mcp_server.tool()
    async def list_knowledge(
        project_id: str | None = None,
        node_type: str | None = None,
        tags: str | None = None,
        external_id: str | None = None,
        status: str = "approved",
        freshness: str | None = None,
        confidence_min: float | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict | list:
        """精确分页枚举项目知识节点（按类型/标签/external_id/新鲜度过滤）。"""
        tool_name = "list_knowledge"
        start = time.monotonic()
        args = {
            "project_id": project_id,
            "node_type": node_type,
            "tags": tags,
            "external_id": external_id,
            "status": status,
            "freshness": freshness,
            "confidence_min": confidence_min,
            "limit": limit,
            "offset": offset,
        }
        try:
            key = require_tool_access(tool_name, project_id=project_id)
            effective_project = resolve_project_id(key, project_id)
            principal = build_principal_for_key(key, project_id=effective_project)
            params: dict[str, Any] = {
                "status": status,
                "limit": max(1, min(int(limit), 200)),
                "offset": max(0, int(offset)),
            }
            if node_type:
                params["node_type"] = node_type
            if tags:
                params["tags"] = [t.strip() for t in tags.split(",") if t.strip()]
            if external_id:
                params["external_id"] = external_id
            if freshness:
                params["freshness"] = freshness
            if confidence_min is not None:
                params["confidence_min"] = confidence_min
            result = await service_client.list_knowledge(
                principal, effective_project, params=params
            )
            items = [_format_node_list_item(n) for n in result.get("items") or []]
            duration_ms = int((time.monotonic() - start) * 1000)
            audit_log.record(
                tool_name=tool_name,
                arguments={**args, "project_id": effective_project},
                result_summary=f"Found {len(items)} items",
                duration_ms=duration_ms,
                **_audit_identity(),
            )
            return {
                "project_id": effective_project,
                "items": items,
                "total": result.get("total", len(items)),
                "limit": result.get("limit", params["limit"]),
                "offset": result.get("offset", params["offset"]),
                "has_more": result.get("has_more", False),
            }
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.monotonic() - start) * 1000)
            code, msg = _error_code(exc), _error_message(exc)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="error",
                duration_ms=duration_ms,
                success=False,
                error=f"{code}: {msg}",
                **_audit_identity(),
            )
            return {"error": msg, "code": code}

    @mcp_server.tool()
    async def get_knowledge_context(
        project_id: str | None = None,
        node_id: str | None = None,
        query: str | None = None,
        depth: int = 2,
        limit: int = 20,
    ) -> dict:
        """获取知识图谱上下文（节点邻居；无 node_id 时先按 query 检索种子节点）。"""
        tool_name = "get_knowledge_context"
        start = time.monotonic()
        args = {
            "project_id": project_id,
            "node_id": node_id,
            "query": query,
            "depth": depth,
            "limit": limit,
        }
        try:
            key = require_tool_access(tool_name, project_id=project_id)
            effective_project = resolve_project_id(key, project_id)
            principal = build_principal_for_key(key, project_id=effective_project)
            seed_id = node_id
            if not seed_id:
                if not query:
                    raise MCPIdentityError(
                        "INVALID_ARGUMENTS", "node_id 与 query 至少提供一个", status_code=400
                    )
                search_result = await service_client.query_knowledge(
                    effective_project,
                    query,
                    top_k=1,
                    principal=principal,
                )
                fused = search_result.get("fused") or []
                if not fused:
                    empty_result: dict[str, Any] = {
                        "project_id": effective_project,
                        "node_id": None,
                        "items": [],
                    }
                    audit_log.record(
                        tool_name=tool_name,
                        arguments=args,
                        result_summary="No seed node",
                        duration_ms=int((time.monotonic() - start) * 1000),
                        **_audit_identity(),
                    )
                    return empty_result
                seed_id = str(fused[0].get("node_id"))
            context = await service_client.get_knowledge_context(
                principal,
                project_id=effective_project,
                node_id=seed_id,
                depth=max(1, min(int(depth), 5)),
                limit=max(1, min(int(limit), 200)),
            )
            raw_items = context.get("items") or context.get("neighbors") or []
            items = []
            for item in raw_items:
                node_type = str(item.get("type") or item.get("node_type") or "")
                items.append(
                    {
                        "node_id": item.get("node_id") or item.get("id"),
                        "title": item.get("title") or item.get("name"),
                        "node_type": node_type,
                        "knowledge_type": _LEGACY_BY_CANONICAL.get(node_type, node_type.lower()),
                        "edge_types": item.get("edge_types") or [],
                        "depth": item.get("depth"),
                    }
                )
            duration_ms = int((time.monotonic() - start) * 1000)
            audit_log.record(
                tool_name=tool_name,
                arguments={**args, "project_id": effective_project, "node_id": seed_id},
                result_summary=f"Found {len(items)} neighbors",
                duration_ms=duration_ms,
                **_audit_identity(),
            )
            return {
                "project_id": effective_project,
                "node_id": seed_id,
                "items": items,
                "total": len(items),
            }
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.monotonic() - start) * 1000)
            code, msg = _error_code(exc), _error_message(exc)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="error",
                duration_ms=duration_ms,
                success=False,
                error=f"{code}: {msg}",
                **_audit_identity(),
            )
            return {"error": msg, "code": code}

    @mcp_server.tool()
    async def propose_knowledge(
        operation_id: str,
        entity_type: str | None = None,
        title: str | None = None,
        content: str | None = None,
        properties: dict | None = None,
        tags: list[str] | None = None,
        items: list[dict] | None = None,
        project_id: str | None = None,
    ) -> dict:
        """提交单个/批量知识候选（operation_id 必填幂等；默认进入待审队列）。"""
        tool_name = "propose_knowledge"
        start = time.monotonic()
        args = {
            "project_id": project_id,
            "operation_id": operation_id,
            "entity_type": entity_type,
            "title": title,
            "items": len(items or []),
        }
        try:
            key = require_tool_access(tool_name, project_id=project_id)
            effective_project = resolve_project_id(key, project_id)
            principal = build_principal_for_key(key, project_id=effective_project)
            raw_items: list[dict] = []
            if items:
                for idx, raw in enumerate(items):
                    if not isinstance(raw, dict):
                        raise MCPIdentityError(
                            "INVALID_ARGUMENTS",
                            f"items[{idx}] 必须为对象",
                            status_code=400,
                        )
                    raw_items.append(raw)
            else:
                if not entity_type or not title or content is None:
                    raise MCPIdentityError(
                        "INVALID_ARGUMENTS",
                        "单条提交需提供 entity_type/title/content，或提供 items",
                        status_code=400,
                    )
                raw_items.append(
                    {
                        "entity_type": entity_type,
                        "title": title,
                        "content": content,
                        "properties": properties or {},
                        "tags": tags or [],
                    }
                )
            knowledge_items = []
            for raw in raw_items:
                knowledge_items.append(
                    {
                        "item_type": "node",
                        "action": "create",
                        "entity_type": raw.get("entity_type"),
                        "payload": {
                            "title": raw.get("title"),
                            "content": raw.get("content") or "",
                            "properties": raw.get("properties") or {},
                            "tags": raw.get("tags") or [],
                            "source": {
                                "origin": "mcp",
                                "agent_key_id": key.key_id,
                                "request_id": get_current_request_id() or None,
                            },
                        },
                    }
                )
            result = await service_client.submit_knowledge(
                principal,
                project_id=effective_project,
                operation_id=operation_id,
                items=knowledge_items,
            )
            duration_ms = int((time.monotonic() - start) * 1000)
            audit_log.record(
                tool_name=tool_name,
                arguments={**args, "project_id": effective_project},
                result_summary=f"Submitted {len(knowledge_items)} items status={result.get('status')}",
                duration_ms=duration_ms,
                **_audit_identity(),
            )
            return {
                "project_id": effective_project,
                "operation_id": operation_id,
                "batch_id": result.get("batch_id"),
                "status": result.get("status"),
                "decision": result.get("decision"),
                "conflict_hint": result.get("conflict_hint"),
                "created": result.get("created") or [],
                "items": result.get("items") or [],
            }
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.monotonic() - start) * 1000)
            code, msg = _error_code(exc), _error_message(exc)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="error",
                duration_ms=duration_ms,
                success=False,
                error=f"{code}: {msg}",
                **_audit_identity(),
            )
            return {"error": msg, "code": code}

    @mcp_server.tool()
    async def get_knowledge_batch(batch_id: str) -> dict:
        """查询知识审批批次状态/详情（仅限 Key 绑定项目）。"""
        tool_name = "get_knowledge_batch"
        start = time.monotonic()
        args = {"batch_id": batch_id}
        try:
            key = require_tool_access(tool_name)
            effective_project = resolve_project_id(key, None)
            principal = build_principal_for_key(key, project_id=effective_project)
            batch = await service_client.get_knowledge_batch(principal, batch_id)
            if str(batch.get("project_id")) != effective_project:
                raise MCPIdentityError(
                    "MCP_PROJECT_FORBIDDEN",
                    "审批批次不属于当前 Key 绑定项目",
                    status_code=403,
                )
            duration_ms = int((time.monotonic() - start) * 1000)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary=f"batch status={batch.get('status')}",
                duration_ms=duration_ms,
                **_audit_identity(),
            )
            return batch
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.monotonic() - start) * 1000)
            code, msg = _error_code(exc), _error_message(exc)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="error",
                duration_ms=duration_ms,
                success=False,
                error=f"{code}: {msg}",
                **_audit_identity(),
            )
            return {"error": msg, "code": code}

    @mcp_server.tool()
    async def get_submission(submission_id: str) -> dict:
        """查询批量知识提交（submission）下的所有审批批次。"""
        tool_name = "get_submission"
        start = time.monotonic()
        args = {"submission_id": submission_id}
        try:
            key = require_tool_access(tool_name)
            effective_project = resolve_project_id(key, None)
            principal = build_principal_for_key(key, project_id=effective_project)
            result = await service_client.list_submission_batches(principal, submission_id)
            batches = [
                b
                for b in (result.get("batches") or [])
                if str(b.get("project_id")) == effective_project
            ]
            duration_ms = int((time.monotonic() - start) * 1000)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary=f"Found {len(batches)} batches",
                duration_ms=duration_ms,
                **_audit_identity(),
            )
            return {
                "submission_id": submission_id,
                "project_id": effective_project,
                "batches": batches,
                "total": len(batches),
            }
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.monotonic() - start) * 1000)
            code, msg = _error_code(exc), _error_message(exc)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="error",
                duration_ms=duration_ms,
                success=False,
                error=f"{code}: {msg}",
                **_audit_identity(),
            )
            return {"error": msg, "code": code}

    @mcp_server.tool()
    async def verify_knowledge_node(node_id: str, note: str | None = None) -> dict:
        """人工验证知识节点（提升置信度/刷新 last_verified_at；仅限绑定项目）。"""
        tool_name = "verify_knowledge_node"
        start = time.monotonic()
        args = {"node_id": node_id, "note": note}
        try:
            key = require_tool_access(tool_name)
            effective_project = resolve_project_id(key, None)
            principal = build_principal_for_key(key, project_id=effective_project)
            node = await service_client.verify_knowledge_node(principal, node_id, note=note)
            if str(node.get("project_id")) != effective_project:
                raise MCPIdentityError(
                    "MCP_PROJECT_FORBIDDEN",
                    "知识节点不属于当前 Key 绑定项目",
                    status_code=403,
                )
            duration_ms = int((time.monotonic() - start) * 1000)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary=f"verified confidence={node.get('confidence_score')}",
                duration_ms=duration_ms,
                **_audit_identity(),
            )
            return {
                "node_id": node.get("node_id"),
                "project_id": node.get("project_id"),
                "freshness": node.get("freshness"),
                "confidence_score": node.get("confidence_score"),
                "version": node.get("version"),
                "quality": node.get("quality") or {},
            }
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.monotonic() - start) * 1000)
            code, msg = _error_code(exc), _error_message(exc)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="error",
                duration_ms=duration_ms,
                success=False,
                error=f"{code}: {msg}",
                **_audit_identity(),
            )
            return {"error": msg, "code": code}

    @mcp_server.tool()
    async def review_knowledge_batch(
        batch_id: str,
        action: str,
        review_comment: str | None = None,
    ) -> dict:
        """审批知识候选批次（approve/reject；仅 admin 角色 + admin scope 可用）。"""
        tool_name = "review_knowledge_batch"
        start = time.monotonic()
        args = {"batch_id": batch_id, "action": action, "review_comment": review_comment}
        try:
            key = require_tool_access(tool_name)
            effective_project = resolve_project_id(key, None)
            if action not in {"approve", "reject"}:
                raise MCPIdentityError(
                    "INVALID_ARGUMENTS", "action 必须为 approve 或 reject", status_code=400
                )
            if action == "reject" and not (review_comment or "").strip():
                raise MCPIdentityError(
                    "INVALID_ARGUMENTS", "reject 必须提供 review_comment", status_code=400
                )
            principal = build_principal_for_key(key, project_id=effective_project)
            batch = await service_client.review_knowledge_batch(
                principal,
                batch_id,
                action=action,
                review_comment=review_comment,
            )
            if str(batch.get("project_id")) != effective_project:
                raise MCPIdentityError(
                    "MCP_PROJECT_FORBIDDEN",
                    "审批批次不属于当前 Key 绑定项目",
                    status_code=403,
                )
            duration_ms = int((time.monotonic() - start) * 1000)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary=f"batch status={batch.get('status')}",
                duration_ms=duration_ms,
                **_audit_identity(),
            )
            return {
                "batch_id": batch.get("batch_id"),
                "project_id": batch.get("project_id"),
                "status": batch.get("status"),
                "decision": batch.get("decision"),
                "created": batch.get("created") or [],
                "conflict_hint": batch.get("conflict_hint"),
            }
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.monotonic() - start) * 1000)
            code, msg = _error_code(exc), _error_message(exc)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="error",
                duration_ms=duration_ms,
                success=False,
                error=f"{code}: {msg}",
                **_audit_identity(),
            )
            return {"error": msg, "code": code}

    @mcp_server.tool()
    async def get_session_detail(session_id: str) -> dict:
        """获取分析 Session 详情（校验 Session 归属当前 Key 绑定项目）。"""
        tool_name = "get_session_detail"
        start = time.monotonic()
        args = {"session_id": session_id}
        try:
            key = require_tool_access(tool_name)
            effective_project = resolve_project_id(key, None)
            result = await service_client.get_session_detail(session_id)
            if str(result.get("project_id")) != effective_project:
                raise MCPIdentityError(
                    "MCP_PROJECT_FORBIDDEN",
                    "Session 不属于当前 Key 绑定项目",
                    status_code=403,
                )
            duration_ms = int((time.monotonic() - start) * 1000)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="Found" if result else "Not found",
                duration_ms=duration_ms,
                **_audit_identity(),
            )
            return result
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.monotonic() - start) * 1000)
            code, msg = _error_code(exc), _error_message(exc)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="error",
                duration_ms=duration_ms,
                success=False,
                error=f"{code}: {msg}",
                **_audit_identity(),
            )
            return {"error": msg, "code": code}

    async def _assert_session_owned(key, session_id: str) -> None:
        detail = await service_client.get_session_detail(session_id)
        if str(detail.get("project_id")) != str(key.project_id):
            raise MCPIdentityError(
                "MCP_PROJECT_FORBIDDEN",
                "Session 不属于当前 Key 绑定项目",
                status_code=403,
            )

    @mcp_server.tool()
    async def read_report(session_id: str) -> dict:
        """读取指定 Session 的最新分析报告（校验项目归属）。"""
        tool_name = "read_report"
        start = time.monotonic()
        args = {"session_id": session_id}
        try:
            key = require_tool_access(tool_name)
            resolve_project_id(key, None)
            await _assert_session_owned(key, session_id)
            result = await service_client.get_latest_report(session_id)
            duration_ms = int((time.monotonic() - start) * 1000)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="Found" if result.get("output_uri") else "No report",
                duration_ms=duration_ms,
                **_audit_identity(),
            )
            return result
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.monotonic() - start) * 1000)
            code, msg = _error_code(exc), _error_message(exc)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="error",
                duration_ms=duration_ms,
                success=False,
                error=f"{code}: {msg}",
                **_audit_identity(),
            )
            return {"error": msg, "code": code}

    @mcp_server.tool()
    async def list_sessions(
        project_id: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> list[dict]:
        """列出当前 Key 绑定项目的分析 Session。"""
        tool_name = "list_sessions"
        start = time.monotonic()
        args = {"project_id": project_id, "status": status, "limit": limit}
        try:
            key = require_tool_access(tool_name, project_id=project_id)
            effective_project = resolve_project_id(key, project_id)
            result = await service_client.get_sessions(
                effective_project, status=status, limit=limit
            )
            sessions = result.get("sessions", [])
            duration_ms = int((time.monotonic() - start) * 1000)
            audit_log.record(
                tool_name=tool_name,
                arguments={**args, "project_id": effective_project},
                result_summary=f"Found {len(sessions)} sessions",
                duration_ms=duration_ms,
                **_audit_identity(),
            )
            return sessions
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.monotonic() - start) * 1000)
            code, msg = _error_code(exc), _error_message(exc)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="error",
                duration_ms=duration_ms,
                success=False,
                error=f"{code}: {msg}",
                **_audit_identity(),
            )
            return [{"error": msg, "code": code}]

    @mcp_server.tool()
    async def get_evidence(
        session_id: str,
        evidence_type: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        """获取分析 Session 证据列表（校验项目归属）。"""
        tool_name = "get_evidence"
        start = time.monotonic()
        args = {
            "session_id": session_id,
            "evidence_type": evidence_type,
            "limit": limit,
        }
        try:
            key = require_tool_access(tool_name)
            resolve_project_id(key, None)
            await _assert_session_owned(key, session_id)
            result = await service_client.get_evidence(
                session_id, evidence_type=evidence_type, limit=limit
            )
            items = result.get("items", [])
            duration_ms = int((time.monotonic() - start) * 1000)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary=f"Found {len(items)} evidence",
                duration_ms=duration_ms,
                **_audit_identity(),
            )
            return items
        except Exception as exc:  # noqa: BLE001
            duration_ms = int((time.monotonic() - start) * 1000)
            code, msg = _error_code(exc), _error_message(exc)
            audit_log.record(
                tool_name=tool_name,
                arguments=args,
                result_summary="error",
                duration_ms=duration_ms,
                success=False,
                error=f"{code}: {msg}",
                **_audit_identity(),
            )
            return [{"error": msg, "code": code}]
