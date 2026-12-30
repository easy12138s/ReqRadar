"""Requirement 投影同步自动审批单元测试。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from reqradar.knowledge_svc.application import requirements as req_app
from reqradar.knowledge_svc.application.principal import PrincipalContext


@pytest.mark.asyncio
async def test_sync_requirement_auto_approve_via_outbox(monkeypatch):
    project_id = uuid.uuid4()
    principal = PrincipalContext(
        actor_id="system:analysis-outbox",
        role="service",
        project_scope=frozenset({project_id}),
        caller_service="cognitive-rt",
    )
    session = AsyncMock()
    batch_id = uuid.uuid4()
    approved_batch = SimpleNamespace(conflict_hint={"has_conflict": False}, items=[])

    monkeypatch.setattr(req_app, "_find_projection", AsyncMock(return_value=None))
    monkeypatch.setattr(req_app, "_build_sync_replay_result", AsyncMock(return_value=None))
    monkeypatch.setattr(
        req_app,
        "submit_knowledge",
        AsyncMock(
            return_value={
                "status": "pending_review",
                "batch_id": str(batch_id),
                "decision": None,
            }
        ),
    )
    review = AsyncMock(return_value=approved_batch)
    monkeypatch.setattr(req_app, "review_approve", review)
    monkeypatch.setattr(req_app, "collect_created_node_ids", lambda _batch: [])
    monkeypatch.setattr(
        req_app,
        "approval_result_to_dict",
        lambda batch, decision=None, conflict_hint=None: {
            "status": "approved",
            "decision": decision,
            "batch_id": str(batch_id),
        },
    )

    result = await req_app.sync_requirement(
        session,
        principal=principal,
        project_id=project_id,
        operation_id="op-sync-auto",
        external_id="release-1",
        requirement={"title": "需求", "content": "正文", "priority": "P1", "module": "general"},
        auto_approve=True,
        graph_store=object(),
        embedding_client=object(),
        vector_searcher=object(),
    )
    assert review.await_count == 1
    assert review.await_args.kwargs["batch_id"] == batch_id
    assert review.await_args.kwargs["review_comment"] == "sync_requirement: auto_approved"
    assert result["status"] == "approved"
    assert result["decision"] == "auto_approved"
    session.commit.assert_awaited()


@pytest.mark.asyncio
async def test_sync_requirement_keeps_pending_without_auto_approve(monkeypatch):
    project_id = uuid.uuid4()
    principal = PrincipalContext(
        actor_id="system:requirement-sync",
        role="service",
        project_scope=frozenset({project_id}),
        caller_service="cognitive-rt",
    )
    session = AsyncMock()
    batch_id = uuid.uuid4()
    monkeypatch.setattr(req_app, "_find_projection", AsyncMock(return_value=None))
    monkeypatch.setattr(req_app, "_build_sync_replay_result", AsyncMock(return_value=None))
    monkeypatch.setattr(
        req_app,
        "submit_knowledge",
        AsyncMock(
            return_value={
                "status": "pending_review",
                "batch_id": str(batch_id),
                "decision": None,
            }
        ),
    )
    review = AsyncMock()
    monkeypatch.setattr(req_app, "review_approve", review)

    result = await req_app.sync_requirement(
        session,
        principal=principal,
        project_id=project_id,
        operation_id="op-sync-pending",
        external_id="release-2",
        requirement={"title": "需求", "content": "正文", "priority": "P1", "module": "general"},
        auto_approve=False,
        graph_store=object(),
        embedding_client=object(),
        vector_searcher=object(),
    )
    assert review.await_count == 0
    assert result["status"] == "pending_review"
    assert result["batch_id"] == str(batch_id)
