"""MCP 输出格式化：detail_level、类型投影、响应预算与统一错误结构。"""

from __future__ import annotations

import copy
import json
import os
import re
from typing import Any

DETAIL_LEVELS = ("summary", "standard", "full")

DEFAULT_TOP_K = 5
MAX_TOP_K = 20
DEFAULT_LIST_LIMIT = 20
MAX_LIST_LIMIT = 100
DEFAULT_CONTEXT_LIMIT = 20
MAX_CONTEXT_LIMIT = 100
DEFAULT_IMPACT_LIMIT = 50
MAX_IMPACT_LIMIT = 200

SUMMARY_TEXT_CHARS = 240
STANDARD_TEXT_CHARS = 1200


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def response_budget_chars() -> int:
    """单次 MCP 响应预算（字符数，服务端硬限制）。"""
    return _env_int("MCP_RESPONSE_BUDGET_CHARS", 8192, 2048, 16384)


def normalize_detail_level(value: str | None) -> str:
    level = str(value or "summary").strip().lower()
    if level not in DETAIL_LEVELS:
        raise ValueError(f"detail_level 必须为 {list(DETAIL_LEVELS)} 之一")
    return level


def clamp_top_k(
    value: int | None, *, default: int = DEFAULT_TOP_K, maximum: int = MAX_TOP_K
) -> int:
    try:
        n = int(value if value is not None else default)
    except (TypeError, ValueError):
        n = default
    return max(1, min(maximum, n))


def clamp_limit(
    value: int | None, *, default: int = DEFAULT_LIST_LIMIT, maximum: int = MAX_LIST_LIMIT
) -> int:
    try:
        n = int(value if value is not None else default)
    except (TypeError, ValueError):
        n = default
    return max(1, min(maximum, n))


def _truncate(text: Any, limit: int) -> str:
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def _props(item: dict[str, Any]) -> dict[str, Any]:
    props = item.get("properties")
    return props if isinstance(props, dict) else {}


def _node_type(item: dict[str, Any]) -> str:
    return str(item.get("node_type") or item.get("type") or "")


def _node_id(item: dict[str, Any]) -> str:
    return str(item.get("node_id") or item.get("id") or "")


def _pick_props(props: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in keys:
        if key in props and props[key] not in (None, "", [], {}):
            out[key] = props[key]
    return out


_TYPE_PROP_FIELDS: dict[str, tuple[str, ...]] = {
    "Requirement": (
        "priority",
        "module",
        "version",
        "external_id",
        "acceptance_criteria",
        "source_doc",
        "source_document_id",
        "supersedes_external_id",
        "version_of_external_id",
    ),
    "CodeSnippet": (
        "name",
        "type",
        "responsibility",
        "file_path",
        "line_start",
        "line_end",
        "language",
    ),
    "ModuleProfile": ("module_name", "responsibility", "tech_stack", "paths"),
    "Solution": ("approach", "version", "alternatives"),
    "DesignIntent": ("rationale", "trade_offs", "references"),
    "Decision": ("decision_id", "decision", "status", "stage"),
    "Pitfall": ("symptom", "root_cause", "solution", "severity"),
    "Risk": ("risk_type", "severity", "risk_description", "mitigation"),
    "Incident": ("incident_type", "severity", "summary", "root_cause", "resolution"),
    "Constraint": ("constraint_type", "description", "scope", "rationale", "severity"),
    "Glossary": ("term", "definition", "aliases", "domain", "module"),
    "ProjectProfile": ("name", "description", "tech_stack", "architecture", "conventions", "repo"),
}


def _normalize_references(value: Any) -> Any:
    """DesignIntent.references 兼容分号/逗号分隔字符串与数组，统一输出数组。"""
    if isinstance(value, str):
        return [part.strip() for part in re.split(r"[;,]", value) if part.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return value


def _normalize_typed_props(node_type: str, props: dict[str, Any]) -> dict[str, Any]:
    if node_type != "DesignIntent" or "references" not in props:
        return props
    normalized = copy.deepcopy(props)
    normalized["references"] = _normalize_references(props.get("references"))
    return normalized


def _type_summary_fields(item: dict[str, Any], node_type: str) -> dict[str, Any]:
    props = _normalize_typed_props(node_type, _props(item))
    fields: dict[str, Any] = {}
    if node_type == "Requirement":
        req_key = item.get("requirement_key")
        if req_key:
            fields["requirement_key"] = req_key
        source_raw = item.get("source")
        source: dict[str, Any] = source_raw if isinstance(source_raw, dict) else {}
        if source.get("release_id"):
            fields["release_id"] = source["release_id"]
        if item.get("source_doc"):
            fields["source_doc"] = item.get("source_doc")
        for key in ("external_id", "priority", "module", "version"):
            value = props.get(key)
            if value not in (None, ""):
                fields[key] = value
        if "version" not in fields and item.get("version") is not None:
            fields["version"] = item.get("version")
        return fields

    if node_type in _TYPE_PROP_FIELDS:
        picked = _pick_props(props, _TYPE_PROP_FIELDS[node_type])
        if node_type == "CodeSnippet":
            # CodeSnippet 的 path/line 字段兼容常见别名
            if "file_path" not in picked:
                for key in ("path", "file"):
                    if props.get(key):
                        picked["file_path"] = props[key]
                        break
            if "line_start" not in picked:
                line_range = props.get("line_range")
                if line_range:
                    picked["line_range"] = line_range
        fields.update(picked)
    return fields


def _summary_text(item: dict[str, Any], node_type: str) -> str:
    props = _normalize_typed_props(node_type, _props(item))
    for key in ("content", "content_preview"):
        value = item.get(key) or ""
        if value:
            return _truncate(value, SUMMARY_TEXT_CHARS)
    for key in (
        "description",
        "definition",
        "responsibility",
        "risk_description",
        "summary",
        "decision",
        "approach",
        "rationale",
        "symptom",
        "solution",
        "acceptance_criteria",
    ):
        value = props.get(key)
        if value:
            if isinstance(value, list):
                value = "；".join(str(item) for item in value if str(item).strip())
            return _truncate(value, SUMMARY_TEXT_CHARS)
    return ""


def project_knowledge_item(item: dict[str, Any], detail_level: str = "summary") -> dict[str, Any]:
    """按节点类型与 detail_level 输出紧凑知识条目。"""
    level = normalize_detail_level(detail_level)
    node_type = _node_type(item)
    out: dict[str, Any] = {
        "id": _node_id(item),
        "node_type": node_type,
        "title": str(item.get("title") or ""),
        "summary": _summary_text(item, node_type),
    }
    out.update(_type_summary_fields(item, node_type))

    for key in (
        "status",
        "freshness",
        "confidence_score",
        "provenance_type",
        "trust_level",
        "impact_level",
    ):
        if item.get(key) is not None:
            out[key] = item.get(key)
    if item.get("version") is not None and "version" not in out:
        out["version"] = item.get("version")
    for key in (
        "score",
        "rank_score",
        "rank_score_kind",
        "score_kind",
        "vector_score",
        "vector_ready",
    ):
        if item.get(key) is not None:
            out[key] = item.get(key)

    if level == "summary":
        return out

    content = item.get("content")
    if content is not None:
        out["content"] = (
            _truncate(content, STANDARD_TEXT_CHARS) if level == "standard" else str(content)
        )
    props = _normalize_typed_props(node_type, _props(item))
    if props:
        out["properties"] = copy.deepcopy(props) if level == "full" else _compact_props(props)
    if item.get("tags"):
        out["tags"] = list(item.get("tags") or [])
    if item.get("source"):
        out["source"] = (
            copy.deepcopy(item.get("source"))
            if level == "full"
            else _compact_source(item.get("source"))
        )
    for key in ("created_at", "updated_at", "quality"):
        if item.get(key) not in (None, "", {}):
            out[key] = item.get(key)
    return out


def _compact_props(props: dict[str, Any]) -> dict[str, Any]:
    compact: dict[str, Any] = {}
    for key, value in props.items():
        if isinstance(value, str):
            compact[key] = _truncate(value, STANDARD_TEXT_CHARS)
        elif isinstance(value, (int, float, bool)) or value is None:
            compact[key] = value
        elif isinstance(value, list):
            compact[key] = value[:20]
        elif isinstance(value, dict):
            compact[key] = _compact_props(value)
        else:
            compact[key] = str(value)[:500]
    return compact


def _compact_source(source: Any) -> dict[str, Any]:
    if not isinstance(source, dict):
        return {}
    allowed = (
        "origin",
        "source_ref",
        "release_id",
        "document_id",
        "requirement_key",
        "project_id",
        "agent_key_id",
        "request_id",
        "created_by",
    )
    out = {k: source[k] for k in allowed if source.get(k) not in (None, "")}
    for key in ("git_commit", "file_path", "line_range", "branch", "requirement_id"):
        if source.get(key) not in (None, ""):
            out[key] = source[key]
    for key in ("doc_ref", "doc_refs"):
        value = source.get(key)
        if isinstance(value, dict) and value:
            out[key] = copy.deepcopy(value)
        elif isinstance(value, list) and value:
            out[key] = copy.deepcopy(value[:5])
    return out


def code_module_item(item: dict[str, Any], detail_level: str = "standard") -> dict[str, Any]:
    """按 detail_level 输出代码模块条目（词法检索结果）。"""
    level = normalize_detail_level(detail_level)
    out: dict[str, Any] = {
        "code_module_id": item.get("code_module_id"),
        "qualified_name": item.get("qualified_name"),
        "file_path": item.get("file_path"),
    }
    if level == "summary":
        if item.get("score") is not None:
            out["score"] = item.get("score")
        return out
    for key in ("module_type", "short_name", "line_start", "line_end", "score"):
        if item.get(key) is not None:
            out[key] = item.get(key)
    text_limit = 240 if level == "standard" else 1200
    signature = str(item.get("signature") or "").strip()
    if signature:
        out["signature"] = _truncate(signature, text_limit)
    docstring = str(item.get("docstring") or "").strip()
    if docstring:
        out["docstring"] = _truncate(docstring, text_limit)
    deps_raw = item.get("dependencies")
    if isinstance(deps_raw, list) and deps_raw:
        dep_limit = 4 if level == "standard" else 8
        deps: list[dict[str, Any]] = []
        for dep in deps_raw[:dep_limit]:
            if not isinstance(dep, dict):
                continue
            deps.append(
                {
                    "direction": dep.get("direction"),
                    "dep_type": dep.get("dep_type"),
                    "qualified_name": dep.get("qualified_name"),
                    "file_path": dep.get("file_path"),
                }
            )
        if deps:
            out["dependencies"] = deps
    return out


def count_items(payload: Any) -> int:
    if isinstance(payload, dict):
        for key in ("items", "batches", "entries", "events"):
            value = payload.get(key)
            if isinstance(value, list):
                return len(value)
        if "error" in payload:
            return 0
        return 1 if payload else 0
    if isinstance(payload, list):
        return len(payload)
    return 1 if payload is not None else 0


def json_size(payload: Any) -> int:
    try:
        return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    except (TypeError, ValueError):
        return len(str(payload))


def _truncate_strings(obj: Any, limit: int) -> Any:
    if isinstance(obj, str):
        return obj if len(obj) <= limit else obj[: max(0, limit - 1)] + "…"
    if isinstance(obj, list):
        return [_truncate_strings(v, limit) for v in obj]
    if isinstance(obj, dict):
        return {k: _truncate_strings(v, limit) for k, v in obj.items()}
    return obj


def _trim_code_dependencies(result: dict[str, Any], budget: int) -> bool:
    changed = False
    while json_size(result) > budget:
        popped = False
        for mod in reversed(result.get("code_modules") or []):
            if isinstance(mod, dict):
                deps = mod.get("dependencies")
                if isinstance(deps, list) and deps:
                    deps.pop()
                    popped = True
                    changed = True
                    if json_size(result) <= budget:
                        break
        if not popped:
            break
    return changed


def enforce_budget(
    payload: Any,
    *,
    max_chars: int | None = None,
    shrink_keys: tuple[str, ...] = (),
) -> Any:
    """确保响应不超过字符预算；截断时显式标记 truncated/omitted_count。

    shrink_keys 用于非分页结构（如 get_task_context）：按给定顺序收缩顶层列表，
    并在收缩 code_modules 前先逐条移除其 dependencies，避免列表结构撑破预算。
    """
    budget = max_chars or response_budget_chars()
    if json_size(payload) <= budget:
        return payload

    result = copy.deepcopy(payload)
    if isinstance(result, dict) and isinstance(result.get("items"), list):
        items = result["items"]
        original = len(items)
        prior_omitted = int(result.get("omitted_count") or 0)
        while items and json_size(result) > budget:
            items.pop()
        omitted = original - len(items)
        if omitted > 0:
            result["truncated"] = True
            result["budget_truncated"] = True
            result["omitted_count"] = prior_omitted + omitted
            if "offset" in result:
                try:
                    offset_value = max(0, int(result.get("offset") or 0))
                except (TypeError, ValueError):
                    offset_value = 0
                result["next_offset"] = offset_value + len(items)
                total_value = result.get("total")
                if isinstance(total_value, int):
                    result["has_more"] = result["next_offset"] < total_value
                else:
                    result["has_more"] = True
            # 预算元数据本身也占字符：补删直到整体满足预算。
            while items and json_size(result) > budget:
                items.pop()
                result["omitted_count"] = prior_omitted + (original - len(items))
                if "next_offset" in result:
                    result["next_offset"] = offset_value + len(items)
                    if isinstance(result.get("total"), int):
                        result["has_more"] = result["next_offset"] < result["total"]
        if json_size(result) <= budget:
            return result

    protected_keys = {
        "project_id",
        "task",
        "detail_level",
        "truncated",
        "budget_truncated",
        "unknown",
        "warnings",
        "freshness",
        "budget_omitted_keys",
    }
    omitted_keys: set[str] = set()
    if isinstance(result, dict) and shrink_keys:
        changed = False
        for key in shrink_keys:
            value = result.get(key)
            if key == "code_modules" and isinstance(value, list):
                before_deps = json_size(value)
                if _trim_code_dependencies(result, budget):
                    changed = True
                    omitted_keys.add(key)
                if json_size(value) != before_deps and not changed:
                    changed = True
                while value and json_size(result) > budget:
                    value.pop()
                    changed = True
                    omitted_keys.add(key)
                continue
            if key == "modules" and isinstance(value, list):
                while json_size(result) > budget:
                    popped_inner = False
                    for entry in reversed(value):
                        if not isinstance(entry, dict):
                            continue
                        inner = entry.get("code_modules")
                        if isinstance(inner, list) and inner:
                            inner.pop()
                            changed = True
                            popped_inner = True
                            omitted_keys.add(key)
                            if json_size(result) <= budget:
                                break
                    if not popped_inner:
                        break
                while value and json_size(result) > budget:
                    value.pop()
                    changed = True
                    omitted_keys.add(key)
                continue
            if not isinstance(value, list):
                continue
            while value and json_size(result) > budget:
                value.pop()
                changed = True
                omitted_keys.add(key)
        if omitted_keys:
            result["budget_omitted_keys"] = sorted(omitted_keys)
        if changed:
            result["truncated"] = True
            result["budget_truncated"] = True
        if json_size(result) <= budget:
            return result

    # 仍超预算（例如单条 full 内容很长）：逐级截断字符串字段
    shrunk: Any = result
    for limit in (4000, 2000, 1000, 500, 240, 120):
        shrunk = _truncate_strings(result, limit)
        if isinstance(shrunk, dict):
            shrunk["truncated"] = True
            shrunk["budget_truncated"] = True
        if json_size(shrunk) <= budget:
            return shrunk
    if isinstance(shrunk, dict):
        minimal = dict(shrunk)
        if omitted_keys and "budget_omitted_keys" not in minimal:
            minimal["budget_omitted_keys"] = sorted(omitted_keys)
        for key in sorted(
            list(minimal.keys()), key=lambda item_key: json_size(minimal.get(item_key)), reverse=True
        ):
            if key in protected_keys:
                continue
            if json_size(minimal) <= budget:
                break
            minimal.pop(key, None)
        for key in ("warnings", "unknown"):
            if isinstance(minimal.get(key), list):
                while minimal[key] and json_size(minimal) > budget:
                    minimal[key].pop()
        if isinstance(minimal.get("freshness"), dict):
            minimal["freshness"] = {}
        for key in shrink_keys:
            if isinstance(minimal.get(key), list):
                minimal[key] = []
        for limit in (60, 30, 10, 1):
            if json_size(minimal) <= budget:
                break
            minimal = _truncate_strings(minimal, limit)
            minimal["truncated"] = True
            minimal["budget_truncated"] = True
        if json_size(minimal) <= budget:
            return minimal
        core = {
            key: minimal[key]
            for key in ("project_id", "task", "truncated", "budget_truncated")
            if key in minimal
        }
        core.setdefault("truncated", True)
        core.setdefault("budget_truncated", True)
        return core
    return shrunk


def error_payload(exc: BaseException, *, request_id: str = "") -> dict[str, Any]:
    """统一 MCP 错误结构；不泄露堆栈和内部配置。"""
    raw_code = getattr(exc, "code", None)
    status_code = getattr(exc, "status_code", None)
    message = getattr(exc, "message", None) or str(exc) or type(exc).__name__
    code = str(raw_code) if isinstance(raw_code, str) and raw_code else ""

    if not code:
        name = type(exc).__name__
        if isinstance(exc, (ValueError, TypeError)):
            code = "INVALID_ARGUMENTS"
        elif name in {"TimeoutException", "ReadTimeout", "ConnectTimeout"}:
            code = "UPSTREAM_TIMEOUT"
        elif "HTTPError" in name:
            code = "UPSTREAM_UNAVAILABLE"
        else:
            code = "MCP_TOOL_ERROR"

    retryable = bool(status_code and int(status_code) >= 500) or code in {
        "KNOWLEDGE_TIMEOUT",
        "KNOWLEDGE_UNAVAILABLE",
        "UPSTREAM_TIMEOUT",
        "UPSTREAM_UNAVAILABLE",
    }
    hints = {
        "MCP_UNAUTHENTICATED": "请检查 Authorization: Bearer 是否提供有效 MCP Key",
        "MCP_KEY_REVOKED": "该 Key 已撤销，请创建或轮换新 Key",
        "MCP_KEY_UNBOUND": "Key 未绑定项目，请使用绑定项目的 Key",
        "MCP_SCOPE_FORBIDDEN": "当前 Key 缺少该工具所需 scope 或角色权限",
        "MCP_PROJECT_FORBIDDEN": "只能访问 Key 绑定项目，请省略或传入绑定项目 ID",
        "INVALID_ARGUMENTS": "请检查参数名称、类型和取值范围",
        "VERSION_CONFLICT": "节点版本已变化，请重新读取节点后再提交更新",
        "KNOWLEDGE_UNAVAILABLE": "knowledge-service 暂不可用，可稍后重试",
        "KNOWLEDGE_TIMEOUT": "knowledge-service 请求超时，可稍后重试",
    }
    return {
        "error": {
            "code": code,
            "message": _truncate(message, 500),
            "hint": hints.get(code, "请检查请求或稍后重试"),
            "retryable": retryable,
            "request_id": request_id,
        }
    }


def compact_conflict_hint(hint: Any) -> dict[str, Any] | None:
    if not isinstance(hint, dict):
        return None
    out: dict[str, Any] = {}
    for key in (
        "has_conflict",
        "source",
        "checked_nodes",
        "checked_updates",
        "nodes_with_conflict",
    ):
        if key in hint:
            out[key] = hint[key]
    details = hint.get("details")
    if isinstance(details, list):
        out["details_count"] = len(details)
        out["details"] = details[:3]
    return out


def compact_batch(batch: dict[str, Any], detail_level: str = "summary") -> dict[str, Any]:
    level = normalize_detail_level(detail_level)
    out: dict[str, Any] = {
        "batch_id": batch.get("batch_id"),
        "project_id": batch.get("project_id"),
        "submission_id": batch.get("submission_id"),
        "batch_type": batch.get("batch_type"),
        "status": batch.get("status"),
        "submitted_by": batch.get("submitted_by"),
        "submitted_at": batch.get("submitted_at"),
        "reviewed_by": batch.get("reviewed_by"),
        "reviewed_at": batch.get("reviewed_at"),
        "review_comment": batch.get("review_comment"),
        "summary": batch.get("summary"),
    }
    hint = compact_conflict_hint(batch.get("conflict_hint"))
    if hint:
        out["conflict_hint"] = hint
    if level in {"standard", "full"}:
        items = batch.get("items") or []
        if level == "summary":
            out["item_count"] = len(items)
        else:
            compact_items = []
            for item in items[:50]:
                if not isinstance(item, dict):
                    continue
                payload_raw = item.get("payload")
                payload: dict[str, Any] = payload_raw if isinstance(payload_raw, dict) else {}
                compact_items.append(
                    {
                        "id": item.get("id"),
                        "seq": item.get("seq"),
                        "item_type": item.get("item_type"),
                        "action": item.get("action"),
                        "entity_type": item.get("entity_type"),
                        "target_id": item.get("target_id"),
                        "title": payload.get("title") or payload.get("node_id"),
                    }
                )
            out["items"] = compact_items
            out["item_count"] = len(items)
            if len(items) > len(compact_items):
                out["truncated"] = True
                out["omitted_count"] = len(items) - len(compact_items)
    else:
        out["item_count"] = len(batch.get("items") or [])
    return out
