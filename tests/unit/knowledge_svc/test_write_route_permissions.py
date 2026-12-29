"""knowledge-service 写路由权限加固测试。"""

from __future__ import annotations

import importlib
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from reqradar.knowledge_svc.application.principal import (
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.errors import ForbiddenError


def _router_module():
    return importlib.import_module("services.knowledge.api.router")


@pytest.mark.asyncio
async def test_freshness_reconcile_rejects_readonly_viewer(monkeypatch):
    router = _router_module()

    monkeypatch.setattr(
        router.governance_app, "reconcile_source_freshness", AsyncMock(return_value={})
    )
    pid = uuid.uuid4()
    principal = PrincipalContext(
        actor_id="viewer-1",
        role="viewer",
        project_scope=frozenset({pid}),
    )
    body = SimpleNamespace(source_revisions={}, dry_run=True, limit=10)
    with pytest.raises(ForbiddenError):
        await router.reconcile_source_freshness(
            project_id=pid,
            body=body,
            principal=principal,
            session=AsyncMock(),
            policy=AuthorizationPolicy(),
        )


@pytest.mark.asyncio
async def test_recompute_governance_rejects_readonly_service(monkeypatch):
    router = _router_module()

    monkeypatch.setattr(
        router.governance_app, "recompute_governance", AsyncMock(return_value={})
    )
    pid = uuid.uuid4()
    principal = PrincipalContext(
        actor_id="service-1",
        role="service",
        project_scope=frozenset({pid}),
        read_only=True,
    )
    body = SimpleNamespace(dry_run=False, limit=10)
    with pytest.raises(ForbiddenError):
        await router.recompute_governance(
            project_id=pid,
            body=body,
            principal=principal,
            session=AsyncMock(),
            policy=AuthorizationPolicy(),
        )


@pytest.mark.asyncio
async def test_mark_stale_without_project_scopes_service_to_its_projects(monkeypatch):
    router = _router_module()

    call = AsyncMock(return_value={"marked": 0})
    monkeypatch.setattr(router.governance_app, "mark_stale_nodes", call)
    pid = uuid.uuid4()
    principal = PrincipalContext(
        actor_id="service-1",
        role="service",
        project_scope=frozenset({pid}),
    )
    session = AsyncMock()
    await router.mark_stale_nodes(
        project_id=None,
        stale_after_days=None,
        limit=10,
        principal=principal,
        session=session,
        policy=AuthorizationPolicy(),
    )
    assert call.await_args.kwargs["project_ids"] == {pid}
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_mark_stale_rejects_readonly_service():
    router = _router_module()
    pid = uuid.uuid4()
    principal = PrincipalContext(
        actor_id="service-1",
        role="service",
        project_scope=frozenset({pid}),
        read_only=True,
    )
    with pytest.raises(ForbiddenError):
        await router.mark_stale_nodes(
            project_id=pid,
            stale_after_days=None,
            limit=10,
            principal=principal,
            session=AsyncMock(),
            policy=AuthorizationPolicy(),
        )


@pytest.mark.asyncio
async def test_create_watermark_rejects_readonly_service():
    from reqradar.knowledge_svc.application.watermarks import create_watermark

    pid = uuid.uuid4()
    principal = PrincipalContext(
        actor_id="service-1",
        role="service",
        project_scope=frozenset({pid}),
        read_only=True,
    )
    with pytest.raises(ForbiddenError):
        await create_watermark(
            AsyncMock(),
            principal,
            pid,
            "readonly-test",
            policy=AuthorizationPolicy(),
        )
