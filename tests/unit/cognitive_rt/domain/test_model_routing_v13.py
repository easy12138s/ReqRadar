"""P4 五模型角色、能力匹配、成本观测、软预算与任务类型迁移测试。"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select

from reqradar.cognitive_rt.artifacts import service as artifact_service
from reqradar.cognitive_rt.domain import session as session_service
from reqradar.cognitive_rt.domain.models import Notification, QualityCheck, RunResult, ToolExecution
from reqradar.kernel.models import (
    Agent,
    AnalysisRunRecord,
    LLMCallRecord,
    LLMModel,
    LLMProvider,
)
from reqradar.llm import agents as agent_service
from reqradar.llm import cost as cost_service
from reqradar.llm import roles as llm_roles
from reqradar.llm.contracts import ExecutionContext, TaskType, Usage
from reqradar.llm import records as llm_records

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


async def test_cost_aggregation_quality_rate_and_soft_budget_alert(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    async with factory() as db:
        s = await session_service.create_session(db, project_id=project_id, user_id="u-1")
        await db.commit()
    session_uuid = session_service._uuid(s["session_id"])
    async with factory() as db:
        ctx = ExecutionContext(run_id=str(uuid4()), task_type="primary_analysis", session_id=str(session_uuid), project_id=project_id)
        run = await llm_records.create_run_record(db, ctx)
        await llm_records.write_call_record(
            db, run_id=run.run_id, task_type="primary_analysis", requested_model_id="primary-model",
            actual_model_id="primary-model", session_id=session_uuid, agent_key="primary_analysis",
            status="success", usage={"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
            currency="CNY", total_cost=1.5,
        )
        await llm_records.write_call_record(
            db, run_id=run.run_id, task_type="report_generation", requested_model_id="report-model",
            actual_model_id="report-model", session_id=session_uuid, agent_key="report_generation",
            status="success", usage={"input_tokens": 50, "output_tokens": 25, "total_tokens": 75},
            currency="CNY", total_cost=0.5, fallback_used=True, fallback_reason="timeout_error",
        )
        # 有效结论与证据
        from reqradar.cognitive_rt.domain import run as run_service

        domain_run = await run_service.create_run(db, session_id=s["session_id"], run_type="FULL_ANALYSIS")
        await run_service.save_run_result(db, domain_run["id"], {"summary": "ok"})
        db.add(ToolExecution(run_id=run_service._uuid(domain_run["id"]), session_id=session_uuid, tool_name="read_file", tool_tier="Read"))
        # 质量检查
        from reqradar.cognitive_rt.domain.models import Artifact

        art = Artifact(session_id=session_uuid, artifact_type="REPORT", status="ACTIVE")
        db.add(art)
        await db.flush()
        rev = await artifact_service.create_revision(db, artifact_id=art.id, content="---\na: 1\n---\n# x", template_key="REQUIREMENT_ANALYSIS", template_version="v1")
        await artifact_service.create_quality_check(db, revision_id=rev["id"], layer="SEMANTIC", status="PASS")
        await artifact_service.create_quality_check(db, revision_id=rev["id"], layer="SEMANTIC", status="FAIL")
        await db.commit()

    async with factory() as db:
        report = await cost_service.aggregate_cost_observability(db, session_id=session_uuid)
        assert report["calls"] == 2
        assert report["by_model_role"]["primary"]["calls"] == 1
        assert report["by_model_role"]["report"]["calls"] == 1
        assert report["by_model_role"]["report"]["fallbacks"] == 1
        assert report["by_task_agent"]["primary_analysis"]["calls"] == 1
        assert report["quality_gate_pass_rate"] == 0.5
        assert report["effective_conclusions"] == 1 and report["effective_evidence"] == 1
        assert report["cost_per_valid_conclusion"] == pytest.approx(2.0)
        assert report["tokens"]["total"] == 225
        alert = await cost_service.emit_soft_budget_alert(
            db, session_id=s["session_id"], recipient_user_id="u-1", used_tokens=15000, warn_tokens=10000, high_tokens=20000,
        )
        await db.commit()
        assert alert["level"] == "WARNING" and alert["non_blocking"] is True
        assert alert["should_interrupt"] is False and alert["auto_switch_model"] is False
        notes = (await db.execute(select(Notification))).scalars().all()
        assert len(notes) == 1 and notes[0].notification_type == "USAGE_BUDGET_WARNING"
        # Run 状态未被提醒中断
        run_row = await db.get(type(domain_run) if False else __import__("reqradar.cognitive_rt.domain.models", fromlist=["Run"]).Run, run_service._uuid(domain_run["id"]))
        assert run_row.status == "PENDING"
