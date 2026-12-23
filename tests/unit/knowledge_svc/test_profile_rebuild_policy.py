"""T0.3 profile_rebuild 来源与人工确认保护策略测试。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from reqradar.knowledge_svc.application import submit as submit_module
from reqradar.knowledge_svc.application.principal import PrincipalContext
from reqradar.knowledge_svc.application.submit import (
    _default_origin,
    _effective_lax_mode,
)


def _principal(caller_service: str = "api-service") -> PrincipalContext:
    return PrincipalContext(
        actor_id="user-1",
        role="pm",
        project_scope=frozenset({uuid.uuid4()}),
        caller_service=caller_service,
        lax_mode=True,
    )


def test_profile_rebuild_origin_is_always_scan():
    p = _principal("api-service")
    assert _default_origin(p, "profile_rebuild") == "scan"
    assert _default_origin(p, "submit_knowledge") == "user"
    assert _default_origin(p, "sync_requirement") == "import"


@pytest.mark.asyncio
async def test_effective_lax_disabled_for_human_verified_update(monkeypatch):
    node_id = uuid.uuid4()
    prepared = [
        {
            "item_type": "node",
            "action": "update",
            "payload": {"node_id": str(node_id)},
        }
    ]

    async def _nodes(*_args, **_kwargs):
        return [SimpleNamespace(quality={"human_verified": True})]

    monkeypatch.setattr(submit_module, "get_nodes_by_ids", _nodes)
    assert (
        await _effective_lax_mode(
            AsyncMock(),
            prepared,
            batch_type="profile_rebuild",
            principal_lax=True,
        )
        is False
    )


@pytest.mark.asyncio
async def test_effective_lax_enabled_for_non_human_verified_update(monkeypatch):
    node_id = uuid.uuid4()
    prepared = [
        {
            "item_type": "node",
            "action": "update",
            "payload": {"node_id": str(node_id)},
        }
    ]

    async def _nodes(*_args, **_kwargs):
        return [SimpleNamespace(quality={"human_verified": False})]

    monkeypatch.setattr(submit_module, "get_nodes_by_ids", _nodes)
    assert (
        await _effective_lax_mode(
            AsyncMock(),
            prepared,
            batch_type="profile_rebuild",
            principal_lax=True,
        )
        is True
    )


@pytest.mark.asyncio
async def test_effective_lax_keeps_other_batch_types_unchanged(monkeypatch):
    prepared = [
        {
            "item_type": "node",
            "action": "update",
            "payload": {"node_id": str(uuid.uuid4())},
        }
    ]

    async def _nodes(*_args, **_kwargs):
        return [SimpleNamespace(quality={"human_verified": True})]

    monkeypatch.setattr(submit_module, "get_nodes_by_ids", _nodes)
    assert (
        await _effective_lax_mode(
            AsyncMock(),
            prepared,
            batch_type="update_node",
            principal_lax=True,
        )
        is True
    )
    assert (
        await _effective_lax_mode(
            AsyncMock(),
            prepared,
            batch_type="profile_rebuild",
            principal_lax=False,
        )
        is False
    )
