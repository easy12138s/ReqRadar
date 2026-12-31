"""Runner/Output 使用的 Runtime 调用门面：保留旧客户端返回结构，记录由 Runtime 写入。"""

from __future__ import annotations

import json
import logging
from typing import Any

from reqradar.llm.contracts import (
    CapabilityDeclaration,
    ExecutionContext,
    LLMError,
    ModelRequest,
    ModelResponse,
)
from reqradar.llm.runtime import FrozenRun, LLMRuntime

logger = logging.getLogger("reqradar.llm.execution_client")


class RuntimeExecutionClient:
    """把 Runtime 调用适配为 runner 所需的 dict 结构（含 usage tokens）。"""

    def __init__(
        self,
        runtime: LLMRuntime,
        frozen: FrozenRun,
        context: ExecutionContext,
        *,
        legacy_client: Any | None = None,
    ) -> None:
        self.runtime = runtime
        self.frozen = frozen
        self.context = context
        self.legacy_client = legacy_client
        self.capabilities = CapabilityDeclaration.from_dict(
            frozen.model.get("capabilities")
        )
        self.supports_tool_calling = bool(self.capabilities.supports_tool_calling)
        self._started_monotonic = __import__("time").monotonic()

    def api_key_configured(self) -> bool:
        if self.legacy_client is not None:
            if hasattr(self.legacy_client, "_api_key"):
                return bool(self.legacy_client._api_key)
            return True
        credentials = self.frozen.provider.get("credentials") or {}
        if isinstance(credentials, dict):
            return bool(credentials.get("api_key") or credentials.get("token"))
        return bool(credentials)

    async def finish(
        self,
        status: str,
        error: str | None = None,
        *,
        error_code: str | None = None,
    ) -> None:
        import time

        duration_ms = int((time.monotonic() - self._started_monotonic) * 1000)
        await self.runtime.finish_run(
            self.frozen.run_id,
            status=status,
            failure_reason=(error[:500] if error else None) if status == "failed" else None,
            error_code=error_code if status == "failed" else None,
            duration_ms=duration_ms,
        )

    def _allowed_override_fields(self) -> set[str]:
        raw = self.frozen.resolved.effective_params.get("allowed_override_fields") or []
        return {str(item) for item in raw}

    def estimate_tokens(self, messages: list[dict[str, Any]]) -> int:
        estimator = getattr(self.legacy_client, "estimate_tokens", None)
        if callable(estimator):
            try:
                return int(estimator(messages))
            except Exception:  # noqa: BLE001
                pass
        return len(str(messages)) // 4

    # legacy direct facade uses the same finish() contract

    def _derive_context(self, *, task_type: str | None = None, step_index: int | None = None) -> ExecutionContext:
        source = self.context
        return ExecutionContext(
            run_id=source.run_id,
            task_type=str(task_type or source.task_type),
            project_id=source.project_id,
            requirement_id=source.requirement_id,
            agent_id=source.agent_id,
            agent_version=source.agent_version,
            agent_key=source.agent_key,
            profile_id=source.profile_id,
            profile_version=source.profile_version,
            session_id=source.session_id,
            step_index=step_index if step_index is not None else source.step_index,
            metadata=dict(source.metadata or {}),
            triggered_by=source.triggered_by,
        )

    @staticmethod
    def _to_legacy_dict(response: ModelResponse) -> dict[str, Any]:
        assistant_message = response.assistant_message
        if assistant_message is None:
            assistant_message = {"role": "assistant", "content": response.content}
            if response.reasoning_content is not None:
                assistant_message["reasoning_content"] = response.reasoning_content
            if response.tool_calls:
                assistant_message["tool_calls"] = [
                    {
                        "id": call.get("id"),
                        "type": "function",
                        "function": {
                            "name": call.get("name", ""),
                            "arguments": call.get("arguments", "{}"),
                        },
                    }
                    for call in response.tool_calls
                ]
        return {
            "content": response.content,
            "reasoning_content": response.reasoning_content,
            "tool_calls": list(response.tool_calls or []),
            "assistant_message": assistant_message,
            "tokens": response.usage.normalized_total(),
            "structured_output": response.structured_output,
        }

    async def complete_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        step_index: int | None = None,
        **kwargs: Any,
    ) -> dict[str, Any] | None:
        context = self._derive_context(step_index=step_index)
        request = ModelRequest(
            model_id=self.frozen.requested_model_id or str(self.frozen.model.get("model_id") or ""),
            messages=messages,
            tools=tools,
            tool_choice=kwargs.get("tool_choice", "auto"),
        )
        try:
            result = await self.runtime.invoke(
                context, request, step_index=step_index
            )
        except LLMError as exc:
            logger.warning("统一执行工具调用失败: %s", exc)
            return None
        return self._to_legacy_dict(result.response)

    async def complete_structured(
        self,
        messages: list[dict[str, Any]],
        schema: dict[str, Any],
        *,
        step_index: int | None = None,
        max_tokens: int | None = None,
        task_type: str | None = None,
    ) -> dict[str, Any] | None:
        return await self._complete_structured_internal(
            messages,
            schema,
            step_index=step_index,
            max_tokens=max_tokens,
            task_type=task_type or self.context.task_type,
        )

    async def complete_report(
        self,
        messages: list[dict[str, Any]],
        schema: dict[str, Any],
        *,
        step_index: int | None = None,
        max_tokens: int = 16384,
    ) -> dict[str, Any] | None:
        return await self._complete_structured_internal(
            messages,
            schema,
            step_index=step_index,
            max_tokens=max_tokens,
            task_type="report_generation",
        )

    async def _complete_structured_internal(
        self,
        messages: list[dict[str, Any]],
        schema: dict[str, Any],
        *,
        step_index: int | None,
        max_tokens: int | None,
        task_type: str,
    ) -> dict[str, Any] | None:
        context = self._derive_context(task_type=task_type, step_index=step_index)
        structured_kind = self.capabilities.structured_output_kind or "prompt_json"
        response_format = {"kind": structured_kind, "schema": schema}
        allowed = self._allowed_override_fields()
        overrides: dict[str, Any] = {}
        if max_tokens is not None:
            cap = int(self.capabilities.max_output_tokens or 0)
            if cap > 0:
                max_tokens = min(int(max_tokens), cap)
        if max_tokens is not None and "max_output_tokens" in allowed:
            overrides["max_output_tokens"] = int(max_tokens)
        request = ModelRequest(
            model_id=self.frozen.requested_model_id or str(self.frozen.model.get("model_id") or ""),
            messages=messages,
            response_format=response_format,
        )
        result = await self.runtime.invoke(
            context,
            request,
            request_overrides=overrides or None,
            step_index=step_index,
        )
        response = result.response
        if response.structured_output is not None:
            return response.structured_output
        if isinstance(response.content, str) and response.content.strip():
            try:
                parsed = json.loads(response.content)
                if isinstance(parsed, dict):
                    return parsed
            except (json.JSONDecodeError, ValueError):
                pass
        return None

    async def complete(self, messages: list[dict[str, Any]], **kwargs: Any) -> str | None:
        context = self._derive_context(task_type=kwargs.get("task_type") or self.context.task_type)
        request = ModelRequest(
            model_id=self.frozen.requested_model_id or str(self.frozen.model.get("model_id") or ""),
            messages=messages,
            max_output_tokens=kwargs.get("max_tokens"),
            temperature=kwargs.get("temperature"),
        )
        result = await self.runtime.invoke(context, request)
        return result.response.content

    async def close(self) -> None:
        return None
