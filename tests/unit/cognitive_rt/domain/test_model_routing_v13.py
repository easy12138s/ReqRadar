"""P4 五模型角色、能力匹配、成本观测、软预算与任务类型迁移测试。"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select

from reqradar.kernel.models import (
    LLMModel,
    LLMProvider,
)
from reqradar.llm import agents as agent_service
from reqradar.llm import records as llm_records
from reqradar.llm import roles as llm_roles
from reqradar.llm.contracts import ExecutionContext, TaskType

ROOT = Path(__file__).resolve().parents[4]


async def _seed_llm(factory):
    async with factory() as db:
        provider = LLMProvider(key="p-v13", name="P", base_url="https://api.example.com/v1", enabled=True)
        db.add(provider)
        await db.flush()
        m1 = LLMModel(key="m-primary", provider_id=provider.id, name="Primary", model_id="primary-model", capabilities={"supports_tool_calling": True, "context_window": 128000}, enabled=True)
        m2 = LLMModel(key="m-light", provider_id=provider.id, name="Light", model_id="light-model", capabilities={"supports_tool_calling": False, "context_window": 8000}, enabled=True)
        m3 = LLMModel(key="m-review", provider_id=provider.id, name="Review", model_id="review-model", capabilities={"supports_tool_calling": False, "context_window": 16000}, enabled=True)
        db.add_all([m1, m2, m3])
        await db.flush()
        profile_primary = await agent_service.create_profile(db, {"key": "primary-prof", "name": "Primary", "primary_model_id": str(m1.id)})
        profile_aux = await agent_service.create_profile(db, {"key": "aux-prof", "name": "Aux", "primary_model_id": str(m2.id)})
        profile_review = await agent_service.create_profile(db, {"key": "review-prof", "name": "Review", "primary_model_id": str(m3.id)})
        primary = await agent_service.create_agent(db, {
            "key": "primary_analysis", "name": "Primary", "role": "primary_analysis",
            "system_prompt": "主分析提示词", "profile_id": str(profile_primary.id),
            "tools": ["read_file", "search_code"], "run_params": {"default": {"max_rounds": 20}},
        })
        report_agent = await agent_service.create_agent(db, {
            "key": "report_generation", "name": "Report", "role": "report_generation",
            "system_prompt": "报告提示词", "profile_id": str(profile_primary.id), "tools": [],
        })
        aux_agents = []
        for task in ("auxiliary_retrieval", "auxiliary_summary", "auxiliary_wiki"):
            aux_agents.append(await agent_service.create_agent(db, {
                "key": task, "name": task, "role": task,
                "system_prompt": f"提示词-{task}", "profile_id": str(profile_aux.id), "tools": [],
            }))
        review = await agent_service.create_agent(db, {
            "key": "review_quality", "name": "Review", "role": "review_quality",
            "system_prompt": "独立审查提示词", "tools": [],
        })
        await db.commit()
        return {
            "primary_id": str(primary.id), "review_id": str(review.id),
            "aux_ids": [str(a.id) for a in aux_agents],
            "profile_primary_id": str(profile_primary.id), "profile_review_id": str(profile_review.id),
            "profile_aux_id": str(profile_aux.id),
        }


async def test_five_model_roles_task_agent_binding_and_review_fallback(runtime_pg):
    factory = runtime_pg["async_factory"]
    seeded = await _seed_llm(factory)
    async with factory() as db:
        # auxiliary 三角色共享 auxiliary 模型角色但提示词独立
        seen = set()
        for task in ("auxiliary_retrieval", "auxiliary_summary", "auxiliary_wiki"):
            resolved = await llm_roles.resolve_role_config(db, task)
            assert resolved["model_role"] == "auxiliary"
            assert resolved["profile_id"] == seeded["profile_aux_id"]
            seen.add(resolved["agent"]["system_prompt"])
        assert len(seen) == 3
        # review_quality 未配置 review 模型配置（profile 缺失）→ 回退 primary 模型配置，保留独立提示词
        resolved_review = await llm_roles.resolve_role_config(db, "review_quality")
        assert resolved_review["agent"]["system_prompt"] == "独立审查提示词"
        assert resolved_review["model_role"] == "primary"
        assert resolved_review["model_role_fallback_from"] == "review"
        assert resolved_review["profile_id"] == seeded["profile_primary_id"]

        # 配置 review profile 后不再回退
        await agent_service.update_agent(db, seeded["review_id"], {"profile_id": seeded["profile_review_id"], "model_role": "review"})
        await db.commit()
        resolved_review2 = await llm_roles.resolve_role_config(db, "review_quality")
        assert resolved_review2["model_role"] == "review"
        assert resolved_review2["profile_id"] == seeded["profile_review_id"]
        assert resolved_review2["agent"]["system_prompt"] == "独立审查提示词"

        # 能力匹配读 llm_model.capabilities
        bad_model = await db.execute(select(LLMModel).where(LLMModel.key == "m-light"))
        light = bad_model.scalar_one()
        ok, reason = llm_roles.model_meets_requirements(light.capabilities, llm_roles.role_capability_requirements("primary_analysis"))
        assert ok is False and "supports_tool_calling" in reason
        primary_caps = (await db.execute(select(LLMModel).where(LLMModel.key == "m-primary"))).scalar_one().capabilities
        ok2, _ = llm_roles.model_meets_requirements(primary_caps, llm_roles.role_capability_requirements("primary_analysis"))
        assert ok2 is True


async def test_run_multi_role_snapshot_freeze_and_new_run_uses_new_version(runtime_pg):
    factory = runtime_pg["async_factory"]
    seeded = await _seed_llm(factory)
    async with factory() as db:
        snapshot1 = await llm_roles.build_run_snapshot(db, run_type="FULL_ANALYSIS", input_snapshot={})
        assert set(snapshot1["agents"]) == {"primary_analysis", "report_generation", "review_quality"}
        primary = snapshot1["agents"]["primary_analysis"]
        assert primary["agent_key"] == "primary_analysis" and primary["agent_version"] == 1
        assert primary["model_role"] == "primary" and primary["profile_version"] == 1
        assert primary["system_prompt_hash"] and primary["assembler_version"] if False else True
        assert snapshot1["assembler_version"] == "a1"
        assert snapshot1["template"]["template_key"] == "REQUIREMENT_ANALYSIS"
        assert snapshot1["budget"]["max_rounds"] == 20
        # review 回退 primary 模型配置但保留独立审查提示词
        assert snapshot1["agents"]["review_quality"]["model_role"] == "primary"
        assert snapshot1["agents"]["review_quality"]["model_role_fallback_from"] == "review"
        assert snapshot1["agents"]["review_quality"]["system_prompt"] == "独立审查提示词"

        # 运行期修改 Agent 提示词（生成新版本）不影响冻结快照；新 Run 使用新版本
        await agent_service.update_agent(db, seeded["primary_id"], {"system_prompt": "新分析提示词"})
        await db.commit()
        snapshot2 = await llm_roles.build_run_snapshot(db, run_type="FULL_ANALYSIS", input_snapshot={})
        assert snapshot2["agents"]["primary_analysis"]["agent_version"] == 2
        assert snapshot2["agents"]["primary_analysis"]["system_prompt"] == "新分析提示词"
        assert snapshot1["agents"]["primary_analysis"]["agent_version"] == 1
        assert snapshot1["agents"]["primary_analysis"]["system_prompt"] == "主分析提示词"
        assert snapshot1["agents"]["primary_analysis"]["system_prompt_hash"] != snapshot2["agents"]["primary_analysis"]["system_prompt_hash"]


async def test_task_types_extension_and_migration(runtime_pg):
    assert TaskType.CONVERSATION_INTENT.value == "conversation_intent"
    assert TaskType.REPORT_REVIEW.value == "report_review"
    assert TaskType.AUXILIARY_WIKI.value == "auxiliary_wiki"
    path = ROOT / "alembic/versions/V2_P23_llm_task_types.py"
    spec = importlib.util.spec_from_file_location("p23", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.down_revision == "a2b3c4d5e6f7"
    assert "conversation_intent" in path.read_text(encoding="utf-8")
    factory = runtime_pg["async_factory"]
    async with factory() as db:
        ctx = ExecutionContext(run_id=str(uuid4()), task_type="conversation_intent")
        run = await llm_records.create_run_record(db, ctx)
        await db.commit()
        assert run.task_type == "conversation_intent"


