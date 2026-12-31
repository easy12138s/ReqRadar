"""Agent / Profile / ConfigVersion 服务单测。"""

from __future__ import annotations

import pytest

from reqradar.kernel.models import (
    Agent,
    LLMModel,
    LLMProvider,
)
from reqradar.llm import agents as agent_service
from reqradar.llm.resolver import InvalidOverrideError
from reqradar.llm.tool_manifest import UnknownToolError


async def _seed_models(factory):
    async with factory() as session:
        provider = LLMProvider(
            key="p1", name="Provider", base_url="https://api.example.com/v1", enabled=True
        )
        session.add(provider)
        await session.flush()
        primary = LLMModel(
            key="m-primary", provider_id=provider.id, name="M1", model_id="m1", capabilities={}, enabled=True
        )
        fallback = LLMModel(
            key="m-fallback", provider_id=provider.id, name="M2", model_id="m2", capabilities={}, enabled=True
        )
        disabled = LLMModel(
            key="m-disabled",
            provider_id=provider.id,
            name="M3",
            model_id="m3",
            capabilities={},
            enabled=False,
            delete_state="disabled",
        )
        session.add_all([primary, fallback, disabled])
        await session.commit()
        return str(provider.id), str(primary.id), str(fallback.id), str(disabled.id)


@pytest.mark.asyncio
async def test_profile_model_validation_and_connection_override(runtime_pg):
    factory = runtime_pg["async_factory"]
    _, primary_id, fallback_id, disabled_id = await _seed_models(factory)
    async with factory() as session:
        with pytest.raises(agent_service.ModelReferenceError):
            await agent_service.create_profile(
                session,
                {"key": "bad-model", "name": "Bad", "primary_model_id": disabled_id},
            )
        await session.rollback()
        with pytest.raises(InvalidOverrideError):
            await agent_service.create_profile(
                session,
                {
                    "key": "bad-override",
                    "name": "Bad",
                    "primary_model_id": primary_id,
                    "params": {"base_url": "https://evil.example/v1"},
                },
            )
        await session.rollback()
        profile = await agent_service.create_profile(
            session,
            {
                "key": "p-main",
                "name": "Main Profile",
                "primary_model_id": primary_id,
                "fallback_model_id": fallback_id,
                "params": {"temperature": 0.2},
                "budget": {"CNY": 10},
                "retry_policy": {"max_retries": 2},
            },
            actor="admin",
        )
        await session.commit()
        assert profile.version == 1
        assert profile.primary_model_id is not None
        profile_id = str(profile.id)
        with pytest.raises(agent_service.ProfileKeyConflictError):
            await agent_service.create_profile(
                session, {"key": "p-main", "name": "Dup", "primary_model_id": primary_id}
            )
    async with factory() as session:
        versions = await agent_service.list_config_versions(
            session, target_type="agent_profile", target_id=profile_id
        )
        assert len(versions) == 1 and versions[0].version == 1
        assert versions[0].full_snapshot_json["primary_model_id"] == primary_id


@pytest.mark.asyncio
async def test_soft_delete_profile_blocked_while_agent_references_it(runtime_pg):
    factory = runtime_pg["async_factory"]
    _, primary_id, _, _ = await _seed_models(factory)
    async with factory() as session:
        profile = await agent_service.create_profile(
            session,
            {"key": "p-ref", "name": "Profile", "primary_model_id": primary_id},
        )
        agent = await agent_service.create_agent(
            session,
            {
                "key": "agent-ref",
                "name": "Agent",
                "profile_id": str(profile.id),
                "tools": ["read_file"],
            },
        )
        await session.commit()
        agent_id, profile_id = str(agent.id), str(profile.id)

    async with factory() as session:
        with pytest.raises(agent_service.ProfileInUseError):
            await agent_service.soft_delete_profile(session, profile_id)
        await session.rollback()
        await agent_service.soft_delete_agent(session, agent_id)
        await session.commit()
    async with factory() as session:
        deleted = await agent_service.soft_delete_profile(session, profile_id)
        await session.commit()
        assert deleted.deleted_at is not None and deleted.enabled is False


@pytest.mark.asyncio
async def test_agent_versioning_rollback_soft_delete_history(runtime_pg):
    factory = runtime_pg["async_factory"]
    _, primary_id, fallback_id, _ = await _seed_models(factory)
    async with factory() as session:
        profile = await agent_service.create_profile(
            session,
            {
                "key": "p-version",
                "name": "Profile",
                "primary_model_id": primary_id,
                "fallback_model_id": fallback_id,
            },
        )
        await session.flush()
        agent = await agent_service.create_agent(
            session,
            {
                "key": "analysis-agent",
                "name": "Agent v1",
                "system_prompt": "prompt v1",
                "profile_id": str(profile.id),
                "tools": ["read_file", "search_code"],
                "allowed_override_fields": ["temperature"],
            },
        )
        await session.commit()
        agent_id = str(agent.id)
        profile_id = str(profile.id)
        assert agent.version == 1

    async with factory() as session:
        with pytest.raises(UnknownToolError):
            await agent_service.create_agent(
                session,
                {"key": "bad-tools", "name": "Bad", "tools": ["get_project_info"]},
            )
        await session.rollback()
        with pytest.raises(InvalidOverrideError):
            await agent_service.create_agent(
                session,
                {"key": "bad-url", "name": "Bad", "run_params": {"base_url": "https://x"}},
            )
        await session.rollback()
        with pytest.raises(agent_service.AgentKeyConflictError):
            await agent_service.create_agent(
                session, {"key": "analysis-agent", "name": "Dup"}
            )
        await session.rollback()

    async with factory() as session:
        updated = await agent_service.update_agent(
            session,
            agent_id,
            {"system_prompt": "prompt v2", "tools": ["search_code"]},
            change_summary="v2 change",
        )
        await session.commit()
        assert updated.version == 2
        assert updated.system_prompt == "prompt v2"

    async with factory() as session:
        with pytest.raises(agent_service.AgentKeyImmutableError):
            await agent_service.update_agent(session, agent_id, {"key": "renamed"})
        await session.rollback()
        rolled = await agent_service.rollback_agent(session, agent_id, 1)
        await session.commit()
        assert rolled.version == 3
        assert rolled.system_prompt == "prompt v1"
        assert rolled.tools == ["read_file", "search_code"]

    async with factory() as session:
        versions = await agent_service.list_config_versions(
            session, target_type="agent", target_id=agent_id
        )
        assert [v.version for v in versions] == [1, 2, 3]
        assert versions[1].diff_json["changed"]["system_prompt"]["from"] == "prompt v1"
        assert versions[2].full_snapshot_json["system_prompt"] == "prompt v1"
        await agent_service.soft_delete_agent(session, agent_id)
        await session.commit()

    async with factory() as session:
        row = await session.get(Agent, __import__("uuid").UUID(agent_id))
        assert row.deleted_at is not None and row.enabled is False
        history = await agent_service.get_agent_versions_by_key(session, "analysis-agent")
        assert [v.version for v in history] == [1, 2, 3]
        # Profile 回滚同样生成新版本保留历史
        updated = await agent_service.update_profile(
            session, profile_id, {"params": {"temperature": 0.9}}
        )
        await session.commit()
        assert updated.version == 2
        rolled = await agent_service.rollback_profile(session, profile_id, 1)
        await session.commit()
        assert rolled.version == 3
        assert rolled.params == {}
        pversions = await agent_service.list_config_versions(
            session, target_type="agent_profile", target_id=profile_id
        )
        assert [v.version for v in pversions] == [1, 2, 3]
