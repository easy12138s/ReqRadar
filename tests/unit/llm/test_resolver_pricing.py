"""配置解析链与定价快照单测。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from reqradar.kernel.models import LLMModel, LLMPricingSnapshot, LLMProvider
from reqradar.llm.contracts import Usage
from reqradar.llm.pricing import (
    estimate_cost,
    match_pricing_snapshot,
    select_pricing_snapshot,
)
from reqradar.llm.resolver import (
    InvalidOverrideError,
    resolve_config,
    validate_agent_payload,
    validate_profile_payload,
)


def _model(**overrides):
    data = {
        "model_id": "m1",
        "capabilities": {
            "structured_output_kind": "prompt_json",
            "input_modalities": ["text"],
            "output_modalities": ["text"],
        },
        "default_params": {"temperature": 0.7},
    }
    data.update(overrides)
    return data


def test_connection_fields_cannot_be_overridden_by_model_profile_or_agent():
    for kwargs in (
        {"model": _model(default_params={"base_url": "https://evil"})},
        {"profile": {"params": {"base_url": "https://evil"}}},
        {"agent": {"run_params": {"base_url": "https://evil"}}},
        {"request_overrides": {"base_url": "https://evil"}},
    ):
        with pytest.raises(InvalidOverrideError) as exc:
            resolve_config(**kwargs)
        assert exc.value.code == "invalid_override"
    resolved = resolve_config(
        env={"LLM_BASE_URL": "https://env.example/v1"},
        provider={"base_url": "https://provider.example/v1", "protocol": "openai_compatible"},
    )
    assert resolved.connection_config["base_url"] == "https://provider.example/v1"
    assert resolved.config_resolution_trace["base_url"]["source"] == "provider"


def test_request_override_requires_allowed_list():
    with pytest.raises(InvalidOverrideError):
        resolve_config(
            agent={"allowed_override_fields": ["top_p"]},
            request_overrides={"temperature": 0.9},
        )
    resolved = resolve_config(
        agent={"allowed_override_fields": ["temperature"]},
        request_overrides={"temperature": 0.9},
    )
    assert resolved.effective_params["temperature"] == 0.9
    assert resolved.config_resolution_trace["temperature"] == {
        "value": 0.9,
        "source": "L4.request",
    }


def test_tools_intersection_and_replace_and_trace():
    resolved = resolve_config(
        model=_model(),
        profile={"params": {"tools": ["a", "b"]}},
        agent={"tools": ["b", "c"], "tools_mode": "intersect"},
    )
    assert resolved.tools == ["b"]
    assert resolved.effective_params["tools"] == ["b"]
    assert resolved.tools_configured is True
    replaced = resolve_config(
        model=_model(),
        profile={"params": {"tools": ["a", "b"]}},
        agent={"tools": ["b", "c"], "tools_mode": "replace"},
    )
    assert replaced.tools == ["b", "c"]


def test_empty_or_disjoint_tool_whitelist_is_enforced():
    explicit_empty = resolve_config(agent={"tools": []})
    assert explicit_empty.tools == []
    assert explicit_empty.tools_configured is True
    disjoint = resolve_config(
        profile={"params": {"tools": ["a"]}}, agent={"tools": ["b"]}
    )
    assert disjoint.tools == []
    assert disjoint.tools_configured is True
    unset = resolve_config(agent={"system_prompt": "x"})
    assert unset.tools == []
    assert unset.tools_configured is False
    replaced_empty = resolve_config(
        profile={"params": {"tools": ["a"]}},
        agent={"tools": [], "tools_mode": "replace"},
    )
    assert replaced_empty.tools == []
    assert replaced_empty.tools_configured is True


def test_env_thinking_suppressed_for_none_and_validated_against_allowed_values():
    none_caps = {
        "structured_output_kind": "prompt_json",
        "thinking_kind": "none",
    }
    none_resolved = resolve_config(
        env={"LLM_REASONING_EFFORT": "medium"},
        model=_model(capabilities=none_caps),
    )
    assert "thinking" not in none_resolved.effective_params

    effort_caps = {
        "structured_output_kind": "prompt_json",
        "thinking_kind": "reasoning_effort",
        "provider_extensions": {"reasoning_effort_values": ["low", "high", "max"]},
    }
    incompatible_env = resolve_config(
        env={"LLM_REASONING_EFFORT": "medium"},
        model=_model(capabilities=effort_caps),
    )
    assert "thinking" not in incompatible_env.effective_params
    model_default = resolve_config(
        env={"LLM_REASONING_EFFORT": "medium"},
        model=_model(capabilities=effort_caps, default_params={"thinking": "high"}),
    )
    assert model_default.effective_params["thinking"] == "high"
    profile_override = resolve_config(
        env={"LLM_REASONING_EFFORT": "medium"},
        model=_model(capabilities=effort_caps),
        profile={"params": {"thinking": "max"}},
    )
    assert profile_override.effective_params["thinking"] == "max"
    extensions_default = _model(
        capabilities={
            **effort_caps,
            "provider_extensions": {
                "reasoning_effort_values": ["low", "high", "max"],
                "default_reasoning_effort": "high",
            },
        }
    )
    defaulted = resolve_config(env={"LLM_REASONING_EFFORT": "medium"}, model=extensions_default)
    assert defaulted.effective_params["thinking"] == "high"


def test_system_prompt_only_agent_and_modalities_only_model():
    with pytest.raises(InvalidOverrideError):
        resolve_config(profile={"params": {"system_prompt": "nope"}})
    with pytest.raises(InvalidOverrideError):
        resolve_config(agent={"run_params": {"input_modalities": ["image"]}})
    resolved = resolve_config(
        model=_model(),
        agent={
            "system_prompt": "agent prompt",
            "allowed_override_fields": ["temperature"],
        },
    )
    assert resolved.effective_params["system_prompt"] == "agent prompt"
    assert resolved.effective_params["input_modalities"] == ["text"]
    assert resolved.config_resolution_trace["system_prompt"]["source"] == "L3.agent"
    assert resolved.config_resolution_trace["model_id"]["source"] == "L1.model"
    assert resolved.config_resolution_trace["temperature"]["source"] == "L1.model"


def test_shallow_merge_and_validation_helpers():
    resolved = resolve_config(
        model=_model(default_params={"thinking": {"a": 1}}),
        profile={"params": {"thinking": {"b": 2}, "capability_policy": "auto_fallback"}},
    )
    assert resolved.effective_params["thinking"] == {"a": 1, "b": 2}
    assert resolved.effective_params["capability_policy"] == "auto_fallback"
    with pytest.raises(InvalidOverrideError):
        validate_agent_payload({"base_url": "https://x"})
    with pytest.raises(InvalidOverrideError):
        validate_profile_payload({"params": {"credentials": "x"}})
    validate_agent_payload({"system_prompt": "ok", "run_params": {"temperature": 0.2}})
    validate_profile_payload({"params": {"timeout_ms": 1000}})


def test_match_pricing_snapshot_effective_window_and_unknown():
    base = datetime(2026, 1, 1, tzinfo=UTC)
    p1 = {
        "id": "p1",
        "currency": "CNY",
        "input_price_per_1k": 1.0,
        "output_price_per_1k": 2.0,
        "cached_input_price_per_1k": 0.5,
        "reasoning_price_per_1k": 3.0,
        "is_free": False,
        "effective_from": base,
        "effective_to": base + timedelta(days=10),
        "created_at": base,
    }
    p2 = {
        **p1,
        "id": "p2",
        "currency": "USD",
        "input_price_per_1k": 2.0,
        "effective_from": base + timedelta(days=10),
        "effective_to": None,
        "created_at": base + timedelta(days=10),
    }
    assert match_pricing_snapshot([p1, p2], base - timedelta(seconds=1)) is None
    assert match_pricing_snapshot([p1, p2], base + timedelta(days=1))["id"] == "p1"
    assert match_pricing_snapshot([p1, p2], base + timedelta(days=10))["id"] == "p2"
    assert match_pricing_snapshot([p1], base + timedelta(days=10)) is None

    cost = estimate_cost(
        Usage(
            input_tokens=1000,
            output_tokens=500,
            cached_input_tokens=200,
            reasoning_tokens=100,
            total_tokens=1500,
        ),
        p1,
    )
    assert cost.currency == "CNY"
    assert cost.pricing_snapshot_id == "p1"
    # input=1000 含 cached=200；output=500 含 reasoning=100，子集不重复计费
    assert cost.input_cost == pytest.approx(0.8)
    assert cost.output_cost == pytest.approx(0.8)
    assert cost.cached_input_cost == pytest.approx(0.1)
    assert cost.reasoning_cost == pytest.approx(0.3)
    assert cost.total_cost == pytest.approx(2.0)
    assert cost.cost_source == "estimated"

    unknown = estimate_cost(Usage(input_tokens=100, output_tokens=10), None)
    assert unknown.total_cost is None
    assert unknown.cost_source == "estimated"
    assert unknown.pricing_snapshot_id is None

    free = estimate_cost(
        Usage(input_tokens=100, output_tokens=10),
        {**p1, "is_free": True},
    )
    assert free.total_cost == 0.0
    reported = estimate_cost(
        Usage(input_tokens=100, output_tokens=10),
        p1,
        cost_source="provider_reported",
        provider_reported_total=0.42,
    )
    assert reported.cost_source == "provider_reported"
    assert reported.total_cost == pytest.approx(0.42)


def test_cost_deduplicates_cached_input_and_reasoning_output_tokens():
    snapshot = {
        "id": "p-real",
        "currency": "CNY",
        "input_price_per_1k": 0.001,
        "output_price_per_1k": 0.002,
        "cached_input_price_per_1k": None,
        "reasoning_price_per_1k": None,
        "is_free": False,
    }
    real_shape = estimate_cost(
        Usage(input_tokens=23, output_tokens=32, reasoning_tokens=32, total_tokens=55),
        snapshot,
    )
    assert real_shape.input_cost == pytest.approx(0.000023)
    assert real_shape.output_cost == pytest.approx(0.0)
    assert real_shape.reasoning_cost == pytest.approx(0.000064)
    assert real_shape.total_cost == pytest.approx(0.000087)

    cached_and_reasoning = estimate_cost(
        Usage(
            input_tokens=100,
            output_tokens=50,
            cached_input_tokens=40,
            reasoning_tokens=20,
            total_tokens=150,
        ),
        {
            **snapshot,
            "input_price_per_1k": 1.0,
            "output_price_per_1k": 2.0,
            "cached_input_price_per_1k": 0.5,
            "reasoning_price_per_1k": 3.0,
        },
    )
    assert cached_and_reasoning.input_cost == pytest.approx(0.06)
    assert cached_and_reasoning.cached_input_cost == pytest.approx(0.02)
    assert cached_and_reasoning.output_cost == pytest.approx(0.06)
    assert cached_and_reasoning.reasoning_cost == pytest.approx(0.06)
    assert cached_and_reasoning.total_cost == pytest.approx(0.20)


@pytest.mark.asyncio
async def test_select_pricing_snapshot_from_db(runtime_pg):
    factory = runtime_pg["async_factory"]
    base = datetime(2026, 1, 1, tzinfo=UTC)
    async with factory() as session:
        provider = LLMProvider(key="prov", name="P", base_url="https://api.example.com/v1")
        session.add(provider)
        await session.flush()
        model = LLMModel(
            key="mkey", provider_id=provider.id, name="M", model_id="m-real", capabilities={}
        )
        session.add(model)
        await session.flush()
        session.add_all(
            [
                LLMPricingSnapshot(
                    model_id=model.id,
                    currency="CNY",
                    input_price_per_1k=1.0,
                    output_price_per_1k=2.0,
                    effective_from=base,
                    effective_to=base + timedelta(days=1),
                ),
                LLMPricingSnapshot(
                    model_id=model.id,
                    currency="USD",
                    input_price_per_1k=3.0,
                    output_price_per_1k=4.0,
                    effective_from=base + timedelta(days=1),
                ),
            ]
        )
        await session.commit()
        found = await select_pricing_snapshot(session, model.id, base + timedelta(hours=5))
        assert found is not None and found.currency == "CNY"
        later = await select_pricing_snapshot(session, model.id, base + timedelta(days=2))
        assert later is not None and later.currency == "USD"
        none_found = await select_pricing_snapshot(session, uuid4(), base)
        assert none_found is None
