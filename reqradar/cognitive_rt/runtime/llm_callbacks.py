"""v1.3 生产 LLM 回调：按任务角色/模型角色通过统一执行平台调用模型。"""

from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

from reqradar.llm import roles as llm_roles
from reqradar.llm.contracts import ExecutionContext
from reqradar.llm.execution_client import RuntimeExecutionClient
from reqradar.llm.runtime import LLMRuntime

logger = logging.getLogger("reqradar.cognitive_rt.runtime.llm_callbacks")


async def invoke_task_llm(
    session_factory: Any,
    *,
    task_role: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    agent: dict[str, Any] | None = None,
    run: dict[str, Any] | None = None,
    dynamic_context: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """在独立短事务内通过 LLMRuntime 调用指定任务角色的模型。

    LLMRuntime.create_run/invoke 会在外部 HTTP 调用前提交快照，不长期持有数据库事务/连接。
    """
    run_ctx = run if isinstance(run, dict) else {}
    context_ctx = context if isinstance(context, dict) else {}
    project_id = run_ctx.get("project_id") or context_ctx.get("project_id")
    session_id = run_ctx.get("session_id") or context_ctx.get("session_id")
    async with session_factory() as db:
        resolved = await llm_roles.resolve_role_config(db, task_role)
        if resolved is None:
            raise RuntimeError(f"未配置任务 Agent: {task_role}")
        resolved_agent = dict(resolved.get("agent") or {})
        # 优先使用调用方传入的冻结 Agent 快照（profile_id/version、agent_version），避免运行中/恢复被新配置覆盖。
        frozen_agent = dict(agent or {})
        profile_id = frozen_agent.get("profile_id") or resolved.get("profile_id") or resolved_agent.get("profile_id")
        profile_version = (
            frozen_agent.get("profile_version")
            if frozen_agent.get("profile_version") is not None
            else resolved.get("profile_version")
        )
        ctx = ExecutionContext(
            run_id=str(uuid4()),
            task_type=task_role,
            project_id=str(project_id) if project_id else None,
            agent_id=frozen_agent.get("agent_id") or resolved_agent.get("agent_id"),
            agent_version=(
                frozen_agent.get("agent_version")
                if frozen_agent.get("agent_version") is not None
                else resolved_agent.get("agent_version")
            ),
            agent_key=frozen_agent.get("agent_key") or resolved_agent.get("agent_key"),
            profile_id=str(profile_id) if profile_id else None,
            profile_version=profile_version,
            session_id=str(session_id) if session_id else None,
            metadata={
                "execution_mode": "v13_runtime",
                "task_role": task_role,
                "model_role": frozen_agent.get("model_role") or resolved.get("model_role"),
            },
        )
        runtime = LLMRuntime(db)
        frozen = await runtime.create_run(ctx)
        client = RuntimeExecutionClient(runtime, frozen, ctx)
        try:
            result = await client.complete_with_tools(messages, list(tools or []))
            if result is None:
                raise RuntimeError(f"LLM 调用失败或返回为空: task_role={task_role}")
            await client.finish("succeeded")
            return dict(result)
        except Exception as exc:
            try:
                await client.finish("failed", error=str(exc)[:1000])
            except Exception:  # noqa: BLE001 - 终止记录失败不覆盖原始异常
                logger.debug("记录 LLM 调用失败状态时出错: %s", exc)
            raise


def build_task_llm_callback(session_factory: Any):
    async def _callback(**kwargs: Any) -> dict[str, Any]:
        return await invoke_task_llm(session_factory, **kwargs)

    return _callback
