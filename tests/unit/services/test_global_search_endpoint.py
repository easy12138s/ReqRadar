"""BFF 全局搜索接口单元测试（不启动完整服务）。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from services.api import app as api_app


@pytest.mark.asyncio
async def test_global_search_route_registered():
    assert any(getattr(route, "path", None) == "/api/v2/search" for route in api_app.app.routes)


@pytest.mark.asyncio
async def test_global_search_returns_grouped_projects_sessions_knowledge(monkeypatch):
    pid = str(uuid.uuid4())
    project = SimpleNamespace(
        id=uuid.UUID(pid),
        name="支付平台",
        description="统一支付",
        source_type="git",
        status="ready",
        updated_at=None,
    )
    result = MagicMock()
    result.scalars.return_value.all.return_value = [project]
    session = SimpleNamespace(execute=AsyncMock(return_value=result))

    monkeypatch.setattr(
        api_app, "_accessible_active_project_ids", AsyncMock(return_value=[pid])
    )
    monkeypatch.setattr(
        api_app,
        "service_client",
        SimpleNamespace(
            list_sessions=AsyncMock(
                return_value={
                    "sessions": [
                        {
                            "session_id": "s-1",
                            "project_id": pid,
                            "requirement_text": "统一支付登录改造",
                            "status": "COMPLETED",
                            "created_at": "2026-12-24T00:00:00Z",
                        }
                    ]
                }
            )
        ),
    )
    monkeypatch.setattr(
        api_app.knowledge_proxy,
        "search_global_knowledge",
        AsyncMock(
            return_value={
                "items": [
                    {
                        "knowledge_id": "k-1",
                        "project_id": pid,
                        "project_name": "支付平台",
                        "knowledge_type": "Requirement",
                        "topic": "登录需求",
                        "title": "登录需求",
                    }
                ],
                "degraded": False,
            }
        ),
    )

    response = await api_app.global_search(
        request=SimpleNamespace(headers={}),
        session=session,
        user={"user_id": "u1", "role": "user", "project_scope": [pid], "project_roles": {pid: "pm"}},
        q="支付",
        limit=10,
        knowledge_types=None,
    )

    assert response["counts"] == {"projects": 1, "sessions": 1, "knowledge": 1}
    assert response["projects"][0]["name"] == "支付平台"
    assert response["sessions"][0]["session_id"] == "s-1"
    assert response["knowledge"][0]["project_name"] == "支付平台"
