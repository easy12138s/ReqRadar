"""T0.2 画像组合读取与派生统计降级测试。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from services.api import knowledge_proxy, project_profile


def _project() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        profile_data={"schema_version": 2, "modules": [], "scan_meta": {"warnings": []}},
    )


@pytest.mark.asyncio
async def test_compose_degrades_when_knowledge_unavailable(monkeypatch):
    async def _boom(*_args, **_kwargs):
        raise RuntimeError("knowledge down")

    monkeypatch.setattr(knowledge_proxy, "get_knowledge_profile", _boom)
    monkeypatch.setattr(knowledge_proxy, "project_knowledge_stats", _boom)
    monkeypatch.setattr(knowledge_proxy, "module_knowledge_counts", _boom)

    result = await project_profile.compose_project_profile(None, {"user_id": "u1"}, _project())

    assert result["knowledge_profile"] is None
    assert result["derived"]["health"] is None
    assert result["derived"]["module_knowledge_counts"] == {}
    assert "knowledge_stats unavailable" in result["warnings"]
    assert "module_knowledge_counts unavailable" in result["warnings"]
    assert result["scan"]["schema_version"] == 2


@pytest.mark.asyncio
async def test_compose_builds_derived_health_score(monkeypatch):
    async def _profile(*_args, **_kwargs):
        return None

    async def _stats(*_args, **_kwargs):
        return {
            "project_id": "p1",
            "total": 4,
            "approved": 4,
            "by_freshness": {"active": 3, "stale": 1},
        }

    async def _counts(*_args, **_kwargs):
        return {"api": 2}

    monkeypatch.setattr(knowledge_proxy, "get_knowledge_profile", _profile)
    monkeypatch.setattr(knowledge_proxy, "project_knowledge_stats", _stats)
    monkeypatch.setattr(knowledge_proxy, "module_knowledge_counts", _counts)

    result = await project_profile.compose_project_profile(None, {"user_id": "u1"}, _project())

    assert result["derived"]["health"] == {
        "total": 4,
        "active": 3,
        "historical": 0,
        "stale": 1,
        "conflicted": 0,
        "score": 75,
    }
    assert result["derived"]["module_knowledge_counts"] == {"api": 2}
    assert result["warnings"] == []
