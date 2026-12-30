"""knowledge_outbox 入队/投递/重试/dead_letter/人工重投/过期清理单元测试。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from reqradar.infrastructure.knowledge import KnowledgeServiceError
from reqradar.infrastructure.knowledge_outbox import (
    claim_outbox_item,
    claim_pending_item,
    cleanup_expired_outbox,
    deliver_item,
    enqueue_outbox,
    outbox_stats,
    process_outbox_batch,
    requeue_dead_letter,
)
from reqradar.kernel.models import KnowledgeOutbox


class FakeSubmitClient:
    def __init__(self, *, error=None):
        self.error = error
        self.calls: list[dict] = []
        self.sync_calls: list[dict] = []

    async def sync_requirement(
        self,
        principal,
        *,
        project_id,
        operation_id,
        external_id,
        requirement=None,
        archived=False,
        auto_approve=False,
    ):
        self.sync_calls.append(
            {
                "principal": principal,
                "project_id": project_id,
                "operation_id": operation_id,
                "external_id": external_id,
                "requirement": requirement,
                "archived": archived,
                "auto_approve": auto_approve,
            }
        )
        if self.error is not None:
            raise self.error
        return {"batch_id": f"req-{external_id}", "status": "pending_review"}

    async def submit(
        self,
        principal,
        *,
        project_id,
        operation_id,
        items,
        batch_type="submit_knowledge",
        submission_id=None,
    ):
        self.calls.append(
            {
                "principal": principal,
                "project_id": project_id,
                "operation_id": operation_id,
                "items": items,
                "batch_type": batch_type,
            }
        )
        if self.error is not None:
            raise self.error
        return {"batch_id": f"batch-{operation_id}", "status": "pending_review"}


def _item_payload():
    return {
        "batch_type": "submit_knowledge",
        "items": [
            {
                "item_type": "node",
                "action": "create",
                "entity_type": "Glossary",
                "payload": {
                    "title": "令牌",
                    "content": "定义",
                    "properties": {"term": "令牌", "definition": "定义"},
                },
            }
        ],
    }


@pytest.mark.asyncio
async def test_enqueue_idempotent_and_claim_cas(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    async with factory() as session:
        first = await enqueue_outbox(
            session,
            project_id=pid,
            operation_id="op-1",
            payload=_item_payload(),
            session_id="not-a-uuid",
        )
        second = await enqueue_outbox(
            session, project_id=pid, operation_id="op-1", payload=_item_payload()
        )
        await session.commit()
        assert first.id == second.id
        assert first.session_id is None

    async with factory() as session:
        rows = (await session.execute(select(KnowledgeOutbox))).scalars().all()
        assert len(rows) == 1

    item1 = await claim_pending_item(factory)
    assert item1 is not None and item1.id == first.id
    assert item1.status == "processing"
    # 已被认领，第二次认领不到
    assert await claim_pending_item(factory) is None


@pytest.mark.asyncio
async def test_outbox_stats_filters_by_project(runtime_pg, seed_project):
    import uuid

    factory = runtime_pg["async_factory"]
    pid1 = await seed_project(factory)
    pid2 = await seed_project(factory)
    async with factory() as session:
        await enqueue_outbox(
            session, project_id=pid1, operation_id="stats-op-1", payload=_item_payload()
        )
        await enqueue_outbox(
            session, project_id=pid2, operation_id="stats-op-2", payload=_item_payload()
        )
        await session.commit()
        stats1 = await outbox_stats(session, project_id=uuid.UUID(pid1))
        stats_all = await outbox_stats(session)
    assert stats1["pending"] == 1
    assert stats_all["pending"] == 2


@pytest.mark.asyncio
async def test_deliver_requirement_sync_uses_requirements_sync_endpoint(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    payload = {
        "batch_type": "sync_requirement",
        "requirement_sync": {
            "external_id": "42",
            "title": "发布 v2",
            "content": "需求正文",
            "priority": "P2",
            "module": "general",
            "version": "2",
            "release_id": "42",
            "source_document_id": "doc-42",
            "acceptance_criteria": "满足限价规则",
            "related_relations": [
                {"target_node_id": "node-risk-1", "edge_type": "relates_to"}
            ],
            "supersedes_external_id": "41",
        },
        "items": [],
    }
    async with factory() as session:
        await enqueue_outbox(session, project_id=pid, operation_id="req-sync:42", payload=payload)
        await session.commit()

    client = FakeSubmitClient()
    item = await claim_pending_item(factory)
    result = await deliver_item(factory, item, client)
    assert result["status"] == "delivered"
    assert client.calls == []
    assert len(client.sync_calls) == 1
    call = client.sync_calls[0]
    assert call["external_id"] == "42"
    assert call["operation_id"] == "req-sync:42"
    assert call["requirement"]["supersedes_external_id"] == "41"
    assert call["requirement"]["source_document_id"] == "doc-42"
    assert call["requirement"]["release_id"] == "42"
    assert call["requirement"]["acceptance_criteria"] == "满足限价规则"
    assert call["requirement"]["related_relations"][0]["target_node_id"] == "node-risk-1"
    assert call["auto_approve"] is True


@pytest.mark.asyncio
async def test_deliver_requirement_sync_fallback_preserves_evidence(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    payload = {
        "batch_type": "sync_requirement",
        "items": [
            {
                "item_type": "node",
                "action": "create",
                "entity_type": "Requirement",
                "payload": {
                    "title": "旧格式需求",
                    "content": "需求正文",
                    "properties": {
                        "external_id": "77",
                        "priority": "P1",
                        "module": "billing",
                        "version": "1",
                        "source_document_id": "doc-77",
                    },
                    "tags": ["requirement"],
                    "requirement_key": "REL-77:v1",
                    "source": {
                        "origin": "import",
                        "release_id": "77",
                        "document_id": "REL-77",
                        "source_ref": "reqradar://releases/77",
                        "doc_ref": {"raw_context_id": "rc-77", "content_hash": "hash-77"},
                        "doc_refs": [{"raw_context_id": "rc-78", "content_hash": "hash-78"}],
                        "evidence": [{"evidence_id": "ev-77", "kind": "requirement_doc"}],
                    },
                },
            }
        ],
    }
    async with factory() as session:
        await enqueue_outbox(session, project_id=pid, operation_id="req-sync:77", payload=payload)
        await session.commit()
    client = FakeSubmitClient()
    item = await claim_pending_item(factory)
    result = await deliver_item(factory, item, client)
    assert result["status"] == "delivered"
    requirement = client.sync_calls[0]["requirement"]
    assert requirement["doc_ref"]["raw_context_id"] == "rc-77"
    assert requirement["doc_refs"][0]["raw_context_id"] == "rc-78"
    assert requirement["evidence"][0]["evidence_id"] == "ev-77"
    assert requirement["source_document_id"] == "doc-77"


@pytest.mark.asyncio
async def test_deliver_success_and_failure_dead_letter_requeue(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    async with factory() as session:
        await enqueue_outbox(session, project_id=pid, operation_id="op-ok", payload=_item_payload())
        await session.commit()

    client = FakeSubmitClient()
    item = await claim_pending_item(factory)
    result = await deliver_item(factory, item, client)
    assert result["status"] == "delivered"
    assert client.calls[0]["operation_id"] == "op-ok"
    assert client.calls[0]["principal"].role == "service"
    async with factory() as session:
        row = await session.get(KnowledgeOutbox, item.id)
        assert row.status == "delivered"
        assert row.last_error is None

    # 503 重试 -> max_retries=1 时进入 dead_letter
    async with factory() as session:
        await enqueue_outbox(
            session, project_id=pid, operation_id="op-fail", payload=_item_payload(), max_retries=1
        )
        await session.commit()
    failing = FakeSubmitClient(
        error=KnowledgeServiceError("down", status_code=503, code="KNOWLEDGE_UNAVAILABLE")
    )
    item2 = await claim_pending_item(factory)
    res2 = await deliver_item(factory, item2, failing)
    assert res2["status"] == "dead_letter"
    async with factory() as session:
        row = await session.get(KnowledgeOutbox, item2.id)
        assert row.status == "dead_letter"
        assert row.retry_count == 1
        assert "KNOWLEDGE_UNAVAILABLE" in row.last_error
        # 人工重投
        requeued = await requeue_dead_letter(session, item2.id)
        assert requeued.status == "pending"
        assert requeued.retry_count == 0
        assert requeued.last_error is None

    # 重投后投递成功
    item3 = await claim_pending_item(factory)
    assert item3.id == item2.id
    ok = await deliver_item(factory, item3, client)
    assert ok["status"] == "delivered"


@pytest.mark.asyncio
async def test_permanent_4xx_goes_dead_letter_and_cleanup_expired(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    async with factory() as session:
        await enqueue_outbox(
            session, project_id=pid, operation_id="op-400", payload=_item_payload(), max_retries=5
        )
        await session.commit()
    permanent = FakeSubmitClient(
        error=KnowledgeServiceError("bad", status_code=400, code="INVALID_INPUT")
    )
    item = await claim_pending_item(factory)
    res = await deliver_item(factory, item, permanent)
    assert res["status"] == "dead_letter"
    async with factory() as session:
        row = await session.get(KnowledgeOutbox, item.id)
        assert row.status == "dead_letter" and row.retry_count == 1

    past = datetime.now(UTC) - timedelta(days=1)
    future = datetime.now(UTC) + timedelta(days=1)
    async with factory() as session:
        await enqueue_outbox(
            session,
            project_id=pid,
            operation_id="op-expired-pending",
            payload=_item_payload(),
            expires_at=past,
        )
        delivered_expired = await enqueue_outbox(
            session,
            project_id=pid,
            operation_id="op-expired-delivered",
            payload=_item_payload(),
            expires_at=past,
        )
        delivered_expired.status = "delivered"
        await enqueue_outbox(
            session,
            project_id=pid,
            operation_id="op-not-expired",
            payload=_item_payload(),
            expires_at=future,
        )
        await session.commit()
        stats = await cleanup_expired_outbox(session)
        assert stats["marked_dead_letter"] == 1
        assert stats["deleted"] == 1
        rows = {
            r.operation_id: r.status
            for r in (await session.execute(select(KnowledgeOutbox))).scalars().all()
        }
        assert rows["op-expired-pending"] == "dead_letter"
        assert "op-expired-delivered" not in rows
        assert rows["op-not-expired"] == "pending"
        final_stats = await outbox_stats(session)
        assert final_stats["dead_letter"] >= 2
        assert final_stats["pending"] >= 1
        assert final_stats["dead_letter_alert"] == 1


@pytest.mark.asyncio
async def test_process_batch_and_stale_processing_reclaim(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    old = datetime.now(UTC) - timedelta(hours=1)
    async with factory() as session:
        await enqueue_outbox(
            session, project_id=pid, operation_id="op-batch-1", payload=_item_payload()
        )
        await enqueue_outbox(
            session, project_id=pid, operation_id="op-batch-2", payload=_item_payload()
        )
        stale = await enqueue_outbox(
            session, project_id=pid, operation_id="op-stale", payload=_item_payload()
        )
        stale.status = "processing"
        stale.updated_at = old
        await session.commit()
    result = await process_outbox_batch(factory, FakeSubmitClient(), limit=10)
    assert result["processed"] == 3
    assert result["counts"]["delivered"] == 3


@pytest.mark.asyncio
async def test_claim_outbox_item_cas_prevents_duplicate_delivery(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    async with factory() as session:
        item = await enqueue_outbox(
            session, project_id=pid, operation_id="op-claim-cas", payload=_item_payload()
        )
        await session.commit()
    claimed = await claim_outbox_item(factory, item.id)
    assert claimed is not None and claimed.status == "processing"
    assert await claim_outbox_item(factory, item.id) is None
    assert await claim_pending_item(factory) is None
