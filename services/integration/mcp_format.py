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


def _item_source(item: dict[str, Any]) -> dict[str, Any]:
    """节点来源对象：检索结果的 source 是召回引擎名，真实节点 source 在 node_source。"""
    raw = item.get("source")
    if isinstance(raw, dict):
        return raw
    alt = item.get("node_source")
    if isinstance(alt, dict):
        return alt
    return {}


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
        source = _item_source(item)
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
        raw_content = str(content)
        if level == "standard":
            out["content"] = _truncate(raw_content, STANDARD_TEXT_CHARS)
            if len(raw_content) > STANDARD_TEXT_CHARS or item.get("content_truncated"):
                out["content_truncated"] = True
        else:
            out["content"] = raw_content
            if item.get("content_truncated"):
                out["content_truncated"] = True
    props = _normalize_typed_props(node_type, _props(item))
    if props:
        out["properties"] = copy.deepcopy(props) if level == "full" else _compact_props(props)
    if item.get("tags"):
        out["tags"] = list(item.get("tags") or [])
    source_obj = _item_source(item)
    if source_obj:
        out["source"] = (
            copy.deepcopy(source_obj)
            if level == "full"
            else _compact_source(source_obj)
        )
    elif isinstance(item.get("source"), dict) and item.get("source"):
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
    for key in ("doc_ref", "doc_refs", "code_ref"):
        value = source.get(key)
        if isinstance(value, dict) and value:
            out[key] = copy.deepcopy(value)
        elif isinstance(value, list) and value:
            out[key] = copy.deepcopy(value[:5])
    if isinstance(source.get("code_refs"), list) and source["code_refs"]:
        out["code_refs"] = copy.deepcopy(source["code_refs"][:5])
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


_METADATA_STRING_KEYS = frozenset(
    {
        "budget_omitted_keys",
        "budget_used",
        "section_counts",
        "omitted_sections",
        "sections_unavailable",
        "retrieval_timing_ms",
        "project_id",
        "source_revisions",
        "mode",
        "seed_source",
        "conflict_hint",
    }
)


_PROTECTED_STRING_KEYS = frozenset(
    {
        *_METADATA_STRING_KEYS,
        "id",
        "file_path",
        "path",
        "paths",
        "qualified_name",
        "source_uri",
        "requirement_key",
        "related_requirements",
        "references",
        "repo_revision",
        "git_commit",
        "content_hash",
        # 枚举/路由等机器可读字段被截断会破坏可解析性，必须保持完整。
        "node_type",
        "kind",
        "route",
        "status",
        "freshness",
        "severity",
        "module_type",
        "dep_type",
        "evidence_type",
        "relation_type",
        "entity_type",
        "provenance_type",
    }
)


def is_protected_string_key(key: Any) -> bool:
    """标识符/路径字段在预算截断时保持完整，避免下游无法定位对象。"""
    name = str(key)
    return name in _PROTECTED_STRING_KEYS or name.endswith("_id")


def _truncate_strings(obj: Any, limit: int) -> Any:
    if isinstance(obj, str):
        return obj if len(obj) <= limit else obj[: max(0, limit - 1)] + "…"
    if isinstance(obj, list):
        return [_truncate_strings(v, limit) for v in obj]
    if isinstance(obj, dict):
        return {
            k: (v if is_protected_string_key(k) else _truncate_strings(v, limit))
            for k, v in obj.items()
        }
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
    min_keep: dict[str, int] | None = None,
) -> Any:
    """确保响应不超过字符预算；截断时显式标记 truncated/omitted_count。

    shrink_keys 用于非分页结构（如 get_task_context）：按给定顺序收缩顶层列表，
    并在收缩 code_modules 前先逐条移除其 dependencies，避免列表结构撑破预算。
    min_keep 可为指定区段保留至少 N 条核心项（例如 requirements 至少保留 top 3）。
    """
    budget = max_chars or response_budget_chars()
    if json_size(payload) <= budget:
        return payload

    keep = {str(k): max(0, int(v or 0)) for k, v in (min_keep or {}).items()}
    result = copy.deepcopy(payload)
    if isinstance(result, dict) and isinstance(result.get("items"), list):
        items = result["items"]
        original = len(items)
        min_items = keep.get("items", 0)
        prior_omitted = int(result.get("omitted_count") or 0)
        try:
            offset_value = max(0, int(result.get("offset") or 0)) if "offset" in result else None
        except (TypeError, ValueError):
            offset_value = 0 if "offset" in result else None

        def _apply_item_omission_metadata() -> None:
            omitted = original - len(result.get("items") or [])
            if omitted <= 0:
                return
            result["truncated"] = True
            result["budget_truncated"] = True
            result["omitted_count"] = prior_omitted + omitted
            if offset_value is not None:
                result["next_offset"] = offset_value + len(result.get("items") or [])
                total_value = result.get("total")
                if isinstance(total_value, int):
                    result["has_more"] = result["next_offset"] < total_value
                else:
                    result["has_more"] = True

        # 先保留头部条目，优先通过截断字段（而非直接丢光 items）满足预算。
        while len(items) > max(1, min_items) and json_size(result) > budget:
            items.pop()
        _apply_item_omission_metadata()
        if json_size(result) <= budget:
            return result

        def _mark_truncated_content(obj: dict[str, Any]) -> None:
            has_content = False
            for item in obj.get("items") or []:
                if not isinstance(item, dict):
                    continue
                if "content" in item:
                    item["content_truncated"] = True
                    has_content = True
                payload_obj = item.get("payload")
                if isinstance(payload_obj, dict) and "content" in payload_obj:
                    item["content_truncated"] = True
                    has_content = True
            if has_content:
                obj["content_truncated"] = True

        if items:
            for limit in (4000, 2000, 1000, 500, 240, 120, 60, 30, 10, 1):
                candidate = _truncate_strings(result, limit)
                if not isinstance(candidate, dict):
                    continue
                candidate["truncated"] = True
                candidate["budget_truncated"] = True
                _mark_truncated_content(candidate)
                if json_size(candidate) <= budget:
                    return candidate
        # 字段截断后仍超预算（或没有可保留条目）才继续弹出条目。
        items = result["items"]
        original_had_content = any(
            isinstance(item, dict)
            and (
                "content" in item
                or (
                    isinstance(item.get("payload"), dict)
                    and "content" in item.get("payload")
                )
            )
            for item in items
        )
        while len(items) > min_items and json_size(result) > budget:
            items.pop()
        _apply_item_omission_metadata()
        if original_had_content and not result.get("items"):
            result["content_truncated"] = True
        if json_size(result) <= budget:
            return result

    protected_keys = {
        "project_id",
        "task",
        "detail_level",
        "mode",
        "seed_source",
        "evidence_refs",
        "project_cognition",
        "summary",
        "truncated",
        "budget_truncated",
        "budget_omitted_keys",
        "budget_used",
        "omitted_sections",
        "section_counts",
        "sections_unavailable",
        "retrieval_timing_ms",
        "unknown",
        "warnings",
        "freshness",
        "source_revisions",
    }
    omitted_keys: set[str] = set()
    if isinstance(result, dict) and shrink_keys:
        changed = False
        for key in shrink_keys:
            value = result.get(key)
            min_value = keep.get(key, 0)
            if key == "code_modules" and isinstance(value, list):
                if _trim_code_dependencies(result, budget):
                    changed = True
                    omitted_keys.add("code_modules.dependencies")
                while len(value) > min_value and json_size(result) > budget:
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
                            omitted_keys.add("modules.code_modules")
                            if json_size(result) <= budget:
                                break
                    if not popped_inner:
                        break
                while len(value) > min_value and json_size(result) > budget:
                    value.pop()
                    changed = True
                    omitted_keys.add(key)
                continue
            if not isinstance(value, list):
                continue
            while len(value) > min_value and json_size(result) > budget:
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
            if key in shrink_keys and keep.get(key, 0) > 0:
                continue
            if json_size(minimal) <= budget:
                break
            if key in shrink_keys and isinstance(minimal.get(key), list) and minimal[key]:
                omitted_keys.add(key)
            minimal.pop(key, None)
        for key in ("warnings", "unknown"):
            if isinstance(minimal.get(key), list):
                while minimal[key] and json_size(minimal) > budget:
                    minimal[key].pop()
        if isinstance(minimal.get("freshness"), dict):
            minimal["freshness"] = {}
        for key in shrink_keys:
            if isinstance(minimal.get(key), list):
                min_value = keep.get(key, 0)
                if len(minimal[key]) > min_value:
                    omitted_keys.add(key)
                    minimal[key] = minimal[key][:min_value]
                elif min_value and len(minimal[key]) > min_value:
                    minimal[key] = minimal[key][:min_value]
        if omitted_keys:
            minimal["budget_omitted_keys"] = sorted(omitted_keys)
        # 只做有限度的字符串截断（最低保留 10 字符的可读片段），绝不允许把
        # 非保护字段截成单个 "…"；仍超预算时继续走下面的区段收缩/降级。
        for limit in (60, 30, 10):
            if json_size(minimal) <= budget:
                return minimal
            minimal = _truncate_strings(minimal, limit)
            minimal["truncated"] = True
            minimal["budget_truncated"] = True
        if json_size(minimal) <= budget:
            return minimal

        # 极端预算下 min_keep 本身可能已放不下：逐级放宽保留数，先确保每个
        # 非空 shrink 区段至少留 1 条，再按收缩优先级丢弃低优先级区段，
        # 避免直接退化为只剩 project_id/task 的 core 字典而丢光核心区段。
        changed = True
        while json_size(minimal) > budget and changed:
            changed = False
            for key in shrink_keys:
                value = minimal.get(key)
                if not isinstance(value, list) or len(value) <= 1:
                    continue
                while len(value) > 1 and json_size(minimal) > budget:
                    value.pop()
                    omitted_keys.add(key)
                    changed = True
            if json_size(minimal) <= budget:
                break
            non_empty = [
                key
                for key in shrink_keys
                if isinstance(minimal.get(key), list) and minimal.get(key)
            ]
            for key in non_empty[:-1]:
                if json_size(minimal) <= budget:
                    break
                minimal[key] = []
                omitted_keys.add(key)
                changed = True
        if json_size(minimal) > budget:
            for key in sorted(
                list(minimal.keys()),
                key=lambda item_key: json_size(minimal.get(item_key)),
                reverse=True,
            ):
                if json_size(minimal) <= budget:
                    break
                if key in protected_keys or key in shrink_keys:
                    continue
                minimal.pop(key, None)
        if omitted_keys:
            minimal["budget_omitted_keys"] = sorted(omitted_keys)
        if json_size(minimal) <= budget:
            return minimal
        core = {
            key: minimal[key]
            for key in ("project_id", "task", "mode", "truncated", "budget_truncated")
            if key in minimal
        }
        core.setdefault("truncated", True)
        core.setdefault("budget_truncated", True)
        return core
    return shrunk


def budget_with_sections(
    payload: dict[str, Any],
    *,
    max_chars: int | None = None,
    shrink_keys: tuple[str, ...] = (),
    min_keep: dict[str, int] | None = None,
    section_keys: tuple[str, ...] = (),
    truncation_warning: str = "",
    initial_counts: dict[str, int] | None = None,
) -> dict[str, Any]:
    """按预算收缩并在响应中附带 section_counts/omitted_sections/budget_used。"""
    budget = max_chars or response_budget_chars()

    def _counts(obj: dict[str, Any]) -> dict[str, int]:
        return {
            key: len(obj.get(key)) if isinstance(obj.get(key), list) else 0
            for key in section_keys
        }

    totals = _counts(payload)
    if initial_counts:
        for key, value in initial_counts.items():
            try:
                totals[key] = max(totals.get(key, 0), int(value or 0))
            except (TypeError, ValueError):
                continue
    base: dict[str, Any] = copy.deepcopy(payload)
    for meta_key in ("section_counts", "omitted_sections", "budget_used"):
        base.pop(meta_key, None)
    all_omitted_keys: set[str] = set()

    def _decorate(obj: dict[str, Any]) -> dict[str, Any]:
        current = _counts(obj)
        all_omitted_keys.update(
            str(item) for item in (obj.get("budget_omitted_keys") or [])
        )
        omitted_keys = sorted(all_omitted_keys)
        section_counts: dict[str, dict[str, int]] = {}
        omitted_sections: dict[str, int] = {}
        for key in section_keys:
            total = totals.get(key, 0)
            returned = current.get(key, 0)
            omitted = max(0, total - returned)
            if total > 0 or returned > 0:
                section_counts[key] = {
                    "total": total,
                    "returned": returned,
                    "omitted": omitted,
                }
            if omitted > 0:
                omitted_sections[key] = omitted
        out = dict(obj)
        out["section_counts"] = section_counts
        out["omitted_sections"] = omitted_sections
        if omitted_keys:
            out["budget_omitted_keys"] = omitted_keys
        if out.get("budget_truncated"):
            warnings = list(out.get("warnings") or [])
            if truncation_warning and not any(
                "response_budget_truncated" in str(item) for item in warnings
            ):
                warnings.append(truncation_warning)
            out["warnings"] = warnings[:10]
        out["budget_used"] = {"chars": 0, "budget_chars": budget}
        for _ in range(3):
            size = json_size(out)
            if out["budget_used"]["chars"] == size:
                break
            out["budget_used"]["chars"] = size
        return out

    # 未超预算时先尝试完整内容 + 元数据，避免无谓裁剪。
    direct_out = _decorate(base)
    if json_size(direct_out) <= budget:
        return direct_out

    # 超出预算：按完整内容实际大小计算需收紧的目标，按超出量逐步收缩正文，
    # 避免为元数据固定预留空间导致无谓裁剪核心区段。
    target = budget
    working = base
    for _ in range(6):
        effective_target = min(target, json_size(working))
        working = enforce_budget(
            working,
            max_chars=effective_target,
            shrink_keys=shrink_keys,
            min_keep=min_keep,
        )
        if not isinstance(working, dict):
            return working
        out = _decorate(working)
        if json_size(out) <= budget:
            return out
        excess = json_size(out) - budget
        content_size = json_size(working)
        new_target = max(256, content_size - excess - 16)
        if new_target >= content_size:
            new_target = max(128, content_size - 64)
        if new_target >= effective_target and new_target >= content_size:
            break
        target = new_target
    # 极端预算下移除元数据并做最后硬裁剪，优先保证响应不超硬上限。
    trimmed = enforce_budget(
        working,
        max_chars=budget,
        shrink_keys=shrink_keys,
        min_keep=min_keep,
    )
    if isinstance(trimmed, dict):
        decorated_trimmed = _decorate(trimmed)
        if json_size(decorated_trimmed) <= budget:
            return decorated_trimmed
        fallback = enforce_budget(
            decorated_trimmed,
            max_chars=budget,
            shrink_keys=shrink_keys,
            min_keep=min_keep,
        )
        if isinstance(fallback, dict):
            if isinstance(fallback.get("budget_used"), dict):
                for _ in range(3):
                    size = json_size(fallback)
                    if fallback["budget_used"].get("chars") == size:
                        break
                    fallback["budget_used"]["chars"] = size
            return fallback
        return decorated_trimmed
    return working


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
        "NODE_NOT_FOUND": "未找到指定知识节点，请确认节点 ID 与项目归属",
        "SESSION_NOT_FOUND": "分析 Session 不存在，请通过 list_sessions 获取有效 Session ID",
        "SUBMISSION_NOT_FOUND": "未找到对应提交批次；请确认 submission_id/batch_id/operation_id 与项目归属",
        "BATCH_NOT_FOUND": "审批批次不存在或不属于当前项目",
        "REPORT_NOT_FOUND": "该 Session 尚无可用分析报告",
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
        "conflict_checked",
        "checked_nodes",
        "checked_updates",
        "candidates_examined",
        "nodes_with_conflict",
    ):
        if key in hint:
            out[key] = hint[key]
    details = hint.get("details")
    if isinstance(details, list):
        out["details_count"] = len(details)
        out["details"] = details[:3]
    return out


def source_summary(source: Any) -> dict[str, Any]:
    """来源结构摘要：用于写入回执与批次详情，说明证据链是否随写入保留。"""
    if not isinstance(source, dict) or not source:
        return {"has_source": False, "code_refs": 0, "doc_refs": 0, "evidence": 0}
    code_refs = 0
    if isinstance(source.get("code_ref"), dict) and source.get("code_ref"):
        code_refs += 1
    if isinstance(source.get("code_refs"), list):
        code_refs += sum(1 for ref in source["code_refs"] if isinstance(ref, dict) and ref)
    doc_refs = 0
    if isinstance(source.get("doc_ref"), dict) and source.get("doc_ref"):
        doc_refs += 1
    if isinstance(source.get("doc_refs"), list):
        doc_refs += sum(1 for ref in source["doc_refs"] if isinstance(ref, dict) and ref)
    evidence = 0
    if isinstance(source.get("evidence"), list):
        evidence = sum(1 for ev in source["evidence"] if isinstance(ev, dict) and ev)
    summary: dict[str, Any] = {
        "has_source": True,
        "code_refs": code_refs,
        "doc_refs": doc_refs,
        "evidence": evidence,
    }
    for key in ("origin", "source_ref", "release_id", "document_id", "agent_key_id"):
        if source.get(key) not in (None, ""):
            summary[key] = source[key]
    return summary


def _compact_batch_item(
    item: dict[str, Any],
    level: str,
    targets: dict[str, Any],
) -> dict[str, Any]:
    payload_raw = item.get("payload")
    payload: dict[str, Any] = payload_raw if isinstance(payload_raw, dict) else {}
    out: dict[str, Any] = {
        "id": item.get("id"),
        "seq": item.get("seq"),
        "item_type": item.get("item_type"),
        "action": item.get("action"),
        "entity_type": item.get("entity_type"),
        "target_id": item.get("target_id"),
        "title": payload.get("title") or payload.get("node_id"),
        "source_summary": source_summary(payload.get("source")),
    }
    diff = item.get("diff")
    if isinstance(diff, dict):
        fields = [
            str(change.get("field"))
            for change in (diff.get("changes") or [])
            if isinstance(change, dict) and change.get("field")
        ]
        if fields:
            out["diff_fields"] = fields
        elif diff.get("historical") is True:
            out["diff_historical"] = True
    if level == "full":
        out["payload"] = copy.deepcopy(payload)
        if isinstance(diff, dict):
            out["diff"] = copy.deepcopy(diff)
        target_key = str(item.get("target_id") or payload.get("node_id") or "")
        target = targets.get(target_key)
        if isinstance(target, dict):
            out["target"] = {
                "node_id": target.get("node_id"),
                "type": target.get("type"),
                "title": target.get("title"),
                "status": target.get("status"),
                "version": target.get("version"),
                "freshness": target.get("freshness"),
            }
    return out


def compact_batch(batch: dict[str, Any], detail_level: str = "summary") -> dict[str, Any]:
    level = normalize_detail_level(detail_level)
    out: dict[str, Any] = {
        "batch_id": batch.get("batch_id"),
        "project_id": batch.get("project_id"),
        "submission_id": batch.get("submission_id"),
        "operation_id": batch.get("operation_id"),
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
    created = batch.get("created")
    if isinstance(created, list) and created:
        out["created"] = created[:20]
        out["created_count"] = len(created)
    if batch.get("edges_created") not in (None, 0):
        out["edges_created"] = batch.get("edges_created")
    has_items = isinstance(batch.get("items"), list)
    items = batch["items"] if has_items else []
    reported_count = batch.get("item_count")
    item_count = (
        int(reported_count)
        if isinstance(reported_count, int) and not isinstance(reported_count, bool)
        else len(items)
    )
    targets = batch.get("targets") if isinstance(batch.get("targets"), dict) else {}
    if level in {"standard", "full"}:
        out["item_count"] = item_count
        if not has_items:
            out["items"] = []
            if item_count > 0:
                out["items_omitted"] = True
                out["truncated"] = True
                out["omitted_count"] = item_count
        else:
            compact_items = [
                _compact_batch_item(item, level, targets)
                for item in items[:50]
                if isinstance(item, dict)
            ]
            out["items"] = compact_items
            if len(items) > len(compact_items):
                out["truncated"] = True
                out["omitted_count"] = len(items) - len(compact_items)
    else:
        out["item_count"] = item_count
    return out
