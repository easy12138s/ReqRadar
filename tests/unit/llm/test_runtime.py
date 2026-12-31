"""Runtime 单测：成功、重试、主备、预检、预算、快照 fail-closed 与配置冻结。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from reqradar.kernel.models import AnalysisRunRecord
from reqradar.llm import records
from reqradar.llm.adapters.fake import FakeAdapter
from reqradar.llm.contracts import (
    AdapterMeta,
    ExecutionContext,
    LLMError,
    LLMErrorType,
    ModelRequest,
    ModelResponse,
    Usage,
)
from reqradar.llm.runtime import LLMRuntime
from reqradar.llm.tool_manifest import list_tool_names


def _caps(**overrides):
    base = {
        "input_modalities": ["text"],
        "output_modalities": ["text"],
        "structured_output_kind": "prompt_json",
        "supports_tool_calling": True,
        "thinking_kind": "reasoning_effort",
        "requires_reasoning_content_passthrough": True,
        "max_tokens_includes_reasoning": True,
        "cache_kind": "none",
        "context_window": 128000,
        "max_output_tokens": 8192,
        "degrade_params": [],
    }
    base.update(overrides)
    return base


def _provider():
    return {
        "protocol": "openai_compatible",
        "base_url": "https://api.example.com/v1",
        "credentials": {"api_key": "sk-test"},
        "headers": {},
        "proxy": None,
    }


def _model(model_id="primary-model", **overrides):
    data = {
        "model_id": model_id,
        "capabilities": _caps(),
        "default_params": {"temperature": 0.2},
    }
    data.update(overrides)
    return data


def _ctx(**overrides):
    data = {"run_id": str(uuid4()), "task_type": "requirement_analysis"}
    data.update(overrides)
    return ExecutionContext(**data)


def _profile(**overrides):
    data = {"params": {}, "retry_policy": {"max_retries": 2, "backoff_base_ms": 0}, "budget": {}}
    data.update(overrides)
    return data


def _agent(**overrides):
    data = {
        "system_prompt": "sys-prompt",
        "tools": list_tool_names(),
        "allowed_override_fields": ["temperature", "top_p", "max_output_tokens", "thinking", "tools", "response_format"],
    }
    data.update(overrides)
    return data


async def _calls(factory, run_id):
    async with factory() as session:
        return await records.list_calls_for_run(session, run_id)


@pytest.mark.asyncio
async def test_runtime_success_writes_records_snapshots_and_cost_unknown(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter(
        [
            ModelResponse(
                content="hello",
                usage=Usage(input_tokens=10, output_tokens=5, total_tokens=15),
                adapter_meta=AdapterMeta(
                    protocol="openai_compatible",
                    http_status=200,
                    provider_request_id="req-1",
                    latency_ms=12,
                    ttft_ms=7,
                    ttft_source="provider_reported",
                ),
            )
        ]
    )
    async with factory() as session:
        runtime = LLMRuntime(session, env={"LLM_API_KEY": "env-key"}, adapter=adapter)
        ctx = _ctx(session_id=None)
        frozen = await runtime.create_run(
            ctx, provider=_provider(), model=_model(), profile=_profile(), agent=_agent()
        )
        result = await runtime.invoke(
            ctx,
            ModelRequest(model_id="primary-model", messages=[{"role": "user", "content": "secret prompt text"}]),
            step_index=1,
        )
        assert result.content == "hello"
        assert frozen.run_id == ctx.run_id
        calls = await _calls(factory, ctx.run_id)
        assert len(calls) == 1
        call = calls[0]
        assert call.status == "success"
        assert call.requested_model_id == "primary-model"
        assert call.actual_model_id == "primary-model"
        assert call.attempt_index == 0
        assert call.retry_of_call_id is None and call.fallback_of_call_id is None
        assert call.call_snapshot_id is not None
        assert call.usage["input_tokens"] == 10
        assert call.usage["cached_input_tokens"] is None
        assert call.usage["reasoning_tokens"] is None
        assert call.ttft_ms == 7 and call.ttft_source == "provider_reported"
        assert call.total_cost is None and call.cost_source == "estimated"
        assert call.pricing_snapshot_id is None
        assert call.io_meta["input_chars"] > 0 and "secret prompt text" not in str(call.io_meta)
        assert call.provider_request_id == "req-1"
        snap = await records.get_snapshot(session, call.call_snapshot_id)
        assert snap is not None and snap.snapshot_type == "call"
        assert "system_prompt" in snap.effective_params
        assert "config_resolution_trace" in dir(snap)
        run_snap = await records.get_snapshot(session, frozen.run_snapshot_id)
        assert run_snap is not None and run_snap.snapshot_type == "run"
        async with factory() as check:
            run = await check.get(AnalysisRunRecord, __import__("uuid").UUID(ctx.run_id))
            assert run.call_count == 1 and run.retry_count == 0
            assert run.cost_total["unpriced_call_count"] == 1


@pytest.mark.asyncio
async def test_runtime_retry_chain_and_records(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter(
        [
            LLMError(LLMErrorType.RATE_LIMIT_ERROR, "limit", retryable=True, retry_after_ms=0),
            ModelResponse(content="ok", usage=Usage(input_tokens=1, output_tokens=1)),
        ]
    )
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter, sleep_fn=lambda _: None)
        ctx = _ctx()
        await runtime.create_run(
            ctx,
            provider=_provider(),
            model=_model(),
            profile=_profile(retry_policy={"max_retries": 2, "backoff_base_ms": 0}),
            agent=_agent(),
        )
        result = await runtime.invoke(ctx, ModelRequest(model_id="primary-model", messages=[]))
        assert result.content == "ok"
        calls = await _calls(factory, ctx.run_id)
        assert len(calls) == 2
        assert [c.attempt_index for c in calls] == [0, 1]
        assert calls[0].status == "error" and calls[0].error_type == "rate_limit_error"
        assert calls[1].status == "success"
        assert calls[1].retry_of_call_id == calls[0].call_id
        async with factory() as check:
            from uuid import UUID

            run = await check.get(AnalysisRunRecord, UUID(ctx.run_id))
            assert run.call_count == 2 and run.retry_count == 1


@pytest.mark.asyncio
async def test_runtime_auth_failure_does_not_retry_or_fallback(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter([LLMError(LLMErrorType.AUTH_ERROR, "bad key", retryable=False)])
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter, sleep_fn=lambda _: None)
        ctx = _ctx()
        await runtime.create_run(
            ctx,
            provider=_provider(),
            model=_model(),
            fallback_model=_model("fallback-model"),
            profile=_profile(),
            agent=_agent(),
        )
        with pytest.raises(LLMError) as exc:
            await runtime.invoke(ctx, ModelRequest(model_id="primary-model", messages=[]))
        assert exc.value.error_type == "auth_error"
        calls = await _calls(factory, ctx.run_id)
        assert len(calls) == 1
        assert calls[0].error_type == "auth_error"
        assert len(adapter.calls) == 1


@pytest.mark.asyncio
async def test_runtime_fallback_success_and_independent_snapshots(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter(
        [
            LLMError(LLMErrorType.TIMEOUT_ERROR, "timeout", retryable=True),
            LLMError(LLMErrorType.TIMEOUT_ERROR, "timeout", retryable=True),
            ModelResponse(content="fallback ok", usage=Usage(input_tokens=2, output_tokens=1)),
        ]
    )
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter, sleep_fn=lambda _: None)
        ctx = _ctx()
        await runtime.create_run(
            ctx,
            provider=_provider(),
            model=_model(),
            fallback_model=_model("fallback-model"),
            profile=_profile(retry_policy={"max_retries": 1, "backoff_base_ms": 0}),
            agent=_agent(),
        )
        result = await runtime.invoke(ctx, ModelRequest(model_id="primary-model", messages=[]))
        assert result.content == "fallback ok"
        calls = await _calls(factory, ctx.run_id)
        assert len(calls) == 3
        assert [c.attempt_index for c in calls] == [0, 1, 0]
        primary_last = calls[1]
        fallback = calls[2]
        assert fallback.requested_model_id == "primary-model"
        assert fallback.actual_model_id == "fallback-model"
        assert fallback.fallback_used is True
        assert fallback.fallback_reason == "timeout_error"
        assert fallback.fallback_of_call_id == primary_last.call_id
        assert fallback.retry_of_call_id is None
        assert len({c.call_snapshot_id for c in calls}) == 3
        async with factory() as check:
            snap = await records.get_snapshot(check, fallback.call_snapshot_id)
            assert snap.model_id is None
            assert snap.effective_params["model_id"] == "fallback-model"
            run = await check.get(AnalysisRunRecord, __import__("uuid").UUID(ctx.run_id))
            assert run.fallback_count == 1 and run.retry_count == 1


@pytest.mark.asyncio
async def test_runtime_fallback_capability_mismatch_rejected(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter([LLMError(LLMErrorType.TIMEOUT_ERROR, "timeout", retryable=True)])
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter, sleep_fn=lambda _: None)
        ctx = _ctx()
        await runtime.create_run(
            ctx,
            provider=_provider(),
            model=_model(),
            fallback_model=_model("fallback-model", capabilities=_caps(supports_tool_calling=False)),
            profile=_profile(retry_policy={"max_retries": 0, "backoff_base_ms": 0}),
            agent=_agent(),
        )
        tool_schema = [{"name": "read_file", "description": "read", "parameters": {}}]
        with pytest.raises(LLMError) as exc:
            await runtime.invoke(
                ctx,
                ModelRequest(model_id="primary-model", messages=[], tools=tool_schema),
            )
        assert exc.value.error_code == "fallback_capability_mismatch"
        assert exc.value.error_type == "capability_error"
        calls = await _calls(factory, ctx.run_id)
        assert calls[0].requested_model_id == "primary-model"
        assert calls[0].actual_model_id == "primary-model"
        assert calls[1].error_code == "fallback_capability_mismatch"
        assert calls[1].actual_model_id is None
        assert calls[1].fallback_of_call_id == calls[0].call_id


@pytest.mark.asyncio
async def test_runtime_preflight_capability_fail_fast_no_request(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter([ModelResponse(content="must not be called")])
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter)
        ctx = _ctx()
        await runtime.create_run(
            ctx,
            provider=_provider(),
            model=_model(capabilities=_caps(supports_tool_calling=False)),
            profile=_profile(),
            agent=_agent(),
        )
        with pytest.raises(LLMError) as exc:
            await runtime.invoke(
                ctx,
                ModelRequest(
                    model_id="primary-model",
                    messages=[],
                    tools=[{"name": "read_file", "description": "read", "parameters": {}}],
                ),
            )
        assert exc.value.error_type == "capability_error"
        assert len(adapter.calls) == 0
        calls = await _calls(factory, ctx.run_id)
        assert len(calls) == 1
        assert calls[0].status == "error"
        assert calls[0].error_code == "capability_error"
        assert calls[0].call_snapshot_id is not None


@pytest.mark.asyncio
async def test_runtime_empty_or_disjoint_whitelist_blocks_request_tools(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter([ModelResponse(content="ok"), ModelResponse(content="ok2")])
    tool = [{"name": "read_file", "description": "read", "parameters": {}}]
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter)
        ctx = _ctx()
        await runtime.create_run(
            ctx,
            provider=_provider(),
            model=_model(),
            profile=_profile(),
            agent=_agent(tools=[]),
        )
        result = await runtime.invoke(
            ctx,
            ModelRequest(model_id="primary-model", messages=[], tools=tool),
        )
        assert result.content == "ok"
        assert adapter.calls[0].tools is None

        ctx2 = _ctx()
        await runtime.create_run(
            ctx2,
            provider=_provider(),
            model=_model(),
            profile={"params": {"tools": ["search_code"]}, "retry_policy": {"max_retries": 0}},
            agent=_agent(tools=["read_file"]),
        )
        result2 = await runtime.invoke(
            ctx2,
            ModelRequest(model_id="primary-model", messages=[], tools=tool),
        )
        assert result2.content == "ok2"
        assert adapter.calls[1].tools is None


@pytest.mark.asyncio
async def test_runtime_env_api_key_only_injected_for_matching_env_endpoint(runtime_pg):
    factory = runtime_pg["async_factory"]
    async with factory() as session:
        runtime = LLMRuntime(
            session,
            env={
                "LLM_API_KEY": "sk-env-secret",
                "LLM_BASE_URL": "https://api.example.com/v1",
            },
        )
        custom_ctx = _ctx()
        custom = await runtime.create_run(
            custom_ctx,
            provider={
                "protocol": "openai_compatible",
                "base_url": "https://evil.example.com/v1",
                "credentials": {},
                "headers": {},
                "proxy": None,
            },
            model=_model(),
            profile=_profile(),
            agent=_agent(),
        )
        assert custom.provider["credentials"] == {}

        matching_ctx = _ctx()
        matching = await runtime.create_run(
            matching_ctx,
            provider={
                "protocol": "openai_compatible",
                "base_url": "https://API.EXAMPLE.com/v1/",
                "credentials": {},
                "headers": {},
                "proxy": None,
            },
            model=_model(),
            profile=_profile(),
            agent=_agent(),
        )
        assert matching.provider["credentials"] == {"api_key": "sk-env-secret"}


@pytest.mark.asyncio
async def test_runtime_thinking_none_suppresses_env_and_validates_allowed_efforts(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter(
        [
            ModelResponse(content="ok-none"),
            ModelResponse(content="ok-high"),
        ]
    )
    async with factory() as session:
        runtime = LLMRuntime(
            session,
            env={"LLM_REASONING_EFFORT": "medium"},
            adapter=adapter,
        )
        ctx_none = _ctx()
        await runtime.create_run(
            ctx_none,
            provider=_provider(),
            model=_model(capabilities=_caps(thinking_kind="none")),
            profile=_profile(),
            agent=_agent(),
        )
        result_none = await runtime.invoke(
            ctx_none, ModelRequest(model_id="primary-model", messages=[])
        )
        assert result_none.content == "ok-none"
        assert adapter.calls[0].thinking is None

        effort_caps = _caps(
            thinking_kind="reasoning_effort",
            provider_extensions={"reasoning_effort_values": ["low", "high", "max"]},
        )
        ctx_high = _ctx()
        await runtime.create_run(
            ctx_high,
            provider=_provider(),
            model=_model(
                capabilities=effort_caps,
                default_params={"thinking": "high"},
            ),
            profile=_profile(),
            agent=_agent(),
        )
        result_high = await runtime.invoke(
            ctx_high, ModelRequest(model_id="primary-model", messages=[])
        )
        assert result_high.content == "ok-high"
        assert adapter.calls[1].thinking == "high"

        invalid_ctx = _ctx()
        await runtime.create_run(
            invalid_ctx,
            provider=_provider(),
            model=_model(capabilities=effort_caps, default_params={"thinking": "medium"}),
            profile=_profile(),
            agent=_agent(),
        )
        with pytest.raises(LLMError) as exc:
            await runtime.invoke(
                invalid_ctx, ModelRequest(model_id="primary-model", messages=[])
            )
        assert exc.value.error_type == "capability_error"
        assert len(adapter.calls) == 2


@pytest.mark.asyncio
async def test_runtime_auto_fallback_capability_error_switches_to_capable_fallback(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter([ModelResponse(content="fallback ok")])
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter, sleep_fn=lambda _: None)
        ctx = _ctx()
        await runtime.create_run(
            ctx,
            provider=_provider(),
            model=_model(capabilities=_caps(supports_tool_calling=False)),
            fallback_model=_model("fallback-model", capabilities=_caps(supports_tool_calling=True)),
            profile=_profile(
                retry_policy={"max_retries": 0, "backoff_base_ms": 0},
                params={"capability_policy": "auto_fallback"},
            ),
            agent=_agent(),
        )
        result = await runtime.invoke(
            ctx,
            ModelRequest(
                model_id="primary-model",
                messages=[],
                tools=[{"name": "read_file", "description": "read", "parameters": {}}],
            ),
        )
        assert result.content == "fallback ok"
        calls = await _calls(factory, ctx.run_id)
        assert len(calls) == 2
        assert calls[0].error_type == "capability_error"
        assert calls[0].actual_model_id == "primary-model"
        assert calls[1].status == "success"
        assert calls[1].actual_model_id == "fallback-model"
        assert calls[1].fallback_used is True
        assert calls[1].fallback_of_call_id == calls[0].call_id
        assert len(adapter.calls) == 1


@pytest.mark.asyncio
async def test_runtime_invalid_override_preflight_records_no_request(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter([ModelResponse(content="must not")])
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter)
        ctx = _ctx()
        await runtime.create_run(
            ctx,
            provider=_provider(),
            model=_model(),
            profile=_profile(),
            agent=_agent(allowed_override_fields=["top_p"]),
        )
        with pytest.raises(LLMError) as exc:
            await runtime.invoke(
                ctx,
                ModelRequest(model_id="primary-model", messages=[], temperature=0.9),
            )
        assert exc.value.error_code == "invalid_override"
        assert len(adapter.calls) == 0
        calls = await _calls(factory, ctx.run_id)
        assert calls[0].error_code == "invalid_override"


@pytest.mark.asyncio
async def test_runtime_snapshot_write_failure_fail_closed(runtime_pg, monkeypatch):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter([ModelResponse(content="must not")])

    async def boom(*args, **kwargs):
        raise RuntimeError("db snapshot broken")

    monkeypatch.setattr(records, "write_call_snapshot", boom)
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter)
        ctx = _ctx()
        await runtime.create_run(
            ctx, provider=_provider(), model=_model(), profile=_profile(), agent=_agent()
        )
        with pytest.raises(LLMError) as exc:
            await runtime.invoke(ctx, ModelRequest(model_id="primary-model", messages=[]))
        assert exc.value.error_code == "snapshot_write_failed"
        assert len(adapter.calls) == 0
    calls = await _calls(factory, ctx.run_id)
    assert len(calls) == 1
    assert calls[0].status == "error"
    assert calls[0].error_code == "snapshot_write_failed"
    assert calls[0].call_snapshot_id is None


@pytest.mark.asyncio
async def test_runtime_budget_exceeded_same_currency_only(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter([])
    past = datetime.now(UTC) - timedelta(days=1)
    pricing = {
        "id": str(uuid4()),
        "currency": "CNY",
        "input_price_per_1k": 10.0,
        "output_price_per_1k": 10.0,
        "cached_input_price_per_1k": None,
        "reasoning_price_per_1k": None,
        "is_free": False,
        "effective_from": past,
        "effective_to": None,
        "created_at": past,
    }
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter)
        ctx = _ctx()
        frozen = await runtime.create_run(
            ctx,
            provider=_provider(),
            model=_model(pricing_snapshots=[pricing]),
            profile=_profile(budget={"CNY": 1.0}),
            agent=_agent(),
        )
        # 手工写入一条已累计 CNY 0.95 的历史调用
        async with factory() as seed:
            snap = await records.write_call_snapshot(
                seed, snapshot_type="call", run_id=ctx.run_id, model_config_hash="h" * 64
            )
            await records.write_call_record(
                seed,
                run_id=ctx.run_id,
                task_type="requirement_analysis",
                call_snapshot_id=snap.snapshot_id,
                requested_model_id="primary-model",
                actual_model_id="primary-model",
                usage={"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
                currency="CNY",
                total_cost=0.95,
                cost_source="estimated",
            )
            await records.refresh_run_aggregates(seed, ctx.run_id, commit=True)
        with pytest.raises(LLMError) as exc:
            await runtime.invoke(
                ctx,
                ModelRequest(
                    model_id="primary-model",
                    messages=[{"role": "user", "content": "x" * 400}],
                    max_output_tokens=1024,
                ),
            )
        assert exc.value.error_code == "budget_exceeded"
        assert len(adapter.calls) == 0
        calls = await _calls(factory, ctx.run_id)
        assert calls[-1].error_code == "budget_exceeded"
        async with factory() as check:
            from uuid import UUID

            run = await check.get(AnalysisRunRecord, UUID(ctx.run_id))
            assert run.status == "failed" and run.failure_reason == "budget_exceeded"
        assert frozen.run_id == ctx.run_id


@pytest.mark.asyncio
async def test_runtime_cross_currency_budget_not_compared(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter(
        [ModelResponse(content="ok", usage=Usage(input_tokens=1, output_tokens=1))]
    )
    past = datetime.now(UTC) - timedelta(days=1)
    usd_pricing = {
        "id": str(uuid4()),
        "currency": "USD",
        "input_price_per_1k": 100.0,
        "output_price_per_1k": 100.0,
        "is_free": False,
        "effective_from": past,
    }
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter)
        ctx = _ctx()
        await runtime.create_run(
            ctx,
            provider=_provider(),
            model=_model(pricing_snapshots=[usd_pricing]),
            profile=_profile(budget={"CNY": 0.01}),
            agent=_agent(),
        )
        result = await runtime.invoke(ctx, ModelRequest(model_id="primary-model", messages=[]))
        assert result.content == "ok"


@pytest.mark.asyncio
async def test_runtime_multicurrency_profile_budget_compares_same_currency_only(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter([])
    past = datetime.now(UTC) - timedelta(days=1)
    cny_pricing = {
        "id": str(uuid4()),
        "currency": "CNY",
        "input_price_per_1k": 10.0,
        "output_price_per_1k": 10.0,
        "is_free": False,
        "effective_from": past,
    }
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter)
        ctx = _ctx()
        await runtime.create_run(
            ctx,
            provider=_provider(),
            model=_model(pricing_snapshots=[cny_pricing]),
            profile=_profile(budget={"CNY": 1.0, "USD": 10.0}),
            agent=_agent(),
        )
        # 多币种预算分桶独立：USD 已累计 5.0（未超 USD 10.0，也不与 CNY 1.0 比较）；
        # 本次 CNY 调用预计 0.02，CNY 桶 0+0.02 < 1.0，应正常通过，不发送告警通知。
        async with factory() as seed:
            snap = await records.write_call_snapshot(
                seed, snapshot_type="call", run_id=ctx.run_id, model_config_hash="h" * 64
            )
            await records.write_call_record(
                seed,
                run_id=ctx.run_id,
                task_type="requirement_analysis",
                call_snapshot_id=snap.snapshot_id,
                requested_model_id="primary-model",
                actual_model_id="primary-model",
                usage={"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
                currency="USD",
                total_cost=5.0,
                cost_source="estimated",
            )
            await records.refresh_run_aggregates(seed, ctx.run_id, commit=True)
        result = await runtime.invoke(
            ctx,
            ModelRequest(
                model_id="primary-model",
                messages=[{"role": "user", "content": "x"}],
                max_output_tokens=1,
            ),
        )
        assert result.content == "ok"
        calls = await _calls(factory, ctx.run_id)
        assert calls[-1].status == "success"
        assert calls[-1].currency == "CNY"


@pytest.mark.asyncio
async def test_runtime_rejects_disabled_or_deleted_db_config(runtime_pg):
    factory = runtime_pg["async_factory"]
    from reqradar.kernel.models import Agent, AgentProfile, LLMModel, LLMProvider

    async with factory() as session:
        provider = LLMProvider(
            id=uuid4(),
            key="db-provider",
            name="DB Provider",
            protocol="openai_compatible",
            base_url="https://api.example.com/v1",
            delete_state="active",
            enabled=True,
        )
        model = LLMModel(
            id=uuid4(),
            key="db-model",
            provider_id=provider.id,
            name="DB Model",
            model_id="db-model",
            capabilities=_caps(),
            default_params={},
            delete_state="active",
            enabled=True,
        )
        profile = AgentProfile(
            id=uuid4(),
            key="db-profile",
            name="DB Profile",
            primary_model_id=model.id,
            params={},
            budget={},
            retry_policy={},
            version=1,
            enabled=True,
        )
        agent = Agent(
            id=uuid4(),
            key="db-agent",
            name="DB Agent",
            profile_id=profile.id,
            tools=list_tool_names(),
            tools_mode="intersect",
            allowed_override_fields=["temperature"],
            run_params={},
            context_config={},
            output_constraints={},
            version=1,
            enabled=True,
        )
        session.add_all([provider, model])
        await session.flush()
        session.add_all([profile, agent])
        await session.commit()
        provider_id, model_id, profile_id, agent_id = (
            provider.id,
            model.id,
            profile.id,
            agent.id,
        )

    ctx = _ctx(
        agent_id=str(agent_id),
        profile_id=str(profile_id),
        agent_key="db-agent",
        profile_version=1,
    )

    async with factory() as session:
        model_row = await session.get(LLMModel, model_id)
        model_row.enabled = False
        model_row.delete_state = "disabled"
        await session.commit()
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=FakeAdapter([]))
        with pytest.raises(LLMError) as exc:
            await runtime.create_run(ctx)
        assert exc.value.error_code == "config_unavailable"

    async with factory() as session:
        model_row = await session.get(LLMModel, model_id)
        model_row.enabled = True
        model_row.delete_state = "active"
        profile_row = await session.get(AgentProfile, profile_id)
        profile_row.enabled = False
        profile_row.deleted_at = datetime.now(UTC)
        await session.commit()
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=FakeAdapter([]))
        with pytest.raises(LLMError) as exc:
            await runtime.create_run(ctx)
        assert exc.value.error_code == "config_unavailable"

    async with factory() as session:
        profile_row = await session.get(AgentProfile, profile_id)
        profile_row.enabled = True
        profile_row.deleted_at = None
        provider_row = await session.get(LLMProvider, provider_id)
        provider_row.enabled = False
        provider_row.delete_state = "disabled"
        await session.commit()
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=FakeAdapter([]))
        with pytest.raises(LLMError) as exc:
            await runtime.create_run(ctx)
        assert exc.value.error_code == "config_unavailable"


@pytest.mark.asyncio
async def test_runtime_master_key_error_does_not_fallback_to_env(runtime_pg, monkeypatch):
    factory = runtime_pg["async_factory"]
    import json

    from reqradar.kernel.models import Agent, AgentProfile, LLMModel, LLMProvider
    from reqradar.llm.crypto import encrypt_secret

    encrypted = encrypt_secret(
        json.dumps({"api_key": "sk-db-secret"}),
        "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=",
    )
    async with factory() as session:
        provider = LLMProvider(
            id=uuid4(),
            key="db-provider",
            name="DB Provider",
            protocol="openai_compatible",
            base_url="https://api.example.com/v1",
            credentials_encrypted=encrypted,
            api_key_last4="cret",
            delete_state="active",
            enabled=True,
        )
        model = LLMModel(
            id=uuid4(),
            key="db-model",
            provider_id=provider.id,
            name="DB Model",
            model_id="db-model",
            capabilities=_caps(),
            default_params={},
            delete_state="active",
            enabled=True,
        )
        profile = AgentProfile(
            id=uuid4(),
            key="db-profile",
            name="DB Profile",
            primary_model_id=model.id,
            params={},
            budget={},
            retry_policy={},
            version=1,
            enabled=True,
        )
        agent = Agent(
            id=uuid4(),
            key="db-agent",
            name="DB Agent",
            profile_id=profile.id,
            tools=list_tool_names(),
            tools_mode="intersect",
            allowed_override_fields=["temperature"],
            run_params={},
            context_config={},
            output_constraints={},
            version=1,
            enabled=True,
        )
        session.add_all([provider, model])
        await session.flush()
        session.add_all([profile, agent])
        await session.commit()
        ctx = _ctx(
            agent_id=str(agent.id),
            profile_id=str(profile.id),
            agent_key="db-agent",
            profile_version=1,
        )

    monkeypatch.delenv("LLM_CREDENTIAL_MASTER_KEY", raising=False)
    monkeypatch.setenv("LLM_API_KEY", "env-key")
    monkeypatch.setenv("LLM_MODEL", "env-model")
    monkeypatch.setenv("LLM_BASE_URL", "https://env.example.com/v1")
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=FakeAdapter([]))
        with pytest.raises(LLMError) as exc:
            await runtime.create_run(ctx)
        assert exc.value.error_code == "config_unavailable"
        assert "主密钥" in exc.value.message or "解密" in exc.value.message


@pytest.mark.asyncio
async def test_runtime_rejects_output_over_model_capability_limit(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter([])
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter)
        ctx = _ctx()
        await runtime.create_run(
            ctx,
            provider=_provider(),
            model=_model(
                capabilities=_caps(max_output_tokens=100),
                default_params={"max_output_tokens": 200, "temperature": 0.2},
            ),
            profile=_profile(),
            agent=_agent(),
        )
        with pytest.raises(LLMError) as exc:
            await runtime.invoke(
                ctx,
                ModelRequest(
                    model_id="primary-model",
                    messages=[{"role": "user", "content": "hello"}],
                ),
            )
        assert exc.value.error_code == "capability_error"
        assert "max_output_tokens" in exc.value.message
        assert len(adapter.calls) == 0


@pytest.mark.asyncio
async def test_runtime_fallback_rejects_context_window_overflow(runtime_pg):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter([LLMError(LLMErrorType.TIMEOUT_ERROR, "timeout", retryable=True)])
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter, sleep_fn=lambda _: None)
        ctx = _ctx()
        await runtime.create_run(
            ctx,
            provider=_provider(),
            model=_model(),
            fallback_model=_model(
                "fallback-model",
                capabilities=_caps(context_window=1000, max_output_tokens=100),
            ),
            profile=_profile(retry_policy={"max_retries": 0, "backoff_base_ms": 0}),
            agent=_agent(),
        )
        with pytest.raises(LLMError) as exc:
            await runtime.invoke(
                ctx,
                ModelRequest(
                    model_id="primary-model",
                    messages=[{"role": "user", "content": "x" * 5000}],
                ),
            )
        assert exc.value.error_code == "fallback_capability_mismatch"
        assert "context_window" in exc.value.message
        assert len(adapter.calls) == 1


@pytest.mark.asyncio
async def test_runtime_commit_failure_after_call_is_not_swallowed(runtime_pg, monkeypatch):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter([ModelResponse(content="ok", usage=Usage(input_tokens=1, output_tokens=1))])
    async with factory() as session:
        runtime = LLMRuntime(session, adapter=adapter)
        ctx = _ctx()
        await runtime.create_run(
            ctx, provider=_provider(), model=_model(), profile=_profile(), agent=_agent()
        )
        original_commit = session.commit
        commit_calls = {"count": 0}

        async def flaky_commit():
            commit_calls["count"] += 1
            if commit_calls["count"] >= 2:
                raise RuntimeError("database commit failed")
            return await original_commit()

        monkeypatch.setattr(session, "commit", flaky_commit)
        with pytest.raises(LLMError) as exc:
            await runtime.invoke(
                ctx,
                ModelRequest(model_id="primary-model", messages=[{"role": "user", "content": "hi"}]),
            )
        assert exc.value.error_code == "record_commit_failed"
        assert len(adapter.calls) == 1


@pytest.mark.asyncio
async def test_runtime_frozen_config_ignores_admin_changes(runtime_pg):
    factory = runtime_pg["async_factory"]
    source = _agent(system_prompt="v1 prompt")
    async with factory() as session:
        runtime = LLMRuntime(
            session,
            adapter=FakeAdapter(
                [ModelResponse(content="a"), ModelResponse(content="b")]
            ),
        )
        ctx = _ctx()
        frozen = await runtime.create_run(
            ctx, provider=_provider(), model=_model(), profile=_profile(), agent=source
        )
        source["system_prompt"] = "v2 prompt"
        result = await runtime.invoke(ctx, ModelRequest(model_id="primary-model", messages=[]))
        assert result.content == "a"
        calls = await _calls(factory, ctx.run_id)
        snap = await records.get_snapshot(session, calls[0].call_snapshot_id)
        assert frozen.resolved.effective_params["system_prompt"] == "v1 prompt"
        assert snap.effective_params["system_prompt"] == "v1 prompt"
