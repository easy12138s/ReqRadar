"""冲突快照、待审视图与提交载荷归一化单元测试。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from reqradar.knowledge_svc.application.principal import PrincipalContext
from reqradar.knowledge_svc.application.submit import _prepare_items
from reqradar.knowledge_svc.approval.models import ApprovalBatch, ApprovalItem
from reqradar.knowledge_svc.approval.pending import (
    batch_view_fields,
    conflict_summary_from_hint,
    duplicate_flags_for_batch,
    summarize_pending_queue,
)
from reqradar.knowledge_svc.approval.snapshot import (
    SNAPSHOT_SCHEMA,
    batch_payload_hash,
    build_conflict_snapshot,
    reusable_conflict_snapshot,
    snapshot_is_complete,
    snapshot_to_auto_hint,
)
from reqradar.knowledge_svc.application.serializers import batch_to_dict
from reqradar.knowledge_svc.errors import UserInputError


def _batch(items: list[ApprovalItem], **kw) -> ApprovalBatch:
    b = ApprovalBatch(
        id=kw.get("id", uuid.uuid4()),
        project_id=kw.get("project_id", uuid.uuid4()),
        batch_type=kw.get("batch_type", "submit_knowledge"),
        submitted_by="user-1",
        submitter_role="pm",
        status=kw.get("status", "pending_review"),
        submitted_at=datetime.now(UTC),
        summary="",
        conflict_hint=kw.get("conflict_hint"),
    )
    for i, it in enumerate(items, start=1):
        it.seq = i
        it.batch = b
    b.items = items
    return b


def _item(**kw) -> ApprovalItem:
    return ApprovalItem(
        id=uuid.uuid4(),
        item_type=kw.get("item_type", "node"),
        action=kw.get("action", "create"),
        entity_type=kw.get("entity_type", "Glossary"),
        payload=kw.get("payload", {}),
        created_at=datetime.now(UTC),
    )


def test_batch_to_dict_keeps_item_count_without_items():
    batch = _batch([_item(payload={"title": "t"})])
    data = batch_to_dict(batch, include_items=False)
    assert "items" not in data
    assert data["item_count"] == 1


def test_snapshot_build_and_reuse():
    conflict = {
        "has_conflict": True,
        "candidates_examined": 2,
        "conflicting_nodes": [{"existing_node_id": "n1", "similarity": 0.9}],
        "suggestion": "review",
    }
    node_results = [{"item_seq": 1, "node_id": None, "title": "t", "conflict": conflict}]
    snap = build_conflict_snapshot(
        source="auto_process",
        checked_nodes=1,
        checked_updates=0,
        candidates_examined=2,
        node_results=node_results,
        update_results=[],
        payload_hash="h",
        conflict_checked=True,
    )
    assert snap["schema"] == SNAPSHOT_SCHEMA
    assert snap["has_conflict"] is True
    assert snap["nodes_with_conflict"] == 1
    assert snapshot_is_complete(snap)
    hint = snapshot_to_auto_hint(snap)
    assert hint["has_conflict"] and len(hint["conflicting_nodes"]) == 1
    assert conflict_summary_from_hint(snap)["conflicting_count"] == 1

    item = _item(payload={"title": "t"})
    batch = _batch([item], conflict_hint=snap)
    batch.conflict_hint["payload_hash"] = batch_payload_hash(batch)
    assert reusable_conflict_snapshot(batch) is not None
    # 多 item 不复用
    batch.items.append(_item(payload={"title": "t2"}))
    assert reusable_conflict_snapshot(batch) is None


def test_pending_views_without_system():
    pid = uuid.uuid4()
    item = _item(
        payload={
            "title": "访问令牌",
            "content": "abc",
            "project_id": str(pid),
            "properties": {"term": "访问令牌"},
        }
    )
    batch = _batch([item], project_id=pid)
    batch2 = _batch([_item(payload=item.payload)], project_id=pid)
    fields = batch_view_fields(batch)
    assert fields["title"] == "访问令牌"
    assert fields["project_id"] == pid
    assert "system_id" not in fields

    flags = duplicate_flags_for_batch(
        batch,
        pending_title_counts={(str(pid), "访问令牌"): 2},
        pending_content_counts={},
        approved_title_keys=set(),
    )
    assert flags["same_title_pending"] == 2

    enrichment = {
        batch.id: {
            **fields,
            "duplicates": flags,
            "conflict": {"has_conflict": True, "conflicting_count": 1},
        },
        batch2.id: {
            **batch_view_fields(batch2),
            "duplicates": {},
            "conflict": None,
        },
    }
    summary = summarize_pending_queue([batch, batch2], enrichment)
    assert summary["pending_total"] == 2
    assert summary["by_project"][0]["project_id"] == str(pid)
    assert summary["duplicate_groups"] == 1
    assert summary["conflict_pending"] == 1
    assert "by_system" not in summary


def test_prepare_items_enforces_project_actor_and_provenance():
    pid = uuid.uuid4()
    principal = PrincipalContext(
        actor_id="user-9",
        role="pm",
        project_scope=frozenset({pid}),
        caller_service="api-service",
        key_id="key-1",
        request_id="req-1",
    )
    items = [
        {
            "item_type": "node",
            "action": "create",
            "entity_type": "Glossary",
            "payload": {
                "title": "t",
                "content": "c",
                "properties": {"term": "t", "definition": "d"},
                "project_id": str(uuid.uuid4()),
                "created_by": "spoofed",
            },
        }
    ]
    prepared = _prepare_items(principal, pid, items)
    payload = prepared[0]["payload"]
    assert payload["project_id"] == str(pid)
    assert payload["created_by"] == "user-9"
    assert payload["source"]["origin"] == "user"
    assert payload["source"]["project_id"] == str(pid)
    assert payload["source"]["created_by"] == "user-9"
    assert payload["source"]["agent_key_id"] == "key-1"
    assert payload["source"]["request_id"] == "req-1"

    # analysis 来源来自 cognitive-rt
    cog = PrincipalContext(
        actor_id="system:analysis",
        role="service",
        project_scope=frozenset({pid}),
        caller_service="cognitive-rt",
    )
    prepared2 = _prepare_items(cog, pid, items)
    assert prepared2[0]["payload"]["source"]["origin"] == "analysis"

    # update 禁止改归属
    bad = [
        {
            "item_type": "node",
            "action": "update",
            "entity_type": "Glossary",
            "payload": {"node_id": str(uuid.uuid4()), "project_id": str(pid), "title": "x"},
        }
    ]
    try:
        _prepare_items(principal, pid, bad)
    except UserInputError:
        pass
    else:  # pragma: no cover
        raise AssertionError("expected UserInputError")


def test_detect_update_conflicts_checks_prospective_content():
    import asyncio
    from types import SimpleNamespace

    from reqradar.knowledge_svc.approval import executor

    node = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        type="Glossary",
        title="旧标题",
        content="旧正文",
        properties={"term": "旧标题", "definition": "旧定义"},
        tags=["old"],
    )
    item = _item(
        action="update",
        payload={
            "node_id": str(node.id),
            "title": "新标题",
            "content": "新正文",
            "properties_patch": {"definition": "新定义"},
        },
    )
    batch = _batch([item])
    captured: list[dict] = []

    async def fake_detect(session, **kwargs):
        captured.append(kwargs)
        return {"has_conflict": True, "candidates_examined": 2}

    class FakeEmbedding:
        async def embed(self, texts, prompt_name="query"):
            assert prompt_name == "query" and len(texts) == 1
            assert "新标题" in texts[0] and "新正文" in texts[0]
            return [[0.1, 0.2]]

    original = executor.detect_conflicts
    executor.detect_conflicts = fake_detect
    try:
        results, checked, candidates = asyncio.run(
            executor.detect_update_conflicts(
                None,
                batch=batch,
                embedding_client=FakeEmbedding(),
                vector_searcher=object(),
                existing_nodes=[node],
            )
        )
    finally:
        executor.detect_conflicts = original

    assert checked == 1 and candidates == 2
    assert results[0]["node_id"] == str(node.id)
    assert results[0]["title"] == "新标题"
    assert captured[0]["exclude_node_id"] == node.id
    assert captured[0]["properties"]["definition"] == "新定义"

    tags_only = _batch(
        [_item(action="update", payload={"node_id": str(node.id), "tags": ["new"]})]
    )
    results, checked, candidates = asyncio.run(
        executor.detect_update_conflicts(
            None,
            batch=tags_only,
            embedding_client=FakeEmbedding(),
            vector_searcher=object(),
            existing_nodes=[node],
        )
    )
    assert results == [] and checked == 0 and candidates == 0


def test_update_payload_schema_validated_at_submission():
    """node+update 非法属性在提交阶段即拒绝，避免候选进入队列后审批才失败。"""
    import pytest

    from reqradar.knowledge_svc.approval.validation import (
        PayloadValidationError,
        _validate_item_payload,
    )

    base = {
        "item_type": "node",
        "action": "update",
        "entity_type": "Glossary",
        "payload": {
            "node_id": str(uuid.uuid4()),
            "title": "访问令牌",
            "content": "新正文",
            "properties": {"term": "访问令牌", "definition": "新定义"},
            "tags": ["auth"],
        },
    }
    _validate_item_payload(base, 0)

    invalid = {
        "item_type": "node",
        "action": "update",
        "entity_type": "Glossary",
        "payload": {
            "node_id": str(uuid.uuid4()),
            "content": "新正文",
            "properties": {"term": "访问令牌", "definition": "x", "audit_note": "bad"},
        },
    }
    with pytest.raises(PayloadValidationError, match="未知字段"):
        _validate_item_payload(invalid, 0)

    bad_patch = {
        "item_type": "node",
        "action": "update",
        "entity_type": "Glossary",
        "payload": {
            "node_id": str(uuid.uuid4()),
            "properties_patch": {"unknown_field": 1},
        },
    }
    with pytest.raises(PayloadValidationError, match="未知字段"):
        _validate_item_payload(bad_patch, 0)
