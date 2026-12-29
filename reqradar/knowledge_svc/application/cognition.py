"""认知来源规范化：长期证据摘要（source.evidence）与后续 code_ref/doc_ref 契约。"""

from __future__ import annotations

import copy
from typing import Any

from reqradar.knowledge_svc.errors import UserInputError

EVIDENCE_MAX_ITEMS = 20
EVIDENCE_EXCERPT_MAX = 500
CODE_REFS_MAX_ITEMS = 50
CODE_REF_SYMBOL_KINDS = frozenset({"file", "directory", "module", "class", "function", "method"})
_CODE_REF_OPTIONAL_STR_KEYS = (
    "repo_revision",
    "qualified_name",
    "code_module_id",
    "content_hash",
    "git_commit",
)
DOC_REFS_MAX_ITEMS = 50
_DOC_REF_OPTIONAL_STR_KEYS = ("source_id", "document_id", "chunk_id", "section_path")

EVIDENCE_WHITELIST: tuple[str, ...] = (
    "evidence_id",
    "kind",
    "type",
    "source_uri",
    "source_display_name",
    "excerpt",
    "observed_at",
    "session_id",
    "source_revision",
    "confidence",
)


def _is_empty_value(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _normalize_evidence_entry(item: dict[str, Any]) -> dict[str, Any] | None:
    entry: dict[str, Any] = {}
    for key in EVIDENCE_WHITELIST:
        if key not in item:
            continue
        value = item[key]
        if value is None:
            continue
        if key == "excerpt":
            text = str(value)
            entry[key] = text[:EVIDENCE_EXCERPT_MAX]
        elif key == "confidence":
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                entry[key] = max(0.0, min(1.0, float(value)))
            else:
                try:
                    entry[key] = max(0.0, min(1.0, float(str(value))))
                except (TypeError, ValueError):
                    continue
        else:
            if _is_empty_value(value):
                continue
            entry[key] = str(value)
    if not entry or all(_is_empty_value(v) for v in entry.values()):
        return None
    return entry


def _normalize_repo_file_path(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise UserInputError("code_ref.file_path 必须为非空字符串")
    path = value.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    path = path.lstrip("/")
    if not path:
        raise UserInputError("code_ref.file_path 必须为非空字符串")
    return path


def normalize_code_ref(ref: dict[str, Any]) -> dict[str, Any]:
    """校验并规范化 source.code_ref（未知键丢弃，非法抛 UserInputError）。"""
    if not isinstance(ref, dict):
        raise UserInputError("code_ref 必须为对象")

    normalized: dict[str, Any] = {}
    if "source_id" in ref:
        source_id = ref.get("source_id")
        if not isinstance(source_id, str) or not source_id.strip():
            raise UserInputError("code_ref.source_id 必须为非空字符串")
        normalized["source_id"] = source_id.strip()
    if "file_path" in ref and ref.get("file_path") not in (None, ""):
        normalized["file_path"] = _normalize_repo_file_path(ref.get("file_path"))
    if "symbol_kind" in ref:
        symbol_kind = ref.get("symbol_kind")
        if not isinstance(symbol_kind, str) or symbol_kind.strip().lower() not in CODE_REF_SYMBOL_KINDS:
            raise UserInputError(
                f"code_ref.symbol_kind 非法: {symbol_kind!r}，合法值: {sorted(CODE_REF_SYMBOL_KINDS)}"
            )
        normalized["symbol_kind"] = symbol_kind.strip().lower()
    if not any(key in normalized for key in ("file_path", "code_module_id")):
        raise UserInputError("code_ref 至少包含 file_path 或 code_module_id 之一")
    for key in _CODE_REF_OPTIONAL_STR_KEYS:
        if key not in ref or ref[key] is None:
            continue
        value = ref[key]
        if not isinstance(value, str):
            raise UserInputError(f"code_ref.{key} 必须为字符串")
        if value.strip():
            normalized[key] = value.strip()
        elif key != "qualified_name":
            raise UserInputError(f"code_ref.{key} 不能为空字符串")

    line_start = ref.get("line_start")
    line_end = ref.get("line_end")
    for key, value in (("line_start", line_start), ("line_end", line_end)):
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int):
            raise UserInputError(f"code_ref.{key} 必须为整数")
        if value < 0:
            raise UserInputError(f"code_ref.{key} 不能为负数")
        normalized[key] = value
    if (
        "line_start" in normalized
        and "line_end" in normalized
        and normalized["line_start"] > normalized["line_end"]
    ):
        raise UserInputError("code_ref.line_start 不能大于 line_end")
    return normalized


def _normalize_code_refs_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise UserInputError("source.code_refs 必须为数组")
    normalized: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for item in value:
        ref = normalize_code_ref(item)
        key = (
            ref.get("source_id"),
            ref.get("file_path"),
            ref.get("qualified_name"),
            ref.get("symbol_kind"),
            ref.get("code_module_id"),
        )
        if key in seen:
            continue
        seen.add(key)
        normalized.append(ref)
        if len(normalized) >= CODE_REFS_MAX_ITEMS:
            break
    return normalized


def normalize_doc_ref(ref: dict[str, Any]) -> dict[str, Any]:
    """校验并规范化 source.doc_ref。

    raw_context_id 是本次上传的定位字段；source_id/document_id 是跨上传稳定身份。
    旧数据仅含 raw_context_id 时仍兼容（fallback source_id = doc:<raw_context_id>）。
    """
    if not isinstance(ref, dict):
        raise UserInputError("doc_ref 必须为对象")
    raw_context_id = ref.get("raw_context_id")
    if not isinstance(raw_context_id, str) or not raw_context_id.strip():
        raise UserInputError("doc_ref.raw_context_id 必须为非空字符串")
    content_hash = ref.get("content_hash")
    if not isinstance(content_hash, str) or not content_hash.strip():
        raise UserInputError("doc_ref.content_hash 必须为非空字符串")
    normalized: dict[str, Any] = {
        "raw_context_id": raw_context_id.strip(),
        "content_hash": content_hash.strip(),
    }
    for key in _DOC_REF_OPTIONAL_STR_KEYS:
        if key not in ref or ref[key] is None:
            continue
        value = ref[key]
        if not isinstance(value, str):
            raise UserInputError(f"doc_ref.{key} 必须为字符串")
        if value.strip():
            normalized[key] = value.strip()
    page_number = ref.get("page_number")
    if page_number is not None:
        if isinstance(page_number, bool) or not isinstance(page_number, int):
            raise UserInputError("doc_ref.page_number 必须为整数")
        if page_number < 0:
            raise UserInputError("doc_ref.page_number 不能为负数")
        normalized["page_number"] = page_number
    return normalized


def _normalize_doc_refs_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise UserInputError("source.doc_refs 必须为数组")
    normalized: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for item in value:
        ref = normalize_doc_ref(item)
        key = (
            ref["raw_context_id"],
            ref.get("source_id"),
            ref.get("document_id"),
            ref.get("chunk_id"),
            ref.get("section_path"),
            ref["content_hash"],
        )
        if key in seen:
            continue
        seen.add(key)
        normalized.append(ref)
        if len(normalized) >= DOC_REFS_MAX_ITEMS:
            break
    return normalized


def normalize_source(source: dict[str, Any] | None) -> dict[str, Any]:
    """清洗 source.evidence 与 code_ref/code_refs、doc_ref/doc_refs，保留其余 source 字段原样。

    - evidence 白名单键；excerpt 截断 500；丢弃非 dict/全空条目；最多 20 条；
      evidence 非 list 时丢弃该键（保留 evidence_id/source_ref 等旧字段）；
    - code_ref 单对象校验；code_refs 数组逐项校验、去重、最多 50 条；非法抛 UserInputError；
    - doc_ref 单对象校验（raw_context_id + content_hash）；doc_refs 数组逐项校验、去重、最多 50 条。
    """
    if not isinstance(source, dict):
        return {}
    result = copy.deepcopy(source)
    if "code_ref" in result:
        result["code_ref"] = normalize_code_ref(result["code_ref"])
    if "code_refs" in result:
        result["code_refs"] = _normalize_code_refs_list(result["code_refs"])
    if "doc_ref" in result:
        result["doc_ref"] = normalize_doc_ref(result["doc_ref"])
    if "doc_refs" in result:
        result["doc_refs"] = _normalize_doc_refs_list(result["doc_refs"])
    if "evidence" not in result:
        return result
    raw_evidence = result.get("evidence")
    if not isinstance(raw_evidence, list):
        result.pop("evidence", None)
        return result
    cleaned: list[dict[str, Any]] = []
    for item in raw_evidence:
        if not isinstance(item, dict):
            continue
        entry = _normalize_evidence_entry(item)
        if entry is None:
            continue
        cleaned.append(entry)
        if len(cleaned) >= EVIDENCE_MAX_ITEMS:
            break
    result["evidence"] = cleaned
    return result
