"""Cognitive-RT Server 单元测试。"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import httpx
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
    async def test_start_uses_saved_requirement_and_depth(self, client, app, monkeypatch):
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

        start_resp = await client.post(f"/internal/v2/sessions/{session_id}/start", json={})
        assert start_resp.status_code == 200
        assert captured["requirement_text"] == DEFAULT_REQUIREMENT_TEXT
        assert captured["config"]["depth"] == "quick"
        assert captured["llm_client"] is app.state.llm_client

    @pytest.mark.anyio
    async def test_start_binds_requirement_retrieval_context(self, client, app, monkeypatch):
        from reqradar.cognitive_rt.runtime import server as server_module

        captured: dict = {}
        retrieval_calls: list[dict] = []

        async def fake_docs(project_id, **kwargs):
            retrieval_calls.append({"project_id": project_id, **kwargs})
            return [
                {
                    "raw_context_id": "raw-1",
                    "filename": "附件.md",
                    "content_hash": "hash-1",
                    "role": "attachment",
                    "chunks": [{"content": "附件资料", "section_path": "附件"}],
                }
            ]

        def fake_factory(**kwargs):
            captured.update(kwargs)
            return MagicMock(), app.state.llm_client, MagicMock()

        async def fake_start(*args, **kwargs):
            session_id = kwargs.get("session_id") or args[0]
            return await server_module._service.get(session_id)

        monkeypatch.setattr(server_module._service, "get_analysis_documents", fake_docs)
        monkeypatch.setattr(server_module, "create_runner_components", fake_factory)
        monkeypatch.setattr(server_module._service, "start", fake_start)

        create_resp = await client.post(
            "/internal/v2/sessions",
            json={
                "project_id": "test-project",
                "user_id": "test-user",
                "requirement_text": "必须支持医保限流",
                "config": {
                    "depth": "quick",
                    "raw_context_ids": ["raw-attach"],
                    "analysis_focus": "重点评估退费影响",
                    "requirement_inputs": [
                        {
                            "kind": "published",
                            "release_id": 7,
                            "release_code": "REQ-1",
                            "version": 2,
                            "title": "医保限流",
                            "selected_chunks": [
                                {
                                    "position": 0,
                                    "section_path": "规则",
                                    "content": "医保限流规则",
                                }
                            ],
                        }
                    ],
                },
            },
        )
        session_id = create_resp.json()["session_id"]
        start_resp = await client.post(f"/internal/v2/sessions/{session_id}/start", json={})
        assert start_resp.status_code == 200
        call = retrieval_calls[0]
        assert call["project_id"] == "test-project"
        assert call["raw_context_ids"] == ["raw-attach"]
        assert "requirement_raw_context_ids" not in call
        assert "医保限流规则" in call["query"]
        assert "重点评估退费影响" in call["query"]
        assert captured["project_documents"][0]["raw_context_id"] == "raw-1"
        assert "## 需求来源：医保限流（REQ-1 v2）" in captured["requirement_text"]
        assert "医保限流规则" in captured["requirement_text"]
        assert "重点评估退费影响" in captured["requirement_text"]
        session_resp = await client.get(f"/internal/v2/sessions/{session_id}")
        assert session_resp.json()["requirement_text"] == "必须支持医保限流"

    @pytest.mark.anyio
    async def test_start_appends_confirmed_requirement_code_evidence(self, client, app, monkeypatch):
        from reqradar.cognitive_rt.runtime import server as server_module

        captured: dict = {}

        async def fake_docs(project_id, **kwargs):
            return [
                {
                    "raw_context_id": "raw-1",
                    "filename": "附件.md",
                    "content_hash": "hash-1",
                    "role": "attachment",
                    "chunks": [{"content": "附件资料", "section_path": "附件"}],
                }
            ]

        async def fake_evidence(project_id, release_ids, **kwargs):
            assert release_ids == [7]
            return [
                {
                    "requirement_node_id": "req-1",
                    "requirement_key": "REL-1:v2",
                    "provenance": "confirmed_requirement_asset",
                    "stale": True,
                    "asset": {
                        "node_id": "asset-1",
                        "title": "verify_token",
                        "code_ref": {
                            "file_path": "pkg/auth.py",
                            "line_start": 1,
                            "line_end": 30,
                        },
                    },
                    "code_binding": {
                        "status": "stale",
                        "stale": True,
                        "reason": "content_hash_mismatch",
                    },
                    "code_module": {
                        "file_path": "pkg/auth.py",
                        "line_start": 1,
                        "line_end": 30,
                    },
                    "commits": [
                        {"commit_hash": "abcdef123456", "summary": "fix login", "author": "Alice"}
                    ],
                }
            ]

        class FakeAgent:
            project_documents_text = ""

        def fake_factory(**kwargs):
            captured.update(kwargs)
            agent = FakeAgent()
            return agent, app.state.llm_client, MagicMock()

        async def fake_start(*args, **kwargs):
            session_id = kwargs.get("session_id") or args[0]
            return await server_module._service.get(session_id)

        monkeypatch.setattr(server_module._service, "get_analysis_documents", fake_docs)
        monkeypatch.setattr(server_module._service, "get_requirement_code_evidence", fake_evidence)
        monkeypatch.setattr(server_module, "create_runner_components", fake_factory)
        monkeypatch.setattr(server_module._service, "start", fake_start)

        create_resp = await client.post(
            "/internal/v2/sessions",
            json={
                "project_id": "test-project",
                "user_id": "test-user",
                "requirement_text": "登录需求原文",
                "config": {
                    "depth": "quick",
                    "requirement_inputs": [
                        {
                            "kind": "published",
                            "release_id": 7,
                            "release_code": "REL-1",
                            "version": 2,
                            "title": "登录",
                            "selected_chunks": [
                                {
                                    "position": 0,
                                    "section_path": "正文",
                                    "content": "登录需求原文",
                                }
                            ],
                        }
                    ],
                },
            },
        )
        session_id = create_resp.json()["session_id"]
        start_resp = await client.post(f"/internal/v2/sessions/{session_id}/start", json={})
        assert start_resp.status_code == 200
        # 主需求来自输入快照；附件与代码证据在返回 agent 上追加，不覆盖需求正文
        assert "登录需求原文" in captured["requirement_text"]
        assert captured["project_documents"][0]["chunks"][0]["content"] == "附件资料"
        from reqradar.cognitive_rt.runtime import server as server_module_again

        started = server_module_again._service._sessions[session_id]
        agent = getattr(started, "agent", None)
        if agent is not None:
            assert "附件资料" in getattr(agent, "project_documents_text", "")
            assert "待复核" in getattr(agent, "project_documents_text", "")
            assert len(getattr(agent, "requirement_code_evidence", [])) == 1

    @pytest.mark.anyio
    async def test_session_response_contains_requirement_config_and_report_fields(self, client):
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

    @pytest.mark.anyio
    async def test_get_evidence_paginates_beyond_200_and_returns_total(self, client):
        from datetime import UTC, datetime
        from types import SimpleNamespace

        from reqradar.cognitive_rt.runtime import server as server_module
        from reqradar.cognitive_rt.runtime.session_api import SessionService
        from reqradar.kernel.enums import EventLevel, EventType

        create_resp = await client.post(
            "/internal/v2/sessions",
            json={"project_id": "test-project", "user_id": "test-user"},
        )
        session_id = create_resp.json()["session_id"]
        for index in range(250):
            server_module._service._publisher.publish(
                session_id=session_id,
                event_type=EventType.EVIDENCE_ADDED,
                event_level=EventLevel.COGNITIVE,
                producer="test",
                payload={
                    "evidence_id": f"ev-{index}",
                    "evidence_type": "inference",
                    "content": f"content-{index}",
                    "created_at": "2026-01-01T00:00:00+00:00",
                },
            )

        first = await client.get(f"/internal/v2/sessions/{session_id}/evidence?limit=200&offset=0")
        assert first.status_code == 200
        first_data = first.json()
        assert first_data["total"] == 250
        assert len(first_data["items"]) == 200
        assert first_data["items"][0]["created_at"] == "2026-01-01T00:00:00+00:00"

        second = await client.get(f"/internal/v2/sessions/{session_id}/evidence?limit=200&offset=200")
        second_data = second.json()
        assert second_data["total"] == 250
        assert len(second_data["items"]) == 50
        assert second_data["items"][0]["evidence_id"] == "ev-200"

        row = SimpleNamespace(
            id="row-1",
            type="code_evidence",
            content="c",
            source_uri="file.py",
            confidence_level="high",
            confidence_score=0.9,
            dimension_refs=["impact"],
            status="verified",
            detail={},
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        payload = SessionService._evidence_row_to_payload(row)
        assert payload["created_at"] == "2026-01-01T00:00:00+00:00"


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


class TestOpenAINormalization:
    @pytest.mark.anyio
    async def test_openai_tool_response_is_normalized(self):
        from reqradar.cognitive_rt.cognition.llm_client import LiteLLMClient
        from tests.mock_llm import AUTH_FILE_SENTINEL

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-mock",
                    "object": "chat.completion",
                    "model": "mock-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "reasoning_content": "先读取 auth.py 再继续分析",
                                "tool_calls": [
                                    {
                                        "id": "call_read_auth_file",
                                        "type": "function",
                                        "function": {
                                            "name": "read_file",
                                            "arguments": json.dumps({"path": "auth.py"}),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 12,
                        "completion_tokens": 4,
                        "total_tokens": 16,
                    },
                },
            )

        client = LiteLLMClient(api_key="test", base_url="http://mock/v1", max_retries=1)
        client._client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="http://mock/v1",
        )
        try:
            result = await client.complete_with_tools(
                [{"role": "user", "content": "步骤 1/10"}],
                [
                    {
                        "type": "function",
                        "function": {
                            "name": "read_file",
                            "description": "读取文件",
                            "parameters": {"type": "object", "properties": {}},
                        },
                    }
                ],
            )
        finally:
            await client.close()

        assert result["content"] is None
        assert len(result["tool_calls"]) == 1
        tool_call = result["tool_calls"][0]
        assert tool_call["id"] == "call_read_auth_file"
        assert tool_call["name"] == "read_file"
        assert "auth.py" in tool_call["arguments"]
        assert result["assistant_message"]["tool_calls"][0]["function"]["name"] == "read_file"
        assert result["assistant_message"]["reasoning_content"] == "先读取 auth.py 再继续分析"
        assert result["tokens"] == 16
        assert AUTH_FILE_SENTINEL

    @pytest.mark.anyio
    async def test_reasoning_effort_injected_from_env(self, monkeypatch):
        from reqradar.cognitive_rt.cognition.llm_client import LiteLLMClient

        monkeypatch.setenv("LLM_REASONING_EFFORT", "medium")
        monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured.update(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"role": "assistant", "content": "pong"}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                },
            )

        client = LiteLLMClient(api_key="test", base_url="http://mock/v1", max_retries=1)
        client._client = httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="http://mock/v1",
        )
        try:
            content = await client.complete([{"role": "user", "content": "ping"}])
        finally:
            await client.close()

        assert content == "pong"
        assert captured["reasoning_effort"] == "medium"
        assert captured["max_tokens"] == 8192

    @pytest.mark.anyio
    async def test_runtime_settings_apply_updates_model_base_url_and_limits(self):
        from reqradar.cognitive_rt.cognition.llm_client import LiteLLMClient

        client = LiteLLMClient(api_key="test", base_url="http://env/v1", max_retries=1)
        await client.apply_runtime_settings(
            {
                "llm.model": "DB-Model",
                "llm.base_url": "http://db/v1",
                "llm.temperature": "0.3",
                "llm.max_tokens": "4096",
            }
        )
        assert client._model == "DB-Model"
        assert client._base_url == "http://db/v1"
        assert client._default_max_tokens == 4096
        assert client._default_temperature == 0.3


class TestCompletedSessionReads:
    @pytest.mark.anyio
    async def test_completed_session_can_read_evidence_dimensions_and_report_data(
        self, client, app, runtime_pg, seed_project, completed_runtime_agent
    ):
        from reqradar.cognitive_rt.runtime import server as server_module
        from tests.mock_llm import DEFAULT_REQUIREMENT_TEXT, EXPECTED_REPORT_DATA

        service = server_module._service
        factory = runtime_pg["async_factory"]
        service.set_db_session_factory(factory)
        service.set_sync_db_session_factory(runtime_pg["sync_factory"])
        project_id = await seed_project(factory, name="server-completed")

        try:
            create_resp = await client.post(
                "/internal/v2/sessions",
                json={
                    "project_id": project_id,
                    "user_id": "test-user",
                    "requirement_text": DEFAULT_REQUIREMENT_TEXT,
                    "config": {"depth": "quick"},
                },
            )
            assert create_resp.status_code == 201
            session_id = create_resp.json()["session_id"]

            sm = await service._get(session_id)
            sm.state.last_checkpoint_version = 1
            await service._finalize_completed_session(
                session_id, completed_runtime_agent, EXPECTED_REPORT_DATA
            )
            await service._publisher.drain()
            service._sessions.clear()

            session_resp = await client.get(f"/internal/v2/sessions/{session_id}")
            assert session_resp.status_code == 200
            session_data = session_resp.json()
            assert session_data["status"] == "COMPLETED"
            assert session_data["requirement_text"] == DEFAULT_REQUIREMENT_TEXT
            assert session_data["report_data"] == EXPECTED_REPORT_DATA
            assert session_data["total_reasoning_steps"] == 3
            assert session_data["total_tool_calls"] == 1
            assert session_data["last_checkpoint_version"] == 1

            evidence_resp = await client.get(f"/internal/v2/sessions/{session_id}/evidence")
            assert evidence_resp.status_code == 200
            evidence_items = evidence_resp.json()["items"]
            assert len(evidence_items) == 1
            assert evidence_items[0]["evidence_id"] == "ev-001"
            assert evidence_items[0]["evidence_type"] == "code_evidence"
            assert "auth.py" in evidence_items[0]["content"]

            dimensions_resp = await client.get(f"/internal/v2/sessions/{session_id}/dimensions")
            assert dimensions_resp.status_code == 200
            # v1.3: 七维度已废弃，兼容端点返回空集合
            assert dimensions_resp.json()["dimensions"] == {}
            assert dimensions_resp.json().get("dimension_evidence") == {}

            # 分析完成只产出报告/知识候选，不发布需求版本或 Requirement 节点
            import uuid

            from sqlalchemy import select

            from reqradar.kernel.models import KnowledgeOutbox, RequirementRelease

            async with factory() as db_session:
                releases = (
                    await db_session.execute(
                        select(RequirementRelease).where(
                            RequirementRelease.project_id == uuid.UUID(project_id)
                        )
                    )
                ).scalars().all()
                assert releases == []
                outbox = (
                    await db_session.execute(
                        select(KnowledgeOutbox).where(
                            KnowledgeOutbox.project_id == uuid.UUID(project_id)
                        )
                    )
                ).scalars().all()
                assert not any(
                    isinstance(row.payload, dict)
                    and row.payload.get("batch_type") == "sync_requirement"
                    for row in outbox
                )
        finally:
            service._sessions.clear()
            service.set_db_session_factory(None)
            service.set_sync_db_session_factory(None)
