"""TemplateRegistry — 模板定义单一来源（prompt 片段 / Frontmatter Schema / 质检规则 / 渲染映射）。"""

from __future__ import annotations

import copy
from typing import Any

from reqradar.cognitive_rt.prompts.assembler import FrozenVersionUnavailableError


def _template(
    key: str,
    version: str,
    *,
    title: str,
    required_sections: list[str],
    optional_sections: list[str],
    required_frontmatter: list[str],
    stats_fields: list[str],
    render_map: dict[str, str],
) -> dict[str, Any]:
    return {
        "template_key": key,
        "template_version": version,
        "title": title,
        "required_sections": list(required_sections),
        "optional_sections": list(optional_sections),
        "required_frontmatter": list(required_frontmatter),
        "stat_fields": list(stats_fields),
        "render_map": dict(render_map),
    }


_BASE_FM = ["template_key", "template_version", "title", "status"]
_BASE_STATS = ["risks", "modules", "open_questions", "evidence_ids", "revision_no", "source_run_id", "validation_status"]
_BASE_RENDER = {
    "template_key": "frontmatter.template_key",
    "title": "frontmatter.title",
    "status": "frontmatter.status",
    "sections": "markdown.sections",
    "evidence_ids": "frontmatter.evidence_ids",
}

_REGISTRY: dict[tuple[str, str], dict[str, Any]] = {
    ("REQUIREMENT_ANALYSIS", "v1"): _template(
        "REQUIREMENT_ANALYSIS",
        "v1",
        title="需求分析报告",
        required_sections=["结论", "证据", "风险", "待确认问题"],
        optional_sections=["影响范围", "假设", "验证要点", "建议"],
        required_frontmatter=_BASE_FM + ["evidence_ids"],
        stats_fields=_BASE_STATS,
        render_map=_BASE_RENDER,
    ),
    ("CHANGE_IMPACT", "v1"): _template(
        "CHANGE_IMPACT",
        "v1",
        title="变更影响分析",
        required_sections=["结论", "影响范围", "风险", "待确认问题"],
        optional_sections=["证据", "假设", "验证要点"],
        required_frontmatter=_BASE_FM + ["evidence_ids"],
        stats_fields=_BASE_STATS,
        render_map=_BASE_RENDER,
    ),
    ("TECHNICAL_INVESTIGATION", "v1"): _template(
        "TECHNICAL_INVESTIGATION",
        "v1",
        title="技术调研报告",
        required_sections=["结论", "方案对比", "风险", "待确认问题"],
        optional_sections=["证据", "影响范围", "验证要点"],
        required_frontmatter=_BASE_FM + ["evidence_ids"],
        stats_fields=_BASE_STATS,
        render_map=_BASE_RENDER,
    ),
    ("PLAN", "v1"): _template(
        "PLAN",
        "v1",
        title="实施计划",
        required_sections=["目标", "步骤", "风险", "验收"],
        optional_sections=["依赖", "待确认问题", "证据"],
        required_frontmatter=_BASE_FM + ["evidence_ids"],
        stats_fields=_BASE_STATS,
        render_map=_BASE_RENDER,
    ),
    ("VALIDATION_RECORD", "v1"): _template(
        "VALIDATION_RECORD",
        "v1",
        title="验证记录",
        required_sections=["验证范围", "结果", "结论"],
        optional_sections=["证据", "待确认问题"],
        required_frontmatter=_BASE_FM,
        stats_fields=["evidence_ids", "revision_no", "source_run_id", "validation_status"],
        render_map=_BASE_RENDER,
    ),
}
CURRENT_TEMPLATE_VERSIONS: dict[str, str] = {
    key: version for key, version in _REGISTRY.keys()
}
TEMPLATE_TYPES = tuple(sorted({k for k, _ in _REGISTRY}))
RUN_TYPE_TEMPLATE_MAP = {
    "LOCAL_VALIDATION": "VALIDATION_RECORD",
    "PLAN_GENERATION": "PLAN",
}


def list_templates() -> list[dict[str, Any]]:
    return [copy.deepcopy(v) for v in _REGISTRY.values()]


def get_template(template_key: str, version: str | None = None) -> dict[str, Any]:
    version = version or CURRENT_TEMPLATE_VERSIONS.get(template_key)
    if not version:
        raise FrozenVersionUnavailableError("template", f"{template_key}:missing")
    tpl = _REGISTRY.get((template_key, version))
    if tpl is None:
        raise FrozenVersionUnavailableError("template", f"{template_key}:{version}")
    return copy.deepcopy(tpl)


def register_template(template: dict[str, Any], *, make_current: bool = True) -> None:
    """测试/发布新模板版本（旧 Run 冻结版本不受影响）。"""
    key = str(template["template_key"])
    version = str(template["template_version"])
    _REGISTRY[(key, version)] = copy.deepcopy(template)
    if make_current:
        CURRENT_TEMPLATE_VERSIONS[key] = version


def resolve_template_for_run(run_type: str, input_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    if run_type in RUN_TYPE_TEMPLATE_MAP:
        key = RUN_TYPE_TEMPLATE_MAP[run_type]
    else:
        snap = dict(input_snapshot or {})
        hint = str(snap.get("template_type") or snap.get("template_key") or "").upper()
        if hint in {"CHANGE_IMPACT", "TECHNICAL_INVESTIGATION", "REQUIREMENT_ANALYSIS"}:
            key = hint
        else:
            focus = str(snap.get("analysis_focus") or "")
            if any(w in focus for w in ("变更", "影响", "change")):
                key = "CHANGE_IMPACT"
            elif any(w in focus for w in ("调研", "技术", "investigation")):
                key = "TECHNICAL_INVESTIGATION"
            else:
                key = "REQUIREMENT_ANALYSIS"
    return get_template(key, CURRENT_TEMPLATE_VERSIONS.get(key))


def template_prompt_fragment(template: dict[str, Any]) -> str:
    return (
        f"模板 {template['template_key']}/{template['template_version']}；"
        f"必需章节：{'、'.join(template['required_sections'])}；"
        f"必需 Frontmatter：{'、'.join(template['required_frontmatter'])}"
    )
