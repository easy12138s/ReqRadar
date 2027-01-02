"""Report/Plan 生成：report_generation 任务 Agent 基于冻结 run_result 与模板生成 Revision。"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.artifacts import service as artifact_service
from reqradar.cognitive_rt.artifacts import template_registry
from reqradar.cognitive_rt.artifacts.frontmatter import FrontmatterError, normalize_revision
from reqradar.cognitive_rt.domain.enums import ArtifactType
from reqradar.cognitive_rt.prompts.assembler import PromptAssembler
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


class ReportGenerationError(ValueError):
    code = "REPORT_GENERATION_FAILED"
    status_code = 502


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
    llm_call: Any | None = None,
    report_agent_config: dict[str, Any] | None = None,
    template: dict[str, Any] | None = None,
) -> dict[str, Any]:
    session_row = await get_session_row(db, session_id)
    artifact = await artifact_service.get_or_create_artifact(db, session_row, artifact_type)
    if template_key is None:
        template_key = "PLAN" if artifact_type == ArtifactType.PLAN.value else "REQUIREMENT_ANALYSIS"
    if not template:
        try:
            template = template_registry.get_template(template_key, template_version)
        except Exception:  # noqa: BLE001 - 模板缺失时走显式错误
            template = template_registry.resolve_template_for_run(str(artifact_type or "REPORT"))
    if llm_call is not None and template is not None:
        agent_cfg = dict(report_agent_config or {})
        if not str(agent_cfg.get("system_prompt") or "").strip():
            from reqradar.llm.roles import DEFAULT_TASK_PROMPTS

            agent_cfg["system_prompt"] = DEFAULT_TASK_PROMPTS["report_generation"]
        assembled = PromptAssembler().assemble(
            task_role="report_generation",
            agent_config=agent_cfg,
            effective_tools=[],
            template=template,
            dynamic_context={
                "run_result": run_result,
                "template_key": template.get("template_key"),
                "template_version": template.get("template_version"),
                "required_sections": template.get("required_sections") or [],
                "optional_sections": template.get("optional_sections") or [],
                "required_frontmatter": template.get("required_frontmatter") or [],
                "response_language": "zh-CN",
            },
        )
        # 释放数据库事务后再调用报告模型，避免慢调用占用连接。
        await db.commit()
        raw = await llm_call(
            messages=assembled.messages,
            tools=[],
            task_role="report_generation",
            agent=agent_cfg,
            context={"session_id": str(session_id), "project_id": str(session_row.project_id) if session_row.project_id else None},
        )
        if isinstance(raw, dict):
            raw_content = raw.get("content") or raw.get("structured_output")
        else:
            raw_content = raw
        content = str(raw_content or "").strip()
        if not content:
            raise ReportGenerationError("report_generation 未返回有效 Markdown 内容")
        try:
            normalized = normalize_revision(content, template)
            content = normalized["normalized_content"]
        except FrontmatterError as exc:
            raise ReportGenerationError(f"report_generation 输出不符合模板契约: {exc}") from exc
    else:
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
