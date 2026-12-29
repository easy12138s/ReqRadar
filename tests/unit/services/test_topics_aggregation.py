"""知识主题 SQL 聚合测试。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from reqradar.knowledge_svc.application.principal import (
    AuthorizationPolicy,
    PrincipalContext,
)
from reqradar.knowledge_svc.application.stats import get_knowledge_topics


@pytest.mark.asyncio
async def test_topics_aggregation_filters_accessible_projects():
    pid = uuid.uuid4()
    other = uuid.uuid4()
    result = SimpleNamespace(all=lambda: [("glossary", 3), ("auth", 2)])
    session = AsyncMock()
    session.execute.return_value = result
    principal = PrincipalContext(actor_id="u1", role="pm", project_scope=frozenset({pid}))

    data = await get_knowledge_topics(
        session,
        principal,
        [pid, other],
        limit=10,
        policy=AuthorizationPolicy(),
    )

    assert data == {
        "items": [{"topic": "glossary", "count": 3}, {"topic": "auth", "count": 2}]
    }
    stmt, params = session.execute.await_args.args
    assert params["project_ids"] == [pid]
    assert params["limit"] == 10
    sql = str(stmt)
    assert "knowledge.knowledge_node" in sql
    assert "jsonb_array_elements_text" in sql


@pytest.mark.asyncio
async def test_topics_aggregation_empty_scope_returns_empty():
    session = AsyncMock()
    principal = PrincipalContext(actor_id="u1", role="viewer", project_scope=frozenset())
    data = await get_knowledge_topics(
        session, principal, [], limit=10, policy=AuthorizationPolicy()
    )
    assert data == {"items": []}
    session.execute.assert_not_awaited()
