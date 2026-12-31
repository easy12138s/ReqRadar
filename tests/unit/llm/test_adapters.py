"""Adapter 契约测试：单次尝试、错误分类、prompt_json、工具与 reasoning_content。"""

from __future__ import annotations

import json

import httpx
import pytest

from reqradar.llm.adapters.base import AdapterConfig
from reqradar.llm.adapters.fake import FakeAdapter
from reqradar.llm.adapters.openai_compatible import OpenAICompatibleAdapter
from reqradar.llm.contracts import LLMError, ModelRequest, ModelResponse


def _config(**overrides):
    base = {
        "base_url": "https://api.example.com/v1",
        "api_key": "sk-test",
        "timeout_ms": 5000,
    }
    base.update(overrides)
    return AdapterConfig(**base)


def _ok_response(**message_extra):
    message = {"role": "assistant", "content": "hello", **message_extra}
    return {
        "id": "chatcmpl-1",
        "model": "m-real",
        "choices": [{"message": message, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


@pytest.mark.asyncio
async def test_adapter_single_attempt_maps_429_without_retry():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            429,
            json={"error": {"message": "rate limited"}},
            headers={"Retry-After": "2"},
        )

    transport = httpx.MockTransport(handler)
    adapter = OpenAICompatibleAdapter(transport=transport)
    with pytest.raises(LLMError) as exc:
        await adapter.invoke(ModelRequest(model_id="m1", messages=[{"role": "user", "content": "hi"}]), _config())
    assert len(calls) == 1
    assert exc.value.error_type == "rate_limit_error"
    assert exc.value.retryable is True
    assert exc.value.retry_after_ms == 2000
    assert exc.value.http_status == 429


@pytest.mark.asyncio
async def test_adapter_auth_and_timeout_connection_errors():
    adapter = OpenAICompatibleAdapter(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(401, json={"error": {"message": "bad key"}})
        )
    )
    with pytest.raises(LLMError) as auth:
        await adapter.invoke(ModelRequest(model_id="m1", messages=[]), _config())
    assert auth.value.error_type == "auth_error" and auth.value.retryable is False

    def timeout(request):
        raise httpx.ReadTimeout("timeout")

    adapter = OpenAICompatibleAdapter(transport=httpx.MockTransport(timeout))
    with pytest.raises(LLMError) as to:
        await adapter.invoke(ModelRequest(model_id="m1", messages=[]), _config())
    assert to.value.error_type == "timeout_error" and to.value.retryable is True

    def conn_err(request):
        raise httpx.ConnectError("refused")

    adapter = OpenAICompatibleAdapter(transport=httpx.MockTransport(conn_err))
    with pytest.raises(LLMError) as ce:
        await adapter.invoke(ModelRequest(model_id="m1", messages=[]), _config())
    assert ce.value.error_type == "connection_error" and ce.value.retryable is True


@pytest.mark.asyncio
async def test_adapter_prompt_json_tools_reasoning_and_usage():
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured.append(body)
        message = {
            "role": "assistant",
            "content": '```json\n{"dimension_status": {"risk": "sufficient"}}\n```',
            "reasoning_content": "thought-chain",
            "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}
            ],
        }
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-2",
                "model": "m-real",
                "choices": [{"message": message, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": 20,
                    "completion_tokens": 10,
                    "total_tokens": 30,
                    "prompt_tokens_details": {"cached_tokens": 7},
                    "completion_tokens_details": {"reasoning_tokens": 4},
                },
            },
            headers={"x-request-id": "req-9"},
        )

    adapter = OpenAICompatibleAdapter(transport=httpx.MockTransport(handler))
    request = ModelRequest(
        model_id="m1",
        messages=[
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": None, "reasoning_content": "prior", "tool_calls": []},
            {"role": "tool", "tool_call_id": "call_0", "content": "result"},
        ],
        tools=[{"name": "read_file", "description": "read", "parameters": {"type": "object"}}],
        tool_choice="auto",
        response_format={"kind": "prompt_json", "schema": {"type": "object"}},
        temperature=0.1,
        max_output_tokens=512,
        thinking="medium",
    )
    resp = await adapter.invoke(request, _config())
    body = captured[0]
    assert body["model"] == "m1"
    assert body["max_tokens"] == 512
    assert body["temperature"] == 0.1
    assert body["reasoning_effort"] == "medium"
    assert body["tools"][0]["function"]["name"] == "read_file"
    assert "schema" in body["messages"][0]["content"]
    assert body["messages"][2]["reasoning_content"] == "prior"
    assert resp.content is not None and resp.reasoning_content == "thought-chain"
    assert resp.tool_calls[0]["name"] == "read_file"
    assert resp.structured_output == {"dimension_status": {"risk": "sufficient"}}
    assert resp.usage.cached_input_tokens == 7
    assert resp.usage.reasoning_tokens == 4
    assert resp.adapter_meta.provider_request_id == "req-9"
    assert resp.adapter_meta.http_status == 200
    assert resp.adapter_meta.ttft_ms is None and resp.adapter_meta.ttft_source is None
    assert resp.adapter_meta.raw_model_id == "m-real"
    assert resp.assistant_message and resp.assistant_message["reasoning_content"] == "thought-chain"


@pytest.mark.asyncio
async def test_adapter_missing_usage_fields_are_none_and_ssrf_blocks_private():
    adapter = OpenAICompatibleAdapter(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=_ok_response()))
    )
    resp = await adapter.invoke(ModelRequest(model_id="m1", messages=[]), _config())
    assert resp.usage.cached_input_tokens is None
    assert resp.usage.reasoning_tokens is None

    with pytest.raises(LLMError) as blocked:
        await adapter.invoke(
            ModelRequest(model_id="m1", messages=[]),
            _config(base_url="http://127.0.0.1:9999/v1"),
        )
    assert blocked.value.error_type == "connection_error"
    assert blocked.value.error_code == "ssrf_blocked"

    class Boom(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            raise AssertionError("must not send request")

    # 私有 URL 校验失败时不会进入 transport
    adapter2 = OpenAICompatibleAdapter(transport=Boom())
    with pytest.raises(LLMError):
        await adapter2.invoke(
            ModelRequest(model_id="m1", messages=[]), _config(base_url="http://10.0.0.1/v1")
        )


@pytest.mark.asyncio
async def test_fake_adapter_scripted():
    err = LLMError("timeout_error", "boom")
    fake = FakeAdapter([err, ModelResponse(content="ok")])
    with pytest.raises(LLMError):
        await fake.invoke(ModelRequest(model_id="m", messages=[]), _config())
    resp = await fake.invoke(ModelRequest(model_id="m", messages=[]), _config())
    assert resp.content == "ok"
    assert len(fake.calls) == 2
