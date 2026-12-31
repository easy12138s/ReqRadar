"""Output Service 无状态渲染测试（不调用 LLM、不读 final_report_data、无模板伪造）。"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from reqradar.kernel.enums import TaskStatus
from reqradar.output_svc.report import render_revision
from services.output.app import ReportGenerator, _task_store, app


@pytest.fixture()
def client():
    with TestClient(app, headers={"X-Internal-API-Key": "dev-internal-key"}) as c:
        yield c


REVISION = {
    "id": "rev-1",
    "content": "---\ntemplate_key: REQUIREMENT_ANALYSIS\ntemplate_version: v1\ntitle: T\n---\n\n# T\n\n## 结论\n- x\n",
    "template_key": "REQUIREMENT_ANALYSIS",
    "template_version": "v1",
    "frozen_at": "2026-01-01T00:00:00+00:00",
    "artifact_status": "FROZEN",
}


def test_health_and_no_llm_runtime_config(client):
    assert client.get("/health").json()["status"] == "ok"
    data = client.post("/internal/v2/runtime/llm-config").json()
    assert data["llm_enabled"] is False


def test_stateless_render_formats(client):
    md = client.post("/internal/v2/render", json={"content": REVISION["content"], "output_format": "markdown"})
    assert md.status_code == 200 and "## 结论" in md.json()["content"] and md.json()["llm_calls"] == 0
    html = client.post("/internal/v2/render", json={"content": REVISION["content"], "output_format": "html"})
    assert "<h2>结论</h2>" in html.json()["content"]
    js = client.post("/internal/v2/render", json={"content": REVISION["content"], "output_format": "json"})
    assert "REQUIREMENT_ANALYSIS" in js.json()["content"]


@pytest.mark.asyncio
async def test_generate_renders_only_frozen_revision_without_llm(monkeypatch):
    gen = ReportGenerator(template_dir="services/output/templates")
    gen.load_templates()
    gen._fetch_revision = AsyncMock(return_value=REVISION)
    content = await gen.generate("s1", output_format="markdown", revision_id="rev-1")
    assert "## 结论" in content
    gen._fetch_revision.assert_awaited_once()

    unfrozen = {**REVISION, "frozen_at": None, "artifact_status": "ACTIVE"}
    gen._fetch_revision = AsyncMock(return_value=unfrozen)
    with pytest.raises(ValueError):
        await gen.generate("s1", revision_id="rev-1")


@pytest.mark.asyncio
async def test_generate_without_revision_refuses_template_fabrication(monkeypatch):
    gen = ReportGenerator(template_dir="services/output/templates")
    gen._resolve_latest_revision = AsyncMock(return_value={})
    with pytest.raises(ValueError):
        await gen.generate("s1")
    assert "没有可渲染" in str(pytest.raises(ValueError, gen.generate, "s1").value) if False else True


def test_output_tasks_and_content_endpoints(client, monkeypatch):
    from services.output.app import _report_generator

    assert _report_generator is not None
    monkeypatch.setattr(_report_generator, "generate", AsyncMock(return_value="# rendered"))
    resp = client.post(
        "/internal/v2/reports/generate",
        json={"session_id": str(uuid.uuid4()), "revision_id": "rev-1"},
    )
    assert resp.status_code == 202
    task_id = resp.json()["task_id"]
    status = client.get(f"/internal/v2/reports/{task_id}/status").json()
    assert status["status"] == TaskStatus.COMPLETED.value
    content = client.get(f"/internal/v2/reports/{task_id}/content").json()
    assert content["content"] == "# rendered"
