"""Output Service 集成测试 — 报告生成 / 状态查询 / 最新报告 / 模板重载 / 内容获取。"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from reqradar.kernel.enums import TaskStatus
from services.output.app import _task_store, app


@pytest.fixture()
def client():
    with TestClient(app, headers={"X-Internal-API-Key": "dev-internal-key"}) as c:
        yield c


def _generate(client: TestClient, session_id: str | None = None, **kwargs) -> dict:
    payload = {"session_id": session_id or str(uuid.uuid4()), **kwargs}
    resp = client.post("/internal/v2/reports/generate", json=payload)
    assert resp.status_code == 202
    return resp.json()


def _generate_and_complete(client: TestClient, session_id: str | None = None, **kwargs) -> dict:
    data = _generate(client, session_id, **kwargs)
    task_id = data["task_id"]
    resp = client.get(f"/internal/v2/reports/{task_id}/status")
    assert resp.status_code == 200
    return resp.json()


class TestHealth:
    def test_health_endpoint(self, client: TestClient):
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["service"] == "output"


class TestReportGeneration:
    def test_generate_returns_202(self, client: TestClient):
        resp = client.post(
            "/internal/v2/reports/generate",
            json={"session_id": str(uuid.uuid4())},
        )
        assert resp.status_code == 202
        assert "task_id" in resp.json()

    def test_generate_response_fields(self, client: TestClient):
        data = _generate(client)
        assert "task_id" in data
        assert data["status"] == TaskStatus.PENDING.value
        assert "estimated_duration_ms" in data
        assert isinstance(data["estimated_duration_ms"], int)

    def test_generate_with_format(self, client: TestClient):
        data = _generate(client, output_format="html")
        assert data["estimated_duration_ms"] == 8000

    def test_generate_with_template_id(self, client: TestClient):
        template_id = str(uuid.uuid4())
        data = _generate(client, template_id=template_id)
        assert "task_id" in data


class TestReportStatus:
    def test_status_queued(self, client: TestClient):
        data = _generate(client)
        task_id = data["task_id"]
        resp = client.get(f"/internal/v2/reports/{task_id}/status")
        assert resp.status_code == 200
        assert resp.json()["status"] in (
            TaskStatus.PENDING.value,
            TaskStatus.RUNNING.value,
            TaskStatus.COMPLETED.value,
        )

    def test_status_completed(self, client: TestClient):
        result = _generate_and_complete(client)
        assert result["status"] == TaskStatus.COMPLETED.value

    def test_status_not_found(self, client: TestClient):
        fake_id = str(uuid.uuid4())
        resp = client.get(f"/internal/v2/reports/{fake_id}/status")
        assert resp.status_code == 404

    def test_status_completed_fields(self, client: TestClient):
        result = _generate_and_complete(client)
        assert "output_uri" in result
        assert "format" in result
        assert "size_bytes" in result
        assert "completed_at" in result


class TestLatestReport:
    def test_latest_no_report(self, client: TestClient):
        session_id = str(uuid.uuid4())
        resp = client.get(f"/internal/v2/reports/{session_id}/latest")
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_id"] == session_id
        assert data["reports"] == []

    def test_latest_after_generate(self, client: TestClient):
        session_id = str(uuid.uuid4())
        _generate_and_complete(client, session_id)
        resp = client.get(f"/internal/v2/reports/{session_id}/latest")
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_id"] == session_id
        assert data["output_uri"] is not None

    def test_latest_returns_most_recent(self, client: TestClient):
        session_id = str(uuid.uuid4())
        _generate_and_complete(client, session_id, output_format="markdown")
        _generate_and_complete(client, session_id, output_format="html")
        resp = client.get(f"/internal/v2/reports/{session_id}/latest")
        assert resp.status_code == 200
        data = resp.json()
        assert data["format"] == "html"


class TestTemplateReload:
    def test_reload_templates(self, client: TestClient):
        resp = client.post("/internal/v2/reports/reload-templates")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

    def test_reload_returns_count(self, client: TestClient):
        resp = client.post("/internal/v2/reports/reload-templates")
        data = resp.json()
        assert "templates_loaded" in data
        assert isinstance(data["templates_loaded"], int)
        assert data["templates_loaded"] > 0

    def test_default_template_key_is_loadable(self, client: TestClient):
        import services.output.app as output_module

        generator = output_module._report_generator
        assert generator is not None
        generator.load_templates()
        assert "default" in generator._templates
        rendered = generator._generate_from_template("sess-1", None, "markdown")
        assert "# 需求分析报告" in rendered


class TestReportContent:
    def test_content_after_complete(self, client: TestClient):
        session_id = str(uuid.uuid4())
        data = _generate(client, session_id)
        task_id = data["task_id"]
        _generate_and_complete(client, session_id)
        resp = client.get(f"/internal/v2/reports/{task_id}/content")
        assert resp.status_code == 200
        result = resp.json()
        assert result["task_id"] == task_id
        assert "content" in result
        assert len(result["content"]) > 0

    def test_content_not_ready(self, client: TestClient):
        from services.output.app import ReportTask

        task = ReportTask(
            task_id="pending-task",
            session_id="sess",
            status=TaskStatus.RUNNING.value,
        )
        _task_store._tasks[task.task_id] = task
        resp = client.get(f"/internal/v2/reports/{task.task_id}/content")
        assert resp.status_code == 400


class TestTaskStoreBoundsAndPersistence:
    def test_cache_eviction_keeps_running_tasks(self):
        from services.output.app import ReportTask, TaskStore

        store = TaskStore(max_cached_tasks=2)
        running = ReportTask(task_id="running", session_id="s1", status=TaskStatus.RUNNING.value)
        completed_old = ReportTask(
            task_id="done-1", session_id="s1", status=TaskStatus.COMPLETED.value
        )
        completed_new = ReportTask(
            task_id="done-2", session_id="s1", status=TaskStatus.COMPLETED.value
        )
        store._cache_task(running)
        store._cache_task(completed_old)
        store._cache_task(completed_new)
        assert "running" in store._tasks
        assert len(store._tasks) <= 2
        assert "done-1" not in store._tasks

    @pytest.mark.asyncio
    async def test_pg_fallback_for_evicted_task_status_and_content(self, runtime_pg):
        from services.output.app import ReportTask, TaskStore

        store = TaskStore(runtime_pg["sync_factory"], max_cached_tasks=1)
        task = ReportTask(
            task_id="persisted-task",
            session_id="session-persisted",
            status=TaskStatus.COMPLETED.value,
            content="完整报告正文",
            size_bytes=18,
            output_uri="memory://reports/session-persisted/persisted-task.md",
        )
        await store.update(task)
        store.clear()

        status_task = await store.get_for_status("persisted-task")
        assert status_task is not None
        assert status_task.status == TaskStatus.COMPLETED.value
        content_task = await store.get_for_content("persisted-task")
        assert content_task is not None
        assert content_task.content == "完整报告正文"
        latest = await store.get_latest_for_session_or_load("session-persisted")
        assert latest is not None
        assert latest.task_id == "persisted-task"


class TestSavedReportRendering:
    def test_generate_renders_saved_report_without_second_llm_call(
        self, client: TestClient, monkeypatch
    ):
        from unittest.mock import AsyncMock

        import services.output.app as output_module
        from tests.mock_llm import EXPECTED_REPORT_DATA

        generator = output_module._report_generator
        assert generator is not None

        async def fake_fetch_session_data(session_id: str):
            return (
                {
                    "session_id": session_id,
                    "status": "COMPLETED",
                    "report_data": EXPECTED_REPORT_DATA,
                },
                [],
                [],
            )

        monkeypatch.setattr(generator, "_fetch_session_data", fake_fetch_session_data)
        monkeypatch.setattr(
            generator._llm_client,
            "complete",
            AsyncMock(return_value="second llm call must not happen"),
        )

        data = _generate(client, "saved-report-session")
        task_id = data["task_id"]
        status = client.get(f"/internal/v2/reports/{task_id}/status").json()
        assert status["status"] == TaskStatus.COMPLETED.value

        content = client.get(f"/internal/v2/reports/{task_id}/content").json()["content"]
        assert "邮箱登录需求分析" in content
        assert "邮箱登录" in content
        generator._llm_client.complete.assert_not_called()


class TestReportFieldNormalization:
    def test_saved_report_fills_missing_meta_and_evidence_fields(self, client: TestClient, monkeypatch):
        import services.output.app as output_module
        from reqradar.output_svc.report import _INLINE_FALLBACK_TEMPLATE, ReportRenderer

        report_data = {
            "requirement_title": "FAQ 分析",
            "timestamp": "未提供生成时间；以需求编号 E2E-001 标识本次分析",
            "risk_level": "high",
            "priority": "high",
            "impact_domains": [{"domain": "客服"}],
            "impact_modules": [{"path": "services/faq.py"}],
            # LLM 回到旧字段名时也应归一化展示
            "evidence_items": [
                {
                    "type": "report",
                    "content": " 7 天内无理由退货",
                    "confidence": "high",
                }
            ],
        }
        renderer = ReportRenderer(render_template_str=_INLINE_FALLBACK_TEMPLATE)
        content = renderer.render_from_data(report_data)
        assert "| 报告概况 |" in content or "## 报告概况" in content
        assert "用户需求描述" in content
        assert "客服、services/faq.py" in content
        assert "| 高 |" in content or "| 高 " in content
        assert "7 天内无理由退货" in content
        assert "| report | 未知来源 |" in content
        assert "未提供生成时间" not in content

        generator = output_module._report_generator
        assert generator is not None

        async def fake_fetch_session_data(session_id: str):
            return (
                {
                    "session_id": session_id,
                    "status": "COMPLETED",
                    "started_at": "2026-12-24T01:00:00+00:00",
                    "requirement_text": "请基于 FAQ 梳理退换货流程",
                    "report_data": report_data,
                },
                [],
                [],
            )

        monkeypatch.setattr(generator, "_fetch_session_data", fake_fetch_session_data)
        data = _generate(client, "normalized-report-session")
        task_id = data["task_id"]
        status = client.get(f"/internal/v2/reports/{task_id}/status").json()
        assert status["status"] == TaskStatus.COMPLETED.value
        content = client.get(f"/internal/v2/reports/{task_id}/content").json()["content"]
        assert "2026-12-24T01:00:00+00:00" in content
        assert "未提供生成时间" not in content
        assert "请基于 FAQ 梳理退换货流程" in content
