"""Report/Plan 生成辅助（P3 将进一步接入 TemplateRegistry 与 Quality Gate）。"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.artifacts import service as artifact_service
from reqradar.cognitive_rt.domain.enums import ArtifactType
from reqradar.cognitive_rt.domain.session import get_session_row


def _yaml_value(value: Any) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(json.dumps(str(v), ensure_ascii=False) for v in value) + "]"
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value, ensure_ascii=False) if isinstance(value, str) else str(value)


def build_markdown_from_result(
    result: dict[str, Any],
    *,
    template_key: str = "REQUIREMENT_ANALYSIS",
    template_version: str = "v1",
    title: str | None = None,
) -> str:
    conclusions = result.get("conclusions") or result.get("summary") or []
    evidence_ids = result.get("evidence_ids") or []
    if not evidence_ids:
        for item in conclusions if isinstance(conclusions, list) else []:
            if isinstance(item, dict):
                evidence_ids.extend(item.get("evidence_ids") or [])
    lines = [
        "---",
        f"template_key: {template_key}",
        f"template_version: {template_version}",
        f"title: {_yaml_value(title or result.get('title') or '分析报告')}",
        "status: draft",
        f"evidence_ids: {_yaml_value(sorted(set(str(e) for e in evidence_ids)))}",
    ]
    for key in ("risks", "assumptions", "open_questions"):
        lines.append(f"{key}: {_yaml_value(len(result.get(key) or []))}")
    lines.append("---")
    lines.append(f"# {title or result.get('title') or '分析报告'}")
    lines.append("")
    lines.append("## 结论")
    if isinstance(conclusions, str):
        lines.append(conclusions)
    else:
        for item in conclusions or []:
            if isinstance(item, dict):
                lines.append(f"- {item.get('statement') or item.get('summary') or json.dumps(item, ensure_ascii=False)}")
            else:
                lines.append(f"- {item}")
    lines.append("")
    lines.append("## 影响范围")
    impact = result.get("impact_scope") or {}
    if isinstance(impact, dict):
        for mod in impact.get("modules") or []:
            lines.append(f"- {mod}")
    for mod in impact if isinstance(impact, list) else []:
        lines.append(f"- {mod}")
    lines.append("")
    lines.append("## 证据")
    for eid in sorted(set(str(e) for e in evidence_ids)):
        lines.append(f"- {{{{evidence:{eid}}}}}")
    lines.append("")
    lines.append("## 风险")
    for item in result.get("risks") or []:
        if isinstance(item, dict):
            lines.append(f"- {item.get('description') or item.get('title') or json.dumps(item, ensure_ascii=False)}")
        else:
            lines.append(f"- {item}")
    lines.append("")
    lines.append("## 待确认问题")
    for item in result.get("open_questions") or []:
        lines.append(f"- {item.get('question') if isinstance(item, dict) else item}")
    return "\n".join(lines) + "\n"


async def generate_report_revision(
    db: AsyncSession,
    *,
    session_id: Any,
    run_id: Any,
    run_result: dict[str, Any],
    artifact_type: str = ArtifactType.REPORT.value,
    template_key: str | None = None,
    template_version: str = "v1",
    created_by: str | None = None,
    expected_parent_revision_id: Any | None = None,
) -> dict[str, Any]:
    session_row = await get_session_row(db, session_id)
    artifact = await artifact_service.get_or_create_artifact(db, session_row, artifact_type)
    if template_key is None:
        template_key = "PLAN" if artifact_type == ArtifactType.PLAN.value else "REQUIREMENT_ANALYSIS"
    content = build_markdown_from_result(
        run_result, template_key=template_key, template_version=template_version
    )
    return await artifact_service.create_revision(
        db,
        artifact_id=artifact.id,
        content=content,
        session_row=session_row,
        expected_parent_revision_id=expected_parent_revision_id,
        source_run_id=run_id,
        source_type="report_generation",
        created_by=created_by or "report_generation",
        template_key=template_key,
        template_version=template_version,
        metadata={"template_key": template_key, "template_version": template_version},
    )
