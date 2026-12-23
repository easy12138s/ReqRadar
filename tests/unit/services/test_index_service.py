"""Index Service 单元测试。"""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient


@pytest.fixture
def app():
    from services.index.app import app

    app.state.checkpoints = {}
    return app


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-Internal-API-Key": "dev-internal-key"},
    ) as c:
        yield c


class TestIndexHealth:
    @pytest.mark.anyio
    async def test_health(self, client):
        resp = await client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"


class TestIndexAPIKey:
    @pytest.mark.anyio
    async def test_no_key_returns_401(self, app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            resp = await c.get(
                "/internal/v2/memory/query",
                params={"project_id": "p1", "query": "test"},
            )
            assert resp.status_code == 401


class TestMemoryQuery:
    @pytest.mark.anyio
    async def test_legacy_knowledge_routes_removed(self, client):
        for path in (
            "/internal/v2/memory/query",
            "/internal/v2/knowledge/query",
            "/internal/v2/knowledge/append",
            "/internal/v2/links/create",
        ):
            method = client.post if path.endswith(("/append", "/create")) else client.get
            resp = await method(path, params={"project_id": "p1"})
            assert resp.status_code == 404, path


class TestCodeGraphRoutes:
    @pytest.mark.anyio
    async def test_legacy_graph_routes_removed(self, client):
        resp = await client.get(
            "/internal/v2/graph/neighbors",
            params={"project_id": "p1", "node_id": "n1"},
        )
        assert resp.status_code == 404
