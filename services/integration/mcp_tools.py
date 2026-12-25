"""MCP 工具定义 — 统一身份/scope/项目归属校验 + knowledge-service 内部 API。

工具契约与权限元数据统一由 `mcp_registry.TOOL_SPECS` 定义；
输出遵循 `mcp_format` 的 detail_level、响应预算与统一错误结构；
每次调用记录 Trace/Audit 与 Metrics。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any
from uuid import UUID

from services.integration import mcp_project_data
from services.integration.client import canonical_knowledge_types
from services.integration.mcp_format import (
    DEFAULT_CONTEXT_LIMIT,
    DEFAULT_IMPACT_LIMIT,
    DEFAULT_TOP_K,
    MAX_CONTEXT_LIMIT,
    MAX_IMPACT_LIMIT,
    MAX_LIST_LIMIT,
    MAX_TOP_K,
    clamp_limit,
    clamp_top_k,
    code_module_item,
    compact_batch,
    compact_conflict_hint,
    count_items,
    enforce_budget,
    error_payload,
    json_size,
    normalize_detail_level,
    project_knowledge_item,
    response_budget_chars,
)
from services.integration.mcp_identity import (
    MCPIdentityError,
    build_principal_for_key,
    get_current_access_key,
    get_current_request_id,
    get_current_trace_id,
    require_tool_access,
    resolve_project_id,
)
from services.integration.mcp_registry import get_tool_spec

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

_PRESET_TYPES: dict[str, list[str]] = {
    "requirements": ["Requirement"],
    "dev_assets": [
        "CodeSnippet",
        "Solution",
        "DesignIntent",
        "Pitfall",
        "Decision",
        "Incident",
        "Risk",
    ],
    "project_context": [
        "ProjectProfile",
        "ModuleProfile",
        "Constraint",
        "Decision",
        "Glossary",
    ],
}
_PRESETS = ("requirements", "dev_assets", "project_context", "all")
_DEV_GUIDE = """ReqRadar MCP Dev Guide

1. 先调用 get_project_info 了解项目画像、知识统计和索引状态。
2. 用 search_knowledge 检索需求/知识：preset=requirements|dev_assets|project_context|all。
   默认返回 summary 紧凑摘要；需要全文时使用 detail_level=full。
3. 用 get_knowledge_context 查看中心节点与关联上下文；多个候选时会返回待消歧列表。
4. 用 analyze_impact_scope 获取知识图、代码依赖与需求-代码关联的组合影响范围。
5. 用 propose_knowledge 提交开发资产候选（operation_id 幂等，建议提供来源上下文）；
   用 update_knowledge 提交已有节点更新候选（必须提供 expected_version）。
6. 写入/更新默认进入审批，可用 get_submission / get_knowledge_batch 查询状态。
7. 用 list_sessions / get_session_detail / get_evidence / read_report 查询分析结果。
8. MCP Key 仅能访问绑定项目；PM/Admin 的审批、画像重建、向量重建和 Key 管理请使用 Web 页面。
"""


def _register_tool(mcp_server: Any, name: str) -> Any:
    """按统一注册元数据注册工具；未声明元数据默认拒绝注册。"""
    spec = get_tool_spec(name)
    if spec is None:
        raise RuntimeError(f"MCP 工具未在 mcp_registry 中声明: {name}")

    def decorator(fn: Any) -> Any:
        fn.__mcp_tool_name__ = name
        return mcp_server.tool()(fn)

    return decorator


def _audit_key_fields(key: Any) -> dict[str, Any]:
    return {
        "key_id": key.key_id if key else "",
        "key_name": key.name if key else "",
        "request_id": get_current_request_id(),
        "trace_id": get_current_trace_id(),
    }


def _success(
    audit_log: Any,
    tool_name: str,
    args: dict[str, Any],
    started: float,
    *,
    result: Any,
    key: Any,
    project_id: str = "",
    outcome: str = "success",
    degraded_reason: str = "",
    detail: dict[str, Any] | None = None,
    response_chars: int | None = None,
    returned_count: int | None = None,
) -> Any:
    duration_ms = int((time.monotonic() - started) * 1000)
    chars = response_chars if response_chars is not None else json_size(result)
    returned = returned_count if returned_count is not None else count_items(result)
    summary = f"ok returned={returned} chars={chars}"
    if outcome == "degraded":
        summary = f"degraded returned={returned} chars={chars}"
    audit_log.record(
        tool_name=tool_name,
        arguments=args,
        result_summary=summary,
        duration_ms=duration_ms,
        success=outcome != "error",
        outcome=outcome,
        response_chars=chars,
        returned_count=returned,
        degraded_reason=degraded_reason,
        detail=detail or {},
        project_id=project_id,
        **_audit_key_fields(key),
    )
    return result


def _failure(
    audit_log: Any,
    tool_name: str,
    args: dict[str, Any],
    started: float,
    exc: BaseException,
    *,
    key: Any = None,
    project_id: str = "",
) -> dict[str, Any]:
    payload = error_payload(exc, request_id=get_current_request_id())
    error = payload["error"]
    duration_ms = int((time.monotonic() - started) * 1000)
    audit_log.record(
        tool_name=tool_name,
        arguments=args,
        result_summary=f"error {error['code']}",
        duration_ms=duration_ms,
        success=False,
        outcome="error",
        error=error["message"],
        error_code=error["code"],
        project_id=project_id,
        **_audit_key_fields(key),
    )
    return payload


def _access(tool_name: str, project_id: str | None) -> tuple[Any, str, Any]:
    key = require_tool_access(tool_name, project_id=project_id)
    effective_project = resolve_project_id(key, project_id)
    principal = build_principal_for_key(key, project_id=effective_project)
    return key, effective_project, principal


def _canonical_types(values: str | list[str] | None) -> list[str] | None:
    return canonical_knowledge_types(values)


def _normalize_tags(values: str | list[str] | None) -> list[str] | None:
    if values is None:
        return None
    if isinstance(values, str):
        tags = [t.strip() for t in values.split(",") if t.strip()]
    else:
        tags = [str(t).strip() for t in values if str(t).strip()]
    return list(dict.fromkeys(tags)) or None


def _compact_evidence(item: dict[str, Any]) -> list[dict[str, Any]]:
    source = item.get("source") if isinstance(item.get("source"), dict) else {}
    raw = source.get("evidence")
    out: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for ev in raw[:3]:
            if not isinstance(ev, dict):
                continue
            out.append(
                {
                    "evidence_id": ev.get("evidence_id"),
                    "kind": ev.get("kind"),
                    "source_uri": ev.get("source_uri"),
                    "excerpt": str(ev.get("excerpt") or "")[:160],
                    "observed_at": ev.get("observed_at"),
                    "session_id": ev.get("session_id"),
                }
            )
    doc_refs: list[dict[str, Any]] = []
    if isinstance(source.get("doc_ref"), dict):
        doc_refs.append(source["doc_ref"])
    if isinstance(source.get("doc_refs"), list):
        doc_refs.extend(r for r in source["doc_refs"] if isinstance(r, dict))
    for ref in doc_refs[:3]:
        out.append(
            {
                "kind": "document",
                "source_uri": ref.get("section_path")
                or ref.get("source_uri")
                or ref.get("raw_context_id"),
                "raw_context_id": ref.get("raw_context_id"),
                "content_hash": ref.get("content_hash"),
                "document_id": ref.get("document_id"),
                "source_id": ref.get("source_id"),
            }
        )
    return out[:5]


def _compact_code_refs(item: dict[str, Any]) -> list[dict[str, Any]]:
    source = item.get("source") if isinstance(item.get("source"), dict) else {}
    refs: list[Any] = []
    if isinstance(source.get("code_ref"), dict):
        refs.append(source["code_ref"])
    if isinstance(source.get("code_refs"), list):
        refs.extend(source["code_refs"])
    out: list[dict[str, Any]] = []
    for ref in refs[:10]:
        if not isinstance(ref, dict):
            continue
        out.append(
            {
                "source_id": ref.get("source_id"),
                "repo_revision": ref.get("repo_revision"),
                "file_path": ref.get("file_path"),
                "qualified_name": ref.get("qualified_name"),
                "symbol_kind": ref.get("symbol_kind"),
                "line_start": ref.get("line_start"),
                "line_end": ref.get("line_end"),
            }
        )
    return out


def _format_node_item(item: dict[str, Any], detail_level: str) -> dict[str, Any]:
    """统一 graph/list/search 条目的投影格式。"""
    projected = project_knowledge_item(item, detail_level)
    if item.get("edge_types") is not None:
        projected["edge_types"] = list(
            dict.fromkeys(str(edge) for edge in (item.get("edge_types") or []) if str(edge))
        )
    if item.get("depth") is not None:
        projected["depth"] = item.get("depth")
    evidence = _compact_evidence(item)
    if evidence:
        projected["evidence"] = evidence
    code_refs = _compact_code_refs(item)
    if code_refs:
        projected["code_refs"] = code_refs
    return projected


async def _build_module_context(
    service_client: Any,
    principal: Any,
    project_id: str,
    module_name: str,
    db_session_factory: Any = None,
) -> dict[str, Any]:
    """定位业务 ModuleProfile 并组装职责/关联/代码聚合/相关知识（预算内）。"""
    target = str(module_name or "").strip()
    if not target:
        raise ValueError("module 不能为空")
    listed = await service_client.list_knowledge(
        principal,
        project_id,
        params={
            "project_id": project_id,
            "node_type": "ModuleProfile",
            "status": "approved",
            "limit": 200,
        },
    )
    raw_items = listed.get("items") if isinstance(listed, dict) else []
    candidates = [
        item
        for item in (raw_items or [])
        if isinstance(item, dict)
        and str(item.get("type") or item.get("node_type") or "") == "ModuleProfile"
        and (item.get("properties") or {}).get("module_kind") != "code_directory"
    ]
    if not candidates:
        search = await service_client.query_knowledge(
            project_id,
            target,
            knowledge_types=["ModuleProfile"],
            top_k=5,
            principal=principal,
        )
        candidates = [
            item
            for item in (search.get("fused") or [])
            if isinstance(item, dict)
            and str(item.get("node_type") or item.get("type") or "") == "ModuleProfile"
            and (item.get("properties") or {}).get("module_kind") != "code_directory"
        ]
    available_modules = [
        str((item.get("properties") or {}).get("module_name") or item.get("title") or "").strip()
        for item in candidates
        if str((item.get("properties") or {}).get("module_name") or item.get("title") or "").strip()
    ]
    if not candidates:
        return {
            "project_id": project_id,
            "found": False,
            "module": None,
            "code_modules": [],
            "related_knowledge": [],
            "available_modules": [],
            "warnings": [f"module_not_found:{target}"],
        }
    target_lower = target.lower()
    selected = next(
        (
            item
            for item in candidates
            if str((item.get("properties") or {}).get("module_name") or item.get("title") or "").strip().lower()
            == target_lower
        ),
        None,
    )
    if selected is None:
        selected = next(
            (
                item
                for item in candidates
                if target_lower
                in str((item.get("properties") or {}).get("module_name") or item.get("title") or "")
                .strip()
                .lower()
            ),
            None,
        )
    if selected is None:
        return {
            "project_id": project_id,
            "found": False,
            "module": None,
            "code_modules": [],
            "related_knowledge": [],
            "available_modules": available_modules[:20],
            "warnings": [f"module_not_found:{target}"],
        }
    props = selected.get("properties") if isinstance(selected.get("properties"), dict) else {}
    source = selected.get("source") if isinstance(selected.get("source"), dict) else {}
    refs: list[dict[str, Any]] = []
    if isinstance(source.get("code_refs"), list):
        refs.extend(r for r in source["code_refs"] if isinstance(r, dict))
    if isinstance(source.get("code_ref"), dict):
        refs.append(source["code_ref"])
    prefixes = [str(ref.get("file_path")) for ref in refs if ref.get("file_path")]
    if not prefixes and isinstance(props.get("paths"), list):
        prefixes = [str(p) for p in props["paths"] if p]
    code_modules: list[dict[str, Any]] = []
    if prefixes and db_session_factory is not None:
        try:
            code_view = await asyncio.to_thread(
                mcp_project_data.read_code_modules_by_prefixes,
                db_session_factory,
                project_id,
                prefixes,
                limit=50,
            )
            code_modules = code_view.get("items") or []
        except Exception:  # noqa: BLE001
            code_modules = []
    related: list[dict[str, Any]] = []
    try:
        search = await service_client.query_knowledge(
            project_id,
            str(props.get("module_name") or selected.get("title") or target),
            knowledge_types=["Constraint", "Decision", "Risk", "Glossary", "Requirement"],
            top_k=5,
            principal=principal,
        )
        related = [
            _format_node_item(item, "summary")
            for item in (search.get("fused") or [])
            if isinstance(item, dict)
        ]
    except Exception:  # noqa: BLE001
        related = []
    payload = {
        "project_id": project_id,
        "found": True,
        "module": {
            "node_id": str(selected.get("node_id") or selected.get("id") or ""),
            "module_name": str(props.get("module_name") or selected.get("title") or target),
            "responsibility": str(props.get("responsibility") or selected.get("content") or ""),
            "module_kind": str(props.get("module_kind") or "business"),
            "business_domain": props.get("business_domain"),
            "boundary": props.get("boundary"),
            "inputs": props.get("inputs") or [],
            "outputs": props.get("outputs") or [],
            "related_requirements": props.get("related_requirements") or [],
            "code_refs": refs,
            "freshness": selected.get("freshness") or "active",
            "confidence_score": selected.get("confidence_score"),
        },
        "code_modules": code_modules,
        "related_knowledge": related,
    }
    return enforce_budget(payload)


async def _search_impl(
    service_client: Any,
    principal: Any,
    project_id: str,
    *,
    query: str,
    preset: str = "all",
    node_types: str | list[str] | None = None,
    tags: str | list[str] | None = None,
    freshness: str | None = None,
    include_history: bool = False,
    min_score: float | None = None,
    top_k: int | None = DEFAULT_TOP_K,
    detail_level: str = "summary",
) -> tuple[dict[str, Any], dict[str, Any]]:
    preset_value = str(preset or "all").strip().lower()
    if preset_value not in _PRESETS:
        raise ValueError(f"preset 必须为 {list(_PRESETS)} 之一")
    level = normalize_detail_level(detail_level)
    k = clamp_top_k(top_k, default=DEFAULT_TOP_K, maximum=MAX_TOP_K)
    warnings: list[str] = []
    if top_k is not None:
        try:
            requested_k = int(top_k)
        except (TypeError, ValueError):
            requested_k = None
        if requested_k is not None and requested_k != k:
            warnings.append(
                f"top_k_clamped: requested={requested_k} applied={k} allowed=1..{MAX_TOP_K}"
            )
    requested = _canonical_types(node_types)
    allowed = _PRESET_TYPES.get(preset_value)
    types: list[str] | None
    if allowed is not None:
        if requested:
            invalid = sorted(set(requested) - set(allowed))
            if invalid:
                raise ValueError(f"node_types 超出 preset={preset_value} 范围: {invalid}")
            types = requested
        else:
            types = allowed
    else:
        types = requested

    effective_freshness = freshness
    if preset_value == "requirements" and effective_freshness is None and not include_history:
        effective_freshness = "active"

    result = await service_client.query_knowledge(
        project_id,
        query,
        knowledge_types=types,
        top_k=k,
        principal=principal,
        tags=_normalize_tags(tags),
        freshness=effective_freshness,
        min_score=min_score,
    )
    fused = result.get("fused") or []
    items = [_format_node_item(entry, level) for entry in fused if isinstance(entry, dict)]
    degraded = bool(result.get("degraded"))
    degraded_reason = str(result.get("degraded_reason") or "")
    if min_score is not None:
        exempt_low = 0
        for entry in items:
            if entry.get("score_kind") == "vector":
                continue
            try:
                entry_score = float(entry.get("score")) if entry.get("score") is not None else None
            except (TypeError, ValueError):
                entry_score = None
            if entry_score is not None and entry_score < float(min_score):
                exempt_low += 1
        if exempt_low:
            warnings.append(
                f"min_score_scope: 阈值按返回 score 比较（exact=1.0 豁免）；"
                f"{exempt_low} 条低于阈值的非向量/兼容命中仍返回"
            )
    payload: dict[str, Any] = {
        "project_id": project_id,
        "preset": preset_value,
        "query": query,
        "items": items,
        "total": len(items),
        "top_k": k,
        "candidates_total": result.get("candidates_total", len(items)),
        "degraded": degraded,
        "query_terms": result.get("query_terms") or [],
        "detail_level": level,
        "score_legend": {
            "score": "相关性/阈值口径：vector=余弦相似度，fulltext=保留的 RRF 分，exact=1.0",
            "rank_score": "排序口径：rerank=精排分，rrf=RRF 融合分，exact=1.0；items 按 rank_score 降序",
        },
    }
    if degraded_reason:
        payload["degraded_reason"] = degraded_reason
    if result.get("rerank_status"):
        payload["rerank_status"] = result.get("rerank_status")
    if result.get("truncated"):
        payload["truncated"] = True
    if effective_freshness:
        payload["freshness_filter"] = effective_freshness
    if warnings:
        payload["warnings"] = warnings
    payload = enforce_budget(payload)
    if payload.get("budget_truncated"):
        merged_warnings = list(payload.get("warnings") or [])
        merged_warnings.append(
            "response_budget_truncated: 响应超出预算已截断，请减小 top_k 或使用 summary 详情级别"
        )
        payload["warnings"] = merged_warnings
    detail = {
        "preset": preset_value,
        "search_timing_ms": result.get("timing_ms") or {},
        "candidates_total": payload.get("candidates_total"),
        "returned": len(payload.get("items") or []),
        "rerank_status": result.get("rerank_status"),
        "query_terms": (result.get("query_terms") or [])[:10],
        "degraded": degraded,
        "degraded_reason": degraded_reason,
    }
    outcome = "degraded" if degraded else "success"
    return payload, {
        "outcome": outcome,
        "degraded_reason": degraded_reason,
        "detail": detail,
        "returned_count": len(payload.get("items") or []),
    }


def _seed_identifiers(node: dict[str, Any]) -> list[str]:
    identifiers: list[str] = []
    for value in (
        node.get("node_id") or node.get("id"),
        node.get("requirement_key"),
        (node.get("properties") or {}).get("external_id"),
        (node.get("source") or {}).get("release_id"),
        (node.get("source") or {}).get("document_id"),
        (node.get("source") or {}).get("source_ref"),
    ):
        if value not in (None, ""):
            text = str(value).strip()
            if text and text not in identifiers:
                identifiers.append(text)
    return identifiers


def register_tools(
    mcp_server: Any,
    service_client: Any,
    audit_log: Any,
    key_manager: Any,
    *,
    db_session_factory: Any = None,
) -> None:
    """在 FastMCP 实例上注册所有 MCP 工具。"""

    # ── 项目认知 ─────────────────────────────────────────────
    @_register_tool(mcp_server, "get_project_info")
    async def get_project_info(
        project_id: str | None = None,
        detail_level: str = "summary",
    ) -> dict:
        """获取项目初始化上下文摘要（画像、知识统计、索引状态与仓库版本）。"""
        tool_name = "get_project_info"
        started = time.monotonic()
        args = {"project_id": project_id, "detail_level": detail_level}
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            level = normalize_detail_level(detail_level)
            warnings: list[str] = []
            snapshot = None
            if db_session_factory is not None:
                snapshot = await asyncio.to_thread(
                    mcp_project_data.read_project_snapshot, db_session_factory, effective
                )
            if snapshot is None:
                raise MCPIdentityError(
                    "PROJECT_NOT_FOUND",
                    "项目不存在或无法读取项目上下文",
                    status_code=404,
                )
            try:
                stats = await service_client.get_knowledge_stats(principal, effective)
            except Exception as exc:  # noqa: BLE001 - 知识统计失败降级
                stats = {}
                warnings.append(f"知识统计暂不可用: {type(exc).__name__}")
            profile = snapshot.get("profile_data") or {}
            tech_stack = profile.get("tech_stack") if isinstance(profile, dict) else {}
            if isinstance(tech_stack, list):
                tech_stack = {"items": tech_stack}
            architecture = ""
            if isinstance(profile, dict):
                architecture = str(
                    profile.get("architecture_style") or profile.get("architecture") or ""
                )
            modules_raw = profile.get("modules") if isinstance(profile, dict) else []
            modules = []
            if isinstance(modules_raw, list):
                module_limit = 30 if level != "summary" else 10
                for mod in modules_raw[:module_limit]:
                    if not isinstance(mod, dict):
                        continue
                    modules.append(
                        {
                            "name": mod.get("name") or mod.get("module_name"),
                            "path": mod.get("code_path") or mod.get("path"),
                            "description": str(mod.get("description") or "")[:160],
                        }
                    )
                if len(modules_raw) > module_limit:
                    warnings.append(f"模块列表已截断，仅展示前 {module_limit} 个")
            knowledge_summary = {
                "total": int(stats.get("total", 0) or 0),
                "approved": int(stats.get("approved", 0) or 0),
                "archived": int(stats.get("archived", 0) or 0),
                "by_type": stats.get("by_type") or {},
                "by_freshness": stats.get("by_freshness") or {},
            }
            scan_meta = (
                profile.get("scan_meta")
                if isinstance(profile, dict) and isinstance(profile.get("scan_meta"), dict)
                else {}
            )
            profile_version = (
                profile.get("version") if isinstance(profile, dict) else None
            )
            if profile_version is None and isinstance(profile, dict):
                profile_version = profile.get("schema_version")
            profile_updated_at = None
            if isinstance(profile, dict):
                profile_updated_at = profile.get("updated_at") or scan_meta.get("scanned_at")
            if not profile_updated_at:
                profile_updated_at = snapshot.get("updated_at")
            by_type_summary = knowledge_summary.get("by_type") or {}
            by_freshness_summary = knowledge_summary.get("by_freshness") or {}
            profile_status = (
                "present"
                if int(by_type_summary.get("ProjectProfile", 0) or 0) > 0
                or (isinstance(profile, dict) and bool(profile.get("name")))
                else "missing"
            )
            stale_k = int(by_freshness_summary.get("stale", 0) or 0)
            conflict_k = int(by_freshness_summary.get("conflicted", 0) or 0)
            attention_count = (
                (0 if profile_status == "present" else 1)
                + (1 if snapshot["index_status"] in {"stale", "failed"} else 0)
                + (1 if stale_k > 0 else 0)
                + (1 if conflict_k > 0 else 0)
            )
            dimensions_ready = sum(
                1
                for ready in (
                    profile_status == "present",
                    bool(profile.get("tech_stack") or profile.get("modules")),
                    int(by_type_summary.get("Glossary", 0) or 0) > 0,
                    int(by_type_summary.get("Requirement", 0) or 0) > 0,
                    int(by_type_summary.get("Constraint", 0) or 0) > 0,
                    stale_k == 0 and conflict_k == 0,
                    snapshot["index_status"] == "ready",
                )
                if ready
            )
            payload: dict[str, Any] = {
                "project_id": snapshot["project_id"],
                "name": snapshot["name"],
                "description": snapshot["description"] or str(profile.get("description") or ""),
                "tech_stack": tech_stack or {},
                "architecture": architecture,
                "modules": modules,
                "profile_version": profile_version,
                "profile_updated_at": profile_updated_at,
                "cognition": {
                    "profile_status": profile_status,
                    "index_status": snapshot["index_status"],
                    "dimensions_ready": int(dimensions_ready),
                    "attention_count": int(attention_count),
                },
                "index_status": snapshot["index_status"],
                "repository_revision": snapshot["repository_revision"],
                "repository_revision_at": snapshot["repository_revision_at"],
                "indexed_revision": snapshot["indexed_revision"],
                "indexed_at": snapshot["indexed_at"],
                "last_sync_at": snapshot["last_sync_at"],
                "pending_index_tasks": 1 if snapshot["index_status"] == "indexing" else 0,
                "stale_asset_count": snapshot["stale_asset_count"],
                "asset_counts": snapshot["asset_counts"],
                "knowledge_summary": knowledge_summary,
                "detail_level": level,
            }
            if snapshot["index_errors"]:
                payload["index_errors"] = snapshot["index_errors"][:5]
            if warnings:
                payload["warnings"] = warnings
            payload = enforce_budget(payload)
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                detail={
                    "index_status": payload.get("index_status"),
                    "repository_revision": payload.get("repository_revision"),
                    "indexed_revision": payload.get("indexed_revision"),
                },
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    @_register_tool(mcp_server, "get_project_cognition")
    async def get_project_cognition(
        project_id: str | None = None,
        level: str = "summary",
        dimension: str | None = None,
    ) -> dict:
        """读取项目认知摘要/维度视图（summary 紧凑；overview 含维度与关键条目）。"""
        tool_name = "get_project_cognition"
        started = time.monotonic()
        args = {"project_id": project_id, "level": level, "dimension": dimension}
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            level_value = str(level or "summary").strip().lower()
            if level_value not in {"summary", "overview"}:
                raise ValueError("level 必须为 summary 或 overview")
            valid_dimensions = {
                "identity",
                "domain",
                "architecture",
                "technology",
                "data_integration",
                "governance",
                "runtime_evolution",
            }
            if dimension is not None and str(dimension).strip() not in valid_dimensions:
                raise ValueError(f"dimension 非法: {dimension}")
            dim_filter = str(dimension).strip() if dimension is not None else None
            raw = await service_client.get_project_cognition(principal, effective)
            cognition: dict[str, Any] = raw if isinstance(raw, dict) else {}
            if not cognition:
                raise RuntimeError("项目认知读模型不可用")
            source_revisions = (
                dict(cognition.get("source_revisions") or {})
                if isinstance(cognition.get("source_revisions"), dict)
                else {}
            )
            all_dimensions = [
                d for d in (cognition.get("dimensions") or []) if isinstance(d, dict)
            ]
            dimensions = (
                [d for d in all_dimensions if d.get("key") == dim_filter]
                if dim_filter
                else all_dimensions
            )
            attention = [
                a for a in (cognition.get("attention") or []) if isinstance(a, dict)
            ]
            dimensions_ready_raw = cognition.get("dimensions_ready")
            dimensions_ready = (
                int(dimensions_ready_raw)
                if dimensions_ready_raw is not None
                else sum(1 for d in all_dimensions if d.get("status") == "ready")
            )
            attention_count_raw = cognition.get("attention_count")
            attention_count = (
                int(attention_count_raw)
                if attention_count_raw is not None
                else len(attention)
            )
            base = {
                "project_id": effective,
                "level": level_value,
                "dimension": dim_filter,
                "profile_status": cognition.get("profile_status") or "missing",
                "index_status": cognition.get("index_status") or "unknown",
                "source_revisions": source_revisions,
                "knowledge_total": int(cognition.get("knowledge_total") or 0),
                "pending_reviews": int(cognition.get("pending_reviews") or 0),
                "dimensions_ready": dimensions_ready,
                "attention_count": attention_count,
            }
            if level_value == "summary":
                payload: dict[str, Any] = {
                    **base,
                    "attention": attention[:3],
                    "attention_truncated": len(attention) > 3,
                }
            else:
                key_items = [
                    item
                    for item in (cognition.get("key_items") or [])
                    if isinstance(item, dict)
                ]
                payload = {
                    **base,
                    "dimensions": dimensions,
                    "attention": attention,
                    "key_items": key_items[:12],
                }
            payload = enforce_budget(payload)
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                detail={
                    "level": level_value,
                    "dimension": dim_filter,
                    "attention_count": len(attention),
                },
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    @_register_tool(mcp_server, "get_module_context")
    async def get_module_context(
        module: str,
        project_id: str | None = None,
        detail_level: str = "summary",
    ) -> dict:
        """获取业务模块职责/边界/关联需求与聚合代码位置。"""
        tool_name = "get_module_context"
        started = time.monotonic()
        args = {"module": module, "project_id": project_id, "detail_level": detail_level}
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            normalize_detail_level(detail_level)
            payload = await _build_module_context(
                service_client, principal, effective, module, db_session_factory
            )
            payload = enforce_budget(payload)
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                detail={"found": bool(payload.get("found"))},
                returned_count=len(payload.get("code_modules") or [])
                + len(payload.get("related_knowledge") or []),
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    @_register_tool(mcp_server, "get_task_context")
    async def get_task_context(
        task: str,
        project_id: str | None = None,
        files: list[str] | None = None,
        modules: list[str] | None = None,
        budget_tokens: int | None = None,
        detail_level: str = "standard",
    ) -> dict:
        """按任务组装项目认知上下文（模块/需求/约束/代码/证据），无匹配项列入 unknown。"""
        tool_name = "get_task_context"
        started = time.monotonic()
        args = {
            "task": task,
            "project_id": project_id,
            "files": files,
            "modules": modules,
            "budget_tokens": budget_tokens,
            "detail_level": detail_level,
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            task_text = str(task or "").strip()
            if not task_text:
                raise ValueError("task 不能为空")
            level = normalize_detail_level(detail_level)
            files_list = [str(f).strip() for f in (files or []) if str(f).strip()]
            module_names = [str(m).strip() for m in (modules or []) if str(m).strip()]
            max_chars = response_budget_chars()
            if budget_tokens is not None:
                try:
                    budget_value = int(budget_tokens)
                except (TypeError, ValueError) as exc:
                    raise ValueError("budget_tokens 必须为正整数") from exc
                if budget_value <= 0:
                    raise ValueError("budget_tokens 必须为正整数")
                max_chars = max(1000, min(max_chars, budget_value * 4))
            unknown: list[str] = []
            warnings: list[str] = []

            cognition_summary: dict[str, Any] = {}
            try:
                raw_cog = await service_client.get_project_cognition(principal, effective)
                if isinstance(raw_cog, dict):
                    cognition_summary = {
                        "profile_status": raw_cog.get("profile_status") or "missing",
                        "knowledge_total": int(raw_cog.get("knowledge_total") or 0),
                        "attention_count": int(raw_cog.get("attention_count") or 0),
                        "dimensions_ready": int(raw_cog.get("dimensions_ready") or 0),
                        "source_revisions": raw_cog.get("source_revisions") or {},
                        "attention": (raw_cog.get("attention") or [])[:3],
                    }
            except Exception as exc:  # noqa: BLE001 - 认知摘要失败降级不阻断任务上下文
                warnings.append(f"认知摘要暂不可用: {type(exc).__name__}")
            if not cognition_summary:
                try:
                    stats = await service_client.get_knowledge_stats(principal, effective)
                    knowledge_total = int(stats.get("approved", stats.get("total", 0)) or 0)
                except Exception:  # noqa: BLE001
                    knowledge_total = 0
                cognition_summary = {
                    "profile_status": "missing",
                    "knowledge_total": knowledge_total,
                    "attention_count": 0,
                    "dimensions_ready": 0,
                    "source_revisions": {},
                }

            if not module_names:
                module_search = await service_client.query_knowledge(
                    effective,
                    task_text,
                    knowledge_types=["ModuleProfile"],
                    top_k=5,
                    principal=principal,
                )
                for item in module_search.get("fused") or []:
                    if not isinstance(item, dict):
                        continue
                    props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
                    if props.get("module_kind") == "code_directory":
                        continue
                    name = str(props.get("module_name") or item.get("title") or "").strip()
                    if name and name not in module_names:
                        module_names.append(name)
                    if len(module_names) >= 3:
                        break
            module_contexts: list[dict[str, Any]] = []
            for name in module_names[:5]:
                ctx = await _build_module_context(
                    service_client, principal, effective, name, db_session_factory
                )
                if ctx.get("found"):
                    module_contexts.append(
                        {
                            "module": ctx.get("module"),
                            "code_modules": (ctx.get("code_modules") or [])[:10],
                        }
                    )
                else:
                    unknown.append(f"module:{name}")
            if not module_contexts:
                unknown.append("modules")

            requirements_raw = await service_client.query_knowledge(
                effective,
                task_text,
                knowledge_types=["Requirement"],
                top_k=5,
                principal=principal,
            )
            requirements = [
                _format_node_item(item, "summary")
                for item in (requirements_raw.get("fused") or [])
                if isinstance(item, dict)
            ]
            if not requirements:
                unknown.append("requirements")

            governance_raw = await service_client.query_knowledge(
                effective,
                task_text,
                knowledge_types=["Constraint", "Decision", "Risk"],
                top_k=5,
                principal=principal,
            )
            rules = [
                _format_node_item(item, "summary")
                for item in (governance_raw.get("fused") or [])
                if isinstance(item, dict)
            ]
            if not rules:
                unknown.append("constraints_decisions_risks")

            # 开发资产三类通道：设计意图 / 实现方案 / 踩坑，避免任务上下文只给需求+代码摘要。
            design_intent_raw = await service_client.query_knowledge(
                effective,
                task_text,
                knowledge_types=["DesignIntent"],
                top_k=3,
                principal=principal,
            )
            design_intents = [
                _format_node_item(item, "summary")
                for item in (design_intent_raw.get("fused") or [])
                if isinstance(item, dict)
            ]
            if not design_intents:
                unknown.append("design_intents")
            solution_raw = await service_client.query_knowledge(
                effective,
                task_text,
                knowledge_types=["Solution"],
                top_k=3,
                principal=principal,
            )
            solutions = [
                _format_node_item(item, "summary")
                for item in (solution_raw.get("fused") or [])
                if isinstance(item, dict)
            ]
            if not solutions:
                unknown.append("solutions")
            pitfall_raw = await service_client.query_knowledge(
                effective,
                task_text,
                knowledge_types=["Pitfall"],
                top_k=3,
                principal=principal,
            )
            pitfalls = [
                _format_node_item(item, "summary")
                for item in (pitfall_raw.get("fused") or [])
                if isinstance(item, dict)
            ]
            if not pitfalls:
                unknown.append("pitfalls")

            snippet_query = task_text
            if files_list:
                snippet_query = f"{task_text} {' '.join(files_list[:5])}"
            snippets_raw = await service_client.query_knowledge(
                effective,
                snippet_query,
                knowledge_types=["CodeSnippet"],
                top_k=5,
                principal=principal,
            )
            snippets_all = [
                _format_node_item(item, "summary")
                for item in (snippets_raw.get("fused") or [])
                if isinstance(item, dict)
            ]
            snippets = snippets_all
            if files_list:
                filtered = [
                    item
                    for item in snippets_all
                    if any(f in str(item.get("file_path") or "") for f in files_list)
                ]
                if filtered:
                    snippets = filtered
                elif snippets_all:
                    warnings.append(f"files_not_matched: {files_list[:5]}")
            if not snippets:
                unknown.append("code_snippets")
            code_modules: list[dict[str, Any]] = []
            if db_session_factory is not None:
                try:
                    code_query = task_text
                    extra_terms = [*files_list[:5], *module_names[:5]]
                    if extra_terms:
                        code_query = f"{code_query} {' '.join(extra_terms)}"
                    code_result = await asyncio.to_thread(
                        mcp_project_data.search_code_modules,
                        db_session_factory,
                        effective,
                        code_query,
                        limit=10,
                    )
                    code_modules = [
                        code_module_item(item, level)
                        for item in (code_result.get("items") or [])
                        if isinstance(item, dict)
                    ]
                    if code_result.get("truncated"):
                        warnings.append(
                            "code_module_candidates_truncated: 候选超过上限，已按相关度取前若干项"
                        )
                    if code_result.get("dependencies_truncated"):
                        warnings.append("code_module_dependencies_truncated")
                except Exception as exc:  # noqa: BLE001 - 代码检索失败降级不阻断任务上下文
                    warnings.append(f"code_module_search_failed: {type(exc).__name__}")
            if not code_modules:
                unknown.append("code_modules")
            if budget_tokens is not None and int(budget_tokens) * 4 > response_budget_chars():
                warnings.append(
                    f"budget_tokens_capped: requested_chars={int(budget_tokens) * 4} "
                    f"applied_cap={response_budget_chars()}"
                )

            evidence: list[dict[str, Any]] = []
            stale_titles: list[str] = []
            active_count = 0
            for collection in (
                requirements,
                rules,
                snippets,
                design_intents,
                solutions,
                pitfalls,
            ):
                for item in collection:
                    if item.get("freshness") == "stale":
                        stale_titles.append(str(item.get("title") or item.get("id") or ""))
                    elif item.get("freshness") == "active":
                        active_count += 1
                    for ev in item.get("evidence") or []:
                        if isinstance(ev, dict) and len(evidence) < 5:
                            evidence.append(
                                {
                                    "evidence_id": ev.get("evidence_id"),
                                    "kind": ev.get("kind"),
                                    "source_uri": ev.get("source_uri"),
                                    "excerpt": str(ev.get("excerpt") or "")[:160],
                                    "observed_at": ev.get("observed_at"),
                                }
                            )
            if stale_titles:
                warnings.append("stale_context_present")
            payload = {
                "project_id": effective,
                "task": task_text,
                "detail_level": level,
                "project_cognition": cognition_summary,
                "modules": module_contexts,
                "requirements": requirements,
                "rules": rules,
                "design_intents": design_intents,
                "solutions": solutions,
                "pitfalls": pitfalls,
                "code_snippets": snippets,
                "code_modules": code_modules,
                "evidence": evidence,
                "freshness": {
                    "active_count": active_count,
                    "stale_count": len(stale_titles),
                    "stale_titles": stale_titles[:5],
                },
                "unknown": unknown,
                "warnings": warnings,
            }
            shrink_keys = (
                "evidence",
                "pitfalls",
                "solutions",
                "design_intents",
                "code_snippets",
                "rules",
                "modules",
                "requirements",
                "code_modules",
            )
            payload = enforce_budget(
                payload,
                max_chars=max_chars,
                shrink_keys=shrink_keys,
            )
            if isinstance(payload, dict) and payload.get("budget_truncated"):
                merged_warnings = list(payload.get("warnings") or [])
                if "response_budget_truncated" not in " ".join(map(str, merged_warnings)):
                    merged_warnings.append(
                        "response_budget_truncated: 输出超出预算已截断；可减小 detail_level 或提高 budget_tokens"
                    )
                omitted = payload.get("budget_omitted_keys") or []
                if omitted:
                    marker = "budget_omitted_keys: " + ",".join(map(str, omitted))
                    if marker not in merged_warnings:
                        merged_warnings.append(marker)
                payload["warnings"] = merged_warnings
                # 追加警告本身也占预算：再次受限裁剪，保证最终响应不超硬预算。
                payload = enforce_budget(
                    payload,
                    max_chars=max_chars,
                    shrink_keys=shrink_keys,
                )
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                detail={"unknown_count": len(payload.get("unknown") or [])},
                returned_count=len(payload.get("modules") or [])
                + len(payload.get("requirements") or [])
                + len(payload.get("rules") or [])
                + len(payload.get("design_intents") or [])
                + len(payload.get("solutions") or [])
                + len(payload.get("pitfalls") or [])
                + len(payload.get("code_snippets") or [])
                + len(payload.get("code_modules") or []),
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    # ── 检索 ─────────────────────────────────────────────────
    @_register_tool(mcp_server, "search_knowledge")
    async def search_knowledge(
        query: str,
        project_id: str | None = None,
        preset: str = "all",
        node_types: list[str] | None = None,
        tags: list[str] | None = None,
        freshness: str | None = None,
        include_history: bool = False,
        min_score: float | None = None,
        top_k: int = DEFAULT_TOP_K,
        detail_level: str = "summary",
    ) -> dict:
        """统一检索项目知识/需求，支持 preset、紧凑输出与预算截断。"""
        tool_name = "search_knowledge"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "query": query,
            "preset": preset,
            "node_types": node_types,
            "tags": tags,
            "freshness": freshness,
            "include_history": include_history,
            "min_score": min_score,
            "top_k": top_k,
            "detail_level": detail_level,
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            payload, meta = await _search_impl(
                service_client,
                principal,
                effective,
                query=query,
                preset=preset,
                node_types=node_types,
                tags=tags,
                freshness=freshness,
                include_history=include_history,
                min_score=min_score,
                top_k=top_k,
                detail_level=detail_level,
            )
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                outcome=meta["outcome"],
                degraded_reason=meta["degraded_reason"],
                detail=meta["detail"],
                returned_count=meta["returned_count"],
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    @_register_tool(mcp_server, "list_knowledge")
    async def list_knowledge(
        project_id: str | None = None,
        node_type: str | None = None,
        tags: str | None = None,
        external_id: str | None = None,
        requirement_key: str | None = None,
        status: str = "approved",
        freshness: str | None = None,
        confidence_min: float | None = None,
        limit: int = 20,
        offset: int = 0,
        detail_level: str = "summary",
    ) -> dict:
        """精确分页枚举项目知识节点。"""
        tool_name = "list_knowledge"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "node_type": node_type,
            "tags": tags,
            "external_id": external_id,
            "requirement_key": requirement_key,
            "status": status,
            "freshness": freshness,
            "confidence_min": confidence_min,
            "limit": limit,
            "offset": offset,
            "detail_level": detail_level,
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            level = normalize_detail_level(detail_level)
            page_limit = clamp_limit(limit)
            page_offset = max(0, int(offset or 0))
            warnings: list[str] = []
            if limit is not None:
                try:
                    requested_limit = int(limit)
                except (TypeError, ValueError):
                    requested_limit = None
                if requested_limit is not None and requested_limit != page_limit:
                    warnings.append(
                        f"limit_clamped: requested={requested_limit} applied={page_limit} "
                        f"allowed=1..{MAX_LIST_LIMIT}"
                    )
            effective_status = (
                "" if str(status or "").strip().lower() == "all" else status
            )
            params: dict[str, Any] = {
                "project_id": effective,
                "status": effective_status,
                "limit": page_limit,
                "offset": page_offset,
            }
            if node_type:
                canonical = _canonical_types(node_type)
                if canonical:
                    params["node_type"] = canonical[0]
            if tags:
                normalized_tags = _normalize_tags(tags)
                if normalized_tags:
                    params["tags"] = normalized_tags
            if external_id:
                params["external_id"] = external_id
            if requirement_key:
                params["requirement_key"] = requirement_key
            if freshness:
                params["freshness"] = freshness
            if confidence_min is not None:
                params["confidence_min"] = confidence_min
            result = await service_client.list_knowledge(principal, effective, params=params)
            raw_items = result.get("items") or []
            items = [_format_node_item(item, level) for item in raw_items if isinstance(item, dict)]
            total = int(result.get("total", len(items)) or 0)
            payload: dict[str, Any] = {
                "project_id": effective,
                "items": items,
                "total": total,
                "limit": int(result.get("limit", page_limit) or page_limit),
                "offset": int(result.get("offset", page_offset) or page_offset),
                "has_more": bool(result.get("has_more", page_offset + len(items) < total)),
                "detail_level": level,
            }
            if warnings:
                payload["warnings"] = warnings
            payload = enforce_budget(payload)
            if payload.get("budget_truncated"):
                merged_warnings = list(payload.get("warnings") or [])
                merged_warnings.append(
                    "response_budget_truncated: 响应超出预算已截断，请减小 limit 或使用 next_offset 继续分页"
                )
                payload["warnings"] = merged_warnings
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                returned_count=len(payload.get("items") or []),
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    # 兼容检索别名 ─────────────────────────────────────────────
    @_register_tool(mcp_server, "search_requirements")
    async def search_requirements(
        query: str = "",
        project_id: str | None = None,
        limit: int = 10,
    ) -> dict:
        """兼容入口：搜索项目需求（内部等价 search_knowledge preset=requirements）。"""
        tool_name = "search_requirements"
        started = time.monotonic()
        args = {"project_id": project_id, "query": query, "limit": limit}
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            payload, meta = await _search_impl(
                service_client,
                principal,
                effective,
                query=query,
                preset="requirements",
                top_k=clamp_top_k(limit, default=5, maximum=MAX_TOP_K),
                detail_level="summary",
            )
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                outcome=meta["outcome"],
                degraded_reason=meta["degraded_reason"],
                detail=meta["detail"],
                returned_count=meta["returned_count"],
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    @_register_tool(mcp_server, "search_project_knowledge")
    async def search_project_knowledge(
        query: str = "",
        project_id: str | None = None,
        knowledge_types: list[str] | None = None,
        top_k: int = DEFAULT_TOP_K,
    ) -> dict:
        """兼容别名：等价 search_knowledge。"""
        tool_name = "search_project_knowledge"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "query": query,
            "knowledge_types": knowledge_types,
            "top_k": top_k,
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            payload, meta = await _search_impl(
                service_client,
                principal,
                effective,
                query=query,
                preset="all",
                node_types=knowledge_types,
                top_k=top_k,
                detail_level="summary",
            )
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                outcome=meta["outcome"],
                degraded_reason=meta["degraded_reason"],
                detail=meta["detail"],
                returned_count=meta["returned_count"],
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    @_register_tool(mcp_server, "get_project_knowledge")
    async def get_project_knowledge(
        project_id: str | None = None,
        knowledge_types: str | None = None,
        topics: str | None = None,
    ) -> dict:
        """兼容入口：按类型/主题获取项目知识（等价 search_knowledge preset=all）。"""
        tool_name = "get_project_knowledge"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "knowledge_types": knowledge_types,
            "topics": topics,
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            payload, meta = await _search_impl(
                service_client,
                principal,
                effective,
                query=topics or "project knowledge",
                preset="all",
                node_types=knowledge_types,
                top_k=MAX_TOP_K,
                detail_level="summary",
            )
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                outcome=meta["outcome"],
                degraded_reason=meta["degraded_reason"],
                detail=meta["detail"],
                returned_count=meta["returned_count"],
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    # ── 上下文 ───────────────────────────────────────────────
    async def _traverse_context(
        service_client: Any,
        principal: Any,
        project_id: str,
        *,
        node_id: str,
        depth: int,
        limit: int,
        edge_types: list[str] | None,
        node_types: list[str] | None,
        detail_level: str,
        center: dict[str, Any],
    ) -> dict[str, Any]:
        graph = await service_client.graph_traverse(
            principal,
            project_id=project_id,
            node_id=node_id,
            depth=depth,
            limit=limit,
            edge_types=edge_types,
            node_types=_canonical_types(node_types),
        )
        raw_items = graph.get("items") or []
        items = [
            _format_node_item(item, detail_level) for item in raw_items if isinstance(item, dict)
        ]
        groups: dict[str, int] = {}
        for item in items:
            key_type = str(item.get("node_type") or "Unknown")
            groups[key_type] = groups.get(key_type, 0) + 1
        payload: dict[str, Any] = {
            "project_id": project_id,
            "node_id": node_id,
            "center": _format_node_item(center, detail_level),
            "items": items,
            "groups": groups,
            "total": len(items),
            "depth": depth,
            "truncated": bool(graph.get("truncated")),
            "detail_level": detail_level,
        }
        if graph.get("truncated"):
            payload["omitted_count"] = max(0, int(graph.get("total", len(items))) - len(items))
        return enforce_budget(payload)

    @_register_tool(mcp_server, "get_knowledge_context")
    async def get_knowledge_context(
        project_id: str | None = None,
        node_id: str | None = None,
        query: str | None = None,
        seed_policy: str = "disambiguate",
        depth: int = 1,
        limit: int = DEFAULT_CONTEXT_LIMIT,
        edge_types: list[str] | None = None,
        node_types: list[str] | None = None,
        detail_level: str = "summary",
    ) -> dict:
        """获取知识节点及关联上下文；query 多候选时返回待消歧列表。"""
        tool_name = "get_knowledge_context"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "node_id": node_id,
            "query": query,
            "seed_policy": seed_policy,
            "depth": depth,
            "limit": limit,
            "edge_types": edge_types,
            "node_types": node_types,
            "detail_level": detail_level,
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            level = normalize_detail_level(detail_level)
            warnings: list[str] = []
            try:
                requested_depth = int(depth or 1)
            except (TypeError, ValueError):
                requested_depth = None
            depth_value = max(1, min(3, int(depth or 1)))
            if requested_depth is not None and requested_depth != depth_value:
                warnings.append(
                    f"depth_clamped: requested={requested_depth} applied={depth_value} allowed=1..3"
                )
            limit_value = clamp_limit(
                limit, default=DEFAULT_CONTEXT_LIMIT, maximum=MAX_CONTEXT_LIMIT
            )
            if limit is not None:
                try:
                    requested_limit = int(limit)
                except (TypeError, ValueError):
                    requested_limit = None
                if requested_limit is not None and requested_limit != limit_value:
                    warnings.append(
                        f"limit_clamped: requested={requested_limit} applied={limit_value} "
                        f"allowed=1..{MAX_CONTEXT_LIMIT}"
                    )
            if node_id and query and str(query).strip():
                warnings.append("query_ignored: node_id 已提供，query 不会参与种子选择")
            detail: dict[str, Any] = {"depth": depth_value}
            target_id = node_id
            if not target_id:
                if not query:
                    raise ValueError("node_id 与 query 至少提供一个")
                search_result = await service_client.query_knowledge(
                    effective,
                    query,
                    knowledge_types=None,
                    top_k=5,
                    principal=principal,
                )
                fused = [
                    item for item in (search_result.get("fused") or []) if isinstance(item, dict)
                ]
                candidates = [_format_node_item(item, "summary") for item in fused[:5]]
                if not candidates:
                    empty: dict[str, Any] = {
                        "project_id": effective,
                        "node_id": None,
                        "center": None,
                        "items": [],
                        "groups": {},
                        "total": 0,
                        "needs_disambiguation": False,
                        "detail_level": level,
                    }
                    if warnings:
                        empty["warnings"] = warnings
                    return _success(
                        audit_log,
                        tool_name,
                        args,
                        started,
                        result=empty,
                        key=key,
                        project_id=effective,
                        detail=detail,
                    )
                policy = str(seed_policy or "disambiguate").strip().lower()
                if policy not in {"disambiguate", "top"}:
                    raise ValueError("seed_policy 必须为 disambiguate 或 top")
                if policy != "top" and len(candidates) > 1:
                    ambiguous: dict[str, Any] = {
                        "project_id": effective,
                        "node_id": None,
                        "center": None,
                        "items": [],
                        "groups": {},
                        "total": 0,
                        "needs_disambiguation": True,
                        "candidates": candidates,
                        "detail_level": level,
                    }
                    if warnings:
                        ambiguous["warnings"] = warnings
                    ambiguous = enforce_budget(ambiguous)
                    detail["seed_selection"] = "needs_disambiguation"
                    detail["candidate_count"] = len(candidates)
                    return _success(
                        audit_log,
                        tool_name,
                        args,
                        started,
                        result=ambiguous,
                        key=key,
                        project_id=effective,
                        detail=detail,
                        returned_count=len(candidates),
                    )
                target_id = str(candidates[0].get("id") or "")
                detail["seed_selection"] = "unique_match" if len(candidates) == 1 else "top"
                if not target_id:
                    raise MCPIdentityError(
                        "NODE_NOT_FOUND", "未找到可用的种子节点", status_code=404
                    )

            center = await service_client.get_knowledge_node(principal, target_id)
            if str(center.get("project_id") or "") != effective:
                raise MCPIdentityError(
                    "MCP_PROJECT_FORBIDDEN",
                    "知识节点不属于当前 Key 绑定项目",
                    status_code=403,
                )
            payload = await _traverse_context(
                service_client,
                principal,
                effective,
                node_id=target_id,
                depth=depth_value,
                limit=limit_value,
                edge_types=edge_types,
                node_types=node_types,
                detail_level=level,
                center=center,
            )
            if warnings:
                payload["warnings"] = list(dict.fromkeys([*(payload.get("warnings") or []), *warnings]))
            detail["returned"] = len(payload.get("items") or [])
            detail["truncated"] = bool(payload.get("truncated"))
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                detail=detail,
                returned_count=len(payload.get("items") or []),
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    # ── 影响面分析 ────────────────────────────────────────────
    async def _resolve_impact_seed(
        service_client: Any,
        principal: Any,
        project_id: str,
        *,
        requirement_id: str | None,
        node_id: str | None,
        module: str | None,
        query: str | None,
    ) -> tuple[dict[str, Any], str]:
        def _safe_uuid(value: str | None) -> str | None:
            if not value:
                return None
            try:
                return str(UUID(str(value)))
            except (ValueError, TypeError):
                return None

        candidate_id = _safe_uuid(node_id) or _safe_uuid(requirement_id)
        if candidate_id:
            node = await service_client.get_knowledge_node(principal, candidate_id)
            return node, "id"
        if requirement_id:
            listed = await service_client.list_knowledge(
                principal,
                project_id,
                params={
                    "project_id": project_id,
                    "node_type": "Requirement",
                    "external_id": requirement_id,
                    "limit": 5,
                },
            )
            items = [i for i in (listed.get("items") or []) if isinstance(i, dict)]
            if not items:
                listed = await service_client.list_knowledge(
                    principal,
                    project_id,
                    params={
                        "project_id": project_id,
                        "node_type": "Requirement",
                        "requirement_key": requirement_id,
                        "limit": 5,
                    },
                )
                items = [i for i in (listed.get("items") or []) if isinstance(i, dict)]
            if not items:
                search = await service_client.query_knowledge(
                    project_id,
                    requirement_id,
                    knowledge_types=["Requirement"],
                    top_k=1,
                    principal=principal,
                )
                items = [i for i in (search.get("fused") or []) if isinstance(i, dict)]
            if not items:
                raise MCPIdentityError("NODE_NOT_FOUND", "未找到对应的需求节点", status_code=404)
            seed_id = str(items[0].get("node_id") or items[0].get("id") or "")
            return await service_client.get_knowledge_node(principal, seed_id), "requirement_lookup"
        if module:
            search = await service_client.query_knowledge(
                project_id,
                module,
                knowledge_types=["ModuleProfile"],
                top_k=1,
                principal=principal,
            )
            fused = [i for i in (search.get("fused") or []) if isinstance(i, dict)]
            if not fused:
                raise MCPIdentityError("NODE_NOT_FOUND", "未找到对应模块节点", status_code=404)
            return (
                await service_client.get_knowledge_node(
                    principal, str(fused[0].get("node_id") or "")
                ),
                "module_lookup",
            )
        if query:
            search = await service_client.query_knowledge(
                project_id, query, knowledge_types=None, top_k=1, principal=principal
            )
            fused = [i for i in (search.get("fused") or []) if isinstance(i, dict)]
            if not fused:
                raise MCPIdentityError("NODE_NOT_FOUND", "未找到匹配的起点节点", status_code=404)
            return (
                await service_client.get_knowledge_node(
                    principal, str(fused[0].get("node_id") or "")
                ),
                "query_top1",
            )
        raise ValueError("requirement_id / node_id / module / query 至少提供一个")

    @_register_tool(mcp_server, "analyze_impact_scope")
    async def analyze_impact_scope(
        project_id: str | None = None,
        requirement_id: str | None = None,
        node_id: str | None = None,
        module: str | None = None,
        query: str | None = None,
        depth: int = 1,
        limit: int = DEFAULT_IMPACT_LIMIT,
        detail_level: str = "summary",
    ) -> dict:
        """组合知识关系图、代码依赖图与需求-代码追踪关系分析影响范围。"""
        tool_name = "analyze_impact_scope"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "requirement_id": requirement_id,
            "node_id": node_id,
            "module": module,
            "query": query,
            "depth": depth,
            "limit": limit,
            "detail_level": detail_level,
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            level = normalize_detail_level(detail_level)
            warnings: list[str] = []
            try:
                requested_depth = int(depth or 1)
            except (TypeError, ValueError):
                requested_depth = None
            depth_value = max(1, min(3, int(depth or 1)))
            if requested_depth is not None and requested_depth != depth_value:
                warnings.append(
                    f"depth_clamped: requested={requested_depth} applied={depth_value} allowed=1..3"
                )
            limit_value = clamp_limit(limit, default=DEFAULT_IMPACT_LIMIT, maximum=MAX_IMPACT_LIMIT)
            if limit is not None:
                try:
                    requested_limit = int(limit)
                except (TypeError, ValueError):
                    requested_limit = None
                if requested_limit is not None and requested_limit != limit_value:
                    warnings.append(
                        f"limit_clamped: requested={requested_limit} applied={limit_value} "
                        f"allowed=1..{MAX_IMPACT_LIMIT}"
                    )
            seed, seed_source = await _resolve_impact_seed(
                service_client,
                principal,
                effective,
                requirement_id=requirement_id,
                node_id=node_id,
                module=module,
                query=query,
            )
            if str(seed.get("project_id") or "") != effective:
                raise MCPIdentityError(
                    "MCP_PROJECT_FORBIDDEN",
                    "种子节点不属于当前 Key 绑定项目",
                    status_code=403,
                )
            seed_id = str(seed.get("node_id") or seed.get("id") or "")
            graph = await service_client.graph_traverse(
                principal,
                project_id=effective,
                node_id=seed_id,
                depth=depth_value,
                limit=limit_value,
            )
            graph_items = [i for i in (graph.get("items") or []) if isinstance(i, dict)]
            direct_requirements: list[dict[str, Any]] = []
            indirect_requirements: list[dict[str, Any]] = []
            related_knowledge: list[dict[str, Any]] = []
            historical_issues: list[dict[str, Any]] = []
            file_paths: list[str] = []
            seen_ids = {seed_id}
            for item in graph_items:
                item_id = str(item.get("node_id") or item.get("id") or "")
                if not item_id or item_id in seen_ids:
                    continue
                seen_ids.add(item_id)
                node_type = str(item.get("node_type") or item.get("type") or "")
                item_depth = item.get("depth")
                projected = _format_node_item(item, level)
                projected["classification"] = "derived"
                projected["source"] = "knowledge_graph"
                projected["evidence"] = {
                    "edge_types": list(
                        dict.fromkeys(
                            str(edge)
                            for edge in (item.get("edge_types") or [])
                            if str(edge)
                        )
                    ),
                    "depth": item_depth,
                }
                if node_type == "Requirement":
                    # 仅 1 跳（depth<=1）属于直接关联需求；depth>=2 是间接需求，
                    # 之前全部塞进 direct_requirements 导致语义错位与结果噪声。
                    try:
                        depth_num = int(item_depth)
                    except (TypeError, ValueError):
                        depth_num = 1
                    if depth_num <= 1:
                        direct_requirements.append(projected)
                    else:
                        indirect_requirements.append(projected)
                elif node_type in {"Pitfall", "Incident", "Risk"}:
                    historical_issues.append(projected)
                else:
                    related_knowledge.append(projected)
                if node_type == "CodeSnippet":
                    props_raw = item.get("properties")
                    props: dict[str, Any] = props_raw if isinstance(props_raw, dict) else {}
                    file_path = str(props.get("file_path") or props.get("path") or "").strip()
                    if file_path:
                        file_paths.append(file_path)

            identifiers = _seed_identifiers(seed)
            code_impact: dict[str, Any] = {"direct": [], "indirect": [], "warnings": []}
            if db_session_factory is not None:
                code_impact = await asyncio.to_thread(
                    mcp_project_data.read_code_impact,
                    db_session_factory,
                    effective,
                    file_paths=file_paths,
                    requirement_identifiers=identifiers,
                    depth=depth_value,
                    limit=limit_value,
                )
                warnings.extend(code_impact.get("warnings") or [])
            else:
                warnings.append("代码依赖/需求代码关联数据源不可用，仅返回知识关系图结果")

            uncertain: list[dict[str, Any]] = []
            if seed.get("title"):
                try:
                    related_search = await service_client.query_knowledge(
                        effective,
                        str(seed.get("title"))[:200],
                        knowledge_types=None,
                        top_k=5,
                        principal=principal,
                    )
                    for item in related_search.get("fused") or []:
                        if not isinstance(item, dict):
                            continue
                        item_id = str(item.get("node_id") or item.get("id") or "")
                        if not item_id or item_id in seen_ids:
                            continue
                        seen_ids.add(item_id)
                        projected = _format_node_item(item, "summary")
                        projected["classification"] = "potential"
                        projected["source"] = "semantic_search"
                        uncertain.append(projected)
                except Exception as exc:  # noqa: BLE001 - 辅助候选失败不阻断
                    warnings.append(f"语义候选检索失败: {type(exc).__name__}")

            direct_code = code_impact.get("direct") or []
            indirect_code = code_impact.get("indirect") or []
            for entry in direct_code:
                entry["classification"] = "confirmed"
            for entry in indirect_code:
                entry["classification"] = "derived"
            truncated = bool(graph.get("truncated")) or bool(code_impact.get("truncated"))
            payload: dict[str, Any] = {
                "project_id": effective,
                "seed": _format_node_item(seed, level),
                "seed_source": seed_source,
                "direct_requirements": direct_requirements,
                "indirect_requirements": indirect_requirements,
                "related_knowledge": related_knowledge,
                "direct_code": direct_code,
                "indirect_code": indirect_code,
                "historical_issues": historical_issues,
                "uncertain_candidates": uncertain,
                "summary": {
                    "direct_requirements": len(direct_requirements),
                    "indirect_requirements": len(indirect_requirements),
                    "related_knowledge": len(related_knowledge),
                    "direct_code": len(direct_code),
                    "indirect_code": len(indirect_code),
                    "historical_issues": len(historical_issues),
                    "uncertain_candidates": len(uncertain),
                },
                "partial": bool(warnings or truncated),
                "truncated": truncated,
                "detail_level": level,
            }
            if warnings:
                payload["warnings"] = list(dict.fromkeys(warnings))[:10]
            payload = enforce_budget(payload)
            if isinstance(payload, dict) and payload.get("budget_truncated"):
                merged_warnings = list(payload.get("warnings") or [])
                if "response_budget_truncated" not in " ".join(map(str, merged_warnings)):
                    merged_warnings.append(
                        "response_budget_truncated: 输出超出预算已截断；可减小 detail_level 或 limit"
                    )
                payload["warnings"] = merged_warnings[:10]
            detail = {
                "seed_id": seed_id,
                "seed_source": seed_source,
                "direct_code": len(direct_code),
                "indirect_code": len(indirect_code),
                "knowledge_items": len(related_knowledge)
                + len(direct_requirements)
                + len(indirect_requirements),
                "partial": payload.get("partial"),
            }
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                detail=detail,
                returned_count=sum(
                    len(payload.get(k) or [])
                    for k in (
                        "direct_requirements",
                        "indirect_requirements",
                        "related_knowledge",
                        "direct_code",
                        "indirect_code",
                        "historical_issues",
                        "uncertain_candidates",
                    )
                ),
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    # ── 写入与更新 ────────────────────────────────────────────
    @_register_tool(mcp_server, "propose_knowledge")
    async def propose_knowledge(
        operation_id: str,
        entity_type: str | None = None,
        title: str | None = None,
        content: str | None = None,
        properties: dict | None = None,
        tags: list[str] | None = None,
        items: list[dict] | None = None,
        project_id: str | None = None,
        git_commit: str | None = None,
        file_path: str | None = None,
        line_range: str | None = None,
        branch: str | None = None,
        requirement_id: str | None = None,
    ) -> dict:
        """提交单个/批量开发资产或知识候选（operation_id 幂等，默认进入待审）。"""
        tool_name = "propose_knowledge"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "operation_id": operation_id,
            "entity_type": entity_type,
            "title": title,
            "items": len(items or []),
            "file_path": file_path,
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            if not operation_id or not str(operation_id).strip():
                raise ValueError("operation_id 必填")
            source_extra: dict[str, Any] = {}
            for name, value in (
                ("git_commit", git_commit),
                ("file_path", file_path),
                ("line_range", line_range),
                ("branch", branch),
                ("requirement_id", requirement_id),
            ):
                if value not in (None, ""):
                    source_extra[name] = str(value)
            raw_items: list[dict] = []
            if items:
                for idx, raw in enumerate(items):
                    if not isinstance(raw, dict):
                        raise ValueError(f"items[{idx}] 必须为对象")
                    raw_items.append(raw)
            else:
                if not entity_type or not title or content is None:
                    raise ValueError("单条提交需提供 entity_type/title/content，或提供 items")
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
                source: dict[str, Any] = {
                    "origin": "mcp",
                    "agent_key_id": key.key_id,
                    "request_id": get_current_request_id() or None,
                }
                source.update(source_extra)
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
                            "source": source,
                        },
                    }
                )
            batch_type = "submit_dev_artifacts" if key.role == "dev" else "submit_knowledge"
            result = await service_client.submit_knowledge(
                principal,
                project_id=effective,
                operation_id=operation_id,
                items=knowledge_items,
                batch_type=batch_type,
            )
            created = result.get("created") or []
            payload: dict[str, Any] = {
                "project_id": effective,
                "operation_id": operation_id,
                "batch_id": result.get("batch_id"),
                "status": result.get("status"),
                "decision": result.get("decision"),
                "item_count": len(knowledge_items),
                "created_count": len(created),
                "created": created[:20],
            }
            hint = compact_conflict_hint(result.get("conflict_hint"))
            if hint:
                payload["conflict_hint"] = hint
            payload = enforce_budget(payload)
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                detail={
                    "batch_id": payload.get("batch_id"),
                    "status": payload.get("status"),
                    "decision": payload.get("decision"),
                    "batch_type": batch_type,
                    "conflict": bool(hint and hint.get("has_conflict")),
                    "created_count": len(created),
                },
                returned_count=len(created),
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    @_register_tool(mcp_server, "update_knowledge")
    async def update_knowledge(
        node_id: str,
        operation_id: str,
        expected_version: int | None = None,
        title: str | None = None,
        content: str | None = None,
        properties_patch: dict | None = None,
        tags_add: list[str] | None = None,
        tags_remove: list[str] | None = None,
        project_id: str | None = None,
    ) -> dict:
        """提交已有节点更新候选（版本检查 + 审批，不直接修改正式节点）。"""
        tool_name = "update_knowledge"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "node_id": node_id,
            "operation_id": operation_id,
            "expected_version": expected_version,
            "properties_patch": properties_patch,
            "tags_add": tags_add,
            "tags_remove": tags_remove,
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            if not operation_id or not str(operation_id).strip():
                raise ValueError("operation_id 必填")
            if not node_id:
                raise ValueError("node_id 必填")
            if expected_version is None:
                raise ValueError("expected_version 必填，用于版本冲突检查")
            if not any(
                value is not None
                for value in (title, content, properties_patch, tags_add, tags_remove)
            ):
                raise ValueError(
                    "至少提供一个变更字段：title/content/properties_patch/tags_add/tags_remove"
                )
            node = await service_client.get_knowledge_node(principal, node_id)
            if str(node.get("project_id") or "") != effective:
                raise MCPIdentityError(
                    "MCP_PROJECT_FORBIDDEN",
                    "知识节点不属于当前 Key 绑定项目",
                    status_code=403,
                )
            if str(node.get("status") or "approved").lower() != "approved" or node.get(
                "is_deleted"
            ):
                raise MCPIdentityError(
                    "NODE_NOT_EDITABLE",
                    "已归档/删除/非 approved 节点不允许提交更新",
                    status_code=409,
                )
            current_version = node.get("version")
            if current_version is not None and int(current_version) != int(expected_version):
                raise MCPIdentityError(
                    "VERSION_CONFLICT",
                    f"节点版本冲突：期望 {expected_version}，当前 {current_version}，请重新读取后重试",
                    status_code=409,
                )
            if properties_patch is not None and not isinstance(properties_patch, dict):
                raise ValueError("properties_patch 必须为对象")
            payload_update: dict[str, Any] = {
                "node_id": str(node.get("node_id") or node_id),
                "base_version": int(expected_version),
            }
            if title is not None:
                payload_update["title"] = title
            if content is not None:
                payload_update["content"] = content
            if properties_patch is not None:
                payload_update["properties_patch"] = properties_patch
            if tags_add:
                payload_update["tags_add"] = list(tags_add)
            if tags_remove:
                payload_update["tags_remove"] = list(tags_remove)
            entity_type = str(node.get("type") or node.get("node_type") or "")
            if not entity_type:
                raise MCPIdentityError("INVALID_NODE_TYPE", "节点缺少类型信息", status_code=400)
            item = {
                "item_type": "node",
                "action": "update",
                "entity_type": entity_type,
                "payload": payload_update,
            }
            batch_type = "submit_dev_artifacts" if key.role == "dev" else "submit_knowledge"
            result = await service_client.submit_knowledge(
                principal,
                project_id=effective,
                operation_id=operation_id,
                items=[item],
                batch_type=batch_type,
            )
            payload: dict[str, Any] = {
                "project_id": effective,
                "node_id": payload_update["node_id"],
                "operation_id": operation_id,
                "base_version": int(expected_version),
                "batch_id": result.get("batch_id"),
                "status": result.get("status"),
                "decision": result.get("decision"),
            }
            hint = compact_conflict_hint(result.get("conflict_hint"))
            if hint:
                payload["conflict_hint"] = hint
            payload = enforce_budget(payload)
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                detail={
                    "batch_id": payload.get("batch_id"),
                    "status": payload.get("status"),
                    "node_id": payload["node_id"],
                    "base_version": int(expected_version),
                },
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    # ── 提交与审批查询 ────────────────────────────────────────
    @_register_tool(mcp_server, "get_knowledge_batch")
    async def get_knowledge_batch(
        batch_id: str,
        project_id: str | None = None,
        detail_level: str = "summary",
    ) -> dict:
        """查询知识审批批次状态/详情（仅限 Key 绑定项目）。"""
        tool_name = "get_knowledge_batch"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "batch_id": batch_id,
            "detail_level": detail_level,
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            level = normalize_detail_level(detail_level)
            batch = await service_client.get_knowledge_batch(principal, batch_id)
            if str(batch.get("project_id")) != effective:
                raise MCPIdentityError(
                    "MCP_PROJECT_FORBIDDEN",
                    "审批批次不属于当前 Key 绑定项目",
                    status_code=403,
                )
            payload = compact_batch(batch, level)
            payload = enforce_budget(payload)
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                detail={"batch_id": batch_id, "status": payload.get("status")},
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    @_register_tool(mcp_server, "get_submission")
    async def get_submission(
        submission_id: str,
        project_id: str | None = None,
        detail_level: str = "summary",
    ) -> dict:
        """查询批量知识提交（submission_id 分组）下的审批批次摘要。"""
        tool_name = "get_submission"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "submission_id": submission_id,
            "detail_level": detail_level,
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            level = normalize_detail_level(detail_level)
            result = await service_client.list_submission_batches(principal, submission_id)
            batches = [
                compact_batch(b, level)
                for b in (result.get("batches") or [])
                if isinstance(b, dict) and str(b.get("project_id")) == effective
            ]
            payload: dict[str, Any] = {
                "submission_id": submission_id,
                "project_id": effective,
                "batches": batches,
                "total": len(batches),
                "detail_level": level,
            }
            payload = enforce_budget(payload)
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                returned_count=len(batches),
                detail={"submission_id": submission_id, "batch_count": len(batches)},
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    @_register_tool(mcp_server, "verify_knowledge_node")
    async def verify_knowledge_node(
        node_id: str,
        note: str | None = None,
        project_id: str | None = None,
    ) -> dict:
        """人工验证知识节点（提升置信度/刷新 last_verified_at；仅限绑定项目）。"""
        tool_name = "verify_knowledge_node"
        started = time.monotonic()
        args = {"project_id": project_id, "node_id": node_id, "note": note}
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            node = await service_client.verify_knowledge_node(principal, node_id, note=note)
            if str(node.get("project_id")) != effective:
                raise MCPIdentityError(
                    "MCP_PROJECT_FORBIDDEN",
                    "知识节点不属于当前 Key 绑定项目",
                    status_code=403,
                )
            payload: dict[str, Any] = {
                "node_id": node.get("node_id"),
                "project_id": node.get("project_id"),
                "freshness": node.get("freshness"),
                "confidence_score": node.get("confidence_score"),
                "version": node.get("version"),
                "quality": node.get("quality") or {},
            }
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                detail={"node_id": node_id, "confidence_score": node.get("confidence_score")},
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    @_register_tool(mcp_server, "review_knowledge_batch")
    async def review_knowledge_batch(
        batch_id: str,
        action: str,
        review_comment: str | None = None,
        project_id: str | None = None,
    ) -> dict:
        """审批知识候选批次（approve/reject；仅 admin 角色 + admin scope 可用）。"""
        tool_name = "review_knowledge_batch"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "batch_id": batch_id,
            "action": action,
            "review_comment": review_comment,
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            if action not in {"approve", "reject"}:
                raise ValueError("action 必须为 approve 或 reject")
            if action == "reject" and not (review_comment or "").strip():
                raise ValueError("reject 必须提供 review_comment")
            batch = await service_client.review_knowledge_batch(
                principal,
                batch_id,
                action=action,
                review_comment=review_comment,
            )
            if str(batch.get("project_id")) != effective:
                raise MCPIdentityError(
                    "MCP_PROJECT_FORBIDDEN",
                    "审批批次不属于当前 Key 绑定项目",
                    status_code=403,
                )
            payload: dict[str, Any] = {
                "batch_id": batch.get("batch_id"),
                "project_id": batch.get("project_id"),
                "status": batch.get("status"),
                "decision": batch.get("decision"),
                "created": (batch.get("created") or [])[:20],
            }
            hint = compact_conflict_hint(batch.get("conflict_hint"))
            if hint:
                payload["conflict_hint"] = hint
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                detail={"batch_id": batch_id, "action": action, "status": payload.get("status")},
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    # ── 分析运行时 ────────────────────────────────────────────
    @_register_tool(mcp_server, "list_sessions")
    async def list_sessions(
        project_id: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> dict:
        """列出当前 Key 绑定项目的分析 Session 摘要。"""
        tool_name = "list_sessions"
        started = time.monotonic()
        args = {"project_id": project_id, "status": status, "limit": limit}
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            limit_value = clamp_limit(limit, default=20, maximum=100)
            result = await service_client.get_sessions(effective, status=status, limit=limit_value)
            sessions = result.get("sessions", [])
            items = []
            for session in sessions[:limit_value]:
                if not isinstance(session, dict):
                    continue
                report = session.get("report_data")
                items.append(
                    {
                        "session_id": session.get("session_id"),
                        "project_id": session.get("project_id"),
                        "status": session.get("status"),
                        "created_at": session.get("created_at"),
                        "started_at": session.get("started_at"),
                        "finished_at": session.get("finished_at"),
                        "total_reasoning_steps": session.get("total_reasoning_steps", 0),
                        "total_tool_calls": session.get("total_tool_calls", 0),
                        "requirement_text": str(session.get("requirement_text") or "")[:200],
                        "has_report": bool(report),
                    }
                )
            payload: dict[str, Any] = {
                "project_id": effective,
                "items": items,
                "total": len(items),
                "limit": limit_value,
                "truncated": len(sessions) > len(items),
            }
            payload = enforce_budget(payload)
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                returned_count=len(items),
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    @_register_tool(mcp_server, "get_session_detail")
    async def get_session_detail(
        session_id: str,
        detail_level: str = "summary",
    ) -> dict:
        """获取分析 Session 详情/状态摘要（校验 Session 归属当前 Key 绑定项目）。"""
        tool_name = "get_session_detail"
        started = time.monotonic()
        args = {"session_id": session_id, "detail_level": detail_level}
        key = None
        effective = ""
        try:
            key, effective, _principal = _access(tool_name, None)
            level = normalize_detail_level(detail_level)
            result = await service_client.get_session_detail(session_id)
            if str(result.get("project_id")) != effective:
                raise MCPIdentityError(
                    "MCP_PROJECT_FORBIDDEN",
                    "Session 不属于当前 Key 绑定项目",
                    status_code=403,
                )
            report = result.get("report_data")
            payload: dict[str, Any] = {
                "session_id": result.get("session_id", session_id),
                "project_id": result.get("project_id"),
                "status": result.get("status"),
                "created_at": result.get("created_at"),
                "started_at": result.get("started_at"),
                "finished_at": result.get("finished_at"),
                "total_reasoning_steps": result.get("total_reasoning_steps", 0),
                "total_tool_calls": result.get("total_tool_calls", 0),
                "last_checkpoint_version": result.get("last_checkpoint_version", 0),
                "requirement_text": str(result.get("requirement_text") or "")[:1000],
                "has_report": bool(report),
                "error_message": result.get("error_message"),
                "detail_level": level,
            }
            if level in {"standard", "full"}:
                if isinstance(report, dict):
                    payload["report_summary"] = {
                        "keys": sorted(report.keys())[:20],
                    }
                payload["config"] = result.get("config") or {}
            if level == "full":
                if isinstance(report, dict):
                    payload["report_data"] = report
                payload["raw"] = result
            payload = enforce_budget(payload)
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=effective,
                detail={"session_id": session_id, "status": payload.get("status")},
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    async def _assert_session_owned(service_client: Any, key: Any, session_id: str) -> None:
        detail = await service_client.get_session_detail(session_id)
        if str(detail.get("project_id")) != str(key.project_id):
            raise MCPIdentityError(
                "MCP_PROJECT_FORBIDDEN",
                "Session 不属于当前 Key 绑定项目",
                status_code=403,
            )

    @_register_tool(mcp_server, "get_evidence")
    async def get_evidence(
        session_id: str,
        evidence_type: str | None = None,
        limit: int = 20,
        offset: int = 0,
        detail_level: str = "summary",
    ) -> dict:
        """分页获取分析 Session 证据列表（校验项目归属）。"""
        tool_name = "get_evidence"
        started = time.monotonic()
        args = {
            "session_id": session_id,
            "evidence_type": evidence_type,
            "limit": limit,
            "offset": offset,
            "detail_level": detail_level,
        }
        key = None
        effective = ""
        try:
            key, effective, _principal = _access(tool_name, None)
            level = normalize_detail_level(detail_level)
            page_limit = clamp_limit(limit, default=20, maximum=100)
            page_offset = max(0, int(offset or 0))
            await _assert_session_owned(service_client, key, session_id)
            result = await service_client.get_evidence(
                session_id,
                evidence_type=evidence_type,
                limit=page_limit,
                offset=page_offset,
            )
            page_items = [i for i in (result.get("items") or []) if isinstance(i, dict)]
            items = []
            for item in page_items:
                evidence = {
                    "id": item.get("id"),
                    "type": item.get("type") or item.get("evidence_type"),
                    "status": item.get("status"),
                    "confidence": item.get("confidence") or item.get("confidence_score"),
                    "source": item.get("source_uri") or item.get("source"),
                }
                if level == "summary":
                    evidence["summary"] = str(item.get("content") or "")[:240]
                else:
                    evidence["content"] = str(item.get("content") or "")
                    if level == "full":
                        evidence.update({k: v for k, v in item.items() if k not in evidence})
                items.append(evidence)
            payload: dict[str, Any] = {
                "session_id": session_id,
                "items": items,
                "total": int(result.get("total", page_offset + len(page_items)) or 0),
                "limit": page_limit,
                "offset": page_offset,
                "has_more": len(page_items) >= page_limit,
                "detail_level": level,
            }
            payload = enforce_budget(payload)
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=key.project_id,
                returned_count=len(items),
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    @_register_tool(mcp_server, "read_report")
    async def read_report(
        session_id: str,
        detail_level: str = "summary",
    ) -> dict:
        """读取指定 Session 的最新分析报告（默认摘要/元信息，full 返回正文）。"""
        tool_name = "read_report"
        started = time.monotonic()
        args = {"session_id": session_id, "detail_level": detail_level}
        key = None
        effective = ""
        try:
            key, effective, _principal = _access(tool_name, None)
            level = normalize_detail_level(detail_level)
            await _assert_session_owned(service_client, key, session_id)
            result = await service_client.get_latest_report(session_id)
            payload: dict[str, Any] = {
                "session_id": session_id,
                "task_id": result.get("task_id"),
                "output_uri": result.get("output_uri"),
                "format": result.get("format"),
                "size_bytes": result.get("size_bytes"),
                "generated_at": result.get("generated_at"),
                "has_report": bool(result.get("output_uri") or result.get("task_id")),
                "detail_level": level,
            }
            if (
                level == "full"
                and result.get("task_id")
                and hasattr(service_client, "get_report_content")
            ):
                content_result = await service_client.get_report_content(str(result["task_id"]))
                payload["content"] = str(content_result.get("content") or "")
            elif level == "standard" and result.get("content"):
                payload["content_preview"] = str(result.get("content") or "")[:1200]
            payload = enforce_budget(payload)
            return _success(
                audit_log,
                tool_name,
                args,
                started,
                result=payload,
                key=key,
                project_id=key.project_id,
                detail={"session_id": session_id, "has_report": payload["has_report"]},
            )
        except Exception as exc:  # noqa: BLE001
            return _failure(
                audit_log,
                tool_name,
                args,
                started,
                exc,
                key=key or get_current_access_key(),
                project_id=effective or (key.project_id if key else ""),
            )

    # ── 轻量 Dev Guide Resource（客户端支持时）────────────────
    if hasattr(mcp_server, "resource"):
        try:

            @mcp_server.resource("reqradar://dev-guide")
            def dev_guide() -> str:
                """ReqRadar MCP Dev 使用指南。"""
                return _DEV_GUIDE
        except Exception as exc:  # noqa: BLE001 - 资源能力随 FastMCP 版本差异可选
            logger.warning("注册 MCP dev-guide resource 失败: %s", exc)
