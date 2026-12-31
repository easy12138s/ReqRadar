"""env_seed 幂等初始化默认 Provider/Model/Profile/Agent 单测。"""

from __future__ import annotations

import base64
import json

import pytest
from sqlalchemy import select

from reqradar.kernel.models import Agent, AgentProfile, ConfigVersion, LLMModel, LLMProvider
from reqradar.llm.crypto import decrypt_secret
from reqradar.llm.env_seed import (
    seed_default_llm_config_async,
    seed_default_llm_config_sync,
)


def _master_key() -> str:
    return base64.b64encode(bytes([7]) * 32).decode()


@pytest.mark.asyncio
async def test_env_seed_empty_idempotent_and_preserves_admin_changes(runtime_pg):
    factory = runtime_pg["async_factory"]
    env = {
        "LLM_API_KEY": "sk-env-secret-9876",
        "LLM_MODEL": "env-model",
        "LLM_BASE_URL": "https://api.example.com/v1",
        "LLM_MAX_TOKENS": "4096",
        "LLM_TEMPERATURE": "0.3",
        "LLM_CREDENTIAL_MASTER_KEY": _master_key(),
    }
    first = await seed_default_llm_config_async(factory, env=env)
    assert first["seeded"] is True
    assert set(first["created"]) == {"llm_provider", "llm_model", "agent_profile", "agent"}

    async with factory() as session:
        provider = (
            await session.execute(select(LLMProvider).where(LLMProvider.key == "default"))
        ).scalar_one()
        model = (
            await session.execute(select(LLMModel).where(LLMModel.key == "default-chat"))
        ).scalar_one()
        profile = (
            await session.execute(select(AgentProfile).where(AgentProfile.key == "default"))
        ).scalar_one()
        agent = (await session.execute(select(Agent).where(Agent.key == "default"))).scalar_one()
        assert provider.base_url == "https://api.example.com/v1"
        assert provider.api_key_last4 == "9876"
        assert "sk-env-secret" not in json.dumps(provider.credentials_encrypted, ensure_ascii=False)
        assert json.loads(decrypt_secret(provider.credentials_encrypted, _master_key())) == {
            "api_key": "sk-env-secret-9876"
        }
        assert model.model_id == "env-model"
        assert model.capabilities["structured_output_kind"] == "prompt_json"
        assert model.default_params["max_output_tokens"] == 4096
        assert profile.primary_model_id == model.id
        assert agent.profile_id == profile.id
        versions = (
            await session.execute(select(ConfigVersion))
        ).scalars().all()
        assert {v.target_type for v in versions} == {"agent", "agent_profile"}

        # 管理员修改后重启不覆盖
        provider.base_url = "https://admin.example.com/v1"
        model.default_params = {**model.default_params, "temperature": 0.9}
        await session.commit()

    second = await seed_default_llm_config_async(factory, env=env)
    assert second["seeded"] is False
    assert second["created"] == []
    async with factory() as session:
        provider = (
            await session.execute(select(LLMProvider).where(LLMProvider.key == "default"))
        ).scalar_one()
        model = (
            await session.execute(select(LLMModel).where(LLMModel.key == "default-chat"))
        ).scalar_one()
        assert provider.base_url == "https://admin.example.com/v1"
        assert model.default_params["temperature"] == 0.9
        assert len(
            (await session.execute(select(LLMProvider))).scalars().all()
        ) == 1


def test_env_seed_without_master_key_skips_credentials(runtime_pg, monkeypatch):
    monkeypatch.delenv("LLM_CREDENTIAL_MASTER_KEY", raising=False)
    env = {"LLM_API_KEY": "sk-plain-1234", "LLM_MODEL": "m1", "LLM_BASE_URL": "https://api.example.com/v1"}
    result = seed_default_llm_config_sync(runtime_pg["sync_factory"], env=env)
    assert result["seeded"] is True
    with runtime_pg["sync_factory"]() as session:
        provider = session.execute(
            select(LLMProvider).where(LLMProvider.key == "default")
        ).scalar_one()
        assert provider.credentials_encrypted is None
        assert provider.api_key_last4 is None
        assert provider.base_url == "https://api.example.com/v1"
