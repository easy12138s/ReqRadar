"""T0.4 节点版本历史单元测试（纯逻辑/降级/错误码）。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from reqradar.knowledge_svc.application import revisions as revisions_app
from reqradar.knowledge_svc.application.principal import PrincipalContext
from reqradar.knowledge_svc.errors import ConflictError, NotFoundError
from reqradar.knowledge_svc.knowledge import revisions as revisions_repo


def _node(**overrides):
    data = dict(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        type="Glossary",
        title="原始标题",
        content="原始内容",
        properties={"term": "令牌", "definition": "原始内容"},
        tags=["auth"],
        source={"origin": "user"},
        quality={"human_verified": True},
        status="approved",
        freshness="active",
        provenance_type="human_confirmed",
        trust_level="verified",
        impact_level="normal",
        confidence_score=0.9,
        version=1,
        requirement_key=None,
        created_by="user-1",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        is_deleted=False,
    )
    data.update(overrides)
    return SimpleNamespace(**data)


def _revision(node, **overrides):
    data = dict(
        id=uuid.uuid4(),
        seq=1,
        node_id=node.id,
        project_id=node.project_id,
        version=node.version,
        action="create",
        title=node.title,
        content=node.content,
        properties=node.properties,
        tags=node.tags,
        source=node.source,
        quality=node.quality,
        freshness=node.freshness,
        status=node.status,
        confidence_score=node.confidence_score,
        requirement_key=node.requirement_key,
        actor="user-1",
        operation_id=None,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    data.update(overrides)
    return SimpleNamespace(**data)


def _principal(project_id, role="pm"):
    return PrincipalContext(
        actor_id="pm-1",
        role=role,
        project_scope=frozenset({project_id}),
    )


def test_snapshot_node_deep_copies_json_fields():
    node = _node()
    snap = revisions_repo.snapshot_node(node)
    snap["properties"]["term"] = "changed"
    snap["tags"].append("x")
    assert node.properties["term"] == "令牌"
    assert node.tags == ["auth"]


@pytest.mark.asyncio
async def test_record_revision_uses_on_conflict_do_nothing():
    node = _node()
    executed = []

    class _FakeSession:
        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, stmt):
            executed.append(stmt)
            return SimpleNamespace()

    session = _FakeSession()
    await revisions_repo.record_revision(
        session, node, action="create", actor="user-1", operation_id="op-1"
    )
    await revisions_repo.record_revision(
        session, node, action="create", actor="user-1", operation_id="op-1"
    )
    assert len(executed) == 2
    sql = str(executed[0].compile(dialect=__import__("sqlalchemy").dialects.postgresql.dialect()))
    assert "ON CONFLICT" in sql
    assert "DO NOTHING" in sql


@pytest.mark.asyncio
async def test_list_node_revisions_truncates_content(monkeypatch):
    node = _node(content="x" * 2500)
    rev = _revision(node, content="y" * 2500)

    async def _get_node(*_args, **_kwargs):
        return node

    async def _list(*_args, **_kwargs):
        return [rev]

    async def _count(*_args, **_kwargs):
        return 1

    monkeypatch.setattr(revisions_app, "get_node", _get_node)
    monkeypatch.setattr(revisions_app, "list_revisions", _list)
    monkeypatch.setattr(revisions_app, "count_revisions", _count)

    out = await revisions_app.list_node_revisions(
        AsyncMock(), _principal(node.project_id), node.id
    )
    assert out["total"] == 1
    assert out["items"][0]["content_truncated"] is True
    assert len(out["items"][0]["content"]) == 2000


@pytest.mark.asyncio
async def test_get_node_revision_missing_raises(monkeypatch):
    node = _node()

    async def _get_node(*_args, **_kwargs):
        return node

    async def _get_rev(*_args, **_kwargs):
        return None

    monkeypatch.setattr(revisions_app, "get_node", _get_node)
    monkeypatch.setattr(revisions_app, "get_revision", _get_rev)

    with pytest.raises(NotFoundError) as exc:
        await revisions_app.get_node_revision(
            AsyncMock(), _principal(node.project_id), node.id, 99
        )
    assert exc.value.code == "REVISION_NOT_FOUND"


@pytest.mark.asyncio
async def test_restore_archived_node_raises_not_restorable(monkeypatch):
    node = _node(status="archived", is_deleted=True)

    async def _get_node(*_args, **_kwargs):
        return node

    monkeypatch.setattr(revisions_app, "get_node", _get_node)
    update_mock = AsyncMock()
    monkeypatch.setattr(revisions_app, "update_node", update_mock)

    with pytest.raises(ConflictError) as exc:
        await revisions_app.restore_node_revision(
            AsyncMock(),
            _principal(node.project_id),
            node.id,
            1,
            "op-1",
            SimpleNamespace(),
            SimpleNamespace(),
        )
    assert exc.value.code == "NODE_NOT_RESTORABLE"
    update_mock.assert_not_awaited()


@pytest.mark.asyncio
async def test_restore_node_increments_version_and_keeps_status(monkeypatch):
    node = _node(version=2, title="新标题", content="新内容", freshness="stale")
    rev = _revision(node, version=1, title="旧标题", content="旧内容")

    async def _get_node(*_args, **_kwargs):
        return node

    async def _get_rev(*_args, **_kwargs):
        return rev

    captured = {}

    async def _update(session, **kwargs):
        captured.update(kwargs)
        node.version = 3
        node.title = kwargs["title"]
        node.content = kwargs["content"]
        node.properties = dict(kwargs["properties"])
        node.tags = list(kwargs["tags"])
        node.source = dict(kwargs["source"])
        return node

    async def _audit(session, **kwargs):
        captured["audit"] = kwargs
        return SimpleNamespace()

    async def _ready(*_args, **_kwargs):
        return {node.id}

    monkeypatch.setattr(revisions_app, "get_node", _get_node)
    monkeypatch.setattr(revisions_app, "get_revision", _get_rev)
    monkeypatch.setattr(revisions_app, "update_node", _update)
    monkeypatch.setattr(revisions_app, "write_audit_log", _audit)
    monkeypatch.setattr(revisions_app, "get_node_ids_with_vectors", _ready)
    delete_mock = AsyncMock()
    monkeypatch.setattr(revisions_app, "delete_node_embeddings", delete_mock)
    from reqradar.knowledge_svc.indexing import background_tasks

    enqueue_mock = AsyncMock()
    monkeypatch.setattr(background_tasks, "start_embed_nodes_task", enqueue_mock)

    session = AsyncMock()
    fake_factory = object()
    fake_embedding = SimpleNamespace()
    out = await revisions_app.restore_node_revision(
        session,
        _principal(node.project_id),
        node.id,
        1,
        "op-restore",
        SimpleNamespace(),
        fake_embedding,
        session_factory=fake_factory,
    )

    assert captured["revision_action"] == "restore"
    assert captured["expected_version"] == 2
    assert captured["operation_id"] == "op-restore"
    assert captured["source"]["restored_from_version"] == 1
    assert captured["audit"]["action"] == "restore"
    assert captured["audit"]["detail"] == {
        "node_type": "Glossary",
        "from_version": 2,
        "to_version": 3,
        "restored_from_version": 1,
    }
    assert out["version"] == 3
    assert out["title"] == "旧标题"
    assert out["content"] == "旧内容"
    # 恢复不改变 status/freshness/quality
    assert out["status"] == "approved"
    assert out["freshness"] == "stale"
    assert out["quality"]["human_verified"] is True
    session.commit.assert_awaited_once()
    delete_mock.assert_awaited_once()
    assert delete_mock.call_args.kwargs["node_ids"] == [node.id]
    enqueue_mock.assert_awaited_once()
    assert enqueue_mock.call_args.args == (node.project_id, [node.id])
    assert enqueue_mock.call_args.kwargs["session_factory"] is fake_factory
    assert enqueue_mock.call_args.kwargs["embedding_client"] is fake_embedding


def test_revision_migration_contains_backfill_and_schema():
    migration = (
        Path(__file__).resolve().parents[3]
        / "services"
        / "knowledge"
        / "alembic"
        / "versions"
        / "c3d4e5f6a7b8_add_node_revision_and_source_index.py"
    )
    text = migration.read_text(encoding="utf-8")
    assert 'schema="knowledge"' in text
    assert "idx_node_source_gin" in text
    assert "'backfill'" in text
    assert "ON CONFLICT (node_id, version) DO NOTHING" in text
    assert "def downgrade" in text
