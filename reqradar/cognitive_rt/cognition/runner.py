from __future__ import annotations

"""共享 ReAct 分析执行逻辑 - CLI 和 Web 共用"""

import asyncio
import contextlib
import json
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from reqradar.cognitive_rt.runtime.checkpoint import CheckpointManager
    from reqradar.cognitive_rt.runtime.checkpoint_storage import CheckpointStorage
    from reqradar.cognitive_rt.runtime.ws import ConnectionManager

from reqradar.cognitive_rt.cognition.analysis_agent import AgentState, AnalysisAgent
from reqradar.cognitive_rt.cognition.evidence import (
    confidence_to_score,
    normalize_evidence_type,
)
from reqradar.cognitive_rt.cognition.llm_client import LiteLLMClient, LLMError
from reqradar.cognitive_rt.cognition.llm_utils import (
    _call_llm_structured,
    _complete_with_tools,
    _parse_json_response,
)
from reqradar.cognitive_rt.cognition.prompts.analysis_phase import (
    STEP_OUTPUT_FORMAT_NOTE,
    build_step_user_prompt,
    build_termination_prompt,
)
from reqradar.cognitive_rt.prompts.assembler import PromptAssembler
from reqradar.cognitive_rt.cognition.prompts.report_phase import build_report_generation_prompt
from reqradar.cognitive_rt.cognition.schemas import REPORT_DATA_SCHEMA, STEP_OUTPUT_SCHEMA
from reqradar.cognitive_rt.cognition.tool_call_tracker import ToolCallTracker
from reqradar.cognitive_rt.cognition.tools import ToolRegistry

logger = logging.getLogger("reqradar.cognitive_rt.cognition.runner")

_RESULT_TRUNCATE_LENGTH = 4000
_HEARTBEAT_INTERVAL_SECONDS = 30.0


class _LegacyDirectExecutionClient:
    """LLM_EXECUTION_MODE=legacy 紧急回退：保留旧客户端直接调用路径。"""

    def __init__(self, client) -> None:
        self.legacy_client = client
        self.runtime = None
        self.frozen = None
        self.context = None
        self.capabilities = None
        self.supports_tool_calling = True

    def api_key_configured(self) -> bool:
        if self.legacy_client is None:
            return False
        if hasattr(self.legacy_client, "_api_key"):
            return bool(self.legacy_client._api_key)
        return True

    def estimate_tokens(self, messages) -> int:
        estimator = getattr(self.legacy_client, "estimate_tokens", None)
        if callable(estimator):
            return int(estimator(messages))
        return len(str(messages)) // 4

    async def complete_with_tools(self, messages, tools, *, step_index=None, **kwargs):
        return await _complete_with_tools(self.legacy_client, messages, tools)

    async def complete_structured(
        self, messages, schema, *, step_index=None, max_tokens=None, task_type=None
    ):
        call_kwargs = {"max_tokens": max_tokens} if max_tokens is not None else {}
        return await _call_llm_structured(self.legacy_client, messages, schema, **call_kwargs)

    async def complete_report(self, messages, schema, *, step_index=None, max_tokens=16384):
        return await _call_llm_structured(
            self.legacy_client, messages, schema, max_tokens=max_tokens
        )

    async def complete(self, messages, **kwargs):
        return await self.legacy_client.complete(messages, **kwargs)

    async def finish(self, status: str, error: str | None = None) -> None:
        return None

    async def close(self) -> None:
        return None


@asynccontextmanager
async def _open_execution_client(
    llm_client,
    *,
    session_id: str | None,
    project_id: str | None,
    db_session_factory,
):
    mode = os.environ.get("LLM_EXECUTION_MODE", "unified").strip().lower()
    if mode == "legacy":
        client = _LegacyDirectExecutionClient(llm_client)
        yield client
        return

    from reqradar.llm.contracts import ExecutionContext, LegacyExecutionContext
    from reqradar.llm.execution_client import RuntimeExecutionClient
    from reqradar.llm.runtime import LLMRuntime

    own_engine = None
    own_path = None
    session_cm = None
    if db_session_factory is not None:
        session_cm = db_session_factory()
    else:
        import tempfile
        from pathlib import Path

        import reqradar.kernel.models  # noqa: F401
        from reqradar.kernel.database import (
            Base,
            create_engine,
            create_session_factory,
        )

        fd, path = tempfile.mkstemp(prefix="reqradar-runner-", suffix=".db")
        os.close(fd)
        own_path = Path(path)
        own_engine = create_engine(f"sqlite+aiosqlite:///{own_path.as_posix()}")
        async with own_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        session_cm = create_session_factory(own_engine)()

    try:
        async with session_cm as session:
            adapter = None
            bridge_client = None
            if llm_client is not None and not isinstance(llm_client, LiteLLMClient):
                from reqradar.llm.adapters.legacy_bridge import LegacyClientBridgeAdapter

                adapter = LegacyClientBridgeAdapter(llm_client)
                bridge_client = llm_client
            runtime = LLMRuntime(session, adapter=adapter)
            run_id = str(uuid.uuid4())
            agent_row = None
            profile_row = None
            if db_session_factory is not None:
                try:
                    from sqlalchemy import select

                    from reqradar.kernel.models import Agent, AgentProfile

                    agent_row = (
                        await session.execute(
                            select(Agent).where(Agent.key == "default")
                        )
                    ).scalar_one_or_none()
                    if agent_row is not None and agent_row.profile_id:
                        profile_row = await session.get(
                            AgentProfile, agent_row.profile_id
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.debug("读取默认 Agent/Profile 失败，回退 LegacyExecutionContext: %s", exc)
            if agent_row is not None and (
                agent_row.deleted_at is not None or not agent_row.enabled
            ):
                raise LLMError("默认 Agent 不存在、已停用或已删除，无法执行分析")
            if profile_row is not None and (
                profile_row.deleted_at is not None or not profile_row.enabled
            ):
                raise LLMError("默认 Profile 已停用或已删除，无法执行分析")
            if agent_row is not None:
                context = ExecutionContext(
                    run_id=run_id,
                    task_type="requirement_analysis",
                    project_id=str(project_id) if project_id else None,
                    agent_id=str(agent_row.id),
                    agent_version=agent_row.version,
                    agent_key=agent_row.key,
                    profile_id=str(agent_row.profile_id) if agent_row.profile_id else None,
                    profile_version=profile_row.version if profile_row is not None else None,
                    session_id=str(session_id) if session_id else None,
                    metadata={"execution_mode": "unified"},
                )
            else:
                context = LegacyExecutionContext(
                    run_id=run_id,
                    task_type="requirement_analysis",
                    project_id=str(project_id) if project_id else None,
                    session_id=str(session_id) if session_id else None,
                    metadata={"execution_mode": "unified"},
                )
            frozen = await runtime.create_run(context)
            execution_client = RuntimeExecutionClient(
                runtime, frozen, context, legacy_client=bridge_client
            )
            try:
                yield execution_client
            finally:
                await execution_client.close()
    finally:
        if own_engine is not None:
            await own_engine.dispose()
        if own_path is not None:
            with contextlib.suppress(OSError):
                own_path.unlink()


def create_pipeline(
    strategy_name: str = "RiskAnalysisStrategy",
    service_url: str | None = None,
    internal_api_key: str | None = None,
    *,
    client: object | None = None,
) -> object | None:
    """创建配置好的 Context Pipeline（长期知识来源统一为 knowledge-service）。

    Args:
        strategy_name: 策略名称，支持 "RiskAnalysisStrategy" 或 "ArchitectureUnderstandingStrategy"
        service_url: knowledge-service URL，默认从 KNOWLEDGE_SERVICE_URL 获取
        client: 可选共享 KnowledgeServiceClient（不传则创建并由 Pipeline 负责关闭）

    Returns:
        配置好的 ContextPipeline 实例，如果创建失败返回 None
    """
    try:
        from reqradar.cognitive_rt.cognition.context_pipeline import ContextPipeline
        from reqradar.cognitive_rt.cognition.context_sources import (
            ArchitectureDocSource,
            CodeGraphSource,
            GitHistorySource,
            ProjectMemorySource,
            VectorResultSource,
        )
        from reqradar.cognitive_rt.cognition.context_strategies import (
            ArchitectureUnderstandingStrategy,
            RiskAnalysisStrategy,
        )
        from reqradar.infrastructure.knowledge import KnowledgeServiceClient

        knowledge_url = (
            service_url or os.environ.get("KNOWLEDGE_SERVICE_URL") or "http://localhost:8006"
        )
        shared_client = client or KnowledgeServiceClient(
            service_id="cognitive-rt",
            base_url=knowledge_url,
            timeout=2.0,
        )

        source_classes = [
            ProjectMemorySource,
            ArchitectureDocSource,
            CodeGraphSource,
            VectorResultSource,
            GitHistorySource,
        ]
        sources = [source_cls(client=shared_client, timeout=2.0) for source_cls in source_classes]

        if strategy_name == "ArchitectureUnderstandingStrategy":
            strategy = ArchitectureUnderstandingStrategy()
        else:
            strategy = RiskAnalysisStrategy()

        pipeline = ContextPipeline(sources=sources, strategy=strategy)
        if client is None:
            pipeline.add_owned_client(shared_client)
        logger.info(
            "Context Pipeline 创建成功: strategy=%s, knowledge_service=%s, sources=%d",
            strategy_name,
            knowledge_url,
            len(sources),
        )
        return pipeline
    except Exception as e:
        logger.warning("Context Pipeline 创建失败, 将使用 f-string 模式: %s", e)
        return None


class AnalysisSessionLogger:
    """分析会话日志包装器，自动注入 task_id/phase/step 标签"""

    def __init__(self, task_id: int | None = None):
        self.task_id = task_id
        self._round_start: float | None = None
        self._round_tools: list[str] = []

    def enter(self):
        from reqradar.infrastructure.logging import set_log_context

        set_log_context(session_id=str(self.task_id or ""))
        self.info("analysis_started")

    def exit(self):
        from reqradar.infrastructure.logging import clear_log_context

        clear_log_context()

    def phase(self, name: str):
        self.info("phase_changed", phase=name)

    def round_start(self, step_count: int):
        self._round_start = time.monotonic()
        self._round_tools.clear()
        self.debug("react_round_start", step=step_count)

    def tool_call(self, seq: int, name: str, args: dict, result_len: int):
        self._round_tools.append(name)
        self.debug(
            "tool_call",
            seq=seq,
            tool=name,
            args=args,
            result_chars=result_len,
        )

    def round_end(self, step_count: int, llm_tokens: int):
        elapsed = 0.0
        if self._round_start is not None:
            elapsed = time.monotonic() - self._round_start
        self.info(
            "react_round_complete",
            step=step_count,
            tools_called=len(self._round_tools),
            tools=self._round_tools,
            tokens=llm_tokens,
            duration_ms=round(elapsed * 1000),
        )
        self._round_start = None

    def report_generated(self, duration_ms: float):
        self.info("report_generated", duration_ms=duration_ms)

    def analysis_done(self, total_steps: int, status: str):
        self.info(
            "analysis_completed",
            total_steps=total_steps,
            status=status,
        )

    # ---- 低级接口（直接透传到 stdlib logger）----

    def info(self, event: str, **kwargs):
        if kwargs:
            extras = " ".join(f"{k}={v}" for k, v in kwargs.items())
            logger.info("%s %s", event, extras)
        else:
            logger.info(event)

    def debug(self, event: str, **kwargs):
        if kwargs:
            extras = " ".join(f"{k}={v}" for k, v in kwargs.items())
            logger.debug("%s %s", event, extras)
        else:
            logger.debug(event)

    def warning(self, event: str, **kwargs):
        if kwargs:
            extras = " ".join(f"{k}={v}" for k, v in kwargs.items())
            logger.warning("%s %s", event, extras)
        else:
            logger.warning(event)

    def error(self, event: str, **kwargs):
        if kwargs:
            extras = " ".join(f"{k}={v}" for k, v in kwargs.items())
            logger.error("%s %s", event, extras)
        else:
            logger.error(event)


def _truncate_result(text: str, max_len: int = _RESULT_TRUNCATE_LENGTH) -> str:
    if len(text) <= max_len:
        return text
    return text[:max_len] + "\n...(截断)"


def _build_atomic_history_groups(history: list[dict]) -> list[list[dict]]:
    """将消息历史拆分为原子组。

    规则：
    - assistant(tool_calls) 与其全部 tool 结果消息构成一个原子组；
    - tool 结果按 assistant.tool_calls 中 tool_call_id 的顺序排列；
    - 缺少任意 tool 结果的 assistant(tool_calls) 整组丢弃（避免输出缺结果的 tool_calls）；
    - 没有对应 assistant 的孤儿 tool 消息丢弃。
    """
    groups: list[list[dict]] = []
    i = 0
    n = len(history)

    while i < n:
        msg = history[i]
        role = msg.get("role")

        if role == "assistant" and msg.get("tool_calls"):
            tool_calls = msg.get("tool_calls") or []
            tool_call_ids = [
                tc.get("id") for tc in tool_calls if isinstance(tc, dict) and tc.get("id")
            ]
            # 收集紧随其后的 tool 结果消息
            tool_msgs: dict[str, dict] = {}
            j = i + 1
            while j < n and history[j].get("role") == "tool":
                tid = history[j].get("tool_call_id")
                if tid in tool_call_ids and tid not in tool_msgs:
                    tool_msgs[tid] = history[j]
                j += 1

            # 全部 tool_call 都有结果才保留整组，且结果顺序与 tool_calls 对齐
            if tool_call_ids and all(tid in tool_msgs for tid in tool_call_ids):
                groups.append([msg] + [tool_msgs[tid] for tid in tool_call_ids])
            i = j
            continue

        if role == "tool":
            # 孤儿 tool 消息：没有前置 assistant(tool_calls)
            i += 1
            continue

        groups.append([msg])
        i += 1

    return groups


def _safe_truncate_history(
    history: list[dict],
    llm_client,
    max_tokens: int = 6000,
    keep_pairs: bool = True,
) -> list[dict]:
    """按 token 数截断历史，保持 assistant(tool_calls) + tool 结果原子性。

    从最新的原子组向前累加，只保留完整组：保证不会出现孤儿 tool 消息，
    也不会出现缺少结果消息的 tool_calls。
    """
    if not history:
        return history

    total_tokens = llm_client.estimate_tokens(history)
    if total_tokens <= max_tokens:
        return history

    groups = _build_atomic_history_groups(history)
    selected: list[list[dict]] = []
    current_tokens = 0

    for group in reversed(groups):
        group_tokens = llm_client.estimate_tokens(group)
        if current_tokens + group_tokens > max_tokens:
            break
        selected.append(group)
        current_tokens += group_tokens

    truncated: list[dict] = []
    for group in reversed(selected):
        truncated.extend(group)
    return truncated


def update_agent_from_step_result(agent: AnalysisAgent, step_data: dict) -> None:
    """v1.3: 不再根据七维度充分性驱动状态机；仅记录证据与待办。"""
    for finding in step_data.get("key_findings", []):
        agent.record_evidence(
            type="analysis",
            source=f"step:{agent.step_count}",
            content=finding.get("finding", ""),
            confidence=finding.get("confidence", "medium"),
            dimensions=[finding.get("dimension", "")],
        )

    agent._pending_actions = step_data.get("next_actions", [])
    agent._llm_declared_terminal = step_data.get("final_step", False)


def update_agent_from_tool_result(agent: AnalysisAgent, data: dict) -> None:
    if data.get("terms"):
        for t in data.get("terms", []):
            if isinstance(t, dict) and t.get("term"):
                agent.record_evidence(
                    type="term",
                    source=f"llm_extract:{t['term']}",
                    content=f"{t['term']}: {t.get('definition', '')}",
                    confidence="medium",
                    dimensions=["understanding"],
                )

    if data.get("impact_modules"):
        for m in data.get("impact_modules", []):
            if isinstance(m, dict):
                agent.record_evidence(
                    type="code",
                    source=m.get("path", "unknown"),
                    content=m.get("relevance_reason", "Unknown relevance"),
                    confidence=m.get("relevance", "low"),
                    dimensions=["impact", "change"],
                )

    if data.get("risks"):
        for r in data.get("risks", []):
            if isinstance(r, dict):
                confidence_map = {"high": "high", "medium": "medium", "low": "low"}
                agent.record_evidence(
                    type="history",
                    source=f"risk:{r.get('description', '')[:50]}",
                    content=r.get("description", ""),
                    confidence=confidence_map.get(r.get("severity", ""), "medium"),
                    dimensions=["risk"],
                )


async def generate_report(
    agent: AnalysisAgent,
    llm_client,
    system_prompt: str,
    section_descriptions=None,
) -> dict:
    termination_prompt = build_termination_prompt()
    evidence_text = agent.evidence_collector.get_all_evidence_text()

    report_prompt = build_report_generation_prompt(
        requirement_text=agent.requirement_text,
        evidence_text=evidence_text,
        dimension_status={},
        template_sections=section_descriptions,
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": report_prompt},
        {"role": "assistant", "content": termination_prompt},
    ]

    try:
        # 推理模型的 reasoning tokens 也计入 completion 预算，报告 JSON 较大，
        # 4096 会被截断导致 JSON 解析失败；这里给足预算（已确认 DeepSeek-Flash 接受 16384）。
        if hasattr(llm_client, "complete_report"):
            result = await llm_client.complete_report(
                messages,
                REPORT_DATA_SCHEMA,
                step_index=getattr(agent, "step_count", None),
                max_tokens=16384,
            )
        else:
            result = await _call_llm_structured(
                llm_client, messages, REPORT_DATA_SCHEMA, max_tokens=16384
            )
        if result:
            result.setdefault("requirement_title", agent.requirement_text[:100])
            result.setdefault("warnings", [])
            return result
    except Exception as e:
        logger.warning("Report generation failed, using fallback: %s", e)

    return build_fallback_report_data(agent)


def build_fallback_report_data(agent: AnalysisAgent) -> dict:
    return {
        "requirement_title": agent.requirement_text[:100],
        "requirement_understanding": f"需求理解: {agent.requirement_text[:200]}",
        "executive_summary": "分析完成，但有部分信息不完整。",
        "technical_summary": "",
        "impact_narrative": "",
        "risk_narrative": "",
        "risk_level": "unknown",
        "decision_highlights": [],
        "impact_domains": [],
        "impact_modules": [],
        "change_assessment": [],
        "risks": [],
        "decision_summary": {
            "summary": "",
            "decisions": [],
            "open_questions": [],
            "follow_ups": [],
        },
        "evidence_items": [
            {
                "kind": normalize_evidence_type(ev.type),
                "source": ev.source,
                "summary": ev.content,
                "confidence": ev.confidence,
            }
            for ev in agent.evidence_collector.evidences
        ],
        "verification_points": [],
        "implementation_suggestion": "",
        "priority": "medium",
        "priority_reason": "",
        "terms": [],
        "keywords": [],
        "constraints": [],
        "structured_constraints": [],
        "contributors": [],
        "warnings": ["Agent analysis completed with partial data due to insufficient evidence."],
    }


def _publish_tool_event(
    event_publisher,
    session_id: str,
    event_type,
    tool_name: str,
    arguments: dict,
    *,
    success: bool | None = None,
    result_preview: str = "",
    error: str = "",
) -> None:
    """发布工具调用事件；事件发布失败不阻塞主流程。"""
    if event_publisher is None or not session_id:
        return
    try:
        from reqradar.kernel.enums import EventLevel

        payload: dict = {"tool": tool_name, "arguments": arguments}
        if success is not None:
            payload.update(
                success=success,
                result_preview=result_preview[:500],
                error=error or "",
            )
        event_publisher.publish(
            session_id=session_id,
            event_type=event_type,
            event_level=EventLevel.REASONING,
            producer="analysis_runner",
            payload=payload,
        )
    except Exception as e:
        logger.warning("工具事件发布失败: %s", e)


def _publish_new_evidence(
    event_publisher,
    session_id: str,
    agent,
    emitted_evidence_ids: set[str],
    step: int,
    tool_name: str = "",
) -> None:
    """为每条新增 Agent 证据发布一条包含完整字段的 EVIDENCE_ADDED 事件。"""
    if event_publisher is None or not session_id:
        return
    try:
        from reqradar.kernel.enums import EventLevel, EventType

        for evidence in agent.evidence_collector.evidences:
            if evidence.id in emitted_evidence_ids:
                continue
            emitted_evidence_ids.add(evidence.id)
            event_publisher.publish(
                session_id=session_id,
                event_type=EventType.EVIDENCE_ADDED,
                event_level=EventLevel.COGNITIVE,
                producer="analysis_runner",
                payload={
                    "evidence_id": evidence.id,
                    "evidence_type": normalize_evidence_type(evidence.type),
                    "agent_evidence_type": evidence.type,
                    "content": evidence.content,
                    "source_uri": evidence.source,
                    "confidence": evidence.confidence,
                    "confidence_score": confidence_to_score(evidence.confidence),
                    "dimension_refs": list(evidence.dimensions),
                    "step": step,
                    "tool": tool_name,
                    "created_at": datetime.now(UTC).isoformat(),
                },
            )
    except Exception as e:
        logger.warning("EVIDENCE_ADDED 事件发布失败: %s", e)


async def _await_with_heartbeat(
    coro,
    *,
    event_publisher,
    session_id: str,
    step: int,
    phase: str,
):
    """等待长耗时 LLM 调用时定期发布阶段心跳，避免界面长时间无事件。"""
    if event_publisher is None or not session_id or _HEARTBEAT_INTERVAL_SECONDS <= 0:
        return await coro

    task = asyncio.create_task(coro)
    started = time.monotonic()
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=_HEARTBEAT_INTERVAL_SECONDS)
            if done:
                return task.result()
            waited = int(time.monotonic() - started)
            try:
                from reqradar.kernel.enums import EventLevel, EventType

                event_publisher.publish(
                    session_id=session_id,
                    event_type=EventType.CONTEXT_COLLECTED,
                    event_level=EventLevel.REASONING,
                    producer="analysis_runner",
                    payload={
                        "summary": f"{phase}（第 {step} 步，已等待 {waited} 秒）",
                        "message": f"{phase}（第 {step} 步，已等待 {waited} 秒）",
                        "step": step,
                        "phase": phase,
                        "waited_seconds": waited,
                        "heartbeat": True,
                    },
                )
            except Exception as exc:  # noqa: BLE001 - 心跳失败不影响主流程
                logger.warning("分析心跳事件发布失败: %s", exc)
    except BaseException:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        raise


async def _execute_tool_calls(
    tool_calls: list[dict],
    tool_registry: ToolRegistry,
    tracker: ToolCallTracker,
    agent: AnalysisAgent | None = None,
    session: AnalysisSessionLogger | None = None,
    ws_manager=None,
    task_id: int | None = None,
    event_publisher=None,
    session_id: str | None = None,
    emitted_evidence_ids: set[str] | None = None,
) -> list[dict]:
    from reqradar.kernel.enums import EventType

    if emitted_evidence_ids is None:
        emitted_evidence_ids = set()
    tool_results = []
    for tc in tool_calls:
        tc_name = tc.get("name", "")
        tc_id = tc.get("id", "")
        tc_args_str = tc.get("arguments", "{}")

        try:
            tc_args = json.loads(tc_args_str) if isinstance(tc_args_str, str) else tc_args_str
        except json.JSONDecodeError:
            tc_args = {}

        _publish_tool_event(
            event_publisher,
            session_id or "",
            EventType.TOOL_INVOKED,
            tc_name,
            tc_args,
        )

        if ws_manager and task_id:
            await ws_manager.broadcast(
                task_id,
                {
                    "type": "agent_action",
                    "task_id": task_id,
                    "message": f"调用工具: {tc_name}",
                    "tool": tc_name,
                    "args": tc_args,
                },
            )

        if tc_name not in tool_registry._tools:
            error_message = f"Unknown tool '{tc_name}'"
            content = f"Error: {error_message}"
            _publish_tool_event(
                event_publisher,
                session_id or "",
                EventType.TOOL_RETURNED,
                tc_name,
                tc_args,
                success=False,
                result_preview=content,
                error=error_message,
            )
            tool_results.append(
                {
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": content,
                }
            )
            continue

        if tracker.is_duplicate(tc_name, tc_args):
            content = "(此调用已去重，跳过重复请求)"
            _publish_tool_event(
                event_publisher,
                session_id or "",
                EventType.TOOL_RETURNED,
                tc_name,
                tc_args,
                success=False,
                result_preview=content,
                error="duplicate tool call skipped",
            )
            tool_results.append(
                {
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": content,
                }
            )
            continue

        if tracker.is_tool_over_limit(tc_name):
            error_message = (
                f"Tool '{tc_name}' has reached its call limit ({tracker.max_calls_per_tool})"
            )
            content = f"Error: {error_message}"
            _publish_tool_event(
                event_publisher,
                session_id or "",
                EventType.TOOL_RETURNED,
                tc_name,
                tc_args,
                success=False,
                result_preview=content,
                error=error_message,
            )
            tool_results.append(
                {
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": content,
                }
            )
            continue

        tracker.track_call(tc_name, tc_args)

        tool_result = None
        tool_success = False
        tool_error = ""
        try:
            result = await tool_registry.execute_with_permissions(tc_name, **tc_args)
            tool_success = result.success
            tool_error = result.error
            result_text = result.data if result.success else f"Error: {result.error}"
            if result.success:
                tool_result = result  # 仅成功时保留，用于结构化数据回写
        except Exception as e:
            tool_error = str(e)
            result_text = f"Error executing {tc_name}: {e}"

        result_text = _truncate_result(result_text)
        _publish_tool_event(
            event_publisher,
            session_id or "",
            EventType.TOOL_RETURNED,
            tc_name,
            tc_args,
            success=tool_success,
            result_preview=result_text,
            error=tool_error,
        )
        if agent is not None:
            agent.record_tool_call(tc_name, tc_args, result_text)
        tool_results.append(
            {
                "role": "tool",
                "tool_call_id": tc_id,
                "content": result_text,
            }
        )
        agent_updated = False
        # 优先使用工具返回的结构化数据回写 Agent
        tool_data = None
        if tool_result is not None and getattr(tool_result, "structured_data", None):
            tool_data = tool_result.structured_data
        else:
            # fallback：尝试从文本解析 JSON（兼容未来工具）
            try:
                parsed = json.loads(result_text)
                if isinstance(parsed, dict):
                    tool_data = parsed
            except (json.JSONDecodeError, TypeError):
                pass

        if tool_data and agent is not None:
            update_agent_from_tool_result(agent, tool_data)
            agent_updated = True

        # 工具结果更新 Agent 后补发 EVIDENCE_ADDED 事件（v1.3 不再发布七维度事件）
        if agent_updated:
            _publish_new_evidence(
                event_publisher,
                session_id or "",
                agent,
                emitted_evidence_ids,
                agent.step_count,
                tc_name,
            )

        if session is not None:
            session.tool_call(tracker.call_count, tc_name, tc_args, len(result_text))
        else:
            logger.debug(
                "Tool #%d: %s(%s) -> %d chars",
                tracker.call_count,
                tc_name,
                json.dumps(tc_args, ensure_ascii=False)[:60],
                len(result_text),
            )

    return tool_results


@dataclass
class HarnessRunContext:
    """v1.3 Harness 入口上下文（四类 Run 策略共用）。"""

    session_id: str
    run_id: str
    run_type: str
    requirement_text: str = ""
    project_id: str = "default"
    user_id: str = "system"
    config: dict = field(default_factory=dict)
    agent_config: dict | None = None
    template: dict | None = None
    effective_tools: list[str] | None = None
    assembler_version: str = "a1"
    agent_snapshot: dict = field(default_factory=dict)


async def run_harness(
    context: HarnessRunContext,
    *,
    agent: AnalysisAgent,
    llm_client,
    tool_registry: ToolRegistry,
    **kwargs,
) -> dict:
    """Harness 统一入口：按 Run 类型应用策略并复用 ReAct/ContextPipeline/ToolRegistry/事件发布。"""
    from reqradar.cognitive_rt.harness.budgets import resolve_budget
    from reqradar.cognitive_rt.harness.tools import resolve_effective_tools

    if context.run_type not in ("FULL_ANALYSIS", "INCREMENTAL_EXPLORATION", "LOCAL_VALIDATION", "PLAN_GENERATION"):
        raise ValueError(f"未知 Run 类型: {context.run_type}")
    agent.run_type = context.run_type
    agent.prompt_assembler = PromptAssembler()
    agent.task_agent_config = dict(context.agent_config or {"system_prompt": ""})
    agent.template_frozen = context.template
    agent.assembler_version = context.assembler_version
    budget = resolve_budget(context.run_type)
    agent.token_budget = int(budget.get("max_rounds", 30)) * 1000
    if getattr(agent, "max_steps", None) in (None, 0, 30):
        agent.max_steps = int(budget["max_rounds"])
    effective = context.effective_tools
    if effective is None:
        effective = list(tool_registry.list_names())
    effective = resolve_effective_tools(
        task_role="primary_analysis",
        run_type=context.run_type,
        agent_tools=list(effective),
        strict_primary=False,
    )
    agent.effective_tools = effective
    tool_registry.set_allowed_tools(effective)
    return await run_react_analysis(
        agent=agent,
        llm_client=llm_client,
        tool_registry=tool_registry,
        config={**dict(context.config or {}), "run_type": context.run_type},
        requirement_text=context.requirement_text,
        session_id=context.session_id,
        **kwargs,
    )


async def run_react_analysis(
    agent: AnalysisAgent,
    llm_client,
    tool_registry: ToolRegistry,
    config=None,
    section_descriptions=None,
    project_memory=None,
    requirement_text: str | None = None,
    ws_manager: ConnectionManager | None = None,  # type: ignore[name-defined]
    task_id: int | None = None,
    progress_callback=None,
    event_publisher=None,
    checkpoint_interval: int = 3,
    # ── V2 集成参数 ──
    session_id: str | None = None,
    checkpoint_mgr: CheckpointManager | None = None,
    checkpoint_storage: CheckpointStorage | None = None,
    on_complete: Callable[[str], Awaitable[None]] | None = None,
    on_fail: Callable[[str, str], Awaitable[None]] | None = None,
    on_checkpoint: Callable[[str, object, int], Awaitable[None]] | None = None,
    # ── Context Pipeline ──
    pipeline: object | None = None,
    # ── Knowledge outbox / precipitatior ──
    db_session_factory: object | None = None,
    knowledge_client: object | None = None,
    knowledge_precipitator: object | None = None,
    defer_knowledge_outbox: bool = False,
    # ── Runtime Wiki ──
    wiki_service: object | None = None,
) -> dict:
    session = AnalysisSessionLogger(task_id=task_id)
    session.enter()
    effective_session_id = session_id or f"agent-{id(agent)}"
    report_start = time.monotonic()
    pipeline_owned = False
    execution_stack = contextlib.AsyncExitStack()
    execution_client = None
    run_status_finished = False

    try:
        execution_client = await execution_stack.enter_async_context(
            _open_execution_client(
                llm_client,
                session_id=effective_session_id,
                project_id=str(getattr(agent, "project_id", "") or "") or None,
                db_session_factory=db_session_factory,
            )
        )
        if requirement_text:
            agent.requirement_text = requirement_text

        # 真正接通 Context Pipeline：未显式传入时自动创建（长期知识来自 knowledge-service）
        if pipeline is None and os.environ.get("REQRADAR_CONTEXT_PIPELINE", "1") != "0":
            pipeline = create_pipeline(client=knowledge_client)
            pipeline_owned = pipeline is not None
            if pipeline is not None:
                logger.info(
                    "Context Pipeline 已自动接入分析循环 (session=%s)", effective_session_id
                )

        tool_schemas = tool_registry.get_schemas(tool_registry.list_names())
        tracker = ToolCallTracker()
        conversation_history: list[dict] = []
        emitted_evidence_ids: set[str] = set()

        def _apply_step_assessment(result: dict) -> None:
            update_agent_from_step_result(agent, result)
            _publish_new_evidence(
                event_publisher,
                effective_session_id,
                agent,
                emitted_evidence_ids,
                agent.step_count,
            )

        async def _finish_step_round(tokens_used: int) -> None:
            """步骤收尾：无论本步是工具调用还是最终回答，都发布 STEP_COMPLETED 并按间隔创建检查点。"""
            session.round_end(agent.step_count, tokens_used)
            if progress_callback is not None:
                await progress_callback(agent.step_count, {})

            if event_publisher is None:
                return

            from reqradar.kernel.enums import EventLevel, EventType

            event_publisher.publish(
                session_id=effective_session_id,
                event_type=EventType.STEP_COMPLETED,
                event_level=EventLevel.REASONING,
                producer="analysis_runner",
                payload={"step": agent.step_count, "tokens": tokens_used},
            )

            if checkpoint_interval > 0 and agent.step_count % checkpoint_interval == 0:
                try:
                    from reqradar.cognitive_rt.runtime.checkpoint import (
                        CheckpointManager,
                        StateSummary,
                    )
                    from reqradar.kernel.enums import CheckpointType

                    mgr = checkpoint_mgr or CheckpointManager()
                    summary = StateSummary(
                        current_step=agent.step_count,
                        total_steps=agent.max_steps,
                        evidence_count=len(agent.evidence_collector.evidences),
                        dimension_status={},
                    )
                    hot_state = {}
                    if hasattr(agent, "get_context_snapshot"):
                        try:
                            hot_state = {"agent_snapshot": agent.get_context_snapshot()}
                        except Exception:
                            hot_state = {}
                    wiki_revision = 0
                    if wiki_service is not None:
                        try:
                            wiki_data = await wiki_service.get_wiki(
                                effective_session_id, include_entries=False
                            )
                            wiki_revision = int(wiki_data.get("revision", 0))
                        except Exception:
                            wiki_revision = 0
                    record = mgr.create_checkpoint(
                        session_id=effective_session_id,
                        checkpoint_type=CheckpointType.STEP_COMPLETE,
                        state_summary=summary,
                        hot_state=hot_state,
                        wiki_revision=wiki_revision,
                    )
                    # create_checkpoint 内部已通过 mgr._storage.save() 持久化
                    # 此处不再重复调用 checkpoint_storage.save()
                    if on_checkpoint is not None:
                        await on_checkpoint(
                            effective_session_id,
                            CheckpointType.STEP_COMPLETE,
                            record.version,
                        )
                except Exception as cp_err:
                    logger.warning("Checkpoint 创建失败: %s", cp_err)

        pipeline_degraded = False
        agent.state = AgentState.ANALYZING
        session.phase("analyze")

        # LLM 可用性预检：未配置 api_key 时直接失败，避免死循环
        if not execution_client.api_key_configured():
            raise LLMError("LLM_API_KEY 未配置，无法执行分析。请在设置页面配置 LLM 后重试。")

        while True:
            agent.step_count += 1
            session.round_start(agent.step_count)

            if event_publisher is not None:
                from reqradar.kernel.enums import EventLevel, EventType

                event_publisher.publish(
                    session_id=effective_session_id,
                    event_type=EventType.STEP_STARTED,
                    event_level=EventLevel.REASONING,
                    producer="analysis_runner",
                    payload={"step": agent.step_count},
                )

            if ws_manager and task_id:
                await ws_manager.broadcast(
                    task_id,
                    {
                        "type": "dimension_progress",
                        "task_id": task_id,
                        "step": agent.step_count,
                        "dimensions": {},
                    },
                )

            # 尝试使用 Context Pipeline 获取增强上下文
            # 缓存机制：每 3 步重新执行一次 Pipeline，避免重复计算
            pipeline_context = ""
            if pipeline is not None:
                # 检查是否需要重新执行 Pipeline
                should_execute_pipeline = (
                    not hasattr(agent, "_pipeline_cache")
                    or agent._pipeline_cache is None
                    or agent.step_count % 3 == 1  # 每 3 步执行一次
                    or agent.step_count == 1  # 第一步必须执行
                )

                if should_execute_pipeline:
                    try:
                        pipeline_result = await pipeline.execute(
                            session_id=effective_session_id,
                            project_id=str(agent.project_id),
                            query=agent.requirement_text[:500],
                            context_budget=128000,
                            event_publisher=event_publisher,
                        )
                        # 缓存结果
                        agent._pipeline_cache = {
                            "context": pipeline_result.context,
                            "strategy_name": pipeline_result.strategy_name,
                            "token_count": pipeline_result.token_count,
                            "step": agent.step_count,
                        }
                        pipeline_context = pipeline_result.context
                        logger.info(
                            "Pipeline 完成: strategy=%s, collected≥1, scored≥1, selected≥1, tokens=%d",
                            pipeline_result.strategy_name,
                            pipeline_result.token_count,
                        )
                    except Exception as e:
                        logger.warning("Context Pipeline 执行失败, 回退到 f-string: %s", e)
                        pipeline_degraded = True
                        # 使用缓存（如果有）
                        if hasattr(agent, "_pipeline_cache") and agent._pipeline_cache:
                            pipeline_context = agent._pipeline_cache["context"]
                else:
                    # 使用缓存
                    pipeline_context = agent._pipeline_cache["context"]
                    logger.debug(
                        "Pipeline 使用缓存 (step=%d, cached_at=%d)",
                        agent.step_count,
                        agent._pipeline_cache["step"],
                    )

            # v1.3: 使用 PromptAssembler 装配稳定 system 前缀；动态/外部正文仅进入 user/context
            from reqradar.cognitive_rt.harness.tools import manifest_for_tools

            assembler = getattr(agent, "prompt_assembler", None) or PromptAssembler()
            agent_config = getattr(agent, "task_agent_config", None) or {"system_prompt": ""}
            effective_tools = getattr(agent, "effective_tools", None)
            if effective_tools is None:
                effective_tools = tool_registry.list_names()
            frozen_template = getattr(agent, "template_frozen", None)
            assembled = assembler.assemble(
                task_role="primary_analysis",
                agent_config=agent_config,
                effective_tools=list(effective_tools),
                tool_manifest=manifest_for_tools(list(effective_tools)),
                template=frozen_template,
                dynamic_context={
                    "session_id": effective_session_id,
                    "run_type": getattr(agent, "run_type", "FULL_ANALYSIS"),
                    "round": agent.step_count,
                    "max_steps": agent.max_steps,
                    "requirement_text": agent.requirement_text,
                    "project_memory": agent.project_memory_text,
                    "user_memory": agent.user_memory_text,
                    "historical_context": agent.historical_context,
                    "project_documents": getattr(agent, "project_documents_text", ""),
                    "pending_actions": agent._pending_actions,
                    "template_sections": section_descriptions or [],
                    "pipeline_context": pipeline_context,
                    "evidence_count": len(agent.evidence_collector.evidences),
                },
                context_pipeline_result={"context": pipeline_context} if pipeline_context else {},
                pipeline_degraded=bool(pipeline_degraded),
                token_budget=int(getattr(agent, "token_budget", 8000)),
                assembler_version=str(getattr(agent, "assembler_version", "a1")),
            )
            system_prompt = assembled.system
            if tool_schemas:
                # 工具调用路径不会走 complete_structured 的 schema 注入，需显式约定 JSON 输出格式
                system_prompt += "\n" + STEP_OUTPUT_FORMAT_NOTE

            user_prompt = build_step_user_prompt(
                requirement_text=agent.requirement_text,
                step_count=agent.step_count,
                max_steps=agent.max_steps,
                weak_dimensions="",
                evidence_count=len(agent.evidence_collector.evidences),
                depth=agent.depth,
            )
            context_message = assembled.messages[-1]["content"]
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt + "\n\n" + context_message},
            ]
            if conversation_history:
                recent = _safe_truncate_history(conversation_history, execution_client, max_tokens=6000)
                messages = messages[:1] + recent + messages[1:]

            if not tool_schemas:
                result = await _await_with_heartbeat(
                    execution_client.complete_structured(
                        messages, STEP_OUTPUT_SCHEMA, step_index=agent.step_count
                    ),
                    event_publisher=event_publisher,
                    session_id=effective_session_id,
                    step=agent.step_count,
                    phase="正在等待模型推理",
                )
                if result:
                    _apply_step_assessment(result)
                else:
                    agent._consecutive_failures += 1
                if agent.should_terminate():
                    break
                await asyncio.sleep(0)
                continue

            supported = bool(getattr(execution_client, "supports_tool_calling", True))
            if not supported:
                result = await _await_with_heartbeat(
                    execution_client.complete_structured(
                        messages, STEP_OUTPUT_SCHEMA, step_index=agent.step_count
                    ),
                    event_publisher=event_publisher,
                    session_id=effective_session_id,
                    step=agent.step_count,
                    phase="正在等待模型推理",
                )
                if result:
                    _apply_step_assessment(result)
                else:
                    agent._consecutive_failures += 1
                if agent.should_terminate():
                    break
                await asyncio.sleep(0)
                continue

            if agent.step_count >= agent.max_steps:
                # 最后一步强制结构化评估，避免模型持续调用工具导致证据/维度始终为空
                result = await _await_with_heartbeat(
                    execution_client.complete_structured(
                        messages, STEP_OUTPUT_SCHEMA, step_index=agent.step_count
                    ),
                    event_publisher=event_publisher,
                    session_id=effective_session_id,
                    step=agent.step_count,
                    phase="正在汇总最终评估",
                )
                if result:
                    _apply_step_assessment(result)
                else:
                    agent._consecutive_failures += 1
                await _finish_step_round(0)
                if agent.should_terminate():
                    break
                await asyncio.sleep(0)
                continue

            response = await _await_with_heartbeat(
                execution_client.complete_with_tools(
                    messages, tool_schemas, step_index=agent.step_count
                ),
                event_publisher=event_publisher,
                session_id=effective_session_id,
                step=agent.step_count,
                phase="正在等待模型决策",
            )

            if response is None:
                agent._consecutive_failures += 1
                if agent.should_terminate():
                    break
                await asyncio.sleep(0)
                continue

            agent._consecutive_failures = 0

            tokens_used = response.get("tokens", 0)

            if response.get("tool_calls"):
                assistant_msg = response.get("assistant_message", {})
                if assistant_msg:
                    conversation_history.append(assistant_msg)

                tool_results = await _execute_tool_calls(
                    response["tool_calls"],
                    tool_registry,
                    tracker,
                    agent,
                    session,
                    ws_manager,
                    task_id,
                    event_publisher,
                    effective_session_id,
                    emitted_evidence_ids,
                )
                conversation_history.extend(tool_results)
                agent._consecutive_empty_steps = 0
                content_text = response.get("content")
                if isinstance(content_text, str) and content_text.strip():
                    try:
                        parsed = _parse_json_response(content_text)
                        if isinstance(parsed, dict) and (
                            "dimension_status" in parsed or "key_findings" in parsed
                        ):
                            _apply_step_assessment(parsed)
                    except (json.JSONDecodeError, ValueError):
                        logger.debug("工具调用响应附带非 JSON 评估，已忽略")
                await _finish_step_round(tokens_used)
                if agent._cancelled or agent.step_count >= agent.max_steps:
                    break
                if agent.should_terminate():
                    break
                await asyncio.sleep(0)
                continue

            if response.get("content"):
                try:
                    parsed = _parse_json_response(response["content"])
                    if not isinstance(parsed, dict):
                        raise ValueError("step 评估不是 JSON 对象: %s" % type(parsed).__name__)
                    _apply_step_assessment(parsed)

                    if len(parsed.get("key_findings", [])) == 0:
                        agent._consecutive_empty_steps += 1
                    else:
                        agent._consecutive_empty_steps = 0
                except (json.JSONDecodeError, ValueError) as e:
                    logger.warning(
                        "Step 评估 JSON 解析失败: %s | content_preview=%s",
                        e,
                        response["content"][:200],
                    )
                    agent._consecutive_empty_steps += 1
                    conversation_history.append(
                        {
                            "role": "assistant",
                            "content": response["content"],
                        }
                    )

            await _finish_step_round(tokens_used)

            if agent.should_terminate():
                break

            await asyncio.sleep(0)

        agent.state = AgentState.GENERATING
        session.phase("report")

        report_assembled = (getattr(agent, "prompt_assembler", None) or PromptAssembler()).assemble(
            task_role="report_generation",
            agent_config={"system_prompt": (getattr(agent, "task_agent_config", None) or {}).get("system_prompt", "")},
            effective_tools=[],
            template=getattr(agent, "template_frozen", None),
            dynamic_context={
                "run_type": getattr(agent, "run_type", "FULL_ANALYSIS"),
                "project_memory": agent.project_memory_text,
                "user_memory": agent.user_memory_text,
                "historical_context": agent.historical_context,
                "project_documents": getattr(agent, "project_documents_text", ""),
                "template_sections": section_descriptions or [],
                "step_count": agent.step_count,
            },
        )
        final_system_prompt = report_assembled.system
        report_data = await _await_with_heartbeat(
            generate_report(agent, execution_client, final_system_prompt, section_descriptions),
            event_publisher=event_publisher,
            session_id=effective_session_id,
            step=agent.step_count,
            phase="正在生成分析报告",
        )

        report_elapsed = round((time.monotonic() - report_start) * 1000)
        session.report_generated(report_elapsed)

        agent.final_report_data = report_data

        # v1.3: 知识候选检测移至 Finalization KNOWLEDGE_CANDIDATE_DETECTION 阶段

        agent.state = AgentState.COMPLETED
        if execution_client is not None:
            await execution_client.finish("succeeded")
            run_status_finished = True
        session.analysis_done(agent.step_count, "completed")
        if on_complete is not None:
            await on_complete(effective_session_id)
        return report_data

    except Exception as e:
        if execution_client is not None and not run_status_finished:
            await execution_client.finish(
                "failed",
                str(e),
                error_code=getattr(e, "error_code", None),
            )
            run_status_finished = True
        session.error("analysis_failed", error=str(e))
        if on_fail is not None:
            await on_fail(effective_session_id, str(e))
        raise
    finally:
        if pipeline_owned and pipeline is not None:
            close = getattr(pipeline, "close", None)
            if callable(close):
                try:
                    await close()
                except Exception:  # noqa: BLE001
                    pass
        with contextlib.suppress(Exception):
            await execution_stack.aclose()
        session.exit()
