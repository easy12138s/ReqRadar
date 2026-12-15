"""Cognitive-RT Server 单元测试。"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from httpx import ASGITransport, AsyncClient


@pytest.fixture
def app(monkeypatch):
    from reqradar.cognitive_rt.runtime import server as server_module
    from reqradar.cognitive_rt.runtime.session_api import SessionService
    from tests.mock_llm import ScriptedLLMClient

    async def _no_background_analysis(self, **kwargs):
        return None

    monkeypatch.setattr(SessionService, "_run_analysis", _no_background_analysis)
    server_module._service._sessions.clear()
    server_module.app.state.llm_client = ScriptedLLMClient()
    return server_module.app


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-Internal-API-Key": "dev-internal-key"},
    ) as c:
        yield c


class TestHealth:
    @pytest.mark.anyio
    async def test_health(self, client):
        resp = await client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"


class TestAPIKey:
    @pytest.mark.anyio
    async def test_no_key_returns_401(self, app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.get("/internal/v2/sessions/nonexistent")
            assert resp.status_code == 401


class TestCreateSession:
    @pytest.mark.anyio
    async def test_create_session(self, client):
        resp = await client.post(
            "/internal/v2/sessions",
            json={
                "project_id": "test-project",
                "user_id": "test-user",
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert "session_id" in data
        assert data["status"] in ("CREATED", "READY")


class TestGetSession:
    @pytest.mark.anyio
    async def test_get_session_not_found(self, client):
        resp = await client.get("/internal/v2/sessions/nonexistent")
        assert resp.status_code == 404
        data = resp.json()
        assert "detail" in data
        assert data["detail"]["error"]["code"] == "SESSION_NOT_FOUND"


class TestStartSession:
    @pytest.mark.anyio
    async def test_start_session(self, client):
        create_resp = await client.post(
            "/internal/v2/sessions",
            json={
                "project_id": "test-project",
                "user_id": "test-user",
            },
        )
        session_id = create_resp.json()["session_id"]
        resp = await client.post(f"/internal/v2/sessions/{session_id}/start", json={})
        assert resp.status_code == 200
        assert resp.json()["status"] == "RUNNING"


class TestSessionConfiguration:
    @pytest.mark.anyio
    async def test_start_uses_saved_requirement_and_depth(
        self, client, app, monkeypatch
    ):
        from reqradar.cognitive_rt.runtime import server as server_module
        from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT

        captured: dict = {}

        def fake_factory(**kwargs):
            captured.update(kwargs)
            return MagicMock(), app.state.llm_client, MagicMock()

        async def fake_start(*args, **kwargs):
            session_id = kwargs.get("session_id") or args[0]
            return await server_module._service.get(session_id)

        monkeypatch.setattr(server_module, "create_runner_components", fake_factory)
        monkeypatch.setattr(server_module._service, "start", fake_start)

        create_resp = await client.post(
            "/internal/v2/sessions",
            json={
                "project_id": "test-project",
                "user_id": "test-user",
                "requirement_text": DEFAULT_REQUIREMENT_TEXT,
                "config": {"depth": "quick"},
            },
        )
        session_id = create_resp.json()["session_id"]

        start_resp = await client.post(
            f"/internal/v2/sessions/{session_id}/start", json={}
        )
        assert start_resp.status_code == 200
        assert captured["requirement_text"] == DEFAULT_REQUIREMENT_TEXT
        assert captured["config"]["depth"] == "quick"
        assert captured["llm_client"] is app.state.llm_client

    @pytest.mark.anyio
    async def test_session_response_contains_requirement_config_and_report_fields(
        self, client
    ):
        from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT

        create_resp = await client.post(
            "/internal/v2/sessions",
            json={
                "project_id": "test-project",
                "user_id": "test-user",
                "requirement_text": DEFAULT_REQUIREMENT_TEXT,
                "config": {"depth": "quick"},
            },
        )
        assert create_resp.status_code == 201
        data = create_resp.json()
        assert data["requirement_text"] == DEFAULT_REQUIREMENT_TEXT
        assert data["config"]["depth"] == "quick"
        assert data["config"]["requirement_text"] == DEFAULT_REQUIREMENT_TEXT
        assert data["error_message"] is None
        assert data["report_data"] is None
        assert data["total_reasoning_steps"] == 0
        assert data["total_tool_calls"] == 0



class TestCancelSession:
    @pytest.mark.anyio
    async def test_cancel_ready_session(self, client):
        create_resp = await client.post(
            "/internal/v2/sessions",
            json={
                "project_id": "test-project",
                "user_id": "test-user",
            },
        )
        session_id = create_resp.json()["session_id"]
        resp = await client.post(f"/internal/v2/sessions/{session_id}/cancel")
        assert resp.status_code == 202


class TestEvidence:
    @pytest.mark.anyio
    async def test_get_evidence_empty(self, client):
        create_resp = await client.post(
            "/internal/v2/sessions",
            json={
                "project_id": "test-project",
                "user_id": "test-user",
            },
        )
        session_id = create_resp.json()["session_id"]
        resp = await client.get(f"/internal/v2/sessions/{session_id}/evidence")
        assert resp.status_code == 200
        data = resp.json()
        assert "items" in data
        assert data["items"] == []

    @pytest.mark.anyio
    async def test_get_evidence_not_found(self, client):
        resp = await client.get("/internal/v2/sessions/nonexistent/evidence")
        assert resp.status_code == 404


class TestDimensions:
    @pytest.mark.anyio
    async def test_get_dimensions(self, client):
        create_resp = await client.post(
            "/internal/v2/sessions",
            json={
                "project_id": "test-project",
                "user_id": "test-user",
            },
        )
        session_id = create_resp.json()["session_id"]
        resp = await client.get(f"/internal/v2/sessions/{session_id}/dimensions")
        assert resp.status_code == 200
        data = resp.json()
        assert "dimensions" in data

    @pytest.mark.anyio
    async def test_get_dimensions_not_found(self, client):
        resp = await client.get("/internal/v2/sessions/nonexistent/dimensions")
        assert resp.status_code == 404


class TestCheckpoints:
    @pytest.mark.anyio
    async def test_create_checkpoint(self, client):
        create_resp = await client.post(
            "/internal/v2/sessions",
            json={
                "project_id": "test-project",
                "user_id": "test-user",
            },
        )
        session_id = create_resp.json()["session_id"]
        await client.post(f"/internal/v2/sessions/{session_id}/start", json={})
        resp = await client.post(f"/internal/v2/sessions/{session_id}/checkpoint")
        assert resp.status_code == 200
        assert "checkpoint_id" in resp.json()


class TestEvents:
    @pytest.mark.anyio
    async def test_get_events(self, client):
        create_resp = await client.post(
            "/internal/v2/sessions",
            json={
                "project_id": "test-project",
                "user_id": "test-user",
            },
        )
        session_id = create_resp.json()["session_id"]
        resp = await client.get(f"/internal/v2/sessions/{session_id}/events")
        assert resp.status_code == 200
        data = resp.json()
        assert "events" in data
