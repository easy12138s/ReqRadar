"""Run 执行器：领取/租约、预算检查、PromptAssembler、工具执行、Checkpoint、终止原因与产物映射。"""

from __future__ import annotations

import hashlib
import inspect
import json
import time
from datetime import UTC, datetime
from typing import Any, Callable
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.cognitive_rt.artifacts import reporting as report_generator
from reqradar.cognitive_rt.artifacts import service as artifact_service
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
from reqradar.cognitive_rt.domain.models import ToolExecution
from reqradar.cognitive_rt.domain.state_machines import StateTransitionError
from reqradar.cognitive_rt.harness.cancellation import CancellationToken, RunCancelled
from reqradar.cognitive_rt.harness.recovery import validate_frozen_versions
from reqradar.cognitive_rt.harness.tools import manifest_for_tools, openai_tool_schemas, resolve_effective_tools
from reqradar.cognitive_rt.prompts.assembler import PromptAssembler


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
        assembler: PromptAssembler | None = None,
        worker_id: str | None = None,
        tool_manifest: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self._db_factory = db_factory
        self._llm_call = llm_call
        self._tool_executor = tool_executor
        self._report_hook = report_hook
        self._assembler = assembler or PromptAssembler()
        self._worker_id = worker_id or f"executor-{uuid4().hex[:8]}"
        self._tool_manifest = tool_manifest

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
            if resume:
                latest = await run_service.latest_checkpoint(db, run_uuid)
                if latest:
                    frozen = dict(latest.get("frozen_versions") or frozen)
                validate_frozen_versions(frozen)
            claimed = await run_service.claim_run(db, run_uuid, owner=self._worker_id)
            await db.commit()

        # 重新打开会话执行主循环（每轮更新持久化状态）
        rounds = int(claimed.get("rounds_used") or 0)
        tool_calls_used = int(claimed.get("tool_calls_used") or 0)
        no_progress = 0
        consecutive_failures = 0
        budget = dict(claimed.get("budget") or {})
        started_at = datetime.now(UTC)
        frozen = dict(frozen)
        primary_cfg = dict((frozen.get("agents") or {}).get("primary_analysis") or {})
        run_type = claimed["run_type"]
        template = frozen.get("template")
        try:
            effective_tools = list(frozen.get("effective_tools") or [])
            if not effective_tools and "effective_tools" not in frozen:
                agent_tools = primary_cfg.get("tools")
                if agent_tools is not None:
                    effective_tools = resolve_effective_tools(
                        task_role="primary_analysis", run_type=run_type, agent_tools=agent_tools
                    )
            tool_meta = manifest_for_tools(effective_tools) if self._tool_manifest is None else self._tool_manifest
            tools_payload = openai_tool_schemas(effective_tools)
            last_summary = ""
            while True:
                async with self._db_factory() as db:
                    await token.check_db(db, run_uuid)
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
                    "external_context": {},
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
                usage = {}
                if isinstance(response, dict):
                    usage = response.get("usage") or {}
                    content = response.get("structured_output") or response.get("content")
                    tool_calls = list(response.get("tool_calls") or [])
                    waiting = bool(response.get("waiting_user"))
                else:
                    content = response
                    tool_calls = []
                    waiting = False

                if waiting:
                    async with self._db_factory() as db:
                        await run_service.save_checkpoint(
                            db, run_uuid, stage="waiting_user",
                            state={"rounds": rounds, "tool_calls": tool_calls_used, "last_summary": last_summary},
                            frozen_versions=frozen,
                        )
                        await run_service.wait_for_user(db, run_uuid, question=str(content or "需要补充信息"))
                        await db.commit()
                    return await self._get_run(run_uuid)

                if tool_calls:
                    for call in tool_calls:
                        tool_calls_used += 1
                        if tool_calls_used > int(budget.get("max_tool_calls", 60)):
                            return await self._finish(db_factory=self._db_factory, run_id=run_uuid, status="PARTIAL", reason="MAX_TOOL_CALLS_REACHED", session_row_id=session_row.session_id)
                        name = call.get("name") if isinstance(call, dict) else str(call)
                        args = call.get("arguments") if isinstance(call, dict) else {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except json.JSONDecodeError:
                                args = {}
                        output = None
                        status = "skipped"
                        error = None
                        if self._tool_executor is not None:
                            try:
                                output = await _maybe_await(
                                    self._tool_executor(name, args, effective_tools, run_id=str(run_uuid), session_id=str(session_row.session_id))
                                )
                                status = "success"
                            except Exception as exc:  # noqa: BLE001
                                status = "error"
                                error = str(exc)
                        serialized = json.dumps(output, ensure_ascii=False, sort_keys=True, default=str)
                        async with self._db_factory() as db:
                            db.add(
                                ToolExecution(
                                    id=uuid4(),
                                    run_id=run_uuid,
                                    session_id=session_row.session_id,
                                    tool_name=str(name),
                                    tool_tier="Read",
                                    arguments=dict(args or {}),
                                    output_ref={"inline": output} if len(serialized) < 8000 else {"truncated": serialized[:1000]},
                                    output_hash=hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
                                    summary=serialized[:500],
                                    summary_meta={"raw_length": len(serialized), "tool": name},
                                    status=status,
                                    error=error,
                                )
                            )
                            await run_service.save_checkpoint(
                                db, run_uuid, stage="after_tool",
                                state={"rounds": rounds, "tool_calls": tool_calls_used, "last_tool": name, "last_summary": serialized[:500]},
                                frozen_versions=frozen,
                            )
                            await db.commit()
                    last_summary = f"tool calls executed: {len(tool_calls)}"
                    if rounds > 0 and no_progress + 1 >= int(budget.get("max_no_progress_rounds", 6)) and not _extract_json(content):
                        return await self._finish(db_factory=self._db_factory, run_id=run_uuid, status="PARTIAL", reason="MAX_NO_PROGRESS_ROUNDS", session_row_id=session_row.session_id)
                    no_progress += 1
                    continue

                result = _extract_json(content)
                if result is None:
                    consecutive_failures += 1
                    async with self._db_factory() as db:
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
                try:
                    async with self._db_factory() as db:
                        session_row = await session_service.get_session_row(db, session_row.session_id)
                        artifact_ids = await self._map_artifacts(
                            db,
                            session_row=session_row,
                            run_id=run_uuid,
                            run_type=run_type,
                            result=result,
                            run_result=run_result,
                            template=frozen.get("template") or {},
                            created_by=self._worker_id,
                        )
                        run_row = await run_service.get_run_row(db, run_uuid)
                        run_row.result_artifact_ids = artifact_ids
                        await db.commit()
                except Exception as report_exc:  # noqa: BLE001
                    return await self._finish(
                        db_factory=self._db_factory, run_id=run_uuid, status="FAILED",
                        reason="REPORT_GENERATION_FAILED", session_row_id=session_row.session_id,
                        error_code="REPORT_GENERATION_FAILED", error_message=str(report_exc)[:1000],
                    )
                return await self._finish(
                    db_factory=self._db_factory, run_id=run_uuid, status="SUCCESS",
                    reason=None, session_row_id=session_row.session_id,
                )
        except RunCancelled:
            return await self._finish(db_factory=self._db_factory, run_id=run_uuid, status="CANCELLED", reason="USER_CANCELLED", session_row_id=session_row.session_id)
        except Exception as exc:  # noqa: BLE001
            return await self._finish(
                db_factory=self._db_factory, run_id=run_uuid, status="FAILED",
                reason="EXECUTION_ERROR", session_row_id=session_row.session_id,
                error_code=getattr(exc, "code", type(exc).__name__), error_message=str(exc)[:1000],
            )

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
    ) -> list[str]:
        template_key = template.get("template_key")
        template_version = template.get("template_version", "v1")
        artifact_ids: list[str] = []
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
            )
            artifact_ids.append(rev["artifact_id"])
        elif run_type == RunType.PLAN_GENERATION.value:
            rev = await report_generator.generate_report_revision(
                db, session_id=session_row.session_id, run_id=run_id, run_result=result,
                artifact_type=ArtifactType.PLAN.value, template_key=template_key or "PLAN",
                template_version=template_version, created_by=created_by,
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
            conv = await conv_service.get_conversation_by_session(db, session_row_id)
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
