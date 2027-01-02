"""MCP 工具定义 — 统一身份/scope/项目归属校验 + knowledge-service 内部 API。

工具契约与权限元数据统一由 `mcp_registry.TOOL_SPECS` 定义；
输出遵循 `mcp_format` 的 detail_level、响应预算与统一错误结构；
每次调用记录 Trace/Audit 与 Metrics。
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
import time
from typing import Any
from uuid import UUID

from reqradar.knowledge_svc.application.cognition import CODE_REFS_MAX_ITEMS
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
    budget_with_sections,
    clamp_limit,
    clamp_top_k,
    code_module_item,
    compact_batch,
    compact_conflict_hint,
    count_items,
    enforce_budget,
    error_payload,
    is_protected_string_key,
    json_size,
    normalize_detail_level,
    project_knowledge_item,
    response_budget_chars,
    source_summary,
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

1. 先调用 get_project_info 了解项目画像、知识统计和索引状态（与 get_project_cognition 同口径）。
2. 用 search_knowledge 检索需求/知识：preset=requirements|dev_assets|project_context|all。
   默认返回 summary 紧凑摘要；需要全文时使用 detail_level=full（注意 candidates_truncated/content_truncated 语义）。
3. 用 get_knowledge_context 查看中心节点、知识图邻居与需求-代码关联（CodeModule 条目）。
4. 用 analyze_impact_scope 获取影响范围：支持 requirement/node/module/query 起点，也支持
   files/changed_files 代码变更输入；低置信度/legacy 代码关联单列在 low_confidence_code。
5. 用 get_task_context 按任务组装上下文（默认并行检索并保留核心需求；fast_mode 仅查需求+代码）。
6. 用 propose_knowledge 提交开发资产候选（operation_id 幂等，支持 source 结构化证据链）；
   用 update_knowledge 提交已有节点更新候选（必须提供 expected_version）。
7. 写入/更新返回 submission_id/batch_id；用 get_submission（支持 submission_id/batch_id/operation_id）
   或 get_knowledge_batch(detail_level=full) 查看 payload、diff 与创建结果。
8. 用 list_sessions / get_session_detail / get_evidence / read_report 查询分析结果。
9. MCP Key 仅能访问绑定项目；PM/Admin 的审批、画像重建、向量重建和 Key 管理请使用 Web 页面。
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


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _item_source(item: dict[str, Any]) -> dict[str, Any]:
    source = _as_dict(item.get("source"))
    return source if source else _as_dict(item.get("node_source"))


def _clip_readable(text: Any, limit: int) -> str:
    """按可读边界截断文本，避免从单词中间截断；保留完整句子/词组。"""
    value = str(text or "").strip()
    if limit <= 0 or len(value) <= limit:
        return value
    window = value[:limit]
    for sep in ("\n", "。", "；", ";", ".", "，", ",", " "):
        idx = window.rfind(sep)
        if idx >= max(1, int(limit * 0.6)):
            return window[:idx].rstrip() + "…"
    return window.rstrip() + "…"


def _looks_like_uuid(value: Any) -> bool:
    try:
        from uuid import UUID as _UUID

        _UUID(str(value))
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def _readable_source_uri(ev: dict[str, Any], *, fallback: str = "") -> str:
    """证据展示优先给可读文件路径/来源，不把内部 UUID 直接暴露给 Agent。"""
    for key in ("file_path", "source_path", "source_uri", "section_path", "url"):
        value = str(ev.get(key) or "").strip()
        if value and not _looks_like_uuid(value):
            return value
    return fallback or ""


def _merge_item_source(
    shared_source: dict[str, Any], item_source: dict[str, Any] | None
) -> dict[str, Any]:
    """合并共享 source 与单项 source；doc_ref/code_ref 做嵌套合并并补齐身份字段。"""
    merged: dict[str, Any] = dict(shared_source)
    if isinstance(item_source, dict):
        for key, value in item_source.items():
            if (
                key in {"doc_ref", "code_ref"}
                and isinstance(value, dict)
                and isinstance(merged.get(key), dict)
            ):
                nested = dict(merged[key])
                nested.update(value)
                merged[key] = nested
            else:
                merged[key] = value
    doc_ref = merged.get("doc_ref")
    if isinstance(doc_ref, dict):
        shared_doc_ref = shared_source.get("doc_ref")
        shared_doc_map = shared_doc_ref if isinstance(shared_doc_ref, dict) else {}
        inherited: dict[str, Any] = {}
        for key in ("document_id", "source_id"):
            if doc_ref.get(key):
                continue
            value = shared_source.get(key) or shared_doc_map.get(key)
            if value:
                inherited[key] = value
        if inherited:
            merged["doc_ref"] = {**inherited, **doc_ref}
    return merged


def _compact_evidence(
    item: dict[str, Any], *, max_items: int = 5
) -> list[dict[str, Any]]:
    source = _item_source(item)
    raw = _as_list(source.get("evidence"))
    out: list[dict[str, Any]] = []
    for ev in raw[:3]:
        if isinstance(ev, dict):
            out.append(
                {
                    "evidence_id": ev.get("evidence_id"),
                    "kind": ev.get("kind"),
                    "source_uri": _readable_source_uri(
                        ev, fallback=str(source.get("file_path") or source.get("source_ref") or "")
                    )
                    or ev.get("source_uri"),
                    "excerpt": _clip_readable(ev.get("excerpt") or source.get("evidence") or "", 160),
                    "observed_at": ev.get("observed_at"),
                    "session_id": ev.get("session_id"),
                    "content_hash": ev.get("content_hash"),
                    "raw_context_id": ev.get("raw_context_id"),
                }
            )
    if isinstance(source.get("evidence"), str) and source.get("evidence").strip():
        out.append(
            {
                "kind": "note",
                "source_uri": str(source.get("file_path") or source.get("source_ref") or ""),
                "excerpt": _clip_readable(source.get("evidence"), 160),
            }
        )
    doc_refs: list[dict[str, Any]] = []
    doc_ref = source.get("doc_ref")
    if isinstance(doc_ref, dict):
        doc_refs.append(doc_ref)
    doc_refs.extend(r for r in _as_list(source.get("doc_refs")) if isinstance(r, dict))
    for ref in doc_refs[:3]:
        out.append(
            {
                "kind": "document",
                "source_uri": ref.get("section_path")
                or ref.get("source_uri")
                or ref.get("source_id")
                or ref.get("document_id")
                or ref.get("raw_context_id"),
                "raw_context_id": ref.get("raw_context_id"),
                "content_hash": ref.get("content_hash"),
                "document_id": ref.get("document_id"),
                "source_id": ref.get("source_id"),
            }
        )
    return out[:max_items]


def _compact_code_refs(
    item: dict[str, Any], *, max_refs: int = 10
) -> list[dict[str, Any]]:
    source = _item_source(item)
    refs: list[Any] = []
    code_ref = source.get("code_ref")
    if isinstance(code_ref, dict):
        refs.append(code_ref)
    refs.extend(_as_list(source.get("code_refs")))
    out: list[dict[str, Any]] = []
    for ref in refs[:max_refs]:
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
    if isinstance(item.get("source"), str) and item.get("source"):
        projected["retrieval_source"] = item["source"]
    if item.get("edge_types") is not None:
        projected["edge_types"] = list(
            dict.fromkeys(str(edge) for edge in (item.get("edge_types") or []) if str(edge))
        )
    if item.get("depth") is not None:
        projected["depth"] = item.get("depth")
    is_summary = detail_level == "summary"
    evidence = _compact_evidence(item, max_items=1 if is_summary else 5)
    if evidence:
        projected["evidence"] = evidence
    code_refs = _compact_code_refs(item, max_refs=2 if is_summary else 10)
    if code_refs:
        projected["code_refs"] = code_refs
    return projected


async def _fallback_code_modules(
    project_id: str,
    target: str,
    db_session_factory: Any,
) -> list[dict[str, Any]]:
    """ModuleProfile 缺失/未命中时的低成本 SQL 词法代码模块兜底。"""
    if db_session_factory is None:
        return []
    try:
        result = await asyncio.to_thread(
            mcp_project_data.search_code_modules,
            db_session_factory,
            project_id,
            target,
            limit=5,
            include_dependencies=False,
        )
        return [
            code_module_item(item, "summary")
            for item in (result.get("items") or [])
            if isinstance(item, dict)
        ]
    except Exception:  # noqa: BLE001
        return []


async def _build_module_context(
    service_client: Any,
    principal: Any,
    project_id: str,
    module_name: str,
    db_session_factory: Any = None,
) -> dict[str, Any]:
    """定位业务 ModuleProfile 并组装职责/关联/代码聚合/相关知识（预算内）。

    ModuleProfile 列表查询已足够定位业务模块，不再无条件走语义检索：
    无任何业务模块时直接返回 readiness 与代码目录兜底（毫秒级失败）。
    """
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
    available_modules = [
        str((item.get("properties") or {}).get("module_name") or item.get("title") or "").strip()
        for item in candidates
        if str((item.get("properties") or {}).get("module_name") or item.get("title") or "").strip()
    ]
    if not candidates:
        fallback = await _fallback_code_modules(project_id, target, db_session_factory)
        return {
            "project_id": project_id,
            "found": False,
            "module": None,
            "code_modules": [],
            "fallback_code_modules": fallback,
            "related_knowledge": [],
            "available_modules": [],
            "readiness": {
                "module_profiles": 0,
                "ready": False,
                "hint": (
                    "项目尚无业务 ModuleProfile 知识节点；可通过知识候选/画像重建补充，"
                    "或使用 get_task_context / analyze_impact_scope 按需求与代码模块检索。"
                ),
            },
            "warnings": [f"module_not_found:{target}", "module_profiles_unavailable"],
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
        fallback = await _fallback_code_modules(project_id, target, db_session_factory)
        return {
            "project_id": project_id,
            "found": False,
            "module": None,
            "code_modules": [],
            "fallback_code_modules": fallback,
            "related_knowledge": [],
            "available_modules": available_modules[:20],
            "readiness": {"module_profiles": len(candidates), "ready": True},
            "warnings": [f"module_not_found:{target}"],
        }
    props = _as_dict(selected.get("properties"))
    source = _item_source(selected)
    refs: list[dict[str, Any]] = []
    refs.extend(r for r in _as_list(source.get("code_refs")) if isinstance(r, dict))
    code_ref = source.get("code_ref")
    if isinstance(code_ref, dict):
        refs.append(code_ref)
    prefixes = [str(ref.get("file_path")) for ref in refs if ref.get("file_path")]
    if not prefixes:
        prefixes = [str(p) for p in _as_list(props.get("paths")) if p]
    if not refs and prefixes:
        refs = [{"file_path": prefix, "symbol_kind": "path"} for prefix in prefixes]

    async def _load_code_modules() -> tuple[list[dict[str, Any]], int, bool]:
        if not prefixes or db_session_factory is None:
            return [], 0, False
        try:
            code_view = await asyncio.to_thread(
                mcp_project_data.read_code_modules_by_prefixes,
                db_session_factory,
                project_id,
                prefixes,
                limit=50,
            )
            return (
                code_view.get("items") or [],
                int(code_view.get("total") or len(code_view.get("items") or [])),
                bool(code_view.get("truncated")),
            )
        except Exception:  # noqa: BLE001
            return [], 0, False

    async def _load_related() -> list[dict[str, Any]]:
        try:
            try:
                search = await service_client.query_knowledge(
                    project_id,
                    str(props.get("module_name") or selected.get("title") or target),
                    knowledge_types=["Constraint", "Decision", "Risk", "Glossary", "Requirement"],
                    top_k=5,
                    principal=principal,
                    skip_rerank=True,
                )
            except TypeError:
                search = await service_client.query_knowledge(
                    project_id,
                    str(props.get("module_name") or selected.get("title") or target),
                    knowledge_types=["Constraint", "Decision", "Risk", "Glossary", "Requirement"],
                    top_k=5,
                    principal=principal,
                )
            return [
                _format_node_item(item, "summary")
                for item in (search.get("fused") or [])
                if isinstance(item, dict)
            ]
        except Exception:  # noqa: BLE001
            return []

    (code_modules, code_total, code_truncated), related = await asyncio.gather(
        _load_code_modules(), _load_related()
    )
    payload: dict[str, Any] = {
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
        "code_modules_total": code_total,
        "code_modules_truncated": code_truncated,
        "related_knowledge": related,
        "readiness": {"module_profiles": len(candidates), "ready": True},
    }
    return payload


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
    db_session_factory: Any = None,
    expand_links: bool = True,
    link_limit: int = 5,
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

    include_full_content = level in {"standard", "full"}
    try:
        result = await service_client.query_knowledge(
            project_id,
            query,
            knowledge_types=types,
            top_k=k,
            principal=principal,
            tags=_normalize_tags(tags),
            freshness=effective_freshness,
            min_score=min_score,
            include_full_content=include_full_content,
        )
    except TypeError:
        # 兼容未声明 include_full_content 的旧客户端/测试替身。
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
            raw_score = entry.get("score")
            try:
                entry_score = float(raw_score) if raw_score is not None else None
            except (TypeError, ValueError):
                entry_score = None
            if entry_score is not None and entry_score < float(min_score):
                exempt_low += 1
        if exempt_low:
            warnings.append(
                f"min_score_scope: 阈值按返回 score 比较（exact=1.0 豁免）；"
                f"{exempt_low} 条低于阈值的非向量/兼容命中仍返回"
            )
    candidates_truncated = bool(result.get("truncated")) or bool(
        isinstance(result.get("candidates_total"), int)
        and result.get("candidates_total", 0) > len(items)
    )
    content_truncated = any(bool(item.get("content_truncated")) for item in items)
    payload: dict[str, Any] = {
        "project_id": project_id,
        "preset": preset_value,
        "query": query,
        "items": items,
        "total": len(items),
        "top_k": k,
        "candidates_total": result.get("candidates_total", len(items)),
        "candidates_truncated": candidates_truncated,
        "content_truncated": content_truncated,
        "degraded": degraded,
        "query_terms": result.get("query_terms") or [],
        "detail_level": level,
        "score_legend": {
            "score": "相关性/阈值口径：vector=余弦相似度，fulltext=保留的 RRF 分，exact=1.0",
            "rank_score": "排序口径：rerank=精排分，rrf=RRF 融合分，exact=1.0；items 按 rank_score 降序",
        },
    }
    if result.get("timing_ms"):
        payload["retrieval_timing_ms"] = dict(result.get("timing_ms") or {})
    if degraded_reason:
        payload["degraded_reason"] = degraded_reason
    if result.get("rerank_status"):
        payload["rerank_status"] = result.get("rerank_status")
    if effective_freshness:
        payload["freshness_filter"] = effective_freshness
    if warnings:
        payload["warnings"] = warnings
    if expand_links and db_session_factory is not None and items:
        try:
            payload["relations"] = await _expand_relation_context(
                service_client,
                principal,
                project_id,
                [item for item in fused if isinstance(item, dict)],
                db_session_factory,
                limit=link_limit,
            )
        except Exception:  # noqa: BLE001 - 关系展开失败不影响检索
            payload["relations"] = {
                "confirmed": [],
                "candidates": [],
                "stale": [],
                "truncated": False,
                "limit": max(1, min(int(link_limit), 20)),
            }
    payload = enforce_budget(payload)
    if payload.get("budget_truncated"):
        merged_warnings = list(payload.get("warnings") or [])
        merged_warnings.append(
            "response_budget_truncated: 响应超出预算已截断，请减小 top_k 或使用 summary 详情级别"
        )
        payload["warnings"] = merged_warnings
        payload["truncated"] = True
    elif content_truncated:
        payload["truncated"] = True
    detail = {
        "preset": preset_value,
        "search_timing_ms": result.get("timing_ms") or {},
        "candidates_total": payload.get("candidates_total"),
        "returned": len(payload.get("items") or []),
        "rerank_status": result.get("rerank_status"),
        "query_terms": (result.get("query_terms") or [])[:10],
        "degraded": degraded,
        "degraded_reason": degraded_reason,
        "content_truncated": bool(payload.get("content_truncated")),
        "budget_truncated": bool(payload.get("budget_truncated")),
    }
    outcome = "degraded" if degraded else "success"
    return payload, {
        "outcome": outcome,
        "degraded_reason": degraded_reason,
        "detail": detail,
        "returned_count": len(payload.get("items") or []),
    }


def _requirement_identity_base(value: Any) -> str:
    text = str(value or "").strip()
    if ":v" in text:
        head, _, tail = text.rpartition(":v")
        if head and tail.isdigit():
            return head
    return text


def _looks_like_code_path(value: str) -> bool:
    """过滤自然语言/查询词，避免把非路径输入当成 changed_files 精确匹配。"""
    text = str(value or "").strip()
    if not text or len(text) > 500:
        return False
    if any(ch.isspace() for ch in text) or "://" in text:
        return False
    if "/" in text or "\\" in text:
        return True
    head, dot, ext = text.rpartition(".")
    return bool(dot and head and ext.isalnum() and 1 <= len(ext) <= 8)


def _seed_identifiers(node: dict[str, Any]) -> list[str]:
    identifiers: list[str] = []
    props = _as_dict(node.get("properties"))
    source = _item_source(node)
    for value in (
        node.get("node_id") or node.get("id"),
        node.get("requirement_key"),
        props.get("external_id"),
        source.get("release_id"),
        source.get("document_id"),
        source.get("source_ref"),
    ):
        if value not in (None, ""):
            text = str(value).strip()
            if text and text not in identifiers:
                identifiers.append(text)
    return identifiers


def _slim_context_code_link(item: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in (
        "id",
        "node_type",
        "title",
        "code_module_id",
        "module_type",
        "qualified_name",
        "short_name",
        "file_path",
        "line_start",
        "line_end",
        "requirement_key",
        "requirement_node_id",
        "relation",
        "link_type",
        "confidence",
        "classification",
        "source_kind",
        "legacy",
        "source",
    ):
        value = item.get(key)
        if value not in (None, "", False, []):
            out[key] = value
    evidence = str(item.get("evidence") or "")
    if evidence:
        out["evidence"] = _clip_readable(evidence, 100)
    return out


def _compact_code_link(link: dict[str, Any]) -> dict[str, Any]:
    evidence = str(link.get("evidence") or "")
    return {
        "code_module_id": link.get("code_module_id"),
        "qualified_name": link.get("qualified_name"),
        "file_path": link.get("file_path"),
        "line_start": link.get("line_start"),
        "link_type": link.get("link_type"),
        "confidence": link.get("confidence"),
        "classification": link.get("classification"),
        "source_kind": link.get("source_kind"),
        "legacy": bool(link.get("legacy")),
        "evidence": evidence[:120],
    }


def _slim_code_impact_item(entry: dict[str, Any]) -> dict[str, Any]:
    """summary 级影响代码条目压缩：保留定位/关联/证据，去掉冗余详情与长字段。"""
    keep_keys = (
        "code_module_id",
        "module_type",
        "qualified_name",
        "short_name",
        "file_path",
        "line_start",
        "line_end",
        "relation",
        "source",
        "classification",
        "confidence",
        "link_type",
        "legacy",
        "requirement_node_id",
        "requirement_key",
        "direction",
        "depth",
        "changed_file_match",
    )
    out: dict[str, Any] = {}
    for key in keep_keys:
        value = entry.get(key)
        if value not in (None, "", False, []):
            out[key] = value
    raw_evidence = entry.get("evidence")
    if isinstance(raw_evidence, list):
        slim_evidence: list[dict[str, Any]] = []
        for ev in raw_evidence[:2]:
            if not isinstance(ev, dict):
                continue
            compact = {
                key: ev.get(key)
                for key in (
                    "evidence_id",
                    "kind",
                    "source_uri",
                    "content_hash",
                    "raw_context_id",
                )
                if ev.get(key) not in (None, "")
            }
            if ev.get("excerpt"):
                compact["excerpt"] = str(ev.get("excerpt"))[:120]
            if compact:
                slim_evidence.append(compact)
        out["evidence"] = slim_evidence
    elif raw_evidence:
        out["evidence"] = str(raw_evidence)[:120]
    path = entry.get("path")
    if isinstance(path, list) and path:
        out["path"] = [str(part)[:120] for part in path[:4]]
        if len(path) > 4:
            out["path_truncated"] = True
    return out


def _slim_requirement_impact_item(entry: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in (
        "id",
        "node_id",
        "node_type",
        "title",
        "requirement_key",
        "classification",
        "confidence",
        "link_type",
        "legacy",
        "source",
        "code_module_id",
        "module_impact",
    ):
        value = entry.get(key)
        if value not in (None, "", False, []):
            out[key] = value
    raw_evidence = entry.get("evidence")
    if isinstance(raw_evidence, list):
        slim_evidence: list[dict[str, Any]] = []
        for ev in raw_evidence[:2]:
            if not isinstance(ev, dict):
                continue
            compact = {
                key: ev.get(key)
                for key in (
                    "evidence_id",
                    "kind",
                    "source_uri",
                    "content_hash",
                    "raw_context_id",
                )
                if ev.get(key) not in (None, "")
            }
            if ev.get("excerpt"):
                compact["excerpt"] = str(ev.get("excerpt"))[:120]
            if compact:
                slim_evidence.append(compact)
        out["evidence"] = slim_evidence
    elif raw_evidence:
        out["evidence"] = str(raw_evidence)[:120]
    return out


async def _load_requirement_code_context(
    db_session_factory: Any,
    project_id: str,
    identifiers: list[str],
    *,
    limit: int = 20,
    include_legacy: bool = False,
) -> dict[str, Any]:
    empty = {"items": [], "total": 0, "truncated": False, "legacy_total": 0}
    if db_session_factory is None or not identifiers:
        return empty
    try:
        result = await asyncio.to_thread(
            mcp_project_data.read_requirement_code_context,
            db_session_factory,
            project_id,
            identifiers,
            limit=limit,
            include_legacy=include_legacy,
        )
        return result if isinstance(result, dict) else empty
    except Exception:  # noqa: BLE001 - 代码关联数据不可用不阻断知识上下文
        return empty


async def _load_requirement_code_links(
    db_session_factory: Any,
    project_id: str,
    identifiers: list[str],
    *,
    limit: int = 5,
    include_legacy: bool = False,
) -> list[dict[str, Any]]:
    result = await _load_requirement_code_context(
        db_session_factory,
        project_id,
        identifiers,
        limit=limit,
        include_legacy=include_legacy,
    )
    return [
        item for item in (result.get("items") or []) if isinstance(item, dict)
    ][:limit]


def _item_code_ref(item: dict[str, Any]) -> dict[str, Any] | None:
    source = _item_source(item)
    ref = source.get("code_ref")
    return ref if isinstance(ref, dict) else None


async def _binding_state(
    db_session_factory: Any, project_id: str, ref: dict[str, Any] | None
) -> dict[str, Any] | None:
    if db_session_factory is None or not isinstance(ref, dict):
        return None
    try:
        states = await asyncio.to_thread(
            mcp_project_data.read_code_binding_states, db_session_factory, project_id, [ref]
        )
        return states[0] if states and isinstance(states[0], dict) else None
    except Exception:  # noqa: BLE001
        return None


async def _recent_commits_for_modules(
    db_session_factory: Any,
    project_id: str,
    module_ids: list[str],
    file_paths: list[str] | None = None,
    *,
    limit: int = 3,
) -> list[dict[str, Any]]:
    if db_session_factory is None or (not module_ids and not file_paths):
        return []
    try:
        result = await asyncio.to_thread(
            mcp_project_data.read_module_recent_commits,
            db_session_factory,
            project_id,
            module_ids=module_ids,
            file_paths=file_paths or [],
            limit=limit,
        )
        return [item for item in (result.get("items") or []) if isinstance(item, dict)]
    except Exception:  # noqa: BLE001
        return []


async def _fetch_graph_neighbors(
    service_client: Any,
    principal: Any,
    project_id: str,
    node_id: str,
    *,
    limit: int,
) -> dict[str, Any]:
    """兼容真实客户端（get_knowledge_context）与测试替身（graph_neighbors）。"""
    fn = getattr(service_client, "graph_neighbors", None)
    if fn is None:
        fn = getattr(service_client, "get_knowledge_context", None)
    if fn is None:
        return {}
    try:
        result = await fn(
            principal,
            project_id=project_id,
            node_id=node_id,
            depth=1,
            limit=limit,
        )
        return result if isinstance(result, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _compact_binding(state: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(state, dict):
        return None
    return {
        "status": state.get("status"),
        "stale": bool(state.get("stale")),
        "reason": state.get("reason") or "",
    }


def _compact_module(module: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(module, dict):
        return None
    keys = (
        "code_module_id",
        "qualified_name",
        "short_name",
        "file_path",
        "line_start",
        "line_end",
    )
    return {key: module.get(key) for key in keys if module.get(key) not in (None, "")}


def _commits_with_status(
    commits: list[dict[str, Any]], requirement: dict[str, Any] | None
) -> list[dict[str, Any]]:
    requirement_keys: set[str] = set()
    if requirement:
        props = _as_dict(requirement.get("properties"))
        for value in (requirement.get("requirement_key"), props.get("external_id")):
            if value not in (None, ""):
                requirement_keys.add(str(value))
    out: list[dict[str, Any]] = []
    for commit in commits:
        matched_keys = sorted(requirement_keys & set(commit.get("requirement_keys") or []))
        matched = bool(matched_keys)
        out.append(
            {
                "commit_hash": commit.get("commit_hash"),
                "committed_at": commit.get("committed_at"),
                "author": commit.get("author"),
                "summary": str(commit.get("summary") or "")[:160],
                "requirement_keys": list(commit.get("requirement_keys") or [])[:5],
                "status": "confirmed" if matched else "candidate",
                "requirement_evidence": (
                    f"Requirement-Key 显式匹配: {matched_keys}"
                    if matched
                    else "由代码模块变更间接推导"
                ),
            }
        )
    return out


async def _expand_relation_context(
    service_client: Any,
    principal: Any,
    project_id: str,
    items: list[dict[str, Any]],
    db_session_factory: Any,
    *,
    limit: int = 5,
) -> dict[str, Any]:
    """需求/资产/代码模块/提交双向展开（只读、限条数、失败降级）。"""
    result: dict[str, Any] = {
        "confirmed": [],
        "candidates": [],
        "stale": [],
        "truncated": False,
        "limit": max(1, min(int(limit), 20)),
    }
    if db_session_factory is None or not items:
        return result
    effective_limit = result["limit"]
    for seed in items[:3]:
        if not isinstance(seed, dict):
            continue
        seed_id = str(seed.get("node_id") or seed.get("id") or "")
        seed_type = str(seed.get("node_type") or seed.get("type") or "")
        if not seed_id or seed_type not in {"Requirement", "CodeSnippet"}:
            continue
        if seed_type == "Requirement":
            links = await _load_requirement_code_links(
                db_session_factory,
                project_id,
                _seed_identifiers(seed),
                limit=effective_limit,
            )
            for link in links:
                if not isinstance(link, dict):
                    continue
                classification = str(link.get("classification") or "candidate")
                status = "confirmed" if classification == "confirmed" else "candidate"
                entry = {
                    "seed_id": seed_id,
                    "relation_kind": "requirement_code_module",
                    "status": status,
                    "requirement_node_id": seed_id,
                    "requirement_key": link.get("requirement_key") or seed.get("requirement_key"),
                    "code_module": {
                        "code_module_id": link.get("code_module_id"),
                        "qualified_name": link.get("qualified_name"),
                        "short_name": link.get("short_name"),
                        "file_path": link.get("file_path"),
                        "line_start": link.get("line_start"),
                        "line_end": link.get("line_end"),
                    },
                    "confidence": link.get("confidence"),
                    "source_kind": link.get("source_kind"),
                    "evidence": str(link.get("evidence") or "")[:200],
                }
                module_id = str(link.get("code_module_id") or "")
                commits = await _recent_commits_for_modules(
                    db_session_factory,
                    project_id,
                    [module_id] if module_id else [],
                    [str(link.get("file_path") or "")] if link.get("file_path") else [],
                    limit=3,
                )
                entry["commits"] = _commits_with_status(commits, seed)
                bucket = result["confirmed"] if status == "confirmed" else result["candidates"]
                if len(bucket) < effective_limit:
                    bucket.append(entry)
                else:
                    result["truncated"] = True
            neighbors = await _fetch_graph_neighbors(
                service_client, principal, project_id, seed_id, limit=effective_limit
            )
            for neighbor in neighbors.get("items") or [] if isinstance(neighbors, dict) else []:
                if not isinstance(neighbor, dict):
                    continue
                if str(neighbor.get("node_type") or neighbor.get("type") or "") != "CodeSnippet":
                    continue
                ref = _item_code_ref(neighbor)
                state = await _binding_state(db_session_factory, project_id, ref)
                modules = (state or {}).get("code_module") or {}
                module_id = str(modules.get("code_module_id") or "")
                commits = await _recent_commits_for_modules(
                    db_session_factory,
                    project_id,
                    [module_id] if module_id else [],
                    [str((ref or {}).get("file_path") or "")] if ref else [],
                    limit=3,
                )
                asset_node_id = neighbor.get("node_id") or neighbor.get("id")
                asset_entry: dict[str, Any] = {
                    "seed_id": seed_id,
                    "relation_kind": "requirement_asset",
                    "status": "confirmed",
                    "requirement_node_id": seed_id,
                    "requirement_key": seed.get("requirement_key"),
                    "relation_types": neighbor.get("edge_types") or [],
                    "asset": {
                        "node_id": asset_node_id,
                        "title": neighbor.get("title"),
                        "node_type": "CodeSnippet",
                        "code_ref": ref,
                    },
                    "code_module": _compact_module(modules) if state else None,
                    "code_binding": _compact_binding(state),
                    "stale": bool((state or {}).get("stale")),
                    "commits": _commits_with_status(commits, seed),
                }
                if state and state.get("stale"):
                    result["stale"].append(
                        {
                            "asset_node_id": asset_node_id,
                            "reason": state.get("reason"),
                            "code_ref": ref,
                        }
                    )
                if len(result["confirmed"]) < effective_limit:
                    result["confirmed"].append(asset_entry)
                else:
                    result["truncated"] = True
        else:
            ref = _item_code_ref(seed)
            state = await _binding_state(db_session_factory, project_id, ref)
            modules = (state or {}).get("code_module") or {}
            module_id = str(modules.get("code_module_id") or "")
            commits = await _recent_commits_for_modules(
                db_session_factory,
                project_id,
                [module_id] if module_id else [],
                [str((ref or {}).get("file_path") or "")] if ref else [],
                limit=3,
            )
            neighbors = await _fetch_graph_neighbors(
                service_client, principal, project_id, seed_id, limit=effective_limit
            )
            requirements: list[dict[str, Any]] = []
            for neighbor in neighbors.get("items") or [] if isinstance(neighbors, dict) else []:
                if not isinstance(neighbor, dict):
                    continue
                if str(neighbor.get("node_type") or neighbor.get("type") or "") != "Requirement":
                    continue
                requirements.append(
                    {
                        "node_id": neighbor.get("node_id") or neighbor.get("id"),
                        "title": neighbor.get("title"),
                        "requirement_key": neighbor.get("requirement_key"),
                        "relation_types": neighbor.get("edge_types") or [],
                    }
                )
            if state and state.get("stale"):
                result["stale"].append(
                    {
                        "asset_node_id": seed_id,
                        "reason": state.get("reason"),
                        "code_ref": ref,
                    }
                )
            entry = {
                "seed_id": seed_id,
                "relation_kind": "asset_context",
                "status": "confirmed",
                "asset": {
                    "node_id": seed_id,
                    "title": seed.get("title"),
                    "node_type": "CodeSnippet",
                    "code_ref": ref,
                },
                "code_module": _compact_module(modules) if state else None,
                "code_binding": _compact_binding(state),
                "stale": bool((state or {}).get("stale")),
                "requirements": requirements[:effective_limit],
                "commits": _commits_with_status(commits, None),
            }
            if len(result["confirmed"]) < effective_limit:
                result["confirmed"].append(entry)
            else:
                result["truncated"] = True
    return result


async def _expand_code_module_relations(
    service_client: Any,
    principal: Any,
    project_id: str,
    code_modules: list[dict[str, Any]],
    db_session_factory: Any,
    *,
    limit: int = 5,
) -> dict[str, Any]:
    """代码模块→绑定资产→相关需求→提交 的展开。"""
    result: dict[str, Any] = {
        "confirmed": [],
        "candidates": [],
        "stale": [],
        "truncated": False,
        "limit": max(1, min(int(limit), 20)),
    }
    if db_session_factory is None or not code_modules:
        return result
    effective_limit = result["limit"]
    snippet_nodes: list[dict[str, Any]] = []
    try:
        listed = await service_client.list_knowledge(
            principal,
            project_id,
            params={
                "project_id": project_id,
                "node_type": "CodeSnippet",
                "status": "approved",
                "limit": 100,
            },
        )
        snippet_nodes = [
            n for n in (listed.get("items") or []) if isinstance(n, dict)
        ]
    except Exception:  # noqa: BLE001
        snippet_nodes = []
    module_ids = [
        str(m.get("code_module_id") or m.get("id") or "")
        for m in code_modules
        if isinstance(m, dict) and (m.get("code_module_id") or m.get("id"))
    ]
    if module_ids:
        try:
            reverse = await asyncio.to_thread(
                mcp_project_data.read_requirement_links_for_modules,
                db_session_factory,
                project_id,
                module_ids,
                limit=effective_limit,
            )
            for link in reverse.get("items") or [] if isinstance(reverse, dict) else []:
                if not isinstance(link, dict):
                    continue
                classification = str(link.get("classification") or "candidate")
                bucket = result["confirmed"] if classification == "confirmed" else result["candidates"]
                if len(bucket) < effective_limit:
                    bucket.append(
                        {
                            "relation_kind": "module_requirement_link",
                            "status": "confirmed" if classification == "confirmed" else "candidate",
                            "code_module_id": link.get("code_module_id"),
                            "requirement_node_id": link.get("node_id") or link.get("node_id"),
                            "requirement_key": link.get("requirement_key"),
                            "link_type": link.get("link_type"),
                            "source_kind": link.get("source_kind"),
                            "confidence": link.get("confidence"),
                            "evidence": str(link.get("evidence") or "")[:200],
                        }
                    )
                else:
                    result["truncated"] = True
        except Exception:  # noqa: BLE001
            pass
    for module in code_modules[:3]:
        if not isinstance(module, dict):
            continue
        module_id = str(module.get("code_module_id") or module.get("id") or "")
        file_path = str(module.get("file_path") or "")
        matched_assets = [
            node
            for node in snippet_nodes
            if _code_ref_matches_module(_item_code_ref(node), module_id, file_path)
        ][:effective_limit]
        commits = await _recent_commits_for_modules(
            db_session_factory,
            project_id,
            [module_id] if module_id else [],
            [file_path] if file_path else [],
            limit=3,
        )
        for node in matched_assets:
            node_id = str(node.get("node_id") or node.get("id") or "")
            ref = _item_code_ref(node)
            state = await _binding_state(db_session_factory, project_id, ref)
            neighbors = await _fetch_graph_neighbors(
                service_client, principal, project_id, node_id, limit=effective_limit
            )
            requirements = [
                {
                    "node_id": n.get("node_id") or n.get("id"),
                    "title": n.get("title"),
                    "requirement_key": n.get("requirement_key"),
                    "relation_types": n.get("edge_types") or [],
                }
                for n in (neighbors.get("items") or [] if isinstance(neighbors, dict) else [])
                if isinstance(n, dict)
                and str(n.get("node_type") or n.get("type") or "") == "Requirement"
            ]
            entry = {
                "relation_kind": "code_module_asset",
                "status": "confirmed",
                "code_module_id": module_id,
                "asset": {
                    "node_id": node_id,
                    "title": node.get("title"),
                    "node_type": "CodeSnippet",
                    "code_ref": ref,
                },
                "code_module": _compact_module(state.get("code_module") if state else None),
                "code_binding": _compact_binding(state),
                "stale": bool((state or {}).get("stale")),
                "requirements": requirements[:effective_limit],
                "commits": _commits_with_status(commits, None),
            }
            if state and state.get("stale"):
                result["stale"].append(
                    {"asset_node_id": node_id, "reason": state.get("reason"), "code_ref": ref}
                )
            if len(result["confirmed"]) < effective_limit:
                result["confirmed"].append(entry)
            else:
                result["truncated"] = True
    return result


def _code_ref_matches_module(
    ref: dict[str, Any] | None, module_id: str, file_path: str
) -> bool:
    if not isinstance(ref, dict):
        return False
    if module_id and str(ref.get("code_module_id") or "") == module_id:
        return True
    ref_path = str(ref.get("file_path") or "").replace("\\", "/")
    module_path = str(file_path or "").replace("\\", "/")
    if not ref_path or not module_path:
        return False
    return (
        ref_path == module_path
        or ref_path.endswith("/" + module_path)
        or module_path.endswith("/" + ref_path)
    )


async def _fetch_source_revisions(
    service_client: Any,
    principal: Any,
    project_id: str,
    db_session_factory: Any = None,
) -> dict[str, Any]:
    if db_session_factory is not None:
        try:
            revisions = await asyncio.to_thread(
                mcp_project_data.read_source_revisions, db_session_factory, project_id
            )
            if isinstance(revisions, dict):
                return revisions
        except Exception:  # noqa: BLE001 - 轻量查询失败降级回退 cognition
            pass
    try:
        cognition = await service_client.get_project_cognition(principal, project_id)
        if isinstance(cognition, dict) and isinstance(cognition.get("source_revisions"), dict):
            return dict(cognition["source_revisions"])
    except Exception:  # noqa: BLE001
        return {}
    return {}


def _collect_evidence_refs(
    collections: list[list[dict[str, Any]]],
    *,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """从上下文条目来源/EVIDENCE/CODE_REFS 汇总可评估的证据引用摘要。"""
    refs: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()

    def add(ref: dict[str, Any]) -> None:
        if len(refs) >= limit:
            return
        key = tuple(sorted((k, str(v)) for k, v in ref.items() if v not in (None, "")))
        if key in seen:
            return
        seen.add(key)
        refs.append(ref)

    for collection in collections:
        for item in collection:
            if not isinstance(item, dict):
                continue
            node_id = str(item.get("id") or item.get("node_id") or "")
            node_type = str(item.get("node_type") or item.get("type") or "")
            title = str(item.get("title") or "")
            default_excerpt = _clip_readable(
                item.get("summary") or item.get("content") or item.get("evidence") or "", 120
            )
            default_uri = str(
                item.get("file_path")
                or item.get("path")
                or item.get("source_ref")
                or ""
            ).strip()
            if not default_uri or _looks_like_uuid(default_uri):
                default_uri = ""
            raw_evidence = item.get("evidence")
            if isinstance(raw_evidence, list):
                for ev in raw_evidence:
                    if not isinstance(ev, dict):
                        continue
                    add(
                        {
                            "node_id": node_id,
                            "node_type": node_type,
                            "title": title[:80],
                            "kind": ev.get("kind") or "evidence",
                            "evidence_id": ev.get("evidence_id"),
                            "source_uri": _readable_source_uri(ev, fallback=default_uri)
                            or ev.get("source_uri"),
                            "content_hash": ev.get("content_hash"),
                            "raw_context_id": ev.get("raw_context_id"),
                            "excerpt": _clip_readable(
                                ev.get("excerpt") or default_excerpt, 120
                            ),
                        }
                    )
            elif isinstance(raw_evidence, str) and raw_evidence.strip():
                add(
                    {
                        "node_id": node_id,
                        "node_type": node_type,
                        "title": title[:80],
                        "kind": "evidence",
                        "source_uri": default_uri or None,
                        "excerpt": _clip_readable(raw_evidence, 120),
                    }
                )
            if item.get("link_type") and item.get("code_module_id"):
                add(
                    {
                        "node_id": node_id,
                        "node_type": node_type,
                        "title": title[:80],
                        "kind": "requirement_code_link",
                        "code_module_id": item.get("code_module_id"),
                        "file_path": item.get("file_path"),
                        "link_type": item.get("link_type"),
                        "confidence": item.get("confidence"),
                        "legacy": bool(item.get("legacy")),
                        "excerpt": _clip_readable(
                            item.get("evidence") if isinstance(item.get("evidence"), str) else default_excerpt,
                            120,
                        ),
                    }
                )
            for code_ref in item.get("code_refs") or []:
                if not isinstance(code_ref, dict):
                    continue
                add(
                    {
                        "node_id": node_id,
                        "node_type": node_type,
                        "title": title[:80],
                        "kind": "code_ref",
                        "source_id": code_ref.get("source_id"),
                        "repo_revision": code_ref.get("repo_revision"),
                        "file_path": code_ref.get("file_path"),
                        "qualified_name": code_ref.get("qualified_name"),
                    }
                )
            # 节点本身没有 evidence/code_ref 时，给出一条可读摘要引用，避免 excerpt 为空。
            if (
                not raw_evidence
                and not (item.get("code_refs") or [])
                and not (item.get("link_type") and item.get("code_module_id"))
                and (title or default_excerpt)
            ):
                add(
                    {
                        "node_id": node_id,
                        "node_type": node_type,
                        "title": title[:80],
                        "kind": "node",
                        "source_uri": default_uri or None,
                        "excerpt": default_excerpt,
                    }
                )
            for link in item.get("code_links") or []:
                if not isinstance(link, dict):
                    continue
                add(
                    {
                        "node_id": node_id,
                        "node_type": node_type,
                        "title": title[:80],
                        "kind": "requirement_code_link",
                        "code_module_id": link.get("code_module_id"),
                        "file_path": link.get("file_path"),
                        "link_type": link.get("link_type"),
                        "confidence": link.get("confidence"),
                        "legacy": bool(link.get("legacy")),
                    }
                )
    return refs


def register_tools(
    mcp_server: Any,
    service_client: Any,
    audit_log: Any,
    key_manager: Any,
    *,
    db_session_factory: Any = None,
) -> None:
    """在 FastMCP 实例上注册所有 MCP 工具。"""

    # L2: 审计样板收敛（等价于内联调用 _success/_failure）
    def _ok(tool_name, args, started, result, key, project_id, **extra):
        return _success(
            audit_log, tool_name, args, started,
            result=result, key=key, project_id=project_id, **extra,
        )

    def _fail(tool_name, args, started, exc, key, effective):
        return _failure(
            audit_log, tool_name, args, started, exc,
            key=key or get_current_access_key(),
            project_id=effective or (key.project_id if key else ""),
        )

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

            async def _load_stats() -> dict[str, Any] | Exception:
                try:
                    return await service_client.get_knowledge_stats(principal, effective)
                except Exception as exc:  # noqa: BLE001
                    return exc

            async def _load_cognition() -> dict[str, Any] | Exception:
                try:
                    return await service_client.get_project_cognition(principal, effective)
                except Exception as exc:  # noqa: BLE001
                    return exc

            snapshot_coro = (
                asyncio.to_thread(
                    mcp_project_data.read_project_snapshot, db_session_factory, effective
                )
                if db_session_factory is not None
                else None
            )
            if snapshot_coro is not None:
                snapshot, stats_result, cognition_result = await asyncio.gather(
                    snapshot_coro, _load_stats(), _load_cognition()
                )
            else:
                snapshot = None
                stats_result, cognition_result = await asyncio.gather(
                    _load_stats(), _load_cognition()
                )
            if snapshot is None:
                raise MCPIdentityError(
                    "PROJECT_NOT_FOUND",
                    "项目不存在或无法读取项目上下文",
                    status_code=404,
                )
            if isinstance(stats_result, Exception):
                stats = {}
                warnings.append(f"知识统计暂不可用: {type(stats_result).__name__}")
            else:
                stats = stats_result if isinstance(stats_result, dict) else {}
            if isinstance(cognition_result, Exception):
                cognition: dict[str, Any] = {}
                warnings.append(f"项目认知读模型暂不可用: {type(cognition_result).__name__}")
            else:
                cognition = cognition_result if isinstance(cognition_result, dict) else {}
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
            profile_dict = profile if isinstance(profile, dict) else {}
            scan_meta = _as_dict(profile_dict.get("scan_meta"))
            profile_version = profile_dict.get("version")
            if profile_version is None:
                profile_version = profile_dict.get("schema_version")
            profile_updated_at: Any = profile_dict.get("updated_at") or scan_meta.get(
                "scanned_at"
            )
            if not profile_updated_at:
                profile_updated_at = snapshot.get("updated_at")
            by_type_summary = _as_dict(knowledge_summary.get("by_type"))
            by_freshness_summary = _as_dict(knowledge_summary.get("by_freshness"))
            fallback_profile_status = (
                "present"
                if int(by_type_summary.get("ProjectProfile", 0) or 0) > 0
                or bool(profile_dict.get("name"))
                else "missing"
            )
            stale_k = int(by_freshness_summary.get("stale", 0) or 0)
            conflict_k = int(by_freshness_summary.get("conflicted", 0) or 0)
            fallback_attention_count = (
                (0 if fallback_profile_status == "present" else 1)
                + (1 if snapshot["index_status"] in {"stale", "failed"} else 0)
                + (1 if stale_k > 0 else 0)
                + (1 if conflict_k > 0 else 0)
            )
            dimension_checks = [
                fallback_profile_status == "present",
                bool(profile_dict.get("tech_stack") or profile_dict.get("modules")),
                int(by_type_summary.get("Glossary", 0) or 0) > 0,
                int(by_type_summary.get("Requirement", 0) or 0) > 0,
                int(by_type_summary.get("Constraint", 0) or 0) > 0,
                stale_k == 0 and conflict_k == 0,
                snapshot["index_status"] == "ready",
            ]
            fallback_dimensions_ready = sum(1 for ready in dimension_checks if ready)
            # 统一口径：认知摘要直接复用 Project Cognition 读模型，与
            # get_project_cognition 的 profile/index/dimensions/attention 完全一致。
            profile_status = str(
                cognition.get("profile_status") or fallback_profile_status
            )
            index_status_unified = str(cognition.get("index_status") or snapshot["index_status"])
            try:
                cog_dims = cognition.get("dimensions_ready")
                dimensions_ready = (
                    int(cog_dims) if cog_dims is not None else fallback_dimensions_ready
                )
            except (TypeError, ValueError):
                dimensions_ready = fallback_dimensions_ready
            try:
                cog_attention = cognition.get("attention_count")
                attention_count = (
                    int(cog_attention) if cog_attention is not None else fallback_attention_count
                )
            except (TypeError, ValueError):
                attention_count = fallback_attention_count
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
                    "index_status": index_status_unified,
                    "dimensions_ready": int(dimensions_ready),
                    "attention_count": int(attention_count),
                },
                "index_status": index_status_unified,
                "source_revisions": (
                    dict(cognition.get("source_revisions") or {})
                    if isinstance(cognition.get("source_revisions"), dict)
                    else {}
                ),
                "repository_revision": snapshot["repository_revision"],
                "repository_revision_at": snapshot["repository_revision_at"],
                "indexed_revision": snapshot["indexed_revision"],
                "indexed_at": snapshot["indexed_at"],
                "last_sync_at": snapshot["last_sync_at"],
                "pending_index_tasks": 1 if index_status_unified == "indexing" else 0,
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
            return _ok(tool_name, args, started, payload, key, effective,
                detail={
                    "index_status": payload.get("index_status"),
                    "repository_revision": payload.get("repository_revision"),
                    "indexed_revision": payload.get("indexed_revision"),
                },
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

    @_register_tool(mcp_server, "get_project_cognition")
    async def get_project_cognition(
        project_id: str | None = None,
        level: str = "summary",
        dimension: str | None = None,
    ) -> dict:
        """读取项目认知摘要/维度视图（summary 紧凑，指定 dimension 时含该维度；overview 含全部维度与关键条目）。"""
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
            # 前端部署在 /app/v2 下，MCP 返回的是给 Agent 直接打开的 URL，
            # 需要补上部署 base 前缀，否则浏览器打开会落到 /dashboard。
            _web_base = "/app/v2"
            normalized_attention: list[dict[str, Any]] = []
            for _item in attention:
                _action = _item.get("action")
                if isinstance(_action, dict) and isinstance(_action.get("route"), str):
                    _route = _action["route"]
                    if _route.startswith("/") and not _route.startswith(f"{_web_base}/"):
                        _item = {**_item, "action": {**_action, "route": f"{_web_base}{_route}"}}
                normalized_attention.append(_item)
            attention = normalized_attention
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
                if dim_filter:
                    # 显式指定维度时 summary 也返回该维度详情，避免参数被静默忽略。
                    payload["dimensions"] = dimensions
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
            return _ok(tool_name, args, started, payload, key, effective,
                detail={
                    "level": level_value,
                    "dimension": dim_filter,
                    "attention_count": len(attention),
                },
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
            context_result, revisions_result = await asyncio.gather(
                _build_module_context(
                    service_client, principal, effective, module, db_session_factory
                ),
                _fetch_source_revisions(service_client, principal, effective, db_session_factory),
            )
            payload = dict(context_result)
            payload["source_revisions"] = (
                revisions_result if isinstance(revisions_result, dict) else {}
            )
            payload["evidence_refs"] = _collect_evidence_refs(
                [
                    [payload.get("module") or {}],
                    payload.get("related_knowledge") or [],
                ]
            )
            payload["retrieval_timing_ms"] = {
                "total": int((time.perf_counter() - started) * 1000)
            }
            payload = budget_with_sections(
                payload,
                shrink_keys=("code_modules", "fallback_code_modules", "related_knowledge"),
                min_keep={
                    "related_knowledge": (
                        min(3, len(payload.get("related_knowledge") or []))
                        if payload.get("related_knowledge")
                        else 0
                    ),
                },
                section_keys=(
                    "code_modules",
                    "fallback_code_modules",
                    "related_knowledge",
                ),
                truncation_warning=(
                    "response_budget_truncated: 模块上下文超出预算已截断"
                ),
            )
            return _ok(tool_name, args, started, payload, key, effective,
                detail={"found": bool(payload.get("found"))},
                returned_count=len(payload.get("code_modules") or [])
                + len(payload.get("related_knowledge") or []),
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

    @_register_tool(mcp_server, "get_task_context")
    async def get_task_context(
        task: str,
        project_id: str | None = None,
        files: list[str] | None = None,
        modules: list[str] | None = None,
        budget_tokens: int | None = None,
        detail_level: str = "standard",
        fast_mode: bool = False,
        link_limit: int = 5,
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
            "fast_mode": fast_mode,
            "link_limit": link_limit,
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
            sections_unavailable: dict[str, str] = {}
            timings: dict[str, int] = {}

            cognition_summary: dict[str, Any] = {}
            raw_cog: dict[str, Any] = {}
            try:
                cog_result = await service_client.get_project_cognition(principal, effective)
                if isinstance(cog_result, dict):
                    raw_cog = cog_result
                    cognition_summary = {
                        "profile_status": raw_cog.get("profile_status") or "missing",
                        "knowledge_total": int(raw_cog.get("knowledge_total") or 0),
                        "attention_count": int(raw_cog.get("attention_count") or 0),
                        "dimensions_ready": int(raw_cog.get("dimensions_ready") or 0),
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
                }
            type_counts_raw = raw_cog.get("by_type") if raw_cog else None
            type_counts: dict[str, int] | None = (
                {str(k): int(v or 0) for k, v in type_counts_raw.items()}
                if isinstance(type_counts_raw, dict)
                else None
            )

            fast_only_types = {"Requirement", "ModuleProfile"}
            def _has_type(node_type: str) -> bool:
                if fast_mode and node_type not in fast_only_types:
                    return False
                if type_counts is not None:
                    return int(type_counts.get(node_type, 0) or 0) > 0
                return True

            def _section_query_allowed(node_type: str, section: str) -> bool:
                if _has_type(node_type):
                    return True
                if type_counts is not None or fast_mode:
                    sections_unavailable[section] = (
                        "fast_mode" if fast_mode and node_type not in fast_only_types else "no_nodes_of_type"
                    )
                return False

            async def _timed_search(
                timing_key: str,
                knowledge_types: list[str],
                query_text: str,
                top_k: int,
                *,
                skip_rerank: bool = False,
            ) -> list[dict[str, Any]] | Exception:
                t0 = time.perf_counter()
                try:
                    try:
                        raw = await service_client.query_knowledge(
                            effective,
                            query_text,
                            knowledge_types=knowledge_types,
                            top_k=top_k,
                            principal=principal,
                            skip_rerank=skip_rerank,
                        )
                    except TypeError:
                        raw = await service_client.query_knowledge(
                            effective,
                            query_text,
                            knowledge_types=knowledge_types,
                            top_k=top_k,
                            principal=principal,
                        )
                    return [item for item in (raw.get("fused") or []) if isinstance(item, dict)]
                except Exception as exc:  # noqa: BLE001
                    return exc
                finally:
                    timings[timing_key] = int((time.perf_counter() - t0) * 1000)

            async def _timed_code_search() -> dict[str, Any] | Exception:
                if db_session_factory is None:
                    return {}
                t0 = time.perf_counter()
                try:
                    code_query = task_text
                    extra_terms = [*files_list[:5], *module_names[:5]]
                    if extra_terms:
                        code_query = f"{code_query} {' '.join(extra_terms)}"
                    return await asyncio.to_thread(
                        mcp_project_data.search_code_modules,
                        db_session_factory,
                        effective,
                        code_query,
                        limit=10,
                    )
                except Exception as exc:  # noqa: BLE001 - 代码检索失败降级不阻断任务上下文
                    return exc
                finally:
                    timings["code_modules"] = int((time.perf_counter() - t0) * 1000)

            # 仅对项目中确实存在节点的知识类型发起检索（避免空类型 rerank 浪费延迟），
            # 各独立查询并行执行。
            raw_requirements: list[dict[str, Any]] = []
            coros: list[tuple[str, Any]] = []
            req_allowed = _section_query_allowed("Requirement", "requirements")
            if req_allowed:
                coros.append(
                    (
                        "requirements",
                        _timed_search(
                            "requirements",
                            ["Requirement"],
                            task_text,
                            5,
                            skip_rerank=bool(fast_mode),
                        ),
                    )
                )
            gov_types = [
                node_type
                for node_type in ("Constraint", "Decision", "Risk")
                if _has_type(node_type)
            ]
            if fast_mode:
                sections_unavailable["rules"] = "fast_mode"
                sections_unavailable["modules"] = "fast_mode"
            elif gov_types:
                coros.append(
                    (
                        "rules",
                        _timed_search("rules", gov_types, task_text, 5),
                    )
                )
            elif type_counts is not None:
                sections_unavailable["rules"] = "no_nodes_of_type"
            for timing_key, section, node_type, top_k in (
                ("design_intents", "design_intents", "DesignIntent", 3),
                ("solutions", "solutions", "Solution", 3),
                ("pitfalls", "pitfalls", "Pitfall", 3),
            ):
                if _section_query_allowed(node_type, section):
                    coros.append(
                        (
                            timing_key,
                            _timed_search(
                                timing_key,
                                [node_type],
                                task_text,
                                top_k,
                                skip_rerank=True,
                            ),
                        )
                    )
            snippet_query = task_text
            if files_list:
                snippet_query = f"{task_text} {' '.join(files_list[:5])}"
            snippets_allowed = _section_query_allowed("CodeSnippet", "code_snippets")
            if snippets_allowed:
                coros.append(
                    (
                        "code_snippets",
                        _timed_search(
                            "code_snippets",
                            ["CodeSnippet"],
                            snippet_query,
                            5,
                            skip_rerank=True,
                        ),
                    )
                )
            # ModuleProfile 自动发现只在确实存在业务模块节点且未指定 modules 时执行。
            module_profiles_available = _has_type("ModuleProfile")
            if (
                not module_names
                and not fast_mode
                and module_profiles_available
            ):
                coros.append(
                    (
                        "module_search",
                        _timed_search(
                            "module_search",
                            ["ModuleProfile"],
                            task_text,
                            5,
                            skip_rerank=True,
                        ),
                    )
                )
            elif not module_profiles_available:
                sections_unavailable.setdefault(
                    "modules",
                    "fast_mode" if fast_mode else "no_nodes_of_type",
                )

            coros.append(("code", _timed_code_search()))
            t_parallel = time.perf_counter()
            gathered = await asyncio.gather(*(coro for _key, coro in coros))
            timings["parallel_wait"] = int((time.perf_counter() - t_parallel) * 1000)
            results_map = {key_name: value for (key_name, _coro), value in zip(coros, gathered)}

            def _section_result(key_name: str) -> list[dict[str, Any]]:
                value = results_map.get(key_name)
                if isinstance(value, Exception):
                    warnings.append(f"{key_name}_query_failed: {type(value).__name__}")
                    return []
                return value if isinstance(value, list) else []

            raw_requirements = _section_result("requirements")
            raw_rules = _section_result("rules")
            raw_design_intents = _section_result("design_intents")
            raw_solutions = _section_result("solutions")
            raw_pitfalls = _section_result("pitfalls")
            raw_snippets = _section_result("code_snippets")

            requirements: list[dict[str, Any]] = []
            requirement_ref_items: list[dict[str, Any]] = []
            req_cap = 2 if (files_list or module_names) else 3
            if raw_requirements:
                selected_requirements = raw_requirements[:req_cap]
                link_tasks = [
                    _load_requirement_code_links(
                        db_session_factory,
                        effective,
                        _seed_identifiers(raw_item),
                        limit=1,
                    )
                    for raw_item in selected_requirements
                ]
                t_links = time.perf_counter()
                link_results = await asyncio.gather(*link_tasks)
                timings["requirement_code_links"] = int((time.perf_counter() - t_links) * 1000)
                for raw_item, raw_links in zip(selected_requirements, link_results):
                    full_projected = _format_node_item(raw_item, "summary")
                    compact_links = [
                        _compact_code_link(link)
                        for link in raw_links
                        if isinstance(link, dict)
                    ][:1]
                    if compact_links:
                        full_projected["code_links"] = compact_links
                    requirement_ref_items.append(full_projected)
                    lean = dict(full_projected)
                    # summary 级需求条目压缩证据/引用，避免长 hash/document_id 挤占代码预算
                    raw_evidence = full_projected.get("evidence")
                    if isinstance(raw_evidence, list) and raw_evidence:
                        first = raw_evidence[0]
                        if isinstance(first, dict):
                            ev_kind = str(first.get("kind") or "evidence")
                            if ev_kind == "document":
                                lean["evidence"] = [
                                    {
                                        "kind": "document",
                                        "source_uri": first.get("source_uri"),
                                    }
                                ]
                            else:
                                lean["evidence"] = [
                                    {
                                        "evidence_id": first.get("evidence_id"),
                                        "kind": ev_kind,
                                        "source_uri": first.get("source_uri"),
                                        "excerpt": str(first.get("excerpt") or "")[:80],
                                    }
                                ]
                    if isinstance(lean.get("code_refs"), list):
                        lean["code_refs"] = lean["code_refs"][:1]
                    requirements.append(lean)
            if not requirements:
                unknown.append("requirements")
                sections_unavailable.setdefault("requirements", "no_nodes_of_type" if not req_allowed else "no_match")
            rules = [_format_node_item(item, "summary") for item in raw_rules]
            if not rules:
                unknown.append("constraints_decisions_risks")
            design_intents = [_format_node_item(item, "summary") for item in raw_design_intents]
            if not design_intents:
                unknown.append("design_intents")
            solutions = [_format_node_item(item, "summary") for item in raw_solutions]
            if not solutions:
                unknown.append("solutions")
            pitfalls = [_format_node_item(item, "summary") for item in raw_pitfalls]
            if not pitfalls:
                unknown.append("pitfalls")
            snippets_all = [_format_node_item(item, "summary") for item in raw_snippets]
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

            module_search_result = results_map.get("module_search")
            if isinstance(module_search_result, list):
                for item in module_search_result:
                    if not isinstance(item, dict):
                        continue
                    props = _as_dict(item.get("properties"))
                    if props.get("module_kind") == "code_directory":
                        continue
                    name = str(props.get("module_name") or item.get("title") or "").strip()
                    if name and name not in module_names:
                        module_names.append(name)
                    if len(module_names) >= 3:
                        break
            module_contexts: list[dict[str, Any]] = []
            if fast_mode:
                for name in module_names[:5]:
                    unknown.append(f"module:{name}")
            elif module_names and module_profiles_available:
                t_modules = time.perf_counter()
                ctx_list = await asyncio.gather(
                    *(
                        _build_module_context(
                            service_client, principal, effective, name, db_session_factory
                        )
                        for name in module_names[:5]
                    ),
                    return_exceptions=True,
                )
                timings["module_contexts"] = int((time.perf_counter() - t_modules) * 1000)
                for name, ctx in zip(module_names[:5], ctx_list):
                    if isinstance(ctx, Exception) or not isinstance(ctx, dict):
                        unknown.append(f"module:{name}")
                        continue
                    if ctx.get("found"):
                        module_contexts.append(
                            {
                                "module": ctx.get("module"),
                                "code_modules": (ctx.get("code_modules") or [])[:10],
                            }
                        )
                    else:
                        unknown.append(f"module:{name}")
            else:
                for name in module_names[:5]:
                    unknown.append(f"module:{name}")
            if not module_contexts:
                unknown.append("modules")

            code_modules: list[dict[str, Any]] = []
            code_modules_total = 0
            code_result = results_map.get("code")
            if isinstance(code_result, Exception):
                warnings.append(f"code_module_search_failed: {type(code_result).__name__}")
            elif isinstance(code_result, dict):
                code_modules_all = [
                    code_module_item(item, level)
                    for item in (code_result.get("items") or [])
                    if isinstance(item, dict)
                ]
                code_modules_total = len(code_modules_all)
                code_modules = code_modules_all[:5]
                if code_result.get("truncated"):
                    warnings.append(
                        "code_module_candidates_truncated: 候选超过上限，已按相关度取前若干项"
                    )
                if code_result.get("dependencies_truncated"):
                    warnings.append("code_module_dependencies_truncated")
            if not code_modules:
                unknown.append("code_modules")
            relation_limit = max(1, min(int(link_limit or 5), 20))
            relations: dict[str, Any] = {
                "confirmed": [],
                "candidates": [],
                "stale": [],
                "truncated": False,
                "limit": relation_limit,
            }
            if db_session_factory is not None:
                try:
                    seeds = [*raw_requirements, *raw_snippets]
                    expanded = await _expand_relation_context(
                        service_client,
                        principal,
                        effective,
                        seeds,
                        db_session_factory,
                        limit=relation_limit,
                    )
                    module_expanded = await _expand_code_module_relations(
                        service_client,
                        principal,
                        effective,
                        code_modules,
                        db_session_factory,
                        limit=relation_limit,
                    )
                    for bucket in ("confirmed", "candidates"):
                        merged = [*(expanded.get(bucket) or []), *(module_expanded.get(bucket) or [])]
                        relations[bucket] = merged[:relation_limit]
                        if len(merged) > relation_limit:
                            relations["truncated"] = True
                    merged_stale: list[dict[str, Any]] = []
                    seen_stale: set[str] = set()
                    for item in [
                        *(expanded.get("stale") or []),
                        *(module_expanded.get("stale") or []),
                    ]:
                        if not isinstance(item, dict):
                            continue
                        asset_id = str(item.get("asset_node_id") or "")
                        if asset_id in seen_stale:
                            continue
                        seen_stale.add(asset_id)
                        merged_stale.append(item)
                    relations["stale"] = merged_stale[:relation_limit]
                    relations["truncated"] = bool(
                        relations["truncated"]
                        or expanded.get("truncated")
                        or module_expanded.get("truncated")
                    )
                except Exception:  # noqa: BLE001 - 关联展开失败不影响任务上下文
                    pass
            if relations["stale"]:
                warnings.append("code_asset_stale_present")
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
                        if isinstance(ev, dict) and len(evidence) < 3:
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
            evidence_refs = _collect_evidence_refs(
                [
                    requirement_ref_items,
                    rules,
                    design_intents,
                    solutions,
                    pitfalls,
                    snippets,
                ],
                limit=5,
            )
            timings["total_before_budget"] = int((time.perf_counter() - started) * 1000)
            payload: dict[str, Any] = {
                "project_id": effective,
                "task": task_text,
                "detail_level": level,
                "fast_mode": bool(fast_mode),
                "project_cognition": cognition_summary,
                "source_revisions": (
                    dict(raw_cog.get("source_revisions") or {})
                    if isinstance(raw_cog.get("source_revisions"), dict)
                    else {}
                ),
                "modules": module_contexts,
                "requirements": requirements,
                "rules": rules,
                "design_intents": design_intents,
                "solutions": solutions,
                "pitfalls": pitfalls,
                "code_snippets": snippets,
                "code_modules": code_modules,
                "relations": relations,
                "evidence": evidence,
                "evidence_refs": evidence_refs,
                "freshness": {
                    "active_count": active_count,
                    "stale_count": len(stale_titles),
                    "stale_titles": stale_titles[:5],
                },
                "unknown": unknown,
                "sections_unavailable": sections_unavailable,
                "retrieval_timing_ms": timings,
                "warnings": warnings,
            }
            shrink_keys = (
                "evidence_refs",
                "evidence",
                "code_snippets",
                "modules",
                "pitfalls",
                "solutions",
                "design_intents",
                "requirements",
                "rules",
                "code_modules",
            )
            payload = budget_with_sections(
                payload,
                max_chars=max_chars,
                shrink_keys=shrink_keys,
                min_keep={
                    "requirements": min(req_cap, len(requirements))
                    if requirements
                    else 0,
                    "rules": 1 if rules else 0,
                    "code_modules": min(3, len(code_modules)) if code_modules else 0,
                    "modules": 1 if module_contexts else 0,
                    "design_intents": 1 if design_intents else 0,
                    "solutions": 1 if solutions else 0,
                    "pitfalls": 1 if pitfalls else 0,
                    "code_snippets": 1 if snippets else 0,
                    "evidence": 1 if evidence else 0,
                    "evidence_refs": 1 if evidence_refs else 0,
                },
                section_keys=(
                    "modules",
                    "requirements",
                    "rules",
                    "design_intents",
                    "solutions",
                    "pitfalls",
                    "code_snippets",
                    "code_modules",
                    "evidence",
                    "evidence_refs",
                ),
                truncation_warning="response_budget_truncated",
                initial_counts={
                    "requirements": len(raw_requirements),
                    "code_modules": code_modules_total,
                },
            )
            if isinstance(payload, dict):
                # 预算收缩后再按最终保留区段重算 evidence/evidence_refs，避免引用被省略区段。
                final_requirements = [
                    item for item in (payload.get("requirements") or []) if isinstance(item, dict)
                ]
                final_rules = [
                    item for item in (payload.get("rules") or []) if isinstance(item, dict)
                ]
                final_design = [
                    item
                    for item in (payload.get("design_intents") or [])
                    if isinstance(item, dict)
                ]
                final_solutions = [
                    item for item in (payload.get("solutions") or []) if isinstance(item, dict)
                ]
                final_pitfalls = [
                    item for item in (payload.get("pitfalls") or []) if isinstance(item, dict)
                ]
                final_snippets = [
                    item
                    for item in (payload.get("code_snippets") or [])
                    if isinstance(item, dict)
                ]
                full_req_by_id = {
                    str(item.get("id") or ""): item
                    for item in requirement_ref_items
                    if isinstance(item, dict) and item.get("id")
                }
                retained_full_reqs: list[dict[str, Any]] = []
                for lean_req in final_requirements:
                    base = full_req_by_id.get(str(lean_req.get("id") or ""))
                    if isinstance(base, dict):
                        ref_req = copy.deepcopy(base)
                        if isinstance(ref_req.get("code_refs"), list):
                            ref_req["code_refs"] = ref_req["code_refs"][:1]
                        retained_full_reqs.append(ref_req)
                    else:
                        retained_full_reqs.append(lean_req)
                recomputed_refs = _collect_evidence_refs(
                    [
                        retained_full_reqs,
                        final_rules,
                        final_design,
                        final_solutions,
                        final_pitfalls,
                        final_snippets,
                    ],
                    limit=5,
                )
                total_refs = len(recomputed_refs)
                payload["evidence_refs"] = list(recomputed_refs)
                # 顶层 evidence 同样只来自最终保留区段。
                evidence_final: list[dict[str, Any]] = []
                for collection in (
                    final_requirements,
                    final_rules,
                    final_snippets,
                    final_design,
                    final_solutions,
                    final_pitfalls,
                ):
                    for item in collection:
                        for ev in item.get("evidence") or []:
                            if isinstance(ev, dict) and len(evidence_final) < 3:
                                evidence_final.append(
                                    {
                                        "evidence_id": ev.get("evidence_id"),
                                        "kind": ev.get("kind"),
                                        "source_uri": ev.get("source_uri"),
                                        "excerpt": str(ev.get("excerpt") or "")[:160],
                                        "observed_at": ev.get("observed_at"),
                                    }
                                )
                total_evidence = len(evidence_final)
                payload["evidence"] = list(evidence_final)
                section_counts = payload.get("section_counts")
                if not isinstance(section_counts, dict):
                    section_counts = {}
                    payload["section_counts"] = section_counts
                omitted_sections = payload.get("omitted_sections")
                if not isinstance(omitted_sections, dict):
                    omitted_sections = {}
                    payload["omitted_sections"] = omitted_sections

                def _sync_task_refs_meta() -> None:
                    refs_list = _as_list(payload.get("evidence_refs"))
                    if total_refs > 0 or refs_list:
                        section_counts["evidence_refs"] = {
                            "total": total_refs,
                            "returned": len(refs_list),
                            "omitted": max(0, total_refs - len(refs_list)),
                        }
                    else:
                        section_counts.pop("evidence_refs", None)
                    if len(refs_list) < total_refs:
                        omitted_sections["evidence_refs"] = total_refs - len(refs_list)
                    else:
                        omitted_sections.pop("evidence_refs", None)

                def _sync_task_evidence_meta() -> None:
                    evidence_list = _as_list(payload.get("evidence"))
                    if total_evidence > 0 or evidence_list:
                        section_counts["evidence"] = {
                            "total": total_evidence,
                            "returned": len(evidence_list),
                            "omitted": max(0, total_evidence - len(evidence_list)),
                        }
                    else:
                        section_counts.pop("evidence", None)
                    if len(evidence_list) < total_evidence:
                        omitted_sections["evidence"] = total_evidence - len(evidence_list)
                    else:
                        omitted_sections.pop("evidence", None)

                def _pop_task_secondary_warning() -> bool:
                    warnings_out = payload.get("warnings")
                    if not isinstance(warnings_out, list) or len(warnings_out) <= 1:
                        return False
                    for idx, item in enumerate(warnings_out):
                        if "response_budget_truncated" not in str(item):
                            warnings_out.pop(idx)
                            return True
                    warnings_out.pop()
                    return True

                _sync_task_refs_meta()
                _sync_task_evidence_meta()
                payload["partial"] = bool(
                    warnings
                    or payload.get("truncated")
                    or payload.get("budget_truncated")
                )
                for _ in range(100):
                    budget_meta = payload.get("budget_used")
                    if not isinstance(budget_meta, dict):
                        budget_meta = {"chars": 0, "budget_chars": max_chars}
                        payload["budget_used"] = budget_meta
                    size = json_size(payload)
                    if budget_meta.get("chars") != size:
                        budget_meta["chars"] = size
                        continue
                    if size <= max_chars:
                        break
                    if payload.get("evidence_refs"):
                        payload["evidence_refs"].pop()
                        _sync_task_refs_meta()
                        continue
                    if _pop_task_secondary_warning():
                        continue
                    if payload.get("evidence"):
                        payload["evidence"].pop()
                        _sync_task_evidence_meta()
                        continue
                    if payload.get("retrieval_timing_ms"):
                        payload["retrieval_timing_ms"] = {}
                        continue
                    progressed = False
                    core_keys = {"requirements", "code_modules"}
                    for section_key in shrink_keys:
                        section_list = payload.get(section_key)
                        if not isinstance(section_list, list) or not section_list:
                            continue
                        if section_key in core_keys and len(section_list) <= 1:
                            continue
                        section_list.pop()
                        payload["truncated"] = True
                        payload["budget_truncated"] = True
                        payload["partial"] = True
                        counts_entry = section_counts.get(section_key)
                        if isinstance(counts_entry, dict):
                            total_value = int(counts_entry.get("total") or 0)
                            returned_value = len(section_list)
                            omitted_value = max(0, total_value - returned_value)
                            counts_entry["returned"] = returned_value
                            counts_entry["omitted"] = omitted_value
                            if omitted_value > 0:
                                omitted_sections[section_key] = omitted_value
                            else:
                                omitted_sections.pop(section_key, None)
                        progressed = True
                        break
                    if progressed:
                        continue
                    break
            return _ok(tool_name, args, started, payload, key, effective,
                detail={
                    "unknown_count": len(payload.get("unknown") or []),
                    "retrieval_timing_ms": payload.get("retrieval_timing_ms") or timings,
                    "budget_truncated": bool(payload.get("budget_truncated")),
                },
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
            return _fail(tool_name, args, started, exc, key, effective)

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
        expand_links: bool = True,
        link_limit: int = 5,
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
            "expand_links": expand_links,
            "link_limit": link_limit,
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
                db_session_factory=db_session_factory,
                expand_links=expand_links,
                link_limit=link_limit,
            )
            return _ok(tool_name, args, started, payload, key, effective,
                outcome=meta["outcome"],
                degraded_reason=meta["degraded_reason"],
                detail=meta["detail"],
                returned_count=meta["returned_count"],
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
            return _ok(tool_name, args, started, payload, key, effective,
                returned_count=len(payload.get("items") or []),
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
            return _ok(tool_name, args, started, payload, key, effective,
                outcome=meta["outcome"],
                degraded_reason=meta["degraded_reason"],
                detail=meta["detail"],
                returned_count=meta["returned_count"],
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
            return _ok(tool_name, args, started, payload, key, effective,
                outcome=meta["outcome"],
                degraded_reason=meta["degraded_reason"],
                detail=meta["detail"],
                returned_count=meta["returned_count"],
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
            return _ok(tool_name, args, started, payload, key, effective,
                outcome=meta["outcome"],
                degraded_reason=meta["degraded_reason"],
                detail=meta["detail"],
                returned_count=meta["returned_count"],
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

    # ── 上下文 ───────────────────────────────────────────────
    def _build_context_payload(
        project_id: str,
        *,
        node_id: str,
        depth: int,
        detail_level: str,
        center: dict[str, Any],
        graph: dict[str, Any],
        code_result: dict[str, Any],
        source_revisions: dict[str, Any],
        timings: dict[str, int],
        warnings: list[str],
    ) -> dict[str, Any]:
        raw_items = graph.get("items") or []

        def _compact_context_graph_item(raw: dict[str, Any]) -> dict[str, Any]:
            formatted = _format_node_item(raw, detail_level)
            if detail_level != "summary":
                return formatted
            keep = (
                "id",
                "node_type",
                "title",
                "summary",
                "status",
                "freshness",
                "confidence_score",
                "provenance_type",
                "module",
                "file_path",
                "requirement_key",
                "name",
                "type",
                "priority",
            )
            out = {
                key: formatted[key]
                for key in keep
                if key in formatted and formatted[key] not in (None, "", [])
            }
            if formatted.get("evidence"):
                out["evidence"] = list(formatted["evidence"])[:1]
            if formatted.get("code_refs"):
                out["code_refs"] = list(formatted["code_refs"])[:1]
            return out

        graph_items = [
            _compact_context_graph_item(item) for item in raw_items if isinstance(item, dict)
        ]
        code_links_raw = [
            item for item in (code_result.get("items") or []) if isinstance(item, dict)
        ]
        code_links = (
            [_slim_context_code_link(item) for item in code_links_raw]
            if detail_level == "summary"
            else code_links_raw
        )
        # 需求-代码关联优先保留：预算收缩 items 默认从尾部弹出，因此放在图邻居之前。
        items = [*code_links, *graph_items]
        groups: dict[str, int] = {}
        for item in items:
            key_type = str(item.get("node_type") or "Unknown")
            groups[key_type] = groups.get(key_type, 0) + 1
        center_projected = _format_node_item(center, detail_level)
        payload: dict[str, Any] = {
            "project_id": project_id,
            "node_id": node_id,
            "center": center_projected,
            "items": items,
            "groups": groups,
            "total": len(items),
            "code_links": {
                "total": int(code_result.get("total") or len(code_links)),
                "returned": len(code_links),
                "legacy_total": int(code_result.get("legacy_total") or 0),
                "truncated": bool(code_result.get("truncated")),
            },
            "depth": depth,
            "truncated": bool(graph.get("truncated")) or bool(code_result.get("truncated")),
            "detail_level": detail_level,
            "source_revisions": source_revisions,
            "retrieval_timing_ms": timings,
        }
        if graph.get("truncated"):
            graph_total = int(graph.get("total", len(graph_items)))
            payload["omitted_count"] = max(0, graph_total - len(graph_items))
        if warnings:
            payload["warnings"] = list(dict.fromkeys(warnings))
        return budget_with_sections(
            payload,
            shrink_keys=(),
            section_keys=("items",),
            truncation_warning="response_budget_truncated: 上下文超出预算已截断；可减小 limit 或 depth",
        )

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
            policy = str(seed_policy or "disambiguate").strip().lower()
            if policy not in {"disambiguate", "top"}:
                raise ValueError("seed_policy 必须为 disambiguate 或 top")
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

            async def _decorate_early(obj: dict[str, Any]) -> dict[str, Any]:
                t0 = time.perf_counter()
                revisions = await _fetch_source_revisions(
                    service_client, principal, effective, db_session_factory
                )
                revisions_ms = int((time.perf_counter() - t0) * 1000)
                obj["source_revisions"] = revisions if isinstance(revisions, dict) else {}
                obj["evidence_refs"] = []
                obj["retrieval_timing_ms"] = {
                    "source_revisions_ms": revisions_ms,
                    "total_before_budget": int((time.perf_counter() - started) * 1000),
                }
                if warnings:
                    obj["warnings"] = list(dict.fromkeys(warnings))
                return budget_with_sections(
                    obj,
                    shrink_keys=(),
                    section_keys=(),
                    truncation_warning=(
                        "response_budget_truncated: 上下文超出预算已截断"
                    ),
                )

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
                    empty = await _decorate_early(empty)
                    return _ok(tool_name, args, started, empty, key, effective,
                        detail=detail,
                    )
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
                    ambiguous = await _decorate_early(ambiguous)
                    detail["seed_selection"] = "needs_disambiguation"
                    detail["candidate_count"] = len(ambiguous.get("candidates") or [])
                    return _ok(tool_name, args, started, ambiguous, key, effective,
                        detail=detail,
                        returned_count=len(ambiguous.get("candidates") or []),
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
            timings: dict[str, int] = {}

            async def _timed_context_call(label: str, coro: Any) -> Any:
                t0 = time.perf_counter()
                try:
                    return await coro
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"{label}_failed: {type(exc).__name__}")
                    return exc
                finally:
                    timings[label] = int((time.perf_counter() - t0) * 1000)

            graph_task = _timed_context_call(
                "graph_traverse_ms",
                service_client.graph_traverse(
                    principal,
                    project_id=effective,
                    node_id=target_id,
                    depth=depth_value,
                    limit=limit_value,
                    edge_types=edge_types,
                    node_types=_canonical_types(node_types),
                ),
            )
            code_task = _timed_context_call(
                "requirement_code_links_ms",
                _load_requirement_code_context(
                    db_session_factory,
                    effective,
                    _seed_identifiers(center),
                    limit=limit_value,
                ),
            )
            revisions_task = _timed_context_call(
                "source_revisions_ms",
                _fetch_source_revisions(service_client, principal, effective, db_session_factory),
            )
            graph_result, code_result, revisions_result = await asyncio.gather(
                graph_task, code_task, revisions_task
            )
            graph = graph_result if isinstance(graph_result, dict) else {}
            code_data = code_result if isinstance(code_result, dict) else {}
            source_revisions = revisions_result if isinstance(revisions_result, dict) else {}
            payload = _build_context_payload(
                effective,
                node_id=target_id,
                depth=depth_value,
                detail_level=level,
                center=center,
                graph=graph,
                code_result=code_data,
                source_revisions=source_revisions,
                timings=timings,
                warnings=warnings,
            )

            def _refresh_context_metadata(
                obj: dict[str, Any], *, max_chars: int | None = None
            ) -> dict[str, Any]:
                final_items = [
                    item for item in (obj.get("items") or []) if isinstance(item, dict)
                ]
                groups_refreshed: dict[str, int] = {}
                for item in final_items:
                    key_type = str(item.get("node_type") or "Unknown")
                    groups_refreshed[key_type] = groups_refreshed.get(key_type, 0) + 1
                obj["groups"] = groups_refreshed
                obj["total"] = len(final_items)
                meta = obj.get("code_links")
                if isinstance(meta, dict):
                    code_items = [
                        item
                        for item in final_items
                        if item.get("node_type") == "CodeModule" and item.get("link_type")
                    ]
                    meta["returned"] = len(code_items)
                    total_links = int(meta.get("total") or 0)
                    meta["truncated"] = total_links > len(code_items)
                center_obj = obj.get("center")
                collections_for_refs: list[list[dict[str, Any]]] = []
                if isinstance(center_obj, dict):
                    collections_for_refs.append([center_obj])
                collections_for_refs.append(final_items)
                refs = _collect_evidence_refs(collections_for_refs)
                if max_chars is not None:
                    while refs and json_size({**obj, "evidence_refs": refs}) > max_chars:
                        refs.pop()
                obj["evidence_refs"] = refs
                if isinstance(obj.get("budget_used"), dict):
                    for _ in range(3):
                        size = json_size(obj)
                        if obj["budget_used"].get("chars") == size:
                            break
                        obj["budget_used"]["chars"] = size
                if max_chars is not None:
                    for _ in range(20):
                        size = json_size(obj)
                        if size <= max_chars:
                            break
                        if obj.get("evidence_refs"):
                            obj["evidence_refs"].pop()
                            continue
                        warnings_out = obj.get("warnings")
                        if isinstance(warnings_out, list) and len(warnings_out) > 1:
                            for idx, item in enumerate(warnings_out):
                                if "response_budget_truncated" not in str(item):
                                    warnings_out.pop(idx)
                                    break
                            else:
                                warnings_out.pop()
                            continue
                        break
                    if isinstance(obj.get("budget_used"), dict):
                        for _ in range(3):
                            size = json_size(obj)
                            if obj["budget_used"].get("chars") == size:
                                break
                            obj["budget_used"]["chars"] = size
                return obj

            budget_chars = response_budget_chars()
            payload = _refresh_context_metadata(payload, max_chars=budget_chars)
            if json_size(payload) > budget_chars:
                original_items_total = int(
                    ((payload.get("section_counts") or {}).get("items") or {}).get(
                        "total", len(payload.get("items") or [])
                    )
                    or 0
                )
                payload["evidence_refs"] = []
                payload = enforce_budget(
                    payload, max_chars=budget_chars, min_keep={"items": 1}
                )
                if isinstance(payload, dict):
                    payload = _refresh_context_metadata(payload, max_chars=budget_chars)
                    returned_items = len(payload.get("items") or [])
                    section_counts = payload.get("section_counts")
                    if isinstance(section_counts, dict) and "items" in section_counts:
                        section_counts["items"] = {
                            "total": original_items_total,
                            "returned": returned_items,
                            "omitted": max(0, original_items_total - returned_items),
                        }
                        omitted = max(0, original_items_total - returned_items)
                        if omitted > 0:
                            payload.setdefault("omitted_sections", {})["items"] = omitted
                            payload["truncated"] = True
                            payload["budget_truncated"] = True
                            warnings_out = list(payload.get("warnings") or [])
                            if not any(
                                "response_budget_truncated" in str(item)
                                for item in warnings_out
                            ):
                                warnings_out.append(
                                    "response_budget_truncated: 上下文超出预算已截断；可减小 limit 或 depth"
                                )
                            payload["warnings"] = warnings_out[:10]
                    payload = _refresh_context_metadata(payload, max_chars=budget_chars)
            detail["returned"] = len(payload.get("items") or [])
            detail["code_links"] = len(payload.get("code_links") or {})
            detail["truncated"] = bool(payload.get("truncated"))
            return _ok(tool_name, args, started, payload, key, effective,
                detail=detail,
                returned_count=len(payload.get("items") or []),
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
            target_lower = str(module).strip().lower()
            selected_id = ""
            try:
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
            except Exception:  # noqa: BLE001 - 列表失败时回退语义检索
                listed = {}
            candidates: list[dict[str, Any]] = []
            listed_items = _as_list(listed.get("items") if isinstance(listed, dict) else [])
            for item in listed_items:
                if not isinstance(item, dict):
                    continue
                if str(item.get("type") or item.get("node_type") or "") != "ModuleProfile":
                    continue
                props = _as_dict(item.get("properties"))
                if props.get("module_kind") == "code_directory":
                    continue
                candidates.append(item)
            for item in candidates:
                props = _as_dict(item.get("properties"))
                name = str(props.get("module_name") or item.get("title") or "").strip()
                if name.lower() == target_lower:
                    selected_id = str(item.get("node_id") or item.get("id") or "")
                    break
            if not selected_id:
                substring_matches: list[tuple[int, str, str]] = []
                for item in candidates:
                    props = _as_dict(item.get("properties"))
                    name = str(props.get("module_name") or item.get("title") or "").strip()
                    if target_lower and target_lower in name.lower():
                        substring_matches.append(
                            (
                                len(name),
                                name.lower(),
                                str(item.get("node_id") or item.get("id") or ""),
                            )
                        )
                substring_matches = [match for match in substring_matches if match[2]]
                if substring_matches:
                    selected_id = sorted(substring_matches)[0][2]
            if selected_id:
                return (
                    await service_client.get_knowledge_node(principal, selected_id),
                    "module_lookup",
                )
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
        files: list[str] | None = None,
        changed_files: list[str] | None = None,
        depth: int = 1,
        limit: int = DEFAULT_IMPACT_LIMIT,
        detail_level: str = "summary",
    ) -> dict:
        """组合知识关系图、代码依赖图与需求-代码追踪关系分析影响范围。

        支持需求/知识/模块起点，也支持仅传入 files/changed_files 的代码变更模式。
        """
        tool_name = "analyze_impact_scope"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "requirement_id": requirement_id,
            "node_id": node_id,
            "module": module,
            "query": query,
            "files": files,
            "changed_files": changed_files,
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
            timings: dict[str, int] = {}
            raw_requested_files = [
                str(item).strip()
                for item in [*(files or []), *(changed_files or [])]
                if str(item).strip()
            ]
            requested_files = [
                item for item in raw_requested_files if _looks_like_code_path(item)
            ]
            ignored_non_paths = [
                item for item in raw_requested_files if not _looks_like_code_path(item)
            ]
            if ignored_non_paths:
                warnings.append(
                    f"ignored_non_path_files: {len(ignored_non_paths)} 项输入不是代码文件路径，已忽略"
                )
            changed_file_list = list(dict.fromkeys(requested_files))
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
            has_seed_input = any(
                value not in (None, "") for value in (requirement_id, node_id, module, query)
            )
            if not has_seed_input and not changed_file_list:
                raise ValueError(
                    "requirement_id / node_id / module / query / files / changed_files 至少提供一个"
                )
            seed: dict[str, Any] | None = None
            seed_source = "changed_files"
            seed_id = ""
            identifiers: list[str] = []
            seed_module_paths: list[str] = []
            seed_related_requirements: list[str] = []
            resolved_related_requirements: dict[str, dict[str, Any]] = {}
            seed_is_module = False
            if has_seed_input:
                t_seed = time.perf_counter()
                seed, seed_source = await _resolve_impact_seed(
                    service_client,
                    principal,
                    effective,
                    requirement_id=requirement_id,
                    node_id=node_id,
                    module=module,
                    query=query,
                )
                timings["seed_resolve"] = int((time.perf_counter() - t_seed) * 1000)
                if str(seed.get("project_id") or "") != effective:
                    raise MCPIdentityError(
                        "MCP_PROJECT_FORBIDDEN",
                        "种子节点不属于当前 Key 绑定项目",
                        status_code=403,
                    )
                seed_id = str(seed.get("node_id") or seed.get("id") or "")
                identifiers = _seed_identifiers(seed)
                seed_is_module = (
                    seed_source == "module_lookup"
                    or str(seed.get("node_type") or seed.get("type") or "") == "ModuleProfile"
                )
                if seed_is_module:
                    seed_props = _as_dict(seed.get("properties"))
                    seed_src = _item_source(seed)
                    raw_paths: list[Any] = _as_list(seed_props.get("paths"))
                    seed_refs: list[Any] = _as_list(seed_src.get("code_refs"))
                    seed_code_ref = seed_src.get("code_ref")
                    if isinstance(seed_code_ref, dict):
                        seed_refs.append(seed_code_ref)
                    for ref in seed_refs:
                        if isinstance(ref, dict) and ref.get("file_path"):
                            raw_paths.append(ref["file_path"])
                    for raw_path in raw_paths:
                        path_text = str(raw_path or "").strip()
                        if path_text and path_text not in seed_module_paths:
                            seed_module_paths.append(path_text)
                    raw_related = _as_list(seed_props.get("related_requirements"))
                    for raw_key in raw_related:
                        key_text = str(raw_key or "").strip()
                        if key_text and key_text not in identifiers:
                            identifiers.append(key_text)
                        if key_text and key_text not in seed_related_requirements:
                            seed_related_requirements.append(key_text)
                    if seed_related_requirements:
                        requirement_nodes: list[dict[str, Any]] = []
                        try:
                            req_listing = await service_client.list_knowledge(
                                principal,
                                effective,
                                params={
                                    "project_id": effective,
                                    "node_type": "Requirement",
                                    "status": "approved",
                                    "limit": 200,
                                },
                            )
                            req_items = _as_list(
                                req_listing.get("items")
                                if isinstance(req_listing, dict)
                                else []
                            )
                            requirement_nodes = [
                                item for item in req_items if isinstance(item, dict)
                            ]
                        except Exception:  # noqa: BLE001 - 需求解析失败不阻断
                            requirement_nodes = []
                        def _requirement_version(value: str) -> int:
                            prefix, sep, suffix = value.rpartition(":v")
                            if sep and prefix and suffix.isdigit():
                                return int(suffix)
                            return 0

                        candidate_rows: list[tuple[dict[str, Any], str, set[str]]] = []
                        for candidate in requirement_nodes:
                            if not isinstance(candidate, dict):
                                continue
                            props = _as_dict(candidate.get("properties"))
                            src = _item_source(candidate)
                            req_key = str(candidate.get("requirement_key") or "")
                            values = {
                                str(value)
                                for value in (
                                    req_key,
                                    props.get("external_id"),
                                    props.get("source_doc"),
                                    src.get("document_id"),
                                    src.get("source_ref"),
                                    src.get("requirement_key"),
                                )
                                if value not in (None, "")
                            }
                            candidate_rows.append((candidate, req_key, values))
                        for raw_key in seed_related_requirements:
                            base_key = _requirement_identity_base(raw_key)
                            matched_node: dict[str, Any] | None = None
                            # 先精确匹配版本化 requirement_key / external_id / document_id。
                            for candidate, _req_key, values in candidate_rows:
                                if raw_key in values:
                                    matched_node = candidate
                                    break
                            if matched_node is None and base_key:
                                # 回退到稳定身份匹配多版本时，选择版本号最大的节点。
                                fallback_matches = [
                                    (candidate, req_key)
                                    for candidate, req_key, values in candidate_rows
                                    if base_key in values
                                    or _requirement_identity_base(req_key) == base_key
                                    or req_key.startswith(f"{base_key}:")
                                ]
                                if fallback_matches:
                                    fallback_matches.sort(
                                        key=lambda pair: (
                                            _requirement_version(pair[1]),
                                            pair[1],
                                        ),
                                        reverse=True,
                                    )
                                    matched_node = fallback_matches[0][0]
                            if matched_node is None:
                                continue
                            resolved_related_requirements[raw_key] = matched_node
                            for value in (
                                matched_node.get("node_id") or matched_node.get("id"),
                                matched_node.get("requirement_key"),
                            ):
                                ident = str(value or "").strip()
                                if ident and ident not in identifiers:
                                    identifiers.append(ident)

            seen_ids = {seed_id} if seed_id else set()
            graph: dict[str, Any] = {}
            uncertain: list[dict[str, Any]] = []
            source_revisions: dict[str, Any] = {}

            async def _timed(label: str, coro: Any) -> Any:
                t0 = time.perf_counter()
                try:
                    return await coro
                except Exception as exc:  # noqa: BLE001
                    return exc
                finally:
                    timings[label] = int((time.perf_counter() - t0) * 1000)

            async def _load_graph() -> dict[str, Any]:
                if not seed_id:
                    return {}
                return await service_client.graph_traverse(
                    principal,
                    project_id=effective,
                    node_id=seed_id,
                    depth=depth_value,
                    limit=limit_value,
                )

            async def _load_uncertain() -> list[dict[str, Any]]:
                if not seed or not seed.get("title"):
                    return []
                try:
                    try:
                        related_search = await service_client.query_knowledge(
                            effective,
                            str(seed.get("title"))[:200],
                            knowledge_types=None,
                            top_k=5,
                            principal=principal,
                            skip_rerank=True,
                        )
                    except TypeError:
                        related_search = await service_client.query_knowledge(
                            effective,
                            str(seed.get("title"))[:200],
                            knowledge_types=None,
                            top_k=5,
                            principal=principal,
                        )
                except Exception as exc:  # noqa: BLE001 - 辅助候选失败不阻断
                    warnings.append(f"语义候选检索失败: {type(exc).__name__}")
                    return []
                items: list[dict[str, Any]] = []
                excluded = set(seen_ids)
                for item in related_search.get("fused") or []:
                    if not isinstance(item, dict):
                        continue
                    item_id = str(item.get("node_id") or item.get("id") or "")
                    if not item_id or item_id in excluded:
                        continue
                    excluded.add(item_id)
                    projected = _format_node_item(item, "summary")
                    projected["classification"] = "potential"
                    projected["source"] = "semantic_search"
                    items.append(projected)
                return items

            if seed_id:
                graph_result, uncertain_result, revisions_result = await asyncio.gather(
                    _timed("graph_traverse", _load_graph()),
                    _timed("uncertain_search", _load_uncertain()),
                    _timed(
                        "source_revisions",
                        _fetch_source_revisions(service_client, principal, effective, db_session_factory),
                    ),
                )
            else:
                revisions_result = await _timed(
                    "source_revisions",
                    _fetch_source_revisions(service_client, principal, effective, db_session_factory),
                )
                graph_result, uncertain_result = {}, []
            if isinstance(graph_result, dict):
                graph = graph_result
            elif isinstance(graph_result, Exception):
                warnings.append(f"知识关系图查询失败: {type(graph_result).__name__}")
            if isinstance(uncertain_result, list):
                uncertain = uncertain_result
            if isinstance(revisions_result, dict):
                source_revisions = revisions_result

            graph_items = [i for i in (graph.get("items") or []) if isinstance(i, dict)]
            direct_requirements: list[dict[str, Any]] = []
            indirect_requirements: list[dict[str, Any]] = []
            related_knowledge: list[dict[str, Any]] = []
            historical_issues: list[dict[str, Any]] = []
            explicit_file_paths: list[str] = [*changed_file_list]
            reference_file_paths: list[str] = [
                p for p in seed_module_paths if p not in explicit_file_paths
            ]
            for item in graph_items:
                item_id = str(item.get("node_id") or item.get("id") or "")
                if not item_id or item_id in seen_ids:
                    continue
                seen_ids.add(item_id)
                node_type = str(item.get("node_type") or item.get("type") or "")
                item_depth = item.get("depth")
                projected = _format_node_item(item, level)
                original_source = (
                    item.get("source")
                    if isinstance(item.get("source"), dict)
                    else item.get("node_source")
                )
                if isinstance(original_source, dict) and original_source:
                    projected["node_source"] = copy.deepcopy(original_source)
                projected["classification"] = "derived"
                projected["classification_source"] = "knowledge_graph"
                projected["source"] = "knowledge_graph"
                projected["graph_evidence"] = {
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
                    # 仅 1 跳（depth<=1）属于直接关联需求；depth>=2 是间接需求。
                    try:
                        depth_num = int(float(str(item_depth)))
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
                    snippet_props = _as_dict(item.get("properties"))
                    file_path = str(
                        snippet_props.get("file_path") or snippet_props.get("path") or ""
                    ).strip()
                    if file_path and file_path not in explicit_file_paths and file_path not in reference_file_paths:
                        reference_file_paths.append(file_path)
            filtered_uncertain: list[dict[str, Any]] = []
            for candidate in uncertain:
                cand_id = str(candidate.get("id") or candidate.get("node_id") or "")
                if cand_id and cand_id in seen_ids:
                    continue
                if cand_id:
                    seen_ids.add(cand_id)
                filtered_uncertain.append(candidate)
            uncertain = filtered_uncertain

            code_impact: dict[str, Any] = {
                "direct": [],
                "indirect": [],
                "legacy": [],
                "warnings": [],
                "truncated": False,
            }
            if db_session_factory is not None:
                t_code = time.perf_counter()
                code_impact = await asyncio.to_thread(
                    mcp_project_data.read_code_impact,
                    db_session_factory,
                    effective,
                    file_paths=explicit_file_paths,
                    reference_paths=reference_file_paths,
                    requirement_identifiers=identifiers,
                    depth=depth_value,
                    limit=limit_value,
                )
                timings["code_impact"] = int((time.perf_counter() - t_code) * 1000)
                warnings.extend(str(w) for w in (code_impact.get("warnings") or []))
            else:
                warnings.append("代码依赖/需求代码关联数据源不可用，仅返回知识关系图结果")

            raw_direct = [
                entry for entry in (code_impact.get("direct") or []) if isinstance(entry, dict)
            ]
            direct_code = [
                entry
                for entry in raw_direct
                if str(entry.get("classification") or "candidate") in {"confirmed", "derived"}
            ]
            low_confidence_code: list[dict[str, Any]] = []
            seen_low_modules: set[str] = set()
            for entry in [
                *[e for e in raw_direct if str(e.get("classification") or "candidate") == "candidate"],
                *[e for e in (code_impact.get("legacy") or []) if isinstance(e, dict)],
            ]:
                module_key = str(entry.get("code_module_id") or "")
                if module_key and module_key in seen_low_modules:
                    continue
                if module_key:
                    seen_low_modules.add(module_key)
                low_confidence_code.append(entry)
            indirect_code = [
                entry for entry in (code_impact.get("indirect") or []) if isinstance(entry, dict)
            ]
            for entry in indirect_code:
                entry.setdefault("classification", "derived")
            for entry in direct_code:
                entry.setdefault("classification", "derived")

            if not seed_id:
                # 代码变更模式：从受影响 CodeModule 反查关联需求（新模型 RequirementCodeLink）。
                direct_module_ids = [str(e.get("code_module_id")) for e in direct_code if e.get("code_module_id")]
                indirect_module_ids = [
                    str(e.get("code_module_id")) for e in indirect_code if e.get("code_module_id")
                ]
                if db_session_factory is not None and (direct_module_ids or indirect_module_ids):
                    t_req = time.perf_counter()
                    direct_req_result, indirect_req_result = await asyncio.gather(
                        asyncio.to_thread(
                            mcp_project_data.read_requirement_links_for_modules,
                            db_session_factory,
                            effective,
                            direct_module_ids,
                            limit=limit_value,
                        ),
                        asyncio.to_thread(
                            mcp_project_data.read_requirement_links_for_modules,
                            db_session_factory,
                            effective,
                            indirect_module_ids,
                            limit=limit_value,
                        ),
                    )
                    timings["linked_requirements"] = int((time.perf_counter() - t_req) * 1000)
                    for entry in direct_req_result.get("items") or []:
                        if isinstance(entry, dict):
                            entry["module_impact"] = "direct"
                            direct_requirements.append(entry)
                    for entry in indirect_req_result.get("items") or []:
                        if isinstance(entry, dict):
                            entry["module_impact"] = "indirect"
                            if entry.get("classification") == "confirmed":
                                entry["classification"] = "derived"
                            indirect_requirements.append(entry)
                if not direct_code and not indirect_code:
                    warnings.append("changed_files_not_matched: 未匹配到变更文件对应的代码模块")
            elif seed_is_module:
                # 模块起点：用受影响代码模块反查需求，并补全 ModuleProfile.related_requirements。
                direct_module_ids = [
                    str(e.get("code_module_id")) for e in direct_code if e.get("code_module_id")
                ]
                indirect_module_ids = [
                    str(e.get("code_module_id")) for e in indirect_code if e.get("code_module_id")
                ]
                existing_req_keys: set[str] = set()
                existing_req_ids: set[str] = set()
                existing_req_bases: set[str] = set()

                def _remember_requirement(entry: dict[str, Any]) -> None:
                    req_id_value = str(entry.get("id") or entry.get("node_id") or "").strip()
                    req_key_value = str(entry.get("requirement_key") or "").strip()
                    if req_id_value:
                        existing_req_ids.add(req_id_value)
                    if req_key_value:
                        existing_req_keys.add(req_key_value)
                    for value in (req_key_value, req_id_value):
                        base = _requirement_identity_base(value)
                        if base:
                            existing_req_bases.add(base)

                for entry in direct_requirements:
                    if isinstance(entry, dict):
                        _remember_requirement(entry)
                direct_req_items: list[dict[str, Any]] = []
                indirect_req_items: list[dict[str, Any]] = []
                if db_session_factory is not None and (
                    direct_module_ids or indirect_module_ids
                ):
                    t_req = time.perf_counter()
                    direct_req_result, indirect_req_result = await asyncio.gather(
                        asyncio.to_thread(
                            mcp_project_data.read_requirement_links_for_modules,
                            db_session_factory,
                            effective,
                            direct_module_ids,
                            limit=limit_value,
                        ),
                        asyncio.to_thread(
                            mcp_project_data.read_requirement_links_for_modules,
                            db_session_factory,
                            effective,
                            indirect_module_ids,
                            limit=limit_value,
                        ),
                    )
                    timings["linked_requirements"] = int((time.perf_counter() - t_req) * 1000)
                    direct_req_items = [
                        entry
                        for entry in (direct_req_result.get("items") or [])
                        if isinstance(entry, dict)
                    ]
                    indirect_req_items = [
                        entry
                        for entry in (indirect_req_result.get("items") or [])
                        if isinstance(entry, dict)
                    ]

                def _resolved_title_for(req_key: str) -> str:
                    base = _requirement_identity_base(req_key)
                    for node in resolved_related_requirements.values():
                        node_key = str(node.get("requirement_key") or "")
                        if node_key == req_key or (
                            base and _requirement_identity_base(node_key) == base
                        ):
                            return str(node.get("title") or "")
                    return ""

                def _is_known_requirement(entry: dict[str, Any]) -> bool:
                    req_id_value = str(entry.get("id") or entry.get("node_id") or "").strip()
                    req_key_value = str(entry.get("requirement_key") or "").strip()
                    base = _requirement_identity_base(req_key_value or req_id_value)
                    return (
                        (req_id_value and req_id_value in existing_req_ids)
                        or (req_key_value and req_key_value in existing_req_keys)
                        or (bool(base) and base in existing_req_bases)
                    )

                for entry in direct_req_items:
                    if _is_known_requirement(entry):
                        continue
                    entry["module_impact"] = "direct"
                    resolved_title = _resolved_title_for(
                        str(entry.get("requirement_key") or entry.get("id") or "")
                    )
                    if resolved_title:
                        entry["title"] = resolved_title
                    direct_requirements.append(entry)
                    _remember_requirement(entry)
                for entry in indirect_req_items:
                    if _is_known_requirement(entry):
                        continue
                    entry["module_impact"] = "indirect"
                    if entry.get("classification") == "confirmed":
                        entry["classification"] = "derived"
                    resolved_title = _resolved_title_for(
                        str(entry.get("requirement_key") or entry.get("id") or "")
                    )
                    if resolved_title:
                        entry["title"] = resolved_title
                    indirect_requirements.append(entry)
                    _remember_requirement(entry)
                for req_key in seed_related_requirements:
                    resolved_node = resolved_related_requirements.get(req_key)
                    if resolved_node:
                        node_id = str(
                            resolved_node.get("node_id") or resolved_node.get("id") or ""
                        ).strip()
                        actual_key = str(
                            resolved_node.get("requirement_key") or req_key
                        ).strip()
                        title = str(resolved_node.get("title") or actual_key)
                        synthetic = {
                            "id": node_id or actual_key,
                            "node_id": node_id or None,
                            "node_type": "Requirement",
                            "title": title,
                            "requirement_key": actual_key,
                            "classification": "derived",
                            "confidence": 0.8,
                            "source": "module_profile_related_requirements",
                            "module_impact": "direct",
                            "evidence": "ModuleProfile.related_requirements 关联需求",
                        }
                    else:
                        synthetic = {
                            "id": req_key,
                            "node_type": "Requirement",
                            "title": req_key,
                            "requirement_key": req_key,
                            "classification": "derived",
                            "confidence": 0.8,
                            "source": "module_profile_related_requirements",
                            "module_impact": "direct",
                            "evidence": "ModuleProfile.related_requirements 关联需求",
                        }
                    if _is_known_requirement(synthetic):
                        continue
                    direct_requirements.append(synthetic)
                    _remember_requirement(synthetic)

            truncated = (
                bool(graph.get("truncated"))
                or bool(code_impact.get("truncated"))
                or int(code_impact.get("legacy_total") or 0) > len(code_impact.get("legacy") or [])
                or bool(uncertain and len(uncertain) >= 5)
            )
            if level == "summary":
                direct_code = [_slim_code_impact_item(entry) for entry in direct_code]
                indirect_code = [_slim_code_impact_item(entry) for entry in indirect_code]
                low_confidence_code = [
                    _slim_code_impact_item(entry) for entry in low_confidence_code
                ]
                direct_requirements = [
                    _slim_requirement_impact_item(entry)
                    for entry in direct_requirements
                    if isinstance(entry, dict)
                ]
                indirect_requirements = [
                    _slim_requirement_impact_item(entry)
                    for entry in indirect_requirements
                    if isinstance(entry, dict)
                ]

            payload: dict[str, Any] = {
                "project_id": effective,
                "mode": "knowledge_seed" if seed_id else "code_change",
                "seed": _format_node_item(seed, level) if seed else None,
                "seed_source": seed_source,
                "changed_files": changed_file_list,
                "direct_requirements": direct_requirements,
                "indirect_requirements": indirect_requirements,
                "related_knowledge": related_knowledge,
                "direct_code": direct_code,
                "indirect_code": indirect_code,
                "low_confidence_code": low_confidence_code,
                "historical_issues": historical_issues,
                "uncertain_candidates": uncertain,
                "source_revisions": source_revisions,
                "partial": bool(warnings or truncated),
                "truncated": truncated,
                "detail_level": level,
                "warnings": list(dict.fromkeys(warnings))[:10],
            }
            section_keys = (
                "direct_code",
                "indirect_code",
                "low_confidence_code",
                "direct_requirements",
                "indirect_requirements",
                "related_knowledge",
                "historical_issues",
                "uncertain_candidates",
            )
            shrink_keys = (
                "uncertain_candidates",
                "related_knowledge",
                "historical_issues",
                "indirect_requirements",
                "low_confidence_code",
                "indirect_code",
                "direct_requirements",
                "direct_code",
            )

            def _summary(obj: dict[str, Any]) -> dict[str, int]:
                return {key: len(obj.get(key) or []) for key in section_keys}

            max_chars = response_budget_chars()
            min_keep = {
                "direct_code": (
                    min(len(direct_code), 12, max(1, max_chars // 700))
                    if direct_code
                    else 0
                ),
                "indirect_code": (
                    min(len(indirect_code), 6, max(1, max_chars // 1400))
                    if indirect_code
                    else 0
                ),
                "direct_requirements": 1 if direct_requirements else 0,
            }
            initial_totals = {
                section_key: len(payload.get(section_key) or [])
                for section_key in section_keys
            }
            timings["total_before_budget"] = int((time.perf_counter() - started) * 1000)
            if max_chars <= 3072:
                payload["source_revisions"] = {}
                payload["retrieval_timing_ms"] = {
                    "total_before_budget": timings["total_before_budget"]
                }
            else:
                payload["retrieval_timing_ms"] = timings
            for _ in range(4):
                payload["summary"] = _summary(payload)
                payload = budget_with_sections(
                    payload,
                    max_chars=max_chars,
                    shrink_keys=shrink_keys,
                    min_keep=min_keep,
                    section_keys=section_keys,
                    truncation_warning="response_budget_truncated",
                )
                if json_size(payload) <= max_chars:
                    break

            # evidence_refs 仅从最终保留区段生成，再按预算裁剪，避免引用被省略候选。
            recomputed_refs = _collect_evidence_refs(
                [
                    payload.get("direct_requirements") or [],
                    payload.get("indirect_requirements") or [],
                    payload.get("related_knowledge") or [],
                    payload.get("historical_issues") or [],
                    payload.get("uncertain_candidates") or [],
                ],
                limit=8,
            )
            total_refs = len(recomputed_refs)
            payload["evidence_refs"] = list(recomputed_refs)
            totals_for_meta = dict(initial_totals)
            existing_counts = payload.get("section_counts")
            if isinstance(existing_counts, dict):
                for section_key in section_keys:
                    meta_entry = existing_counts.get(section_key)
                    if isinstance(meta_entry, dict):
                        try:
                            totals_for_meta[section_key] = max(
                                totals_for_meta.get(section_key, 0),
                                int(meta_entry.get("total") or 0),
                            )
                        except (TypeError, ValueError):
                            continue

            def _refresh_impact_meta() -> None:
                payload["summary"] = {
                    key: int(totals_for_meta.get(key, 0) or 0) for key in section_keys
                }
                counts: dict[str, dict[str, int]] = {}
                payload["section_counts"] = counts
                omitted_sections_obj: dict[str, int] = {}
                payload["omitted_sections"] = omitted_sections_obj
                for section_key in section_keys:
                    total_value = int(totals_for_meta.get(section_key, 0) or 0)
                    returned_value = len(payload.get(section_key) or [])
                    omitted_value = max(0, total_value - returned_value)
                    if total_value > 0 or returned_value > 0:
                        counts[section_key] = {
                            "total": total_value,
                            "returned": returned_value,
                            "omitted": omitted_value,
                        }
                    if omitted_value > 0:
                        omitted_sections_obj[section_key] = omitted_value
                refs_list = _as_list(payload.get("evidence_refs"))
                if total_refs > 0 or refs_list:
                    counts["evidence_refs"] = {
                        "total": total_refs,
                        "returned": len(refs_list),
                        "omitted": max(0, total_refs - len(refs_list)),
                    }
                if len(refs_list) < total_refs:
                    omitted_sections_obj["evidence_refs"] = total_refs - len(refs_list)
                if payload.get("truncated") or payload.get("budget_truncated"):
                    warnings_out = payload.get("warnings")
                    if not isinstance(warnings_out, list):
                        warnings_out = []
                        payload["warnings"] = warnings_out
                    if not any(
                        "response_budget_truncated" in str(item) for item in warnings_out
                    ):
                        warnings_out.append("response_budget_truncated")

            def _pop_secondary_warning() -> bool:
                warnings_out = payload.get("warnings")
                if not isinstance(warnings_out, list) or not warnings_out:
                    return False
                for idx, item in enumerate(warnings_out):
                    if "response_budget_truncated" not in str(item):
                        warnings_out.pop(idx)
                        return True
                if len(warnings_out) > 1:
                    warnings_out.pop()
                    return True
                return False

            def _truncate_core_value(value: Any, limit: int) -> Any:
                if isinstance(value, str):
                    return value if len(value) <= limit else value[: max(0, limit - 1)] + "…"
                if isinstance(value, list):
                    return [_truncate_core_value(item, limit) for item in value]
                if isinstance(value, dict):
                    return {
                        key: (
                            item
                            if is_protected_string_key(key)
                            else _truncate_core_value(item, limit)
                        )
                        for key, item in value.items()
                    }
                return value

            core_min_keep = {
                "direct_code": 1 if initial_totals.get("direct_code", 0) > 0 else 0,
                "indirect_code": 1 if initial_totals.get("indirect_code", 0) > 0 else 0,
                "direct_requirements": (
                    1 if initial_totals.get("direct_requirements", 0) > 0 else 0
                ),
            }
            payload["partial"] = bool(
                warnings
                or payload.get("truncated")
                or payload.get("budget_truncated")
            )
            _refresh_impact_meta()
            for _ in range(200):
                budget_meta = payload.get("budget_used")
                if not isinstance(budget_meta, dict):
                    budget_meta = {"chars": 0, "budget_chars": max_chars}
                    payload["budget_used"] = budget_meta
                size = json_size(payload)
                if budget_meta.get("chars") != size:
                    budget_meta["chars"] = size
                    continue
                if size <= max_chars:
                    break
                if payload.get("evidence_refs"):
                    payload["evidence_refs"].pop()
                    _refresh_impact_meta()
                    continue
                if _pop_secondary_warning():
                    continue
                optional_dropped = False
                for optional_key in (
                    "retrieval_timing_ms",
                    "source_revisions",
                    "budget_omitted_keys",
                ):
                    optional_value = payload.get(optional_key)
                    if optional_value:
                        if isinstance(optional_value, dict):
                            payload[optional_key] = {}
                        elif isinstance(optional_value, list):
                            payload[optional_key] = []
                        else:
                            payload[optional_key] = None
                        optional_dropped = True
                        break
                if optional_dropped:
                    continue
                progressed = False
                for section_key in shrink_keys:
                    section_list = payload.get(section_key)
                    if not isinstance(section_list, list) or not section_list:
                        continue
                    if len(section_list) <= core_min_keep.get(section_key, 0):
                        continue
                    section_list.pop()
                    payload["truncated"] = True
                    payload["budget_truncated"] = True
                    payload["partial"] = True
                    _refresh_impact_meta()
                    progressed = True
                    break
                if progressed:
                    continue
                # 核心区段各保留 1 条仍超预算时，先逐级截断核心条目长字符串字段。
                for limit in (120, 60, 30, 16, 8):
                    changed_core = False
                    for core_key in core_min_keep:
                        current = payload.get(core_key)
                        if isinstance(current, list) and current:
                            truncated_value = _truncate_core_value(current, limit)
                            if truncated_value != current:
                                payload[core_key] = truncated_value
                                changed_core = True
                    if changed_core:
                        _refresh_impact_meta()
                        progressed = True
                        break
                if progressed:
                    continue
                # 极端预算下最后才按收缩优先级丢弃核心区段最后一条。
                for section_key in shrink_keys:
                    section_list = payload.get(section_key)
                    if isinstance(section_list, list) and section_list:
                        section_list.pop()
                        payload["truncated"] = True
                        payload["budget_truncated"] = True
                        payload["partial"] = True
                        _refresh_impact_meta()
                        progressed = True
                        break
                if progressed:
                    continue
                break
            final_direct_code = payload.get("direct_code") or []
            final_indirect_code = payload.get("indirect_code") or []
            detail = {
                "seed_id": seed_id or None,
                "seed_source": seed_source,
                "mode": payload.get("mode"),
                "direct_code": len(final_direct_code),
                "indirect_code": len(final_indirect_code),
                "low_confidence_code": len(payload.get("low_confidence_code") or []),
                "knowledge_items": len(payload.get("related_knowledge") or [])
                + len(payload.get("direct_requirements") or [])
                + len(payload.get("indirect_requirements") or []),
                "partial": payload.get("partial"),
                "budget_truncated": bool(payload.get("budget_truncated")),
            }
            return _ok(tool_name, args, started, payload, key, effective,
                detail=detail,
                returned_count=sum(
                    len(payload.get(k) or [])
                    for k in (
                        *section_keys,
                    )
                ),
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
        source: dict | None = None,
        relation_type: str | None = None,
    ) -> dict:
        """提交单个/批量开发资产或知识候选（operation_id 幂等，默认进入待审）。

        source 支持结构化证据链：code_ref/code_refs、doc_ref/doc_refs、evidence；
        items 模式下每项也可自带 source（优先级：item.source > 共享 source > 顶层字段）。
        提供 requirement_id 时会校验当前项目 Requirement 节点，并为每个资产节点
        生成真实的关系边候选（默认 relates_to，可通过 relation_type 指定注册表合法边）。
        """
        tool_name = "propose_knowledge"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "operation_id": operation_id,
            "entity_type": entity_type,
            "title": title,
            "items": len(items or []),
            "file_path": file_path,
            "requirement_id": requirement_id,
            "relation_type": relation_type,
            "has_source": bool(source),
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            if not operation_id or not str(operation_id).strip():
                raise ValueError("operation_id 必填")
            relation_edge_type = str(relation_type or "relates_to").strip() or "relates_to"
            requirement_uuid: str | None = None
            if requirement_id not in (None, ""):
                from reqradar.knowledge_svc.knowledge.schema import (
                    SchemaValidationError,
                    validate_edge_endpoints,
                    validate_edge_type,
                )

                try:
                    validate_edge_type(relation_edge_type)
                except SchemaValidationError as exc:
                    raise ValueError(str(exc)) from exc
                requirement_uuid = str(requirement_id).strip()
                try:
                    requirement_node = await service_client.get_knowledge_node(
                        principal, requirement_uuid
                    )
                except Exception as exc:  # noqa: BLE001 - 明确映射为无效需求引用
                    raise ValueError(f"requirement_id 无效或不属于当前项目: {requirement_uuid}") from exc
                if (
                    str(requirement_node.get("project_id") or "") != effective
                    or str(requirement_node.get("node_type") or requirement_node.get("type") or "")
                    != "Requirement"
                    or str(requirement_node.get("status") or "approved") != "approved"
                    or bool(requirement_node.get("is_deleted"))
                ):
                    raise ValueError(
                        f"requirement_id 必须是当前项目内有效且未删除的 Requirement 节点: {requirement_uuid}"
                    )
                endpoint_validator = validate_edge_endpoints
            else:
                endpoint_validator = None
            if source is not None and not isinstance(source, dict):
                raise ValueError("source 必须为对象")
            shared_source: dict[str, Any] = dict(source or {})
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
            request_id = get_current_request_id() or None
            raw_items: list[dict] = []
            if items:
                for idx, raw in enumerate(items):
                    if not isinstance(raw, dict):
                        raise ValueError(f"items[{idx}] 必须为对象")
                    item_source = raw.get("source")
                    if item_source is not None and not isinstance(item_source, dict):
                        raise ValueError(f"items[{idx}].source 必须为对象")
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
            relation_refs: list[tuple[str, str]] = []

            async def _validated_code_ref(raw_ref: Any) -> dict[str, Any]:
                if isinstance(raw_ref, dict):
                    raw_ref = dict(raw_ref)
                    if not raw_ref.get("file_path") and file_path:
                        raw_ref["file_path"] = file_path
                    if not raw_ref.get("git_commit") and git_commit:
                        raw_ref["git_commit"] = git_commit
                return await asyncio.to_thread(
                    mcp_project_data.validate_code_ref,
                    db_session_factory,
                    effective,
                    raw_ref,
                )

            for idx, raw in enumerate(raw_items):
                entity_type = raw.get("entity_type")
                item_source = raw.get("source")
                item_properties = dict(raw.get("properties") or {})
                item_file_path = raw.get("file_path") or file_path
                item_line_range = raw.get("line_range") or line_range
                raw_title = raw.get("title")
                raw_content = raw.get("content") or ""
                if item_file_path and not item_properties.get("file_path"):
                    item_properties["file_path"] = str(item_file_path)
                if entity_type == "CodeSnippet":
                    if not item_properties.get("name") and raw_title:
                        item_properties["name"] = str(raw_title)
                    if not item_properties.get("responsibility") and raw_content:
                        item_properties["responsibility"] = str(raw_content)
                    if not item_properties.get("type"):
                        item_properties["type"] = "function"
                merged_source: dict[str, Any] = {}
                merged_source.update(source_extra)
                merged_source = _merge_item_source(
                    merged_source | shared_source,
                    item_source if isinstance(item_source, dict) else None,
                )
                merged_source["origin"] = "mcp"
                merged_source["agent_key_id"] = key.key_id
                if request_id:
                    merged_source["request_id"] = request_id
                raw_evidence = merged_source.get("evidence")
                if isinstance(raw_evidence, str) and raw_evidence.strip():
                    merged_source["evidence"] = [{"kind": "note", "excerpt": raw_evidence.strip()}]
                elif isinstance(raw_evidence, list):
                    normalized_evidence: list[dict[str, Any]] = []
                    for entry in raw_evidence:
                        if isinstance(entry, dict):
                            normalized_evidence.append(entry)
                        elif str(entry or "").strip():
                            normalized_evidence.append({"kind": "note", "excerpt": str(entry).strip()})
                    merged_source["evidence"] = normalized_evidence
                if isinstance(merged_source.get("code_ref"), dict) and item_line_range:
                    existing_code_ref = dict(merged_source["code_ref"])
                    if not existing_code_ref.get("line_start"):
                        match_ref_range = re.match(
                            r"^\s*(\d+)\s*[-~:]\s*(\d+)\s*$", str(item_line_range)
                        )
                        if match_ref_range:
                            existing_code_ref["line_start"] = int(match_ref_range.group(1))
                            existing_code_ref["line_end"] = int(match_ref_range.group(2))
                    merged_source["code_ref"] = existing_code_ref
                if (
                    item_file_path
                    and merged_source.get("code_ref") is None
                    and not merged_source.get("code_refs")
                ):
                    auto_ref: dict[str, Any] = {"file_path": str(item_file_path)}
                    commit_value = raw.get("git_commit") or git_commit
                    if commit_value:
                        auto_ref["git_commit"] = str(commit_value)
                    branch_value = raw.get("branch") or branch
                    if branch_value:
                        auto_ref["branch"] = str(branch_value)
                    if item_properties.get("name"):
                        auto_ref["qualified_name"] = str(item_properties.get("name"))
                    if item_properties.get("type"):
                        auto_ref["symbol_kind"] = str(item_properties.get("type"))
                    if item_line_range:
                        match_range = re.match(
                            r"^\s*(\d+)\s*[-~:]\s*(\d+)\s*$", str(item_line_range)
                        )
                        if match_range:
                            auto_ref["line_start"] = int(match_range.group(1))
                            auto_ref["line_end"] = int(match_range.group(2))
                    try:
                        merged_source["code_ref"] = await _validated_code_ref(auto_ref)
                    except Exception:  # noqa: BLE001 - 未索引路径仍保留原始 code_ref 供审批查看
                        merged_source["code_ref"] = auto_ref
                if "code_ref" in merged_source and merged_source.get("code_ref") is not None:
                    merged_source["code_ref"] = await _validated_code_ref(
                        merged_source.get("code_ref")
                    )
                if "code_refs" in merged_source and merged_source.get("code_refs") is not None:
                    raw_code_refs = merged_source.get("code_refs")
                    if not isinstance(raw_code_refs, list):
                        raise ValueError("source.code_refs 必须为数组")
                    deduped_raw_refs: list[Any] = []
                    seen_raw_refs: set[str] = set()
                    for raw_ref in raw_code_refs:
                        raw_key = json.dumps(
                            raw_ref, sort_keys=True, ensure_ascii=False, default=str
                        )
                        if raw_key in seen_raw_refs:
                            continue
                        seen_raw_refs.add(raw_key)
                        deduped_raw_refs.append(raw_ref)
                        if len(deduped_raw_refs) >= CODE_REFS_MAX_ITEMS:
                            break
                    validated_refs: list[dict[str, Any]] = []
                    for ref_index, raw_ref in enumerate(deduped_raw_refs):
                        try:
                            validated_refs.append(await _validated_code_ref(raw_ref))
                        except Exception as exc:  # noqa: BLE001 - 补充列表下标
                            raise ValueError(
                                f"source.code_refs[{ref_index}] 无效: {exc}"
                            ) from exc
                    merged_source["code_refs"] = validated_refs
                entity_type = raw.get("entity_type")
                item_ref = f"item-{idx}"
                node_payload: dict[str, Any] = {
                    "title": raw.get("title"),
                    "content": raw.get("content") or "",
                    "properties": item_properties,
                    "tags": raw.get("tags") or [],
                    "source": merged_source,
                }
                if requirement_uuid:
                    node_payload["ref"] = item_ref
                    try:
                        assert endpoint_validator is not None
                        endpoint_validator(
                            relation_edge_type, str(entity_type or ""), "Requirement"
                        )
                    except Exception as exc:  # noqa: BLE001
                        from reqradar.knowledge_svc.knowledge.schema import SchemaValidationError

                        if isinstance(exc, SchemaValidationError):
                            raise ValueError(str(exc)) from exc
                        raise ValueError(
                            f"资产类型 {entity_type!r} 与 Requirement 不兼容: {exc}"
                        ) from exc
                    relation_refs.append((item_ref, str(entity_type or "")))
                knowledge_items.append(
                    {
                        "item_type": "node",
                        "action": "create",
                        "entity_type": entity_type,
                        "payload": node_payload,
                    }
                )
            if requirement_uuid and relation_refs:
                for item_ref, _entity_type in relation_refs:
                    knowledge_items.append(
                        {
                            "item_type": "edge",
                            "action": "create",
                            "entity_type": relation_edge_type,
                            "payload": {
                                "from_ref": item_ref,
                                "to_ref": requirement_uuid,
                                "properties": {
                                    "relation_basis": "mcp_dev_attachment",
                                    "operation_id": str(operation_id),
                                    "request_id": request_id or "",
                                    "agent_key_id": key.key_id,
                                    **(
                                        {"git_commit": str(git_commit)}
                                        if git_commit not in (None, "")
                                        else {}
                                    ),
                                    **(
                                        {"file_path": str(file_path)}
                                        if file_path not in (None, "")
                                        else {}
                                    ),
                                },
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
            evidence_refs: list[dict[str, Any]] = []
            for knowledge_item in knowledge_items[:10]:
                item_payload = _as_dict(knowledge_item.get("payload"))
                item_source = _as_dict(item_payload.get("source"))
                for ref in _compact_evidence({"source": item_source}):
                    if len(evidence_refs) < 10:
                        evidence_refs.append(ref)
                for ref in _compact_code_refs({"source": item_source}):
                    if len(evidence_refs) < 10:
                        evidence_refs.append({"kind": "code_ref", **ref})
            payload: dict[str, Any] = {
                "project_id": effective,
                "operation_id": operation_id,
                "submission_id": result.get("submission_id"),
                "batch_id": result.get("batch_id"),
                "status": result.get("status"),
                "decision": result.get("decision"),
                "item_count": len(knowledge_items),
                "created_count": len(created),
                "created": created[:20],
                "source_summaries": [
                    source_summary(_as_dict(item.get("payload")).get("source"))
                    for item in knowledge_items[:20]
                ],
                "evidence_refs": evidence_refs,
            }
            hint = compact_conflict_hint(result.get("conflict_hint"))
            if hint:
                payload["conflict_hint"] = hint
            payload = enforce_budget(payload)
            return _ok(tool_name, args, started, payload, key, effective,
                detail={
                    "submission_id": payload.get("submission_id"),
                    "batch_id": payload.get("batch_id"),
                    "status": payload.get("status"),
                    "decision": payload.get("decision"),
                    "batch_type": batch_type,
                    "conflict": bool(hint and hint.get("has_conflict")),
                    "created_count": len(created),
                    "evidence_ref_count": len(evidence_refs),
                },
                returned_count=len(created),
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
        source: dict | None = None,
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
            "has_source": bool(source),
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
            if source is not None and not isinstance(source, dict):
                raise ValueError("source 必须为对象")
            if not any(
                value is not None
                for value in (title, content, properties_patch, tags_add, tags_remove, source)
            ):
                raise ValueError(
                    "至少提供一个变更字段：title/content/properties_patch/tags_add/tags_remove/source"
                )
            if properties_patch is not None and not isinstance(properties_patch, dict):
                raise ValueError("properties_patch 必须为对象")
            # 幂等查询先于节点版本校验：审批通过会递增节点版本，重放同一
            # operation_id 时应返回原批次，而不是因旧 expected_version 报冲突。
            existing_batch: dict | None = None
            try:
                existing_batch = await service_client.get_batch_by_operation(
                    principal, effective, operation_id
                )
            except Exception as exc:  # noqa: BLE001
                code = str(getattr(exc, "code", "") or "")
                if code not in {"BATCH_NOT_FOUND", "NODE_NOT_FOUND", "NOT_FOUND"}:
                    raise
            if existing_batch is not None:
                if str(existing_batch.get("project_id") or "") != effective:
                    raise MCPIdentityError(
                        "MCP_PROJECT_FORBIDDEN",
                        "operation_id 对应批次不属于当前 Key 绑定项目",
                        status_code=403,
                    )
                same_actor = str(existing_batch.get("submitted_by") or "") == str(
                    principal.actor_id
                )
                matches_update = any(
                    isinstance(item, dict)
                    and item.get("item_type") == "node"
                    and item.get("action") == "update"
                    and str((item.get("payload") or {}).get("node_id") or "").strip()
                    == str(node_id).strip()
                    for item in (existing_batch.get("items") or [])
                )
                if not (same_actor and matches_update):
                    if same_actor and existing_batch.get("batch_type") == "update_node":
                        raise ValueError(
                            "operation_id 已被用于其他更新请求，请更换 operation_id"
                        )
                    existing_batch = None
            if existing_batch is not None:
                status = existing_batch.get("status")
                replay_decision = (
                    "auto_approved"
                    if status == "approved"
                    and str(existing_batch.get("review_comment") or "").startswith(
                        "auto_approved"
                    )
                    else None
                )
                replay_payload = {
                    "project_id": effective,
                    "node_id": node_id,
                    "operation_id": operation_id,
                    "submission_id": existing_batch.get("submission_id"),
                    "base_version": int(expected_version),
                    "batch_id": existing_batch.get("batch_id"),
                    "status": status,
                    "decision": replay_decision,
                }
                if source is not None:
                    replay_payload["source_summary"] = source_summary(source)
                hint = compact_conflict_hint(existing_batch.get("conflict_hint"))
                if hint:
                    replay_payload["conflict_hint"] = hint
                replay_payload = enforce_budget(replay_payload)
                return _ok(tool_name, args, started, replay_payload, key, effective,
                    detail={
                        "submission_id": replay_payload.get("submission_id"),
                        "batch_id": replay_payload.get("batch_id"),
                        "status": status,
                        "node_id": replay_payload["node_id"],
                        "base_version": int(expected_version),
                        "idempotent_replay": True,
                    },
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
            if source is not None:
                payload_update["source"] = dict(source)
            entity_type = str(node.get("type") or node.get("node_type") or "")
            if not entity_type:
                raise MCPIdentityError("INVALID_NODE_TYPE", "节点缺少类型信息", status_code=400)
            item = {
                "item_type": "node",
                "action": "update",
                "entity_type": entity_type,
                "payload": payload_update,
            }
            batch_type = "update_node"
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
                "submission_id": result.get("submission_id"),
                "base_version": int(expected_version),
                "batch_id": result.get("batch_id"),
                "status": result.get("status"),
                "decision": result.get("decision"),
            }
            if source is not None:
                payload["source_summary"] = source_summary(source)
            hint = compact_conflict_hint(result.get("conflict_hint"))
            if hint:
                payload["conflict_hint"] = hint
            payload = enforce_budget(payload)
            return _ok(tool_name, args, started, payload, key, effective,
                detail={
                    "submission_id": payload.get("submission_id"),
                    "batch_id": payload.get("batch_id"),
                    "status": payload.get("status"),
                    "node_id": payload["node_id"],
                    "base_version": int(expected_version),
                },
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
            return _ok(tool_name, args, started, payload, key, effective,
                detail={"batch_id": batch_id, "status": payload.get("status")},
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

    @_register_tool(mcp_server, "get_submission")
    async def get_submission(
        submission_id: str | None = None,
        batch_id: str | None = None,
        operation_id: str | None = None,
        project_id: str | None = None,
        detail_level: str = "summary",
    ) -> dict:
        """查询提交批次：支持 submission_id / batch_id / operation_id 定位。"""
        tool_name = "get_submission"
        started = time.monotonic()
        args = {
            "project_id": project_id,
            "submission_id": submission_id,
            "batch_id": batch_id,
            "operation_id": operation_id,
            "detail_level": detail_level,
        }
        key = None
        effective = ""
        try:
            key, effective, principal = _access(tool_name, project_id)
            level = normalize_detail_level(detail_level)
            submission_id = (
                str(submission_id).strip() if submission_id is not None else None
            )
            batch_id = str(batch_id).strip() if batch_id is not None else None
            operation_id = str(operation_id).strip() if operation_id is not None else None
            if not any(value for value in (submission_id, batch_id, operation_id)):
                raise ValueError("submission_id / batch_id / operation_id 至少提供一个")
            resolved_by = "submission_id"
            resolved_submission = submission_id
            resolved_batch_id = batch_id
            resolved_operation_id = operation_id
            raw_batches: list[dict[str, Any]] = []
            if batch_id:
                resolved_by = "batch_id"
                try:
                    batch = await service_client.get_knowledge_batch(principal, batch_id)
                except Exception as exc:  # noqa: BLE001
                    code = str(getattr(exc, "code", "") or "")
                    if code in {"VALIDATION_ERROR", "INVALID_ARGUMENTS"}:
                        raise ValueError(f"batch_id 必须为有效 UUID: {batch_id}") from exc
                    if code in {"BATCH_NOT_FOUND", "NODE_NOT_FOUND", "NOT_FOUND"}:
                        raise MCPIdentityError(
                            "SUBMISSION_NOT_FOUND",
                            f"审批批次不存在或不属于当前项目: {batch_id}",
                            status_code=404,
                        ) from exc
                    raise
                if str(batch.get("project_id") or "") != effective:
                    raise MCPIdentityError(
                        "MCP_PROJECT_FORBIDDEN",
                        "审批批次不属于当前 Key 绑定项目",
                        status_code=403,
                    )
                raw_batches = [batch]
                resolved_submission = batch.get("submission_id") or submission_id
            elif operation_id:
                resolved_by = "operation_id"
                try:
                    batch = await service_client.get_batch_by_operation(
                        principal, effective, operation_id
                    )
                except Exception as exc:  # noqa: BLE001
                    code = str(getattr(exc, "code", "") or "")
                    if code in {"VALIDATION_ERROR", "INVALID_ARGUMENTS"}:
                        raise ValueError(
                            f"operation_id 非法或 project_id 无效: {operation_id}"
                        ) from exc
                    if code in {"BATCH_NOT_FOUND", "NODE_NOT_FOUND", "NOT_FOUND"}:
                        raise MCPIdentityError(
                            "SUBMISSION_NOT_FOUND",
                            f"未找到 operation_id 对应的提交批次: {operation_id}",
                            status_code=404,
                        ) from exc
                    raise
                if str(batch.get("project_id") or "") != effective:
                    raise MCPIdentityError(
                        "SUBMISSION_NOT_FOUND",
                        "提交批次不存在或不属于当前项目",
                        status_code=404,
                    )
                raw_batches = [batch]
                resolved_submission = batch.get("submission_id") or submission_id
                resolved_batch_id = batch.get("batch_id") or batch_id
            else:
                try:
                    result = await service_client.list_submission_batches(
                        principal, str(submission_id)
                    )
                except Exception as exc:  # noqa: BLE001
                    code = str(getattr(exc, "code", "") or "")
                    if code in {"VALIDATION_ERROR", "INVALID_ARGUMENTS"}:
                        raise ValueError(
                            f"submission_id 必须为有效 UUID: {submission_id}"
                        ) from exc
                    raise
                raw_batches = [
                    b
                    for b in (result.get("batches") or [])
                    if isinstance(b, dict) and str(b.get("project_id")) == effective
                ]
                if not raw_batches:
                    raise MCPIdentityError(
                        "SUBMISSION_NOT_FOUND",
                        "未找到对应提交批次或当前 Key 无项目访问权限",
                        status_code=404,
                    )
            batches = [compact_batch(b, level) for b in raw_batches]
            if len(raw_batches) == 1:
                resolved_operation_id = (
                    raw_batches[0].get("operation_id") or resolved_operation_id
                )
                if resolved_submission is None:
                    resolved_submission = raw_batches[0].get("submission_id")
                if resolved_batch_id is None:
                    resolved_batch_id = raw_batches[0].get("batch_id")
            payload: dict[str, Any] = {
                "submission_id": resolved_submission,
                "batch_id": resolved_batch_id,
                "operation_id": resolved_operation_id,
                "project_id": effective,
                "resolved_by": resolved_by,
                "batches": batches,
                "total": len(batches),
                "detail_level": level,
            }
            payload = enforce_budget(payload)
            return _ok(tool_name, args, started, payload, key, effective,
                returned_count=len(batches),
                detail={
                    "submission_id": resolved_submission,
                    "resolved_by": resolved_by,
                    "batch_count": len(batches),
                },
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
            return _ok(tool_name, args, started, payload, key, effective,
                detail={"node_id": node_id, "confidence_score": node.get("confidence_score")},
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
            return _ok(tool_name, args, started, payload, key, effective,
                detail={"batch_id": batch_id, "action": action, "status": payload.get("status")},
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
            result = await service_client.get_sessions(
                effective, status=status, limit=limit_value, principal=principal
            )
            sessions = result.get("sessions", [])
            items = []
            for session in sessions[:limit_value]:
                if not isinstance(session, dict):
                    continue
                snapshot = session.get("input_snapshot") or (session.get("config") or {}).get("input_snapshot") or {}
                items.append(
                    {
                        "session_id": session.get("session_id"),
                        "project_id": session.get("project_id"),
                        "status": session.get("status"),
                        "title": session.get("title"),
                        "created_at": session.get("created_at"),
                        "updated_at": session.get("updated_at"),
                        "requirement_text": str(snapshot.get("requirement_text") or "")[:200],
                        "has_report": bool(
                            session.get("report_summary")
                            or session.get("artifacts")
                            or session.get("has_report")
                        ),
                        "finalization_started_at": session.get("finalization_started_at"),
                        "completed_at": session.get("completed_at"),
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
            return _ok(tool_name, args, started, payload, key, effective,
                returned_count=len(items),
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
            key, effective, principal = _access(tool_name, None)
            level = normalize_detail_level(detail_level)
            result = await service_client.get_session_detail(
                session_id, project_id=effective, principal=principal
            )
            if not isinstance(result, dict) or not result.get("project_id"):
                raise MCPIdentityError(
                    "SESSION_NOT_FOUND",
                    "分析 Session 不存在",
                    status_code=404,
                )
            if str(result.get("project_id")) != effective:
                raise MCPIdentityError(
                    "MCP_PROJECT_FORBIDDEN",
                    "Session 不属于当前 Key 绑定项目",
                    status_code=403,
                )
            snapshot = result.get("input_snapshot") or (result.get("config") or {}).get("input_snapshot") or {}
            artifacts = result.get("artifacts") or []
            runs = result.get("runs") or []
            finalization = result.get("finalization")
            raw_requirement = str(snapshot.get("requirement_text") or "")
            payload: dict[str, Any] = {
                "session_id": result.get("session_id", session_id),
                "project_id": result.get("project_id"),
                "status": result.get("status"),
                "title": result.get("title"),
                "created_at": result.get("created_at"),
                "updated_at": result.get("updated_at"),
                "started_at": result.get("started_at"),
                "finished_at": result.get("finished_at"),
                "completed_at": result.get("completed_at"),
                "requirement_text": raw_requirement
                if level == "full"
                else raw_requirement[:1000],
                "has_report": any(
                    isinstance(a, dict) and a.get("artifact_type") == "REPORT" for a in artifacts
                )
                or bool(artifacts),
                "error_message": result.get("error_message"),
                "finalization_status": (finalization or {}).get("status") if isinstance(finalization, dict) else None,
                "artifact_count": len(artifacts),
                "run_count": len(runs),
                "detail_level": level,
            }
            if level in {"standard", "full"}:
                payload["artifacts"] = artifacts
                payload["runs"] = runs
                payload["finalization"] = finalization
                payload["input_snapshot"] = snapshot
            if level == "full":
                # 不返回原始 system prompt；仅保留非系统角色的对话消息供排查。
                conversation = result.get("conversation")
                if isinstance(conversation, list):
                    payload["conversation"] = [
                        msg
                        for msg in conversation
                        if isinstance(msg, dict)
                        and str(msg.get("role") or "").lower() != "system"
                        and "system_prompt" not in msg
                    ]
            payload = enforce_budget(payload)
            return _ok(tool_name, args, started, payload, key, effective,
                detail={"session_id": session_id, "status": payload.get("status")},
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

    async def _assert_session_owned(
        service_client: Any, key: Any, session_id: str, principal: Any = None
    ) -> None:
        detail = await service_client.get_session_detail(
            session_id, project_id=str(key.project_id), principal=principal
        )
        if not isinstance(detail, dict) or not detail.get("project_id"):
            raise MCPIdentityError(
                "SESSION_NOT_FOUND", "分析 Session 不存在", status_code=404
            )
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
            key, effective, principal = _access(tool_name, None)
            level = normalize_detail_level(detail_level)
            page_limit = clamp_limit(limit, default=20, maximum=100)
            page_offset = max(0, int(offset or 0))
            await _assert_session_owned(service_client, key, session_id, principal)
            result = await service_client.get_evidence(
                session_id,
                evidence_type=evidence_type,
                limit=page_limit,
                offset=page_offset,
                project_id=effective,
                principal=principal,
            )
            page_items = [i for i in (result.get("items") or []) if isinstance(i, dict)]
            items = []
            for item in page_items:
                evidence = {
                    "evidence_id": item.get("evidence_id") or item.get("id"),
                    "id": item.get("id") or item.get("evidence_id"),
                    "type": item.get("type") or item.get("evidence_type"),
                    "status": item.get("status"),
                    "confidence": item.get("confidence") or item.get("confidence_score"),
                    "source": item.get("source_uri") or item.get("source"),
                }
                if level == "summary":
                    evidence["summary"] = _clip_readable(item.get("content") or "", 240)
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
            return _ok(tool_name, args, started, payload, key, key.project_id,
                returned_count=len(items),
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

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
            key, effective, principal = _access(tool_name, None)
            level = normalize_detail_level(detail_level)
            await _assert_session_owned(service_client, key, session_id, principal)
            artifacts_result = await service_client.list_session_artifacts(
                session_id, project_id=effective, principal=principal
            )
            artifacts = artifacts_result.get("artifacts") or []
            report_artifact = next(
                (
                    a
                    for a in artifacts
                    if isinstance(a, dict)
                    and str(a.get("artifact_type") or "").upper() == "REPORT"
                ),
                None,
            )
            if not report_artifact or not report_artifact.get("current_revision_id"):
                raise MCPIdentityError(
                    "REPORT_NOT_FOUND",
                    "分析 Session 尚未生成 REPORT 产物",
                    status_code=404,
                )
            revision = await service_client.get_artifact_revision(
                str(report_artifact["current_revision_id"]),
                project_id=effective,
                principal=principal,
            )
            payload: dict[str, Any] = {
                "session_id": session_id,
                "artifact_id": report_artifact.get("id"),
                "revision_id": revision.get("id") or report_artifact.get("current_revision_id"),
                "revision_no": revision.get("revision_no"),
                "template_key": revision.get("template_key"),
                "template_version": revision.get("template_version"),
                "validation_status": revision.get("validation_status"),
                "quality_status": revision.get("quality_status"),
                "frozen_at": revision.get("frozen_at"),
                "created_at": revision.get("created_at"),
                "has_report": True,
                "detail_level": level,
            }
            content = str(revision.get("content") or "")
            if level == "full":
                payload["content"] = content
            elif level == "standard" and content:
                payload["content_preview"] = content[:1200]
            payload = enforce_budget(payload)
            return _ok(tool_name, args, started, payload, key, key.project_id,
                detail={"session_id": session_id, "has_report": payload["has_report"]},
            )
        except Exception as exc:  # noqa: BLE001
            return _fail(tool_name, args, started, exc, key, effective)

    # ── 轻量 Dev Guide Resource（客户端支持时）────────────────
    if hasattr(mcp_server, "resource"):
        try:

            @mcp_server.resource("reqradar://dev-guide")
            def dev_guide() -> str:
                """ReqRadar MCP Dev 使用指南。"""
                return _DEV_GUIDE
        except Exception as exc:  # noqa: BLE001 - 资源能力随 FastMCP 版本差异可选
            logger.warning("注册 MCP dev-guide resource 失败: %s", exc)


