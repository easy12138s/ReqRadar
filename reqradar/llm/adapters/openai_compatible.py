"""OpenAI 兼容 Adapter（单次尝试，无重试）。"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import httpx

from reqradar.llm.adapters.base import AdapterConfig, BaseAdapter, register_adapter
from reqradar.llm.contracts import (
    AdapterMeta,
    LLMError,
    LLMErrorType,
    ModelRequest,
    ModelResponse,
    Usage,
    llm_error_from_http_status,
)
from reqradar.llm.ssrf import (
    ResponseTooLargeError,
    SSRFBlockedError,
    TooManyRedirectsError,
    ssrf_request,
    validate_llm_url,
)

logger = logging.getLogger("reqradar.llm.adapters.openai_compatible")


def extract_json_from_text(text: str) -> Any:
    """从模型文本中提取 JSON（兼容 markdown 围栏与前后说明文字）。"""
    cleaned = re.sub(r"◀thinking▶.*?◀/thinking▶", "", text or "", flags=re.DOTALL)
    cleaned = re.sub(
        r"◀reasoning_content▶.*?◀/reasoning_content▶", "", cleaned, flags=re.DOTALL
    ).strip()
    if not cleaned:
        raise ValueError("empty response")
    fence = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except (json.JSONDecodeError, ValueError):
        pass
    decoder = json.JSONDecoder()
    for opener in ("{", "["):
        for index, char in enumerate(cleaned):
            if char != opener:
                continue
            try:
                obj, _ = decoder.raw_decode(cleaned[index:])
                return obj
            except (json.JSONDecodeError, ValueError):
                continue
    return json.loads(cleaned)


def _normalize_tools(tools: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    if not tools:
        return None
    normalized: list[dict[str, Any]] = []
    for tool in tools:
        if "function" in tool:
            normalized.append(tool)
        else:
            normalized.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool.get("name", ""),
                        "description": tool.get("description", ""),
                        "parameters": tool.get("parameters") or {"type": "object", "properties": {}},
                    },
                }
            )
    return normalized


def _response_format_kind(response_format: dict[str, Any] | None) -> str | None:
    if not isinstance(response_format, dict):
        return None
    return str(response_format.get("kind") or response_format.get("type") or "")


def _apply_prompt_json(
    messages: list[dict[str, Any]], response_format: dict[str, Any] | None
) -> tuple[list[dict[str, Any]], bool]:
    kind = _response_format_kind(response_format)
    if kind not in ("prompt_json", "json_schema"):
        return messages, False
    schema = (response_format or {}).get("schema")
    if kind == "json_schema" and not schema:
        nested = (response_format or {}).get("json_schema") or {}
        schema = nested.get("schema") if isinstance(nested, dict) else None
    if not schema:
        return messages, True
    instruction = (
        "你必须以严格的 JSON 格式响应，符合以下 schema:\n"
        f"{json.dumps(schema, ensure_ascii=False)}\n"
        "不要包含任何其他文本，只输出 JSON。"
    )
    enhanced = [dict(message) for message in messages]
    if enhanced and enhanced[0].get("role") == "system":
        enhanced[0]["content"] = str(enhanced[0].get("content") or "") + "\n\n" + instruction
    else:
        enhanced.insert(0, {"role": "system", "content": instruction})
    return enhanced, True


def _extract_usage(data: dict[str, Any]) -> Usage:
    usage = data.get("usage") or {}
    prompt_details = usage.get("prompt_tokens_details") or {}
    completion_details = usage.get("completion_tokens_details") or {}
    cached = (
        usage.get("cached_input_tokens")
        if usage.get("cached_input_tokens") is not None
        else usage.get("prompt_cache_hit_tokens")
    )
    if cached is None:
        cached = prompt_details.get("cached_tokens")
    reasoning = usage.get("reasoning_tokens")
    if reasoning is None:
        reasoning = completion_details.get("reasoning_tokens")
    total = usage.get("total_tokens")
    input_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    output_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    if total is None:
        total = input_tokens + output_tokens
    return Usage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=int(cached) if cached is not None else None,
        reasoning_tokens=int(reasoning) if reasoning is not None else None,
        total_tokens=int(total) if total is not None else None,
    )


def _retry_after_ms(headers: Any) -> int | None:
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0, int(float(str(raw).strip()) * 1000))
    except (TypeError, ValueError):
        return None


@register_adapter("openai_compatible")
class OpenAICompatibleAdapter(BaseAdapter):
    protocol = "openai_compatible"

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._injected_transport = transport

    async def invoke(self, request: ModelRequest, config: AdapterConfig) -> ModelResponse:
        allowed = config.allowed_private_hosts
        try:
            validate_llm_url(
                config.base_url,
                label="LLM Base URL",
                allowed_private_hosts=allowed,
                resolve_dns=False,
            )
        except SSRFBlockedError as exc:
            raise LLMError(
                LLMErrorType.CONNECTION_ERROR, str(exc), retryable=False, error_code="ssrf_blocked"
            ) from exc
        messages, is_prompt_json = _apply_prompt_json(request.messages, request.response_format)
        payload: dict[str, Any] = {
            "model": request.model_id,
            "messages": messages,
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.top_p is not None:
            payload["top_p"] = request.top_p
        if request.max_output_tokens is not None:
            payload["max_tokens"] = int(request.max_output_tokens)
        tools = _normalize_tools(request.tools)
        if tools:
            payload["tools"] = tools
            if request.tool_choice is not None:
                payload["tool_choice"] = request.tool_choice
        if request.stop:
            payload["stop"] = request.stop
        if request.thinking:
            if isinstance(request.thinking, str):
                payload["reasoning_effort"] = request.thinking
            elif isinstance(request.thinking, dict):
                effort = request.thinking.get("effort") or request.thinking.get("level")
                if effort:
                    payload["reasoning_effort"] = effort
        kind = _response_format_kind(request.response_format)
        if kind == "native_json_schema":
            rf = dict(request.response_format or {})
            payload["response_format"] = rf.get("raw") or {
                "type": "json_schema",
                "json_schema": rf.get("json_schema") or {"name": "output", "schema": rf.get("schema")},
            }

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if config.api_key:
            headers["Authorization"] = f"Bearer {config.api_key}"
        headers.update(config.headers or {})
        url = f"{config.base_url.rstrip('/')}/chat/completions"
        started = time.perf_counter()
        timeout_s = max(0.001, float(config.timeout_ms) / 1000.0)
        try:
            if self._injected_transport is not None:
                async with httpx.AsyncClient(
                    transport=self._injected_transport,
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(timeout_s),
                ) as client:
                    resp = await client.post(url, json=payload, headers=headers)
                    response = _resp_to_ssrf(resp)
            else:
                response = await ssrf_request(
                    "POST",
                    url,
                    headers=headers,
                    json_body=payload,
                    timeout_s=timeout_s,
                    max_response_bytes=config.max_response_bytes,
                    allowed_private_hosts=allowed,
                    proxy=config.proxy,
                    label="LLM Base URL",
                )
        except httpx.TimeoutException as exc:
            raise LLMError(
                LLMErrorType.TIMEOUT_ERROR, f"LLM 请求超时: {exc}", retryable=True
            ) from exc
        except ResponseTooLargeError as exc:
            raise LLMError(
                LLMErrorType.PROVIDER_ERROR,
                str(exc),
                retryable=False,
                error_code="response_too_large",
            ) from exc
        except (TooManyRedirectsError, SSRFBlockedError) as exc:
            raise LLMError(
                LLMErrorType.CONNECTION_ERROR, str(exc), retryable=False, error_code="ssrf_blocked"
            ) from exc
        except (httpx.ConnectError, httpx.NetworkError, httpx.ProxyError) as exc:
            raise LLMError(
                LLMErrorType.CONNECTION_ERROR, f"无法连接到目标服务: {exc}", retryable=True
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMError(
                LLMErrorType.CONNECTION_ERROR, f"LLM 连接失败: {exc}", retryable=True
            ) from exc
        except LLMError:
            raise
        latency_ms = int((time.perf_counter() - started) * 1000)
        status = response.status_code
        provider_request_id = response.headers.get("x-request-id")
        if status >= 400:
            err_message = _extract_error_message(response.content)
            if response.headers.get("x-request-id"):
                provider_request_id = response.headers.get("x-request-id")
            error = llm_error_from_http_status(
                status,
                err_message,
                retry_after_ms=_retry_after_ms(response.headers),
                provider_request_id=provider_request_id,
            )
            raise error
        try:
            data = json.loads(response.content.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise LLMError(
                LLMErrorType.PROVIDER_ERROR, "供应商响应不是合法 JSON", retryable=False
            ) from exc

        choices = data.get("choices") or []
        message = (choices[0].get("message") or {}) if choices else {}
        finish_reason = choices[0].get("finish_reason") if choices else None
        if finish_reason == "content_filter":
            raise LLMError(
                LLMErrorType.CONTENT_FILTER_ERROR,
                "供应商内容过滤拦截",
                http_status=status,
                provider_request_id=provider_request_id,
            )
        content = message.get("content")
        reasoning_content = message.get("reasoning_content")
        raw_tool_calls = message.get("tool_calls") or []
        tool_calls: list[dict[str, Any]] = []
        for index, tool_call in enumerate(raw_tool_calls):
            function = tool_call.get("function") or {}
            tool_calls.append(
                {
                    "id": tool_call.get("id") or f"call_{index}",
                    "name": function.get("name", ""),
                    "arguments": function.get("arguments", "{}"),
                }
            )
        assistant_message: dict[str, Any] = {"role": "assistant", "content": content}
        if reasoning_content is not None:
            assistant_message["reasoning_content"] = reasoning_content
        if raw_tool_calls:
            assistant_message["tool_calls"] = raw_tool_calls
        structured = None
        if is_prompt_json and isinstance(content, str):
            try:
                structured = extract_json_from_text(content)
            except (json.JSONDecodeError, ValueError):
                structured = None
        ttft_ms = _provider_ttft_ms(data, response.headers)
        usage = _extract_usage(data)
        cache = {
            "kind": "provider_prompt_cache" if usage.cached_input_tokens is not None else "none",
            "cached_input_tokens": usage.cached_input_tokens,
        }
        return ModelResponse(
            content=content,
            reasoning_content=reasoning_content,
            tool_calls=tool_calls,
            structured_output=structured,
            finish_reason=finish_reason,
            usage=usage,
            adapter_meta=AdapterMeta(
                protocol=self.protocol,
                http_status=status,
                provider_request_id=provider_request_id
                or (str(data.get("id")) if data.get("id") else None),
                latency_ms=latency_ms,
                ttft_ms=ttft_ms[0],
                ttft_source=ttft_ms[1],
                cache=cache,
                raw_model_id=str(data.get("model")) if data.get("model") else None,
                assistant_message=assistant_message,
            ),
            assistant_message=assistant_message,
        )


def _resp_to_ssrf(resp: httpx.Response):
    from reqradar.llm.ssrf import SSRFResponse

    return SSRFResponse(
        status_code=resp.status_code,
        headers=dict(resp.headers),
        content=resp.content,
        url=str(resp.url),
    )


def _extract_error_message(content: bytes) -> str:
    text = content.decode("utf-8", errors="replace")
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            error = data.get("error")
            if isinstance(error, dict):
                return str(error.get("message") or text)[:500]
            if error:
                return str(error)[:500]
            return str(data.get("message") or text)[:500]
    except (json.JSONDecodeError, ValueError):
        pass
    return text[:500]


def _provider_ttft_ms(data: dict[str, Any], headers: Any) -> tuple[int | None, str | None]:
    for header_name in ("x-ttft-ms", "X-TTFT-MS", "ttft-ms"):
        raw = headers.get(header_name)
        if raw is not None:
            try:
                return int(float(str(raw))), "provider_reported"
            except (TypeError, ValueError):
                pass
    raw = data.get("ttft_ms")
    if raw is not None:
        try:
            return int(float(raw)), "provider_reported"
        except (TypeError, ValueError):
            pass
    return None, None
