"""Output Service 报告客户端：通过共享 Runtime 生成独立 report_generation run。"""

from __future__ import annotations

import logging
import os
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select

from reqradar.kernel.models import Agent, AgentProfile
from reqradar.llm.contracts import (
    CapabilityDeclaration,
    ExecutionContext,
    LegacyExecutionContext,
    LLMError,
    ModelRequest,
)
from reqradar.llm.runtime import LLMRuntime

logger = logging.getLogger(__name__)


def _safe_uuid(value: Any) -> str | None:
    if value in (None, ""):
        return None
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return None


class RuntimeReportLLMClient:
    """使用共享 Runtime 的报告生成客户端（保留旧属性以兼容配置热更新响应）。"""

    def __init__(
        self,
        *,
        async_session_factory: Any | None = None,
        adapter: Any | None = None,
    ) -> None:
        self._async_session_factory = async_session_factory
        self._adapter = adapter
        self._model = os.environ.get("LLM_MODEL", "gpt-4o-mini")
        self._base_url = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        self._reasoning_effort = os.environ.get("LLM_REASONING_EFFORT", "").strip()
        try:
            self._default_max_tokens = int(os.environ.get("LLM_MAX_TOKENS", "8192"))
        except ValueError:
            self._default_max_tokens = 8192
        try:
            self._default_temperature = float(os.environ.get("LLM_TEMPERATURE", "0.7"))
        except ValueError:
            self._default_temperature = 0.7

    def apply_runtime_settings(self, stored: dict[str, str]) -> None:
        if (stored.get("llm.model") or "").strip():
            self._model = stored["llm.model"].strip()
        if (stored.get("llm.base_url") or "").strip():
            self._base_url = stored["llm.base_url"].strip().rstrip("/")
        if stored.get("llm.temperature"):
            try:
                self._default_temperature = float(stored["llm.temperature"])
            except ValueError:
                pass
        if stored.get("llm.max_tokens"):
            try:
                self._default_max_tokens = int(float(stored["llm.max_tokens"]))
            except ValueError:
                pass

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        session_id: str | None = None,
        project_id: str | None = None,
        triggered_by: str | None = None,
        **kwargs: Any,
    ) -> str | None:
        if self._async_session_factory is None:
            raise RuntimeError("Output Runtime LLM 客户端未初始化数据库会话工厂")
        import time

        started = time.monotonic()
        actor = str(triggered_by or "").strip()[:128] or None
        async with self._async_session_factory() as session:
            agent_row = (
                await session.execute(select(Agent).where(Agent.key == "default"))
            ).scalar_one_or_none()
            if agent_row is not None and (
                agent_row.deleted_at is not None or not agent_row.enabled
            ):
                raise RuntimeError("默认 Agent 已停用或已删除，无法生成报告")
            profile_row = None
            if agent_row is not None and agent_row.profile_id:
                profile_row = await session.get(AgentProfile, agent_row.profile_id)
                if profile_row is not None and (
                    profile_row.deleted_at is not None or not profile_row.enabled
                ):
                    raise RuntimeError("默认 Profile 已停用或已删除，无法生成报告")
            if agent_row is not None:
                context = ExecutionContext(
                    run_id=str(uuid4()),
                    task_type="report_generation",
                    project_id=_safe_uuid(project_id),
                    session_id=_safe_uuid(session_id),
                    agent_id=str(agent_row.id),
                    agent_version=agent_row.version,
                    agent_key=agent_row.key,
                    profile_id=str(agent_row.profile_id) if agent_row.profile_id else None,
                    profile_version=profile_row.version if profile_row is not None else None,
                    metadata={"source": "output-service"},
                    triggered_by=actor,
                )
            else:
                context = LegacyExecutionContext(
                    run_id=str(uuid4()),
                    task_type="report_generation",
                    project_id=_safe_uuid(project_id),
                    session_id=_safe_uuid(session_id),
                    metadata={"source": "output-service"},
                    triggered_by=actor,
                )
            runtime = LLMRuntime(session, adapter=self._adapter)
            frozen = await runtime.create_run(context)
            allowed = {
                str(item)
                for item in (frozen.resolved.effective_params.get("allowed_override_fields") or [])
            }
            overrides: dict[str, Any] = {}
            temperature = kwargs.get("temperature", self._default_temperature)
            max_tokens = kwargs.get("max_tokens", self._default_max_tokens)
            cap = CapabilityDeclaration.from_dict(frozen.model.get("capabilities")).max_output_tokens
            if max_tokens is not None and cap and int(max_tokens) > int(cap):
                max_tokens = int(cap)
            if temperature is not None and "temperature" in allowed:
                overrides["temperature"] = float(temperature)
            if max_tokens is not None and "max_output_tokens" in allowed:
                overrides["max_output_tokens"] = int(max_tokens)
            request = ModelRequest(
                model_id=frozen.requested_model_id
                or str(frozen.model.get("model_id") or ""),
                messages=messages,
            )
            try:
                result = await runtime.invoke(
                    context, request, request_overrides=overrides or None
                )
            except LLMError as exc:
                await runtime.finish_run(
                    frozen.run_id,
                    status="failed",
                    failure_reason=exc.message or exc.error_type,
                    error_code=exc.error_code,
                    duration_ms=int((time.monotonic() - started) * 1000),
                )
                logger.warning("output-service 报告生成模型调用失败: %s", exc)
                raise
            await runtime.finish_run(
                frozen.run_id,
                status="succeeded",
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            return result.response.content

    async def close(self) -> None:
        return None
