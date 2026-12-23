"""认知来源规范化：长期证据摘要（source.evidence）与后续 code_ref/doc_ref 契约。"""

from __future__ import annotations

import copy
from typing import Any

EVIDENCE_MAX_ITEMS = 20
EVIDENCE_EXCERPT_MAX = 500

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


def normalize_source(source: dict[str, Any] | None) -> dict[str, Any]:
    """清洗 source.evidence 列表，保留其余 source 字段原样。

    - 白名单键；excerpt 截断 500；丢弃非 dict/全空条目；最多 20 条；
    - evidence 非 list 时丢弃该键（保留 evidence_id/source_ref 等旧字段）。
    """
    if not isinstance(source, dict):
        return {}
    result = copy.deepcopy(source)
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
