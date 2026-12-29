"""审批 item 级 diff 构建单元测试。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from reqradar.knowledge_svc.application.submit import _build_item_diff


def test_summarize_batch_items_marks_updates():
    from reqradar.knowledge_svc.approval.repository import summarize_batch_items

    assert summarize_batch_items([{"item_type": "node", "action": "create"}]) == "1 个节点 + 0 个关系"
    summary = summarize_batch_items(
        [
            {"item_type": "node", "action": "update"},
            {"item_type": "edge", "action": "create"},
        ]
    )
    assert summary == "1 个节点（含 1 个更新） + 1 个关系"


def test_build_item_diff_for_node_update_fields_and_patch():
    node_id = uuid.uuid4()
    target = SimpleNamespace(
        id=node_id,
        title="旧标题",
        content="旧正文",
        properties={"term": "旧", "definition": "旧定义"},
        tags=["旧标签"],
        version=3,
    )
    item = SimpleNamespace(
        item_type="node",
        action="update",
        entity_type="Glossary",
        payload={
            "node_id": str(node_id),
            "title": "新标题",
            "content": "新正文",
            "properties_patch": {"definition": "新定义"},
            "tags_add": ["新标签"],
            "tags_remove": ["旧标签"],
            "source": {"origin": "user", "project_id": "p1"},
        },
    )
    target.source = {"origin": "user", "project_id": "p1"}
    diff = _build_item_diff(item, {node_id: target})
    assert diff["kind"] == "update"
    assert diff["target_version"] == 3
    by_field = {c["field"]: c for c in diff["changes"]}
    assert set(by_field) == {"title", "content", "properties", "tags"}
    assert by_field["properties"]["before"] == {"term": "旧", "definition": "旧定义"}
    assert by_field["properties"]["after"] == {"term": "旧", "definition": "新定义"}
    assert by_field["tags"]["after"] == ["新标签"]

    item.payload["source"] = {"origin": "user", "project_id": "p2"}
    item.payload["tags_remove"] = [{"bad": "payload"}]
    source_diff = _build_item_diff(item, {node_id: target})
    source_change = next(c for c in source_diff["changes"] if c["field"] == "source")
    assert source_change["after"]["project_id"] == "p2"
    historical = _build_item_diff(item, {node_id: target}, historical=True)
    assert historical["historical"] is True
    assert historical["changes"] == []


def test_build_item_diff_tolerates_malformed_historical_tags():
    node_id = uuid.uuid4()
    target = SimpleNamespace(
        id=node_id,
        title="t",
        content="c",
        properties={},
        tags=[],
        source={},
        version=1,
    )
    item = SimpleNamespace(
        item_type="node",
        action="update",
        entity_type="Glossary",
        payload={"node_id": str(node_id), "tags": "not-a-list"},
    )
    diff = _build_item_diff(item, {node_id: target})
    assert all(change["field"] != "tags" for change in diff["changes"])


def test_resolve_ref_tolerates_whitespace_in_historical_payloads():
    import asyncio

    from reqradar.knowledge_svc.approval.executor import _resolve_ref

    target_id = uuid.uuid4()
    item = SimpleNamespace(
        item_type="node",
        action="create",
        payload={"ref": " requirement-current "},
        target_id=target_id,
    )
    batch = SimpleNamespace(items=[item])
    assert asyncio.run(_resolve_ref(None, "requirement-current", batch)) == target_id


def test_build_item_diff_handles_missing_target_and_create_edge():
    missing = _build_item_diff(
        SimpleNamespace(
            item_type="node",
            action="update",
            entity_type="Glossary",
            payload={"node_id": str(uuid.uuid4())},
        ),
        {},
    )
    assert missing["target_missing"] is True
    create = _build_item_diff(
        SimpleNamespace(item_type="node", action="create", entity_type="Glossary", payload={}),
        {},
    )
    assert create == {"kind": "create", "changes": []}
    edge = _build_item_diff(
        SimpleNamespace(item_type="edge", action="create", entity_type="relates_to", payload={}),
        {},
    )
    assert edge == {"kind": "edge", "edge_type": "relates_to", "changes": []}
