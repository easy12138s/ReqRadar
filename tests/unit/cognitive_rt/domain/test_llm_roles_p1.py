"""Agent model_role 与旧任务角色迁移单测。"""

from __future__ import annotations

from reqradar.llm import agents as agent_service


async def test_agent_model_role_alias_and_snapshot(runtime_pg):
    factory = runtime_pg["async_factory"]
    async with factory() as session:
        agent = await agent_service.create_agent(
            session,
            {"key": "legacy-analysis", "name": "A", "role": "requirement_analysis", "tools": []},
        )
        await session.commit()
        assert agent.role == "primary_analysis"
        assert agent.model_role == "primary"
        snap = agent_service.agent_snapshot(agent)
        assert snap["model_role"] == "primary" and snap["role"] == "primary_analysis"
        versions = await agent_service.list_config_versions(session, target_type="agent", target_key="legacy-analysis")
        assert versions and versions[0].full_snapshot_json["model_role"] == "primary"

        updated = await agent_service.update_agent(
            session, agent.id, {"role": "review_quality", "system_prompt": "独立审查"}
        )
        await session.commit()
        assert updated.model_role == "primary"  # 已有绑定不因 role 变更被静默改绑
        updated2 = await agent_service.update_agent(session, agent.id, {"model_role": "review"})
        await session.commit()
        assert updated2.model_role == "review"
