"""Run 执行器：领取/租约、预算检查、PromptAssembler、工具执行、Checkpoint、终止原因与产物映射。"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any, Callable
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.artifacts import quality as quality_service
from reqradar.cognitive_rt.artifacts import reporting as report_generator
from reqradar.cognitive_rt.artifacts import service as artifact_service
from reqradar.cognitive_rt.artifacts import template_registry
from reqradar.cognitive_rt.domain import conversation as conv_service
from reqradar.cognitive_rt.domain import run as run_service
from reqradar.cognitive_rt.domain import session as session_service
from reqradar.cognitive_rt.domain.enums import (
    AnalysisSessionStatus as SS,
    ArtifactType,
    MessageType,
    RunStatus,
    RunType,
)
from reqradar.cognitive_rt.domain.models import Artifact, ArtifactRevision, QualityCheck, Run, ToolExecution
from reqradar.cognitive_rt.domain.state_machines import StateTransitionError
from reqradar.cognitive_rt.harness.cancellation import CancellationToken, RunCancelled
from reqradar.cognitive_rt.harness.recovery import validate_frozen_versions
from reqradar.cognitive_rt.harness.tools import (
    manifest_for_tools,
    openai_tool_schemas,
    platform_allowed_for,
    resolve_effective_tools,
    tool_tier,
)
from reqradar.cognitive_rt.prompts.assembler import PromptAssembler
from reqradar.kernel.enums import EvidenceStatus
from reqradar.kernel.models import EvidenceRecord

_DOMAIN_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")


def _format_exec_error(exc: Exception) -> tuple[str, str]:
    """SQLAlchemy DBAPIError.code 是文档链接短哈希（如 9h9h），不可直接当业务错误码；提取根因单行信息。"""
    raw_code = getattr(exc, "code", None)
    code = raw_code if isinstance(raw_code, str) and _DOMAIN_CODE_RE.fullmatch(raw_code) else type(exc).__name__
    code = code[:64]
    orig = getattr(exc, "orig", None)
    orig_args = getattr(orig, "args", None) if orig is not None else None
    if orig_args and isinstance(orig_args[0], str) and orig_args[0].strip():
        raw_msg = orig_args[0].strip()
    else:
        raw_msg = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    return code, raw_msg[:500]


def _extract_json(text: Any) -> dict[str, Any] | None:
    if isinstance(text, dict):
        return text
    raw = str(text or "").strip()
    if not raw:
        return None
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
        raw = raw.strip()
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(raw[start : end + 1])
                return data if isinstance(data, dict) else None
            except json.JSONDecodeError:
                return None
    return None


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


class RunExecutor:
    """单 Run 执行器；支持注入确定性/真实 LLM 调用与工具执行器。"""

    def __init__(
        self,
        db_factory,
        *,
        llm_call: Callable[..., Any] | None = None,
        tool_executor: Callable[..., Any] | None = None,
        report_hook: Callable[..., Any] | None = None,
        review_llm_call: Callable[..., Any] | None = None,
        assembler: PromptAssembler | None = None,
        worker_id: str | None = None,
        tool_manifest: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self._db_factory = db_factory
        self._llm_call = llm_call
        self._review_llm_call = review_llm_call
        self._tool_executor = tool_executor
        self._report_hook = report_hook
        self._assembler = assembler or PromptAssembler()
        self._worker_id = worker_id or f"executor-{uuid4().hex[:8]}"
        self._tool_manifest = tool_manifest
        self._rejected_tools: list[str] = []

    async def execute(self, run_id: Any, *, resume: bool = False, token: CancellationToken | None = None) -> dict[str, Any]:
        run_uuid = run_id if isinstance(run_id, UUID) else UUID(str(run_id))
        token = token or CancellationToken()
        async with self._db_factory() as db:
            run = await run_service.get_run_row(db, run_uuid)
            if run.status in (RunStatus.SUCCESS.value, RunStatus.PARTIAL.value, RunStatus.FAILED.value, RunStatus.CANCELLED.value):
                return run_service.run_to_dict(run)
            session_row = await session_service.get_session_row(db, run.session_id)
            if session_row.status == SS.COMPLETED.value:
                raise StateTransitionError("Session 已完成，拒绝恢复 Run")
            frozen = dict(run.profile_snapshot or {})
            resume_checkpoint = None
            if resume:
                latest = await run_service.latest_checkpoint(db, run_uuid)
                resume_checkpoint = latest
                if latest:
                    frozen = dict(latest.get("frozen_versions") or frozen)
                validate_frozen_versions(frozen)
            claimed = await run_service.claim_run(db, run_uuid, owner=self._worker_id)
            await db.commit()

        # 重新打开会话执行主循环（每轮更新持久化状态）；恢复时同时从 Run 行与 Checkpoint 恢复已消耗计数与工具上下文。
        cp_state = dict(resume_checkpoint.get("state") or {}) if (resume and resume_checkpoint) else {}
        rounds = int(claimed.get("rounds_used") or 0)
        tool_calls_used = int(claimed.get("tool_calls_used") or 0)
        if cp_state:
            rounds = max(rounds, int(cp_state.get("rounds") or 0))
            tool_calls_used = max(tool_calls_used, int(cp_state.get("tool_calls") or 0))
        no_progress = int(cp_state.get("no_progress") or 0)
        consecutive_failures = 0
        seen_tool_signatures: set[str] = {
            str(sig) for sig in (cp_state.get("tool_signatures") or []) if sig
        }
        budget = dict(claimed.get("budget") or {})
        started_at = datetime.now(UTC)
        frozen = dict(frozen)
        primary_cfg = dict((frozen.get("agents") or {}).get("primary_analysis") or {})
        run_type = claimed["run_type"]
        template = frozen.get("template")
        try:
            raw_effective_tools = list(frozen.get("effective_tools") or [])
            if not raw_effective_tools and "effective_tools" not in frozen:
                agent_tools = primary_cfg.get("tools")
                if agent_tools is not None:
                    raw_effective_tools = resolve_effective_tools(
                        task_role="primary_analysis", run_type=run_type, agent_tools=agent_tools
                    )
            # 二次校验：只允许平台按任务角色/run_type 允许的生效工具，拒绝注入的未知或越权工具。
            allowed_tools = platform_allowed_for("primary_analysis", run_type)
            effective_tools = sorted({str(t) for t in raw_effective_tools if str(t) in allowed_tools})
            if len(effective_tools) != len(set(str(t) for t in raw_effective_tools)):
                self._rejected_tools = sorted({str(t) for t in raw_effective_tools} - set(effective_tools))
            tool_meta = manifest_for_tools(effective_tools) if self._tool_manifest is None else self._tool_manifest
            tools_payload = openai_tool_schemas(effective_tools)
            last_summary = str(cp_state.get("last_summary") or "")
            tool_results: list[dict[str, Any]] = list(cp_state.get("tool_results") or [])[-20:]
            if resume and cp_state.get("run_result_id"):
                # run_result 已落库后崩溃恢复：直接复用不可变结果进入报告/质检，不重新调用 primary 触发不可变冲突
                async with self._db_factory() as db:
                    saved = await run_service.get_run_result(db, run_uuid)
                if saved is not None:
                    return await self._map_quality_and_finish(
                        session_row_id=session_row.session_id, run_uuid=run_uuid, run_type=run_type,
                        result=dict(saved["content"]), frozen=frozen, claimed=claimed, run_result=saved,
                    )
            while True:
                async with self._db_factory() as db:
                    await token.check_db(db, run_uuid)
                    await db.execute(
                        update(Run)
                        .where(Run.id == run_uuid, Run.status == RunStatus.RUNNING.value)
                        .values(lease_expires_at=datetime.now(UTC) + timedelta(seconds=120))
                    )
                    await db.commit()
                elapsed = (datetime.now(UTC) - started_at).total_seconds()
                if elapsed > int(budget.get("max_duration_seconds", 1800)):
                    return await self._finish(db_factory=self._db_factory, run_id=run_uuid, status="PARTIAL", reason="MAX_DURATION_REACHED", session_row_id=session_row.session_id)
                if rounds >= int(budget.get("max_rounds", 30)):
                    return await self._finish(db_factory=self._db_factory, run_id=run_uuid, status="PARTIAL", reason="MAX_ROUNDS_REACHED", session_row_id=session_row.session_id)

                async with self._db_factory() as db:
                    session_row = await session_service.get_session_row(db, session_row.session_id)
                    conv = await conv_service.get_conversation_by_session(db, session_row.session_id)
                    recent = await conv_service.list_messages(db, session_row.session_id, limit=20)
                    inputs = await conv_service.list_session_inputs(db, session_row.session_id)
                    artifacts = await artifact_service.list_artifacts(db, session_row.session_id)

                dynamic_context = {
                    "session_id": str(session_row.session_id),
                    "run_id": str(run_uuid),
                    "run_type": run_type,
                    "round": rounds + 1,
                    "budget": budget,
                    "session_status": session_row.status,
                    "input_snapshot": dict((session_row.config or {}).get("input_snapshot") or {}),
                    "session_inputs": inputs,
                    "recent_messages": recent,
                    "artifacts": [
                        {
                            "id": a["id"],
                            "artifact_type": a["artifact_type"],
                            "current_revision_id": a.get("current_revision_id"),
                        }
                        for a in artifacts
                    ],
                    "last_summary": last_summary,
                    "tool_results": list(tool_results),
                    "external_context": {},
                    "budget_notice": (
                        f"剩余轮次 {max(0, int(budget.get('max_rounds', 30)) - rounds)}，"
                        f"剩余工具调用 {max(0, int(budget.get('max_tool_calls', 60)) - tool_calls_used)}；"
                        "证据足够时请停止调用工具并直接输出最终 JSON 结论，不要耗尽预算。"
                    ),
                }
                assembled = self._assembler.assemble(
                    task_role="primary_analysis",
                    agent_config=primary_cfg,
                    effective_tools=effective_tools,
                    tool_manifest=tool_meta,
                    template=template,
                    dynamic_context=dynamic_context,
                    context_pipeline_result=frozen.get("context_pipeline"),
                    pipeline_degraded=bool(frozen.get("pipeline_degraded")),
                    token_budget=int(budget.get("token_budget", 8000)),
                    assembler_version=str(frozen.get("assembler_version") or "a1"),
                )
                if self._llm_call is None:
                    raise RuntimeError("RunExecutor 未注入 llm_call")
                response = await _maybe_await(
                    self._llm_call(
                        messages=assembled.messages,
                        tools=tools_payload,
                        task_role="primary_analysis",
                        agent=primary_cfg,
                        run=claimed,
                        dynamic_context=dynamic_context,
                    )
                )
                rounds += 1
                if isinstance(response, dict):
                    content = response.get("structured_output") or response.get("content")
                    tool_calls = list(response.get("tool_calls") or [])
                    waiting = bool(response.get("waiting_user"))
                else:
                    content = response
                    tool_calls = []
                    waiting = False

                if waiting:
                    async with self._db_factory() as db:
                        run_row = await run_service.get_run_row(db, run_uuid)
                        run_row.rounds_used = rounds
                        run_row.tool_calls_used = tool_calls_used
                        await run_service.save_checkpoint(
                            db, run_uuid, stage="waiting_user",
                            state={"rounds": rounds, "tool_calls": tool_calls_used, "last_summary": last_summary, "tool_results": tool_results[-20:]},
                            frozen_versions=frozen,
                        )
                        await run_service.wait_for_user(db, run_uuid, question=str(content or "需要补充信息"))
                        await db.commit()
                    return await self._get_run(run_uuid)

                if tool_calls:
                    round_has_new_progress = False
                    for call in tool_calls:
                        tool_calls_used += 1
                        if tool_calls_used > int(budget.get("max_tool_calls", 60)):
                            return await self._finish(db_factory=self._db_factory, run_id=run_uuid, status="PARTIAL", reason="MAX_TOOL_CALLS_REACHED", session_row_id=session_row.session_id)
                        name = call.get("name") if isinstance(call, dict) else str(call)
                        call_id = str(call.get("id") or "") if isinstance(call, dict) else ""
                        args = call.get("arguments") if isinstance(call, dict) else {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except json.JSONDecodeError:
                                args = {}
                        try:
                            tool_signature = f"{name}:{json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)}"
                        except Exception:  # noqa: BLE001
                            tool_signature = f"{name}:{args!r}"
                        if tool_signature not in seen_tool_signatures:
                            round_has_new_progress = True
                            seen_tool_signatures.add(tool_signature)
                        output = None
                        status = "skipped"
                        error = None
                        if name not in set(effective_tools):
                            status = "denied"
                            error = f"TOOL_NOT_ALLOWED: {name}"
                        elif self._tool_executor is not None:
                            try:
                                output = await _maybe_await(
                                    self._tool_executor(name, args, effective_tools, run_id=str(run_uuid), session_id=str(session_row.session_id))
                                )
                                status = "success"
                            except Exception as exc:  # noqa: BLE001
                                status = "error"
                                error = str(exc)
                        serialized = json.dumps(output, ensure_ascii=False, sort_keys=True, default=str)
                        evidence_id: str | None = None
                        async with self._db_factory() as db:
                            if status == "success":
                                evidence_id = uuid4().hex
                                db.add(
                                    EvidenceRecord(
                                        id=evidence_id,
                                        session_id=session_row.session_id,
                                        type="tool_output",
                                        status=EvidenceStatus.DISCOVERED.value,
                                        confidence_score=0.6,
                                        confidence_level="medium",
                                        confidence_basis="tool_result",
                                        source_context_kind="TOOL",
                                        source_uri=f"tool://{name}/{run_uuid}",
                                        source_display_name=str(name)[:256],
                                        content=serialized[:20000],
                                        detail={
                                            "run_id": str(run_uuid),
                                            "tool": name,
                                            "tool_call_id": call_id,
                                            "arguments": dict(args or {}),
                                        },
                                        tool_call_id=call_id[:64] or None,
                                    )
                                )
                            db.add(
                                ToolExecution(
                                    id=uuid4(),
                                    run_id=run_uuid,
                                    session_id=session_row.session_id,
                                    tool_name=str(name),
                                    tool_tier=tool_tier(str(name)),
                                    arguments=dict(args or {}),
                                    output_ref={"inline": output, "evidence_id": evidence_id} if len(serialized) < 8000 else {"truncated": serialized[:1000], "evidence_id": evidence_id},
                                    output_hash=hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
                                    summary=serialized[:500],
                                    summary_meta={"raw_length": len(serialized), "tool": name, "evidence_id": evidence_id},
                                    status=status,
                                    error=error,
                                )
                            )
                            run_row = await run_service.get_run_row(db, run_uuid)
                            run_row.rounds_used = rounds
                            run_row.tool_calls_used = tool_calls_used
                            await run_service.save_checkpoint(
                                db, run_uuid, stage="after_tool",
                                state={
                                    "rounds": rounds,
                                    "tool_calls": tool_calls_used,
                                    "last_tool": name,
                                    "last_summary": serialized[:500],
                                    "no_progress": no_progress,
                                    "tool_signatures": sorted(seen_tool_signatures)[-200:],
                                    "tool_results": (tool_results + [{"tool_call_id": call_id, "name": name, "status": status, "evidence_id": evidence_id, "output": serialized[:4000]}])[-20:],
                                },
                                frozen_versions=frozen,
                            )
                            await db.commit()
                        tool_results.append(
                            {
                                "tool_call_id": call_id,
                                "name": name,
                                "status": status,
                                "evidence_id": evidence_id,
                                "output": serialized[:4000],
                                "error": error,
                            }
                        )
                        del tool_results[:-20]
                    last_summary = f"tool calls executed: {len(tool_calls)}"
                    # 只有连续多轮都在重复完全相同的工具调用时才视为“无进展”，
                    # 避免正常的多轮检索/阅读在几轮后就被防死循环保护误杀。
                    if round_has_new_progress:
                        no_progress = 0
                    else:
                        no_progress += 1
                    if no_progress >= int(budget.get("max_no_progress_rounds", 6)) and not _extract_json(content):
                        return await self._finish(db_factory=self._db_factory, run_id=run_uuid, status="PARTIAL", reason="MAX_NO_PROGRESS_ROUNDS", session_row_id=session_row.session_id)
                    continue

                result = _extract_json(content)
                if result is None:
                    consecutive_failures += 1
                    async with self._db_factory() as db:
                        run_row = await run_service.get_run_row(db, run_uuid)
                        run_row.rounds_used = rounds
                        run_row.tool_calls_used = tool_calls_used
                        await run_service.save_checkpoint(
                            db, run_uuid, stage="parse_failed",
                            state={"rounds": rounds, "tool_calls": tool_calls_used, "failure": consecutive_failures},
                            frozen_versions=frozen,
                        )
                        await db.commit()
                    if consecutive_failures >= int(budget.get("max_consecutive_failures", 5)):
                        return await self._finish(db_factory=self._db_factory, run_id=run_uuid, status="PARTIAL", reason="MAX_CONSECUTIVE_FAILURES_REACHED", session_row_id=session_row.session_id)
                    continue

                # primary 结构化结论 → run_result（不可变）先落库；report 失败不丢 run_result、不伪造 Revision
                async with self._db_factory() as db:
                    run_result = await run_service.save_run_result(db, run_uuid, result)
                    run_row = await run_service.get_run_row(db, run_uuid)
                    run_row.rounds_used = rounds
                    run_row.tool_calls_used = tool_calls_used
                    run_row.budget = budget
                    await run_service.save_checkpoint(
                        db, run_uuid, stage="result_saved",
                        state={"rounds": rounds, "tool_calls": tool_calls_used, "run_result_id": run_result["id"]},
                        frozen_versions=frozen,
                    )
                    await db.commit()
                return await self._map_quality_and_finish(
                    session_row_id=session_row.session_id, run_uuid=run_uuid, run_type=run_type,
                    result=result, frozen=frozen, claimed=claimed, run_result=run_result,
                )
        except RunCancelled:
            return await self._finish(db_factory=self._db_factory, run_id=run_uuid, status="CANCELLED", reason="USER_CANCELLED", session_row_id=session_row.session_id)
        except Exception as exc:  # noqa: BLE001
            return await self._finish(
                db_factory=self._db_factory, run_id=run_uuid, status="FAILED",
                reason="EXECUTION_ERROR", session_row_id=session_row.session_id,
                error_code=_format_exec_error(exc)[0], error_message=_format_exec_error(exc)[1],
            )

    async def _map_quality_and_finish(
        self,
        *,
        session_row_id: UUID,
        run_uuid: UUID,
        run_type: str,
        result: dict[str, Any],
        frozen: dict[str, Any],
        claimed: dict[str, Any],
        run_result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            await self._renew_lease(run_uuid)
            async with self._db_factory() as db:
                session_row = await session_service.get_session_row(db, session_row_id)
                artifact_ids = await self._map_artifacts(
                    db,
                    session_row=session_row,
                    run_id=run_uuid,
                    run_type=run_type,
                    result=result,
                    run_result=run_result,
                    template=frozen.get("template") or {},
                    created_by=self._worker_id,
                    report_agent_config=dict((frozen.get("agents") or {}).get("report_generation") or {}),
                )
                run_row = await run_service.get_run_row(db, run_uuid)
                run_row.result_artifact_ids = artifact_ids
                await db.commit()
        except Exception as report_exc:  # noqa: BLE001
            return await self._finish(
                db_factory=self._db_factory, run_id=run_uuid, status="FAILED",
                reason="REPORT_GENERATION_FAILED", session_row_id=session_row_id,
                error_code="REPORT_GENERATION_FAILED", error_message=str(report_exc)[:1000],
            )
        quality_status = await self._run_quality_pipeline(run_uuid, frozen, result, run=claimed)
        if quality_status not in ("PASS", "WARN", "OVERRIDDEN"):
            async with self._db_factory() as db:
                srow = await session_service.get_session_row(db, session_row_id)
                if srow.status == SS.ACTIVE.value:
                    try:
                        await session_service.transition_session(
                            db, srow.session_id, SS.NEEDS_ATTENTION.value,
                            reason="质量门禁未通过", actor=self._worker_id,
                        )
                        await db.commit()
                    except Exception:  # noqa: BLE001
                        await db.rollback()
            return await self._finish(
                db_factory=self._db_factory, run_id=run_uuid, status="PARTIAL",
                reason="QUALITY_GATE_NOT_PASSED", session_row_id=session_row_id,
            )
        return await self._finish(
            db_factory=self._db_factory, run_id=run_uuid, status="SUCCESS",
            reason=None, session_row_id=session_row_id,
        )

    async def _renew_lease(self, run_uuid: UUID) -> None:
        async with self._db_factory() as db:
            await db.execute(
                update(Run)
                .where(Run.id == run_uuid, Run.status == RunStatus.RUNNING.value)
                .values(lease_expires_at=datetime.now(UTC) + timedelta(seconds=120))
            )
            await db.commit()

    async def _run_quality_pipeline(
        self,
        run_uuid: UUID,
        frozen: dict[str, Any],
        run_result: dict[str, Any] | None = None,
        *,
        run: dict[str, Any] | None = None,
    ) -> str:
        """主流程质量门禁：确定性检查 + 独立语义审查 + 有限修复（最多 2 次）。"""
        template = dict(frozen.get("template") or {})
        if not template:
            rt = str((run or {}).get("run_type") or frozen.get("run_type") or "FULL_ANALYSIS")
            template = template_registry.resolve_template_for_run(rt, {})
        review_cfg = dict((frozen.get("agents") or {}).get("review_quality") or {})
        report_cfg = dict((frozen.get("agents") or {}).get("report_generation") or {})
        if not str(report_cfg.get("system_prompt") or "").strip():
            from reqradar.llm.roles import DEFAULT_TASK_PROMPTS

            report_cfg["system_prompt"] = DEFAULT_TASK_PROMPTS["report_generation"]
        review_call = self._review_llm_call or self._llm_call
        async with self._db_factory() as db:
            revs = (
                await db.execute(
                    select(ArtifactRevision).where(ArtifactRevision.source_run_id == run_uuid)
                )
            ).scalars().all()
            revision_ids = [r.id for r in revs]
        if not revision_ids:
            return "PASS"
        final_status = "PASS"
        for rev_id in revision_ids:
            current_id = rev_id
            async with self._db_factory() as db:
                det = await quality_service.run_deterministic_gate(db, current_id, template)
                await db.commit()
            status = det["status"]
            sem: dict[str, Any] | None = None
            if status == "PASS" and review_call is not None:
                async with self._db_factory() as db:
                    sem = await quality_service.run_semantic_gate(
                        db, current_id, llm_call=review_call, template=template,
                        review_agent_config=review_cfg,
                        model_meta={"task_role": "review_quality", "model_role": review_cfg.get("model_role")},
                    )
                    await db.commit()
                status = sem.get("status") or "FAIL"
            if status not in ("PASS", "WARN"):
                current_findings: list[dict[str, Any]] = list(det.get("findings") or [])
                if sem is not None and sem.get("status") == "FAIL":
                    current_findings = list(sem.get("findings") or []) or current_findings

                # 自动修复最多 2 次（每次产生新 Revision 并保留检查记录）
                async def _repair_fn(rev: ArtifactRevision) -> str:
                    # 修复前释放事务，避免 LLM 调用期间持有数据库连接
                    try:
                        await db.commit()
                    except Exception:  # noqa: BLE001
                        pass
                    assembled = self._assembler.assemble(
                        task_role="report_generation",
                        agent_config=report_cfg,
                        effective_tools=[],
                        template=template,
                        dynamic_context={
                            "run_result": run_result or {},
                            "revision_content": rev.content,
                            "revision_no": rev.revision_no,
                            "findings": current_findings,
                            "repair_request": "请修复上述质量问题并输出完整 Markdown+Frontmatter 报告",
                        },
                    )
                    raw = await _maybe_await(
                        self._llm_call(
                            messages=assembled.messages,
                            tools=[],
                            task_role="report_generation",
                            agent=report_cfg,
                            run=run or {"id": str(run_uuid)},
                        )
                    )
                    text = raw.get("content") if isinstance(raw, dict) else raw
                    if not str(text or "").strip():
                        return ""
                    from reqradar.cognitive_rt.artifacts.frontmatter import normalize_revision

                    normalized = normalize_revision(str(text), template)
                    return str(normalized["normalized_content"])
                for _ in range(2):
                    async with self._db_factory() as db:
                        rep = await quality_service.attempt_repair(
                            db, current_id, repair_fn=_repair_fn, template=template,
                            max_repairs=2, llm_call=review_call, review_agent_config=review_cfg,
                        )
                        await db.commit()
                    if rep.get("stopped"):
                        status = "NEEDS_ATTENTION"
                        break
                    new_rev = rep.get("revision") or {}
                    if new_rev.get("id"):
                        current_id = UUID(str(new_rev["id"]))
                    ev_obj = rep.get("evaluation") or {}
                    det_ev = (ev_obj.get("deterministic") or {}).get("findings") or []
                    sem_ev = (ev_obj.get("semantic") or {}).get("findings") or []
                    if det_ev or sem_ev:
                        current_findings = list(det_ev) + list(sem_ev)
                    ev_status = ev_obj.get("status") or "FAIL"
                    if ev_status in ("PASS", "WARN"):
                        status = "PASS"
                        break
                    status = "NEEDS_ATTENTION" if rep.get("exhausted") else ev_status
                    if status == "NEEDS_ATTENTION":
                        break
            if status not in ("PASS", "WARN", "OVERRIDDEN"):
                final_status = "NEEDS_ATTENTION"
                break
            if status == "WARN":
                final_status = "WARN"
        return final_status

    async def _map_artifacts(
        self,
        db: AsyncSession,
        *,
        session_row,
        run_id: UUID,
        run_type: str,
        result: dict[str, Any],
        run_result: dict[str, Any],
        template: dict[str, Any],
        created_by: str,
        report_agent_config: dict[str, Any] | None = None,
    ) -> list[str]:
        template_key = template.get("template_key")
        template_version = template.get("template_version", "v1")
        artifact_ids: list[str] = []
        # 恢复幂等：本 Run 已生成对应类型 Revision 时直接复用，不重复追加新 Revision
        if run_type in (RunType.FULL_ANALYSIS.value, RunType.INCREMENTAL_EXPLORATION.value, RunType.PLAN_GENERATION.value):
            want_type = ArtifactType.PLAN.value if run_type == RunType.PLAN_GENERATION.value else ArtifactType.REPORT.value
            already = (
                await db.execute(
                    select(ArtifactRevision)
                    .join(Artifact, ArtifactRevision.artifact_id == Artifact.id)
                    .where(ArtifactRevision.source_run_id == run_id, Artifact.artifact_type == want_type)
                    .order_by(ArtifactRevision.revision_no.desc())
                    .limit(1)
                )
            ).scalars().first()
            if already is not None:
                return [str(already.artifact_id)]
        if self._report_hook is not None:
            hook_result = await _maybe_await(
                self._report_hook(
                    db=db, session_row=session_row, run_id=run_id, run_type=run_type,
                    run_result=run_result, result=result, template=template,
                )
            )
            if hook_result:
                artifact_ids.extend(hook_result if isinstance(hook_result, list) else [str(hook_result)])
                return artifact_ids
        if run_type in (RunType.FULL_ANALYSIS.value, RunType.INCREMENTAL_EXPLORATION.value):
            rev = await report_generator.generate_report_revision(
                db, session_id=session_row.session_id, run_id=run_id, run_result=result,
                artifact_type=ArtifactType.REPORT.value, template_key=template_key,
                template_version=template_version, created_by=created_by,
                llm_call=self._llm_call, report_agent_config=report_agent_config, template=template,
            )
            artifact_ids.append(rev["artifact_id"])
        elif run_type == RunType.PLAN_GENERATION.value:
            rev = await report_generator.generate_report_revision(
                db, session_id=session_row.session_id, run_id=run_id, run_result=result,
                artifact_type=ArtifactType.PLAN.value, template_key=template_key or "PLAN",
                template_version=template_version, created_by=created_by,
                llm_call=self._llm_call, report_agent_config=report_agent_config, template=template,
            )
            artifact_ids.append(rev["artifact_id"])
        elif run_type == RunType.LOCAL_VALIDATION.value:
            # 验证记录：独立 run_result 保存；关联原 REPORT，不强制新建 Revision
            artifacts = await artifact_service.list_artifacts(db, session_row.session_id)
            for art in artifacts:
                if art["artifact_type"] == ArtifactType.REPORT.value:
                    artifact_ids.append(art["id"])
            conv = await conv_service.get_conversation_by_session(db, session_row.session_id)
            await conv_service.append_message(
                db, session=session_row, conversation=conv, role="assistant",
                message_type=MessageType.VALIDATION_RESULT.value,
                content="局部验证完成",
                payload={"schema_version": "v1", "run_id": str(run_id), "run_result": run_result},
                operation_id=f"validation:{run_id}",
                run_id=run_id,
                artifact_refs=artifact_ids,
            )
        return artifact_ids

    async def _finish(
        self,
        *,
        db_factory,
        run_id: UUID,
        status: str,
        reason: str | None,
        session_row_id: UUID,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> dict[str, Any]:
        async with db_factory() as db:
            run = await run_service.get_run_row(db, run_id)
            if run.status not in (RunStatus.SUCCESS.value, RunStatus.PARTIAL.value, RunStatus.FAILED.value, RunStatus.CANCELLED.value):
                await run_service.transition_run(
                    db, run_id, status, reason=reason, error_code=error_code, error_message=error_message
                )
            session_row = await session_service.get_session_row(db, session_row_id)
            if status == RunStatus.SUCCESS.value and session_row.status == SS.ACTIVE.value:
                try:
                    await session_service.transition_session(
                        db, session_row_id, SS.REVIEWABLE.value, reason="Run 成功完成", actor=self._worker_id
                    )
                except StateTransitionError:
                    pass
            elif status in (RunStatus.PARTIAL.value, RunStatus.FAILED.value) and session_row.status == SS.ACTIVE.value:
                # 运行失败/部分完成时让会话进入“需要关注”，避免继续被算作进行中。
                try:
                    await session_service.transition_session(
                        db, session_row_id, SS.NEEDS_ATTENTION.value,
                        reason=f"Run {status}: {reason or '未成功完成'}", actor=self._worker_id,
                    )
                except StateTransitionError:
                    pass
            conv = await conv_service.ensure_conversation_for_session(db, session_row)
            if conv.status == "OPEN":
                await conv_service.append_message(
                    db,
                    session=session_row,
                    conversation=conv,
                    role="assistant",
                    message_type=MessageType.RUN_STATUS.value,
                    content=f"Run {status}",
                    payload={"schema_version": "v1", "run_id": str(run_id), "status": status, "reason": reason},
                    operation_id=f"run:{run_id}",
                    run_id=run_id,
                )
            await db.commit()
            return run_service.run_to_dict(await run_service.get_run_row(db, run_id))

    async def _get_run(self, run_id: UUID) -> dict[str, Any]:
        async with self._db_factory() as db:
            return run_service.run_to_dict(await run_service.get_run_row(db, run_id))
