"""P3 现有分析迁移测试：统一执行链、legacy 开关、report_generation 归属与配置冻结。"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from reqradar.cognitive_rt.cognition.runner import run_react_analysis
from reqradar.cognitive_rt.runtime.runner_factory import create_runner_components
from reqradar.kernel.models import AnalysisRunRecord, ExecutionSnapshot, LLMCallRecord
from reqradar.llm.adapters.fake import FakeAdapter
from reqradar.llm.contracts import AdapterMeta, ModelResponse, Usage
from reqradar.llm.env_seed import seed_default_llm_config_async
from tests.mock_llm import (
    EXPECTED_REPORT_DATA,
    STEP_3_STEP_DATA,
    ScriptedLLMClient,
)


def _tool_response():
    call = {
        "id": "call_read_1",
        "type": "function",
        "function": {"name": "read_file", "arguments": json.dumps({"path": "auth.py"})},
    }
    return ModelResponse(
        content=None,
        tool_calls=[{"id": "call_read_1", "name": "read_file", "arguments": json.dumps({"path": "auth.py"})}],
        assistant_message={"role": "assistant", "content": None, "tool_calls": [call]},
        finish_reason="tool_calls",
        usage=Usage(input_tokens=10, output_tokens=5, total_tokens=15),
        adapter_meta=AdapterMeta(protocol="fake", http_status=200, latency_ms=5),
    )


def _structured(data):
    return ModelResponse(
        content=json.dumps(data, ensure_ascii=False),
        structured_output=data,
        finish_reason="stop",
        usage=Usage(input_tokens=12, output_tokens=8, total_tokens=20),
        adapter_meta=AdapterMeta(protocol="fake", http_status=200, latency_ms=4),
    )


@pytest.mark.asyncio
async def test_unified_runner_frozen_config_records_and_report_attribution(
    runtime_pg, seed_project, tmp_path, monkeypatch
):
    from reqradar.llm import runtime as runtime_module

    factory = runtime_pg["async_factory"]
    src_master = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
    await seed_default_llm_config_async(
        factory,
        env={
            "LLM_API_KEY": "sk-test",
            "LLM_MODEL": "mock-model",
            "LLM_BASE_URL": "https://api.example.com/v1",
            "LLM_CREDENTIAL_MASTER_KEY": src_master,
        },
    )
    project_id = await seed_project(factory, name="p3-unified")
    (tmp_path / "auth.py").write_text("def login():\n    return True\n", encoding="utf-8")
    adapter = FakeAdapter(
        [
            _tool_response(),
            _structured(STEP_3_STEP_DATA),
            _structured(EXPECTED_REPORT_DATA),
        ]
    )
    monkeypatch.setattr(runtime_module, "get_adapter", lambda protocol: adapter)
    monkeypatch.setenv("LLM_EXECUTION_MODE", "unified")
    monkeypatch.setenv("REQRADAR_CONTEXT_PIPELINE", "0")
    monkeypatch.setenv("LLM_CREDENTIAL_MASTER_KEY", src_master)

    session_id = str(uuid.uuid4())
    agent, client, registry = create_runner_components(
        session_id=session_id,
        requirement_text="分析 auth.py",
        project_id=project_id,
        user_id="user-1",
        config={"depth": "quick"},
        repo_path=str(tmp_path),
        llm_client=None,
    )
    assert client is None
    agent.max_steps = 2

    report = await run_react_analysis(
        agent=agent,
        llm_client=None,
        tool_registry=registry,
        config={"depth": "quick"},
        requirement_text="分析 auth.py",
        session_id=session_id,
        db_session_factory=factory,
        checkpoint_interval=0,
    )
    assert report == EXPECTED_REPORT_DATA
    assert len(adapter.calls) == 3

    async with factory() as session:
        runs = (
            await session.execute(
                select(AnalysisRunRecord).where(
                    AnalysisRunRecord.session_id == uuid.UUID(session_id)
                )
            )
        ).scalars().all()
        assert len(runs) == 1
        run = runs[0]
        assert run.task_type == "requirement_analysis"
        assert run.status == "succeeded"
        assert run.agent_key == "default"
        assert run.run_snapshot_id is not None
        assert run.call_count == 3
        calls = (
            await session.execute(
                select(LLMCallRecord)
                .where(LLMCallRecord.run_id == run.run_id)
                .order_by(LLMCallRecord.created_at.asc())
            )
        ).scalars().all()
        assert len(calls) == 3
        assert [c.task_type for c in calls] == [
            "requirement_analysis",
            "requirement_analysis",
            "report_generation",
        ]
        assert [c.step_index for c in calls] == [1, 2, 2]
        assert all(c.run_id == run.run_id for c in calls)
        assert all(c.call_snapshot_id is not None for c in calls)
        assert len({c.call_snapshot_id for c in calls}) == 3
        snapshots = (
            await session.execute(select(ExecutionSnapshot))
        ).scalars().all()
        assert len(snapshots) == 4
        assert any(s.snapshot_type == "run" for s in snapshots)
        run_snap = await session.get(ExecutionSnapshot, run.run_snapshot_id)
        assert run_snap is not None
        assert run_snap.effective_params["model_id"] == "mock-model"
        assert "config_resolution_trace" in run_snap.__table__.columns


@pytest.mark.asyncio
async def test_unified_legacy_context_runs_without_agent_and_writes_records(
    runtime_pg, seed_project, tmp_path, monkeypatch
):
    from reqradar.llm import runtime as runtime_module

    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="p3-legacy-context")
    (tmp_path / "auth.py").write_text("def login():\n    return True\n", encoding="utf-8")
    adapter = FakeAdapter(
        [
            _tool_response(),
            _structured(STEP_3_STEP_DATA),
            _structured(EXPECTED_REPORT_DATA),
        ]
    )
    monkeypatch.setattr(runtime_module, "get_adapter", lambda protocol: adapter)
    monkeypatch.setenv("LLM_EXECUTION_MODE", "unified")
    monkeypatch.setenv("REQRADAR_CONTEXT_PIPELINE", "0")
    monkeypatch.setenv("LLM_API_KEY", "sk-env-only")
    monkeypatch.setenv("LLM_MODEL", "env-model")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")

    session_id = str(uuid.uuid4())
    agent, _, registry = create_runner_components(
        session_id=session_id,
        requirement_text="分析 auth.py",
        project_id=project_id,
        user_id="user-1",
        config={"depth": "quick"},
        repo_path=str(tmp_path),
        llm_client=None,
    )
    agent.max_steps = 2
    await run_react_analysis(
        agent=agent,
        llm_client=None,
        tool_registry=registry,
        config={"depth": "quick"},
        requirement_text="分析 auth.py",
        session_id=session_id,
        db_session_factory=factory,
        checkpoint_interval=0,
    )
    async with factory() as session:
        run = (
            await session.execute(
                select(AnalysisRunRecord).where(
                    AnalysisRunRecord.session_id == uuid.UUID(session_id)
                )
            )
        ).scalar_one()
        assert run.agent_id is None and run.profile_id is None
        assert run.agent_key is None
        assert run.task_type == "requirement_analysis"
        calls = (
            await session.execute(
                select(LLMCallRecord).where(LLMCallRecord.run_id == run.run_id)
            )
        ).scalars().all()
        assert len(calls) == 3
        assert calls[0].requested_model_id == "env-model"


@pytest.mark.asyncio
async def test_legacy_mode_switch_uses_old_client_without_new_records(
    runtime_pg, tmp_path, monkeypatch
):
    factory = runtime_pg["async_factory"]
    (tmp_path / "auth.py").write_text("def login():\n    return True\n", encoding="utf-8")
    client = ScriptedLLMClient()
    monkeypatch.setenv("LLM_EXECUTION_MODE", "legacy")
    monkeypatch.setenv("REQRADAR_CONTEXT_PIPELINE", "0")
    session_id = str(uuid.uuid4())
    agent, llm, registry = create_runner_components(
        session_id=session_id,
        requirement_text="分析 auth.py",
        project_id=str(uuid.uuid4()),
        user_id="user-1",
        config={"depth": "quick"},
        repo_path=str(tmp_path),
        llm_client=client,
    )
    assert llm is client
    report = await run_react_analysis(
        agent=agent,
        llm_client=llm,
        tool_registry=registry,
        config={"depth": "quick"},
        requirement_text="分析 auth.py",
        session_id=session_id,
        db_session_factory=factory,
        checkpoint_interval=0,
    )
    assert report == EXPECTED_REPORT_DATA
    assert client.calls
    assert any(call["kind"] == "complete_with_tools" for call in client.calls)
    async with factory() as session:
        runs = (await session.execute(select(AnalysisRunRecord))).scalars().all()
        assert runs == []


@pytest.mark.asyncio
async def test_runner_factory_unified_does_not_create_litellm_client(monkeypatch):
    monkeypatch.setenv("LLM_EXECUTION_MODE", "unified")
    agent, client, registry = create_runner_components(
        session_id="s1",
        requirement_text="req",
        project_id="p1",
    )
    assert client is None
    assert "read_file" in registry.list_names()
