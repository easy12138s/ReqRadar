"""两层 Quality Gate：确定性检查 + 独立语义审查 + 有限修复预算 + 用户覆盖审计。"""

from __future__ import annotations

import inspect
import json
from typing import Any, Callable
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.artifacts import service as artifact_service
from reqradar.cognitive_rt.artifacts.frontmatter import (
    FrontmatterError,
    normalize_revision,
    parse_sections,
    validate_required_sections,
)
from reqradar.cognitive_rt.domain import session as session_service
from reqradar.cognitive_rt.domain.audit import write_audit
from reqradar.cognitive_rt.domain.enums import AnalysisSessionStatus as SS, QualityStatus
from reqradar.cognitive_rt.domain.models import Artifact, ArtifactRevision
from reqradar.cognitive_rt.prompts.assembler import PromptAssembler
from reqradar.kernel.models import CognitiveSession, EvidenceRecord

REVIEW_SYSTEM_PROMPT = (
    "你是独立质量审查者（review_quality）。请不要复用主分析提示词，只依据给定 Revision 与模板要求"
    "审查：需求目标理解、范围明确性、核心结论清晰度、结论证据支撑、明显遗漏、风险合理性、"
    "技术建议可执行性、结论与证据矛盾、未解决问题与不确定性。"
)


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def _default_evidence_resolver(db: AsyncSession, evidence_id: str) -> dict[str, Any] | None:
    row = await db.get(EvidenceRecord, str(evidence_id))
    if row is None:
        return None
    project_id = None
    session_row = await db.get(CognitiveSession, row.session_id)
    if session_row is not None:
        project_id = str(session_row.project_id) if session_row.project_id else None
    return {"id": row.id, "project_id": project_id, "content": row.content}


async def deterministic_check(
    db: AsyncSession,
    revision: ArtifactRevision,
    template: dict[str, Any],
    *,
    evidence_resolver: Callable[[AsyncSession, str], Any] | None = None,
    required_artifact_types: list[str] | None = None,
) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    normalized: dict[str, Any] | None = None
    try:
        normalized = normalize_revision(
            revision.content,
            template,
            server_fields={
                "revision_no": int(revision.revision_no),
                "source_run_id": str(revision.source_run_id) if revision.source_run_id else None,
                "validation_status": revision.validation_status,
            },
        )
        warnings.extend(normalized["warnings"])
        findings.extend(validate_required_sections(normalized, template))
        fm_status = str((normalized.get("frontmatter") or {}).get("status") or "").strip().lower()
        if fm_status == "incomplete":
            findings.append({
                "code": "REPORT_INCOMPLETE",
                "severity": "HARD",
                "message": "报告状态为 incomplete，不能通过质量门禁",
            })
        if "evidence_ids" in (template.get("required_frontmatter") or []) and not normalized.get("evidence_ids"):
            findings.append({
                "code": "EVIDENCE_IDS_EMPTY",
                "severity": "HARD",
                "message": "报告未提供任何证据引用，不能通过质量门禁",
            })
    except FrontmatterError as exc:
        findings.append({"code": "FRONTMATTER_INVALID", "severity": "HARD", "message": str(exc)})
    # Revision 合法性
    if int(revision.revision_no or 0) < 1:
        findings.append({"code": "REVISION_INVALID", "severity": "HARD", "message": "revision_no 非法"})
    artifact = await db.get(Artifact, revision.artifact_id)
    if artifact is None:
        findings.append({"code": "ARTIFACT_MISSING", "severity": "HARD", "message": "Artifact 不存在"})
    # 必要产物存在性
    if required_artifact_types and artifact is not None:
        for atype in required_artifact_types:
            exists = (
                await db.execute(
                    select(Artifact).where(
                        Artifact.session_id == artifact.session_id,
                        Artifact.artifact_type == atype,
                    )
                )
            ).scalar_one_or_none()
            if exists is None:
                findings.append({"code": "REQUIRED_ARTIFACT_MISSING", "severity": "HARD", "message": f"缺少必要产物 {atype}"})
    # 证据存在性与 Project 归属
    evidence_ids = (normalized or {}).get("evidence_ids") or []
    resolver = evidence_resolver or _default_evidence_resolver
    artifact_project = None
    if artifact is not None:
        session_row = await db.get(CognitiveSession, artifact.session_id)
        artifact_project = str(session_row.project_id) if session_row and session_row.project_id else None
    for eid in evidence_ids:
        found = await _maybe_await(resolver(db, eid))
        if not found:
            findings.append({"code": "EVIDENCE_NOT_FOUND", "severity": "HARD", "message": f"证据不存在: {eid}", "evidence_id": eid})
        elif artifact_project and found.get("project_id") and str(found["project_id"]) != artifact_project:
            findings.append({
                "code": "EVIDENCE_PROJECT_MISMATCH", "severity": "HARD",
                "message": f"证据 {eid} 属于其他 Project", "evidence_id": eid,
            })
    hard_fail = any(f.get("severity") in ("HARD", "HIGH") for f in findings)
    return {
        "status": "FAIL" if hard_fail else "PASS",
        "findings": findings,
        "warnings": warnings,
        "normalized": normalized,
        "parsed": normalized,
    }


async def run_deterministic_gate(
    db: AsyncSession,
    revision_id: Any,
    template: dict[str, Any],
    *,
    evidence_resolver: Callable[..., Any] | None = None,
    required_artifact_types: list[str] | None = None,
) -> dict[str, Any]:
    revision = await db.get(ArtifactRevision, artifact_service._uuid(revision_id))
    if revision is None:
        raise artifact_service.ArtifactError("Revision 不存在", code="REVISION_NOT_FOUND", status_code=404)
    result = await deterministic_check(
        db, revision, template, evidence_resolver=evidence_resolver,
        required_artifact_types=required_artifact_types,
    )
    new_validation_status = "VALID" if result["status"] == "PASS" else "INVALID"
    if result["normalized"] is not None:
        normalized_content = result["normalized"]["normalized_content"]
        frontmatter_data = result["normalized"]["frontmatter"]
        stats_data = result["normalized"]["stats"]
        try:
            refreshed = normalize_revision(
                normalized_content,
                template,
                server_fields={
                    "revision_no": int(revision.revision_no),
                    "source_run_id": str(revision.source_run_id) if revision.source_run_id else None,
                    "validation_status": new_validation_status,
                },
            )
            normalized_content = refreshed["normalized_content"]
            frontmatter_data = refreshed["frontmatter"]
            stats_data = refreshed["stats"]
        except FrontmatterError:
            pass
        revision.content = normalized_content
        revision.metadata_ = {
            **dict(revision.metadata_ or {}),
            "frontmatter": frontmatter_data,
            "stats": stats_data,
        }
    revision.validation_status = new_validation_status
    if result["status"] == "FAIL":
        revision.quality_status = QualityStatus.NEEDS_REVISION.value
    else:
        if revision.quality_status in ("NEEDS_REVISION", "FAILED", "INVALID"):
            revision.quality_status = QualityStatus.PENDING.value
    await db.flush()
    check = await artifact_service.create_quality_check(
        db,
        revision_id=revision.id,
        layer="DETERMINISTIC",
        status=result["status"],
        findings=[*result["findings"], *result["warnings"]],
        input_snapshot={"template_key": template.get("template_key"), "template_version": template.get("template_version")},
        output_snapshot={"status": result["status"], "stats": (result["normalized"] or {}).get("stats")},
    )
    return {**check, "parsed": result.get("parsed"), "normalized": result.get("normalized")}


async def run_semantic_gate(
    db: AsyncSession,
    revision_id: Any,
    *,
    llm_call: Callable[..., Any],
    template: dict[str, Any],
    review_agent_config: dict[str, Any] | None = None,
    model_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    revision = await db.get(ArtifactRevision, artifact_service._uuid(revision_id))
    if revision is None:
        raise artifact_service.ArtifactError("Revision 不存在", code="REVISION_NOT_FOUND", status_code=404)
    # 独立审查提示词：绝不回落使用 primary_analysis 的 system_prompt
    agent_cfg = dict(review_agent_config or {})
    if not str(agent_cfg.get("system_prompt") or "").strip():
        agent_cfg["system_prompt"] = REVIEW_SYSTEM_PROMPT
    elif "primary" in str(agent_cfg.get("source") or ""):
        agent_cfg["system_prompt"] = REVIEW_SYSTEM_PROMPT
    assembler = PromptAssembler()
    assembled = assembler.assemble(
        task_role="review_quality",
        agent_config=agent_cfg,
        effective_tools=[],
        template=template,
        dynamic_context={
            "revision_id": str(revision.id),
            "revision_no": revision.revision_no,
            "template": {"template_key": template.get("template_key"), "template_version": template.get("template_version")},
            "revision_content": revision.content,
            "checks": ["目标理解", "范围明确", "结论清晰", "证据支撑", "遗漏", "风险", "可执行性", "矛盾", "不确定性"],
        },
    )
    art_row = await db.get(Artifact, revision.artifact_id)
    sess_row = await db.get(CognitiveSession, art_row.session_id) if art_row is not None else None
    review_context = {
        "session_id": str(art_row.session_id) if art_row is not None and art_row.session_id else None,
        "project_id": str(sess_row.project_id) if sess_row is not None and sess_row.project_id else None,
    }
    output: Any = None
    findings: list[dict[str, Any]] = []
    status = "FAIL"
    # 释放当前事务/连接后再调用模型，避免慢 LLM 调用持有数据库事务。
    await db.commit()
    try:
        raw = await _maybe_await(
            llm_call(
                messages=assembled.messages, tools=[], task_role="review_quality",
                agent=agent_cfg, context=review_context,
            )
        )
        if isinstance(raw, dict):
            output = raw.get("structured_output") or raw.get("content") or raw
        else:
            output = raw
        if isinstance(output, str):
            text = output.strip()
            if text.startswith("```"):
                text = text.strip("`").strip()
                if text.lower().startswith("json"):
                    text = text[4:].strip()
            parsed = json.loads(text)
        elif isinstance(output, dict):
            parsed = output
        else:
            raise ValueError("语义审查输出必须为 JSON")
        status = str(parsed.get("status") or "FAIL").upper()
        if status not in ("PASS", "WARN", "FAIL"):
            raise ValueError(f"非法审查状态: {status}")
        findings = [f for f in (parsed.get("findings") or []) if isinstance(f, dict)]
    except Exception as exc:  # noqa: BLE001 - 语义审查失败按 FAIL 记录
        status = "FAIL"
        findings = [{"code": "SEMANTIC_REVIEW_ERROR", "severity": "HIGH", "message": str(exc)}]
    revision = await db.get(
        ArtifactRevision, artifact_service._uuid(revision_id), populate_existing=True
    )
    if revision is None:
        raise artifact_service.ArtifactError("Revision 不存在", code="REVISION_NOT_FOUND", status_code=404)
    revision.quality_status = "PASS" if status in ("PASS", "WARN") else QualityStatus.NEEDS_REVISION.value
    await db.flush()
    check = await artifact_service.create_quality_check(
        db,
        revision_id=revision.id,
        layer="SEMANTIC",
        status=status,
        findings=findings,
        input_snapshot={
            "system": assembled.system,
            "messages": assembled.messages,
            "prompt_hash": assembled.prompt_hash,
            "assembler_version": assembled.assembler_version,
        },
        output_snapshot={"raw": output, "parsed_status": status},
        model_meta=dict(model_meta or {}),
    )
    return check


async def evaluate_revision(
    db: AsyncSession,
    revision_id: Any,
    *,
    template: dict[str, Any],
    llm_call: Callable[..., Any] | None = None,
    review_agent_config: dict[str, Any] | None = None,
    model_meta: dict[str, Any] | None = None,
    evidence_resolver: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    det = await run_deterministic_gate(
        db, revision_id, template, evidence_resolver=evidence_resolver
    )
    if det["status"] == "FAIL":
        return {"deterministic": det, "semantic": None, "status": "FAIL"}
    if llm_call is None:
        return {"deterministic": det, "semantic": None, "status": "PASS"}
    sem = await run_semantic_gate(
        db, revision_id, llm_call=llm_call, template=template,
        review_agent_config=review_agent_config, model_meta=model_meta,
    )
    return {"deterministic": det, "semantic": sem, "status": sem["status"]}


async def attempt_repair(
    db: AsyncSession,
    revision_id: Any,
    *,
    repair_fn: Callable[[ArtifactRevision], Any],
    template: dict[str, Any],
    max_repairs: int = 2,
    llm_call: Callable[..., Any] | None = None,
    review_agent_config: dict[str, Any] | None = None,
    created_by: str = "auto_repair",
) -> dict[str, Any]:
    """有限自动修复：每个 Revision 最多 2 次；耗尽后停止并置 Session NEEDS_ATTENTION。"""
    revision = await db.get(ArtifactRevision, artifact_service._uuid(revision_id))
    if revision is None:
        raise artifact_service.ArtifactError("Revision 不存在", code="REVISION_NOT_FOUND", status_code=404)
    artifact = await db.get(Artifact, revision.artifact_id)
    session_row = await db.get(CognitiveSession, artifact.session_id)
    # 找到修复链根节点
    root_id = str((revision.metadata_ or {}).get("repair_root_id") or revision.id)
    existing = (
        await db.execute(
            select(ArtifactRevision).where(ArtifactRevision.artifact_id == artifact.id)
        )
    ).scalars().all()
    repair_count = sum(
        1 for r in existing
        if (r.metadata_ or {}).get("repair_root_id") == root_id
        or (r.metadata_ or {}).get("repair_of") == root_id
    )
    if repair_count >= int(max_repairs):
        if session_row is not None and session_row.status not in (SS.COMPLETED.value, SS.FINALIZING.value):
            try:
                await session_service.transition_session(
                    db, session_row.session_id, SS.NEEDS_ATTENTION, reason="修复预算耗尽",
                )
            except Exception:  # noqa: BLE001
                pass
        return {"stopped": True, "reason": "REPAIR_BUDGET_EXHAUSTED", "repair_count": repair_count}
    try:
        new_content = await _maybe_await(repair_fn(revision))
    except Exception as exc:  # noqa: BLE001 - 单次修复模型异常消耗一次调用机会但不伪造 Revision，交由外层剩余预算重试
        return {
            "stopped": False,
            "reason": "REPAIR_FAILED",
            "error": str(exc),
            "repair_count": repair_count,
            "evaluation": {"status": "FAIL"},
            "exhausted": False,
        }
    if not new_content:
        return {"stopped": True, "reason": "REPAIR_EMPTY", "repair_count": repair_count}
    new_rev = await artifact_service.create_revision(
        db,
        artifact_id=artifact.id,
        content=str(new_content),
        session_row=session_row,
        parent_revision_id=revision.id,
        source_type="auto_repair",
        created_by=created_by,
        metadata={
            **(dict(revision.metadata_ or {})),
            "repair_of": str(revision.id),
            "repair_root_id": root_id,
            "repair_attempt": repair_count + 1,
        },
        template_key=template.get("template_key"),
        template_version=template.get("template_version"),
    )
    result = await evaluate_revision(
        db, new_rev["id"], template=template, llm_call=llm_call, review_agent_config=review_agent_config
    )
    exhausted = result["status"] == "FAIL" and repair_count + 1 >= int(max_repairs)
    if exhausted and session_row is not None and session_row.status not in (SS.COMPLETED.value, SS.FINALIZING.value):
        try:
            await session_service.transition_session(
                db, session_row.session_id, SS.NEEDS_ATTENTION, reason="修复预算耗尽",
            )
        except Exception:  # noqa: BLE001
            pass
    return {
        "stopped": False,
        "revision": new_rev,
        "evaluation": result,
        "repair_count": repair_count + 1,
        "exhausted": exhausted,
    }


async def override_semantic_warning(
    db: AsyncSession, *, revision_id: Any, actor: str, reason: str, project_id: Any | None = None
) -> dict[str, Any]:
    if not str(reason or "").strip():
        raise artifact_service.ArtifactError("覆盖必须填写原因", code="VALIDATION_ERROR", status_code=422)
    override = await artifact_service.apply_override(
        db, revision_id=revision_id, actor=actor, reason=reason
    )
    revision = await db.get(ArtifactRevision, artifact_service._uuid(revision_id))
    await write_audit(
        db,
        actor=actor,
        action="quality.override",
        target_type="artifact_revision",
        target_id=str(revision_id),
        project_id=project_id,
        session_id=revision.session_id if revision else None,
        reason=reason,
        context={"override_id": override["id"], "original_status": override["original_status"]},
    )
    return override
