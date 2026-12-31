"""Legacy 客户端桥接 Adapter：把旧客户端接口适配为共享 Runtime 的单次尝试 Adapter。"""

from __future__ import annotations

import json
from typing import Any

from reqradar.llm.adapters.base import AdapterConfig, BaseAdapter, register_adapter
from reqradar.llm.adapters.openai_compatible import extract_json_from_text
from reqradar.llm.contracts import (
    AdapterMeta,
    LLMError,
    LLMErrorType,
    ModelRequest,
    ModelResponse,
    Usage,
)


@register_adapter("legacy_bridge")
class LegacyClientBridgeAdapter(BaseAdapter):
    protocol = "legacy_bridge"

    def __init__(self, client: Any) -> None:
        self.client = client

    def _schema_of(self, request: ModelRequest) -> dict[str, Any] | None:
        fmt = request.response_format if isinstance(request.response_format, dict) else {}
        schema = fmt.get("schema")
        if schema:
            return schema
        nested = fmt.get("json_schema")
        if isinstance(nested, dict):
            return nested.get("schema")
        return None

    async def invoke(self, request: ModelRequest, config: AdapterConfig) -> ModelResponse:
        kwargs: dict[str, Any] = {}
        if request.max_output_tokens is not None:
            kwargs["max_tokens"] = request.max_output_tokens
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature
        try:
            if request.tools:
                if not hasattr(self.client, "complete_with_tools"):
                    raise LLMError(
                        LLMErrorType.CAPABILITY_ERROR,
                        "legacy 客户端不支持工具调用",
                        retryable=False,
                    )
                raw = await self.client.complete_with_tools(
                    request.messages,
                    request.tools,
                    tool_choice=request.tool_choice or "auto",
                    **kwargs,
                )
                raw = raw or {}
                content = raw.get("content")
                tool_calls = list(raw.get("tool_calls") or [])
                assistant_message = raw.get("assistant_message") or {
                    "role": "assistant",
                    "content": content,
                }
                tokens = int(raw.get("tokens") or 0)
                structured = None
                if isinstance(content, str) and content.strip():
                    try:
                        structured = extract_json_from_text(content)
                    except (json.JSONDecodeError, ValueError):
                        structured = None
                return ModelResponse(
                    content=content,
                    reasoning_content=assistant_message.get("reasoning_content"),
                    tool_calls=tool_calls,
                    structured_output=structured,
                    finish_reason="tool_calls" if tool_calls else "stop",
                    usage=Usage(
                        input_tokens=0,
                        output_tokens=tokens,
                        total_tokens=tokens,
                    ),
                    adapter_meta=AdapterMeta(
                        protocol=self.protocol,
                        http_status=200,
                        assistant_message=assistant_message,
                    ),
                    assistant_message=assistant_message,
                )
            schema = self._schema_of(request)
            if schema is not None and hasattr(self.client, "complete_structured"):
                structured = await self.client.complete_structured(
                    request.messages, schema, **kwargs
                )
                content = (
                    json.dumps(structured, ensure_ascii=False)
                    if structured is not None
                    else None
                )
                return ModelResponse(
                    content=content,
                    structured_output=structured,
                    finish_reason="stop" if structured is not None else None,
                    usage=Usage(),
                    adapter_meta=AdapterMeta(protocol=self.protocol, http_status=200),
                )
            if not hasattr(self.client, "complete"):
                raise LLMError(
                    LLMErrorType.CAPABILITY_ERROR, "legacy 客户端不支持文本补全", retryable=False
                )
            content = await self.client.complete(request.messages, **kwargs)
            if content is None:
                return ModelResponse(
                    content=None,
                    finish_reason=None,
                    usage=Usage(),
                    adapter_meta=AdapterMeta(protocol=self.protocol, http_status=200),
                )
            structured = None
            if self._schema_of(request) is not None or (
                isinstance(request.response_format, dict)
                and request.response_format.get("kind") == "prompt_json"
                and request.response_format.get("parse", True)
            ):
                try:
                    structured = extract_json_from_text(str(content))
                except (json.JSONDecodeError, ValueError):
                    structured = None
            return ModelResponse(
                content=str(content),
                structured_output=structured,
                finish_reason="stop",
                usage=Usage(),
                adapter_meta=AdapterMeta(protocol=self.protocol, http_status=200),
            )
        except LLMError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise LLMError(
                LLMErrorType.PROVIDER_ERROR,
                f"legacy 客户端调用失败: {exc}",
                retryable=False,
            ) from exc

    def estimate_tokens(self, messages: list[dict[str, Any]]) -> int:
        estimator = getattr(self.client, "estimate_tokens", None)
        if callable(estimator):
            try:
                return int(estimator(messages))
            except Exception:  # noqa: BLE001
                pass
        return len(str(messages)) // 4
