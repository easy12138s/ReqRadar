"""Output-service v1.3 迁移测试：无状态渲染，不产生 LLM 调用记录。"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from unittest.mock import AsyncMock

from reqradar.kernel.models import AnalysisRunRecord, LLMCallRecord
from services.output.app import ReportGenerator


@pytest.mark.asyncio
async def test_output_renderer_makes_no_llm_calls_or_run_records(runtime_pg):
    factory = runtime_pg["async_factory"]
    gen = ReportGenerator(template_dir="services/output/templates")
    gen._fetch_revision = AsyncMock(return_value={
        "id": "rev-1",
        "content": "---\ntemplate_key: REQUIREMENT_ANALYSIS\ntemplate_version: v1\ntitle: T\n---\n\n# T\n",
        "frozen_at": "2026-01-01T00:00:00+00:00",
        "artifact_status": "FROZEN",
    })
    content = await gen.generate(str(uuid.uuid4()), output_format="markdown", revision_id="rev-1")
    assert "# T" in content
    async with factory() as db:
        assert (await db.execute(select(AnalysisRunRecord))).scalars().all() == []
        assert (await db.execute(select(LLMCallRecord))).scalars().all() == []


@pytest.mark.asyncio
async def test_output_renderer_failure_does_not_fabricate_report(runtime_pg):
    gen = ReportGenerator(template_dir="services/output/templates")
    gen._fetch_revision = AsyncMock(side_effect=RuntimeError("revision unavailable"))
    with pytest.raises(RuntimeError):
        await gen.generate("s1", revision_id="rev-missing")
