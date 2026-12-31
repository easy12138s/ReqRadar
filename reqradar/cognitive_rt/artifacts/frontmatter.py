"""Markdown + YAML Frontmatter 解析、规范化与服务端统计字段重算。"""

from __future__ import annotations

import re
from typing import Any

import yaml

EVIDENCE_INLINE_RE = re.compile(r"\{\{\s*evidence:([A-Za-z0-9_\-\.:]+)\s*\}\}")


class FrontmatterError(ValueError):
    code = "FRONTMATTER_INVALID"

    def __init__(self, message: str, *, missing: list[str] | None = None) -> None:
        super().__init__(message)
        self.missing = missing or []


def split_frontmatter(content: str) -> tuple[dict[str, Any], str]:
    text = str(content or "").replace("\r\n", "\n")
    if not text.startswith("---\n"):
        raise FrontmatterError("缺少 YAML Frontmatter 起始 ---")
    marker = text.find("\n---", 4)
    if marker < 0:
        raise FrontmatterError("缺少 YAML Frontmatter 结束 ---")
    raw_fm = text[4:marker]
    body = text[marker + 4 :].lstrip("\n")
    try:
        data = yaml.safe_load(raw_fm) or {}
    except yaml.YAMLError as exc:
        raise FrontmatterError(f"Frontmatter YAML 解析失败: {exc}") from exc
    if not isinstance(data, dict):
        raise FrontmatterError("Frontmatter 必须为对象")
    return data, body


def parse_sections(body: str) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in str(body or "").splitlines():
        if line.startswith("## "):
            current = {"title": line[3:].strip(), "lines": []}
            sections.append(current)
        elif current is not None:
            current["lines"].append(line)
    return [{"title": s["title"], "content": "\n".join(s["lines"]).strip()} for s in sections]


def _count_list_items(text: str) -> int:
    count = 0
    for line in str(text or "").splitlines():
        if re.match(r"^\s*([-*]|\d+\.)\s+\S", line):
            count += 1
    return count


def _section_text(sections: list[dict[str, Any]], keywords: tuple[str, ...]) -> str:
    parts = [s["content"] for s in sections if any(k in s["title"] for k in keywords)]
    return "\n".join(parts)


def compute_server_stats(body: str, frontmatter: dict[str, Any]) -> dict[str, Any]:
    sections = parse_sections(body)
    evidence_ids = set()
    for eid in frontmatter.get("evidence_ids") or []:
        if eid:
            evidence_ids.add(str(eid))
    for m in EVIDENCE_INLINE_RE.finditer(body):
        evidence_ids.add(m.group(1))
    return {
        "risks": _count_list_items(_section_text(sections, ("风险", "Risk"))),
        "modules": _count_list_items(_section_text(sections, ("影响", "模块", "Impact"))),
        "open_questions": _count_list_items(_section_text(sections, ("待确认", "开放问题", "问题", "Question"))),
        "evidence_ids": sorted(evidence_ids),
    }


def normalize_revision(
    content: str,
    template: dict[str, Any],
    *,
    server_fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """解析 + 校验必需字段 + 忽略 Agent 统计声明并重算 + 规范化内容。"""
    fm, body = split_frontmatter(content)
    required = list(template.get("required_frontmatter") or [])
    missing = []
    for field in required:
        if field not in fm or fm.get(field) is None:
            missing.append(field)
        elif isinstance(fm.get(field), str) and not fm.get(field).strip():
            missing.append(field)
    if missing:
        raise FrontmatterError(f"Frontmatter 缺少必需字段: {', '.join(missing)}", missing=missing)
    if str(fm.get("template_key")) != template["template_key"]:
        raise FrontmatterError(f"template_key 不匹配：期望 {template['template_key']}")
    if str(fm.get("template_version")) != template["template_version"]:
        raise FrontmatterError(f"template_version 不匹配：期望 {template['template_version']}")
    stats = compute_server_stats(body, fm)
    warnings: list[dict[str, Any]] = []
    declared_map = {
        "risks": ("risks", "risk_count"),
        "modules": ("modules", "module_count", "affected_modules"),
        "open_questions": ("open_questions", "open_question_count"),
    }
    for field, aliases in declared_map.items():
        for alias in aliases:
            if alias in fm and fm.get(alias) != stats[field]:
                warnings.append(
                    {
                        "code": "DECLARED_STAT_IGNORED",
                        "field": alias,
                        "declared": fm.get(alias),
                        "computed": stats[field],
                    }
                )
    if "evidence_ids" in fm:
        declared_evidence = sorted(str(x) for x in (fm.get("evidence_ids") or []))
        if declared_evidence != stats["evidence_ids"]:
            warnings.append(
                {
                    "code": "EVIDENCE_IDS_NORMALIZED",
                    "declared": declared_evidence,
                    "computed": stats["evidence_ids"],
                }
            )
    if server_fields:
        for key, value in server_fields.items():
            if fm.get(key) != value:
                warnings.append(
                    {"code": "SERVER_FIELD_RECOMPUTED", "field": key, "declared": fm.get(key), "computed": value}
                )
    normalized_fm = dict(fm)
    normalized_fm["risks"] = stats["risks"]
    normalized_fm["modules"] = stats["modules"]
    normalized_fm["open_questions"] = stats["open_questions"]
    normalized_fm["evidence_ids"] = stats["evidence_ids"]
    for key, value in (server_fields or {}).items():
        normalized_fm[key] = value
    # 固定 key 顺序：模板/标题/状态/证据/统计/服务端字段，其余保持
    ordered_keys = [
        "template_key",
        "template_version",
        "title",
        "status",
        "evidence_ids",
        "risks",
        "modules",
        "open_questions",
    ]
    for key in (server_fields or {}):
        if key not in ordered_keys:
            ordered_keys.append(key)
    ordered_fm: dict[str, Any] = {}
    for key in ordered_keys:
        if key in normalized_fm:
            ordered_fm[key] = normalized_fm[key]
    for key, value in normalized_fm.items():
        if key not in ordered_fm:
            ordered_fm[key] = value
    try:
        frontmatter_text = yaml.safe_dump(ordered_fm, allow_unicode=True, sort_keys=False).strip()
    except TypeError:
        frontmatter_text = yaml.safe_dump(json_safe(ordered_fm), allow_unicode=True, sort_keys=False).strip()
    normalized_content = f"---\n{frontmatter_text}\n---\n\n{body.strip()}\n"
    return {
        "frontmatter": ordered_fm,
        "body": body,
        "sections": [s["title"] for s in parse_sections(body)],
        "stats": stats,
        "warnings": warnings,
        "normalized_content": normalized_content,
        "evidence_ids": stats["evidence_ids"],
    }


def json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def validate_required_sections(parsed: dict[str, Any], template: dict[str, Any]) -> list[dict[str, Any]]:
    present = set(parsed.get("sections") or [])
    missing = [s for s in (template.get("required_sections") or []) if s not in present]
    return [
        {"code": "MISSING_REQUIRED_SECTION", "severity": "HARD", "message": f"缺少必需章节: {s}", "section": s}
        for s in missing
    ]
