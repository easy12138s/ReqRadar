"""P3 output-service 报告生成迁移测试。"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from reqradar.kernel.models import AnalysisRunRecord, LLMCallRecord
from reqradar.llm.adapters.fake import FakeAdapter
from reqradar.llm.contracts import LLMError, LLMErrorType, ModelResponse, Usage
from reqradar.llm.env_seed import seed_default_llm_config_async
from services.output.app import ReportGenerator
from services.output.llm_client import RuntimeReportLLMClient


def _generator(factory, adapter):

    gen = ReportGenerator(
        template_dir=Path("services/output/templates"),
        llm_client=RuntimeReportLLMClient(async_session_factory=factory, adapter=adapter),
    )
    gen.load_templates()
    return gen


@pytest.mark.asyncio
async def test_output_report_success_creates_independent_report_generation_run(
    runtime_pg, monkeypatch
):
    factory = runtime_pg["async_factory"]
    await seed_default_llm_config_async(
        factory,
        env={
            "LLM_MODEL": "mock-model",
            "LLM_BASE_URL": "https://api.example.com/v1",
        },
    )
    adapter = FakeAdapter([ModelResponse(content="# 模型生成报告\n\n正文", usage=Usage(input_tokens=20, output_tokens=10, total_tokens=30))])
    generator = _generator(factory, adapter)
    session_id = str(uuid.uuid4())
    project_id = str(uuid.uuid4())

    async def fake_fetch(sid):
        return (
            {
                "session_id": sid,
                "project_id": project_id,
                "user_id": "session-owner",
                "status": "COMPLETED",
                "started_at": "2026-01-01T00:00:00Z",
                "requirement_text": "测试需求",
            },
            [{"event_type": "SESSION_COMPLETED", "sequence": 1, "payload": {}}],
            [{"evidence_type": "code", "content": "证据"}],
        )

    monkeypatch.setattr(generator, "_fetch_session_data", fake_fetch)
    content = await generator.generate(session_id, triggered_by="operator-1")
    assert "# 模型生成报告" in content
    assert len(adapter.calls) == 1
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
        assert run.task_type == "report_generation"
        assert run.status == "succeeded"
        assert run.project_id == uuid.UUID(project_id)
        assert run.triggered_by == "operator-1"
        assert run.agent_key == "default"
        assert run.agent_version == 1
        assert run.profile_id is not None
        assert run.profile_version == 1
        calls = (
            await session.execute(
                select(LLMCallRecord).where(LLMCallRecord.run_id == run.run_id)
            )
        ).scalars().all()
        assert len(calls) == 1
        assert calls[0].task_type == "report_generation"
        assert calls[0].session_id == uuid.UUID(session_id)
        assert calls[0].agent_key == "default"
        assert calls[0].profile_id == run.profile_id
        assert calls[0].profile_version == 1
        assert calls[0].status == "success"


@pytest.mark.asyncio
async def test_output_report_failure_records_and_falls_back_to_template(runtime_pg, monkeypatch):
    factory = runtime_pg["async_factory"]
    adapter = FakeAdapter([LLMError(LLMErrorType.AUTH_ERROR, "bad key", retryable=False)])
    generator = _generator(factory, adapter)
    session_id = str(uuid.uuid4())

    async def fake_fetch(sid):
        return (
            {
                "session_id": sid,
                "status": "COMPLETED",
                "started_at": "2026-01-01T00:00:00Z",
                "requirement_text": "测试需求",
            },
            [],
            [],
        )

    monkeypatch.setattr(generator, "_fetch_session_data", fake_fetch)
    content = await generator.generate(session_id)
    assert "需求分析报告" in content or "报告" in content
    async with factory() as session:
        run = (
            await session.execute(
                select(AnalysisRunRecord).where(
                    AnalysisRunRecord.session_id == uuid.UUID(session_id)
                )
            )
        ).scalar_one()
        assert run.status == "failed"
        assert run.task_type == "report_generation"
        calls = (
            await session.execute(
                select(LLMCallRecord).where(LLMCallRecord.run_id == run.run_id)
            )
        ).scalars().all()
        assert calls and calls[0].status == "error"
        assert calls[0].error_type == "auth_error"
