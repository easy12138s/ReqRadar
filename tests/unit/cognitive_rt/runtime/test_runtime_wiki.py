"""Runtime Wiki 服务单测（SQLite 真实 ORM）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from reqradar.cognitive_rt.runtime.wiki import (
    RuntimeWikiService,
    WikiAccessError,
    WikiFrozenError,
    WikiRevisionConflictError,
    WikiRevisionMismatchError,
    WikiValidationError,
    build_wiki_promotion_item,
)
from reqradar.kernel.models import CognitiveSession


async def _seed_session(async_factory, project_id: str) -> str:
    session_id = str(uuid4())
    async with async_factory() as session:
        session.add(
            CognitiveSession(
                session_id=UUID(session_id),
                project_id=UUID(project_id),
                status="ready",
                config={},
                state={},
                status_history=[],
            )
        )
        await session.commit()
    return session_id


@pytest.fixture
async def wiki_env(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory)
    session_id = await _seed_session(factory, project_id)
    service = RuntimeWikiService(factory)
    return {
        "factory": factory,
        "service": service,
        "project_id": project_id,
        "session_id": session_id,
    }


class TestRuntimeWikiService:
    async def test_ensure_upsert_and_revision_snapshots(self, wiki_env):
        service = wiki_env["service"]
        session_id = wiki_env["session_id"]
        project_id = wiki_env["project_id"]

        initial = await service.ensure_wiki(session_id, project_id)
        assert initial["revision"] == 0
        assert initial["content"] == {}
        assert initial["entries"] == []
        assert initial["frozen"] is False

        # 幂等 ensure
        again = await service.ensure_wiki(session_id, project_id)
        assert again["id"] == initial["id"]
        assert again["revision"] == 0

        updated = await service.upsert_entry(
            session_id,
            project_id,
            section="findings",
            key="auth",
            content="登录逻辑缺少限流",
            tags=["auth"],
            source_refs=[{"evidence_id": "ev-1"}],
            confidence=0.8,
        )
        assert updated["revision"] == 1
        assert updated["content"]["sections"]["findings"]["auth"]["content"] == "登录逻辑缺少限流"
        assert len(updated["entries"]) == 1
        entry_id = updated["entries"][0]["id"]

        updated2 = await service.upsert_entry(
            session_id,
            project_id,
            section="decisions",
            key="d1",
            content="引入限流组件",
            confidence=0.7,
        )
        assert updated2["revision"] == 2
        assert len(updated2["entries"]) == 2

        # 同 section/key 更新而不是新增
        updated3 = await service.upsert_entry(
            session_id,
            project_id,
            section="findings",
            key="auth",
            content="登录逻辑需要加限流与验证码",
            confidence=0.9,
        )
        assert updated3["revision"] == 3
        assert len(updated3["entries"]) == 2
        auth_entry = next(e for e in updated3["entries"] if e["key"] == "auth")
        assert auth_entry["id"] == entry_id
        assert auth_entry["content"] == "登录逻辑需要加限流与验证码"

        revisions = await service.list_revisions(session_id, project_id=project_id)
        assert [r["revision"] for r in revisions] == [3, 2, 1, 0]

        snapshot1 = await service.get_revision_snapshot(session_id, 1, project_id=project_id)
        assert len(snapshot1["snapshot"]["entries"]) == 1
        assert snapshot1["snapshot"]["entries"][0]["key"] == "auth"

    async def test_write_document_and_archive_entry(self, wiki_env):
        service = wiki_env["service"]
        session_id = wiki_env["session_id"]
        project_id = wiki_env["project_id"]
        await service.ensure_wiki(session_id, project_id)

        doc = await service.write_document(
            session_id,
            project_id,
            content={"markdown": "# 当前任务笔记", "sections": {}},
        )
        assert doc["revision"] == 1
        assert doc["content"]["markdown"] == "# 当前任务笔记"

        added = await service.upsert_entry(
            session_id,
            project_id,
            section="open_questions",
            key="q1",
            content="是否需要兼容旧登录？",
        )
        entry_id = added["entries"][0]["id"]
        archived = await service.archive_entry(
            entry_id, session_id=session_id, project_id=project_id
        )
        assert archived["entry"]["status"] == "archived"
        assert archived["wiki"]["revision"] == 3
        assert "q1" not in archived["wiki"]["content"]["sections"].get("open_questions", {})

    async def test_write_document_syncs_entries_and_preserves_doc_fields(self, wiki_env):
        service = wiki_env["service"]
        session_id = wiki_env["session_id"]
        project_id = wiki_env["project_id"]
        doc = await service.write_document(
            session_id,
            project_id,
            content={
                "markdown": "# 任务笔记",
                "sections": {
                    "findings": {
                        "a": {
                            "content": "文档条目内容",
                            "tags": ["doc"],
                            "source_refs": [],
                            "confidence": 0.8,
                        }
                    }
                },
            },
        )
        assert doc["entries"][0]["key"] == "a"
        assert doc["content"]["sections"]["findings"]["a"]["content"] == "文档条目内容"

        updated = await service.upsert_entry(
            session_id, project_id, section="findings", key="b", content="新条目"
        )
        assert updated["content"]["markdown"] == "# 任务笔记"
        assert updated["content"]["sections"]["findings"]["a"]["content"] == "文档条目内容"
        assert updated["content"]["sections"]["findings"]["b"]["content"] == "新条目"
        assert {e["key"] for e in updated["entries"]} == {"a", "b"}

    async def test_expected_revision_conflict(self, wiki_env):
        service = wiki_env["service"]
        session_id = wiki_env["session_id"]
        project_id = wiki_env["project_id"]
        await service.ensure_wiki(session_id, project_id)
        await service.upsert_entry(
            session_id, project_id, section="s", key="k", content="v1", expected_revision=0
        )
        with pytest.raises(WikiRevisionConflictError):
            await service.upsert_entry(
                session_id, project_id, section="s", key="k", content="v2", expected_revision=0
            )

    async def test_validation_errors(self, wiki_env):
        service = wiki_env["service"]
        with pytest.raises(WikiValidationError):
            await service.upsert_entry(
                wiki_env["session_id"], wiki_env["project_id"], section="", key="k", content="v"
            )
        with pytest.raises(WikiValidationError):
            await service.upsert_entry(
                wiki_env["session_id"],
                wiki_env["project_id"],
                section="s",
                key="k",
                content="v",
                confidence=1.5,
            )
        with pytest.raises(WikiValidationError):
            await service.write_document(
                wiki_env["session_id"], wiki_env["project_id"], content="not-dict"
            )

    async def test_freeze_blocks_writes_and_unfreeze_allows(self, wiki_env):
        service = wiki_env["service"]
        session_id = wiki_env["session_id"]
        project_id = wiki_env["project_id"]
        await service.upsert_entry(
            session_id, project_id, section="s", key="k", content="v", confidence=0.5
        )
        frozen = await service.freeze_wiki(session_id)
        assert frozen["frozen"] is True
        assert frozen["frozen_at"] is not None

        with pytest.raises(WikiFrozenError) as exc_info:
            await service.upsert_entry(session_id, project_id, section="s", key="k2", content="x")
        assert exc_info.value.status_code == 409
        assert exc_info.value.code == "WIKI_FROZEN"

        with pytest.raises(WikiFrozenError):
            await service.write_document(session_id, project_id, content={"a": 1})

        entry_id = frozen["entries"][0]["id"]
        with pytest.raises(WikiFrozenError):
            await service.archive_entry(entry_id, session_id=session_id, project_id=project_id)

        unfrozen = await service.unfreeze_wiki(session_id)
        assert unfrozen["frozen"] is False
        updated = await service.upsert_entry(
            session_id, project_id, section="s", key="k2", content="x"
        )
        assert updated["revision"] == 2

    async def test_restore_revision_equal_rollback_and_mismatch(self, wiki_env):
        service = wiki_env["service"]
        session_id = wiki_env["session_id"]
        project_id = wiki_env["project_id"]
        await service.ensure_wiki(session_id, project_id)
        await service.upsert_entry(session_id, project_id, section="s", key="a", content="v1")
        await service.upsert_entry(session_id, project_id, section="s", key="b", content="v2")
        # 追加第三个条目并冻结，模拟结束后恢复旧检查点
        await service.upsert_entry(session_id, project_id, section="s", key="c", content="v3")
        await service.freeze_wiki(session_id)

        # C == R：直接复用并保持冻结
        same = await service.restore_to_revision(session_id, 3, project_id=project_id)
        assert same["rolled_back"] is False
        assert same["wiki"]["revision"] == 3
        assert same["wiki"]["frozen"] is True

        # C > R：回滚到 revision 1，只保留条目 a，并解冻
        rolled = await service.restore_to_revision(session_id, 1, project_id=project_id)
        assert rolled["rolled_back"] is True
        assert rolled["previous_revision"] == 3
        assert rolled["wiki"]["revision"] == 1
        assert rolled["wiki"]["frozen"] is False
        assert [e["key"] for e in rolled["wiki"]["entries"]] == ["a"]
        assert rolled["wiki"]["content"]["sections"]["s"]["a"]["content"] == "v1"

        revisions = await service.list_revisions(session_id, project_id=project_id)
        assert sorted(r["revision"] for r in revisions) == [0, 1]

        # 回滚后可继续写入
        continued = await service.upsert_entry(
            session_id, project_id, section="s", key="d", content="v4"
        )
        assert continued["revision"] == 2
        assert {e["key"] for e in continued["entries"]} == {"a", "d"}

        # C < R：fail-fast
        with pytest.raises(WikiRevisionMismatchError) as exc_info:
            await service.restore_to_revision(session_id, 5, project_id=project_id)
        assert exc_info.value.status_code == 409
        assert exc_info.value.code == "WIKI_REVISION_MISMATCH"

    async def test_cross_session_and_cross_project_access_denied(self, wiki_env, seed_project):
        service = wiki_env["service"]
        factory = wiki_env["factory"]
        session_id = wiki_env["session_id"]
        project_id = wiki_env["project_id"]
        other_project = await seed_project(factory, name="other-project")
        other_session = await _seed_session(factory, project_id)

        await service.upsert_entry(session_id, project_id, section="s", key="k", content="secret")

        # 跨项目读取/写入拒绝
        with pytest.raises(WikiAccessError):
            await service.get_wiki(session_id, project_id=other_project)
        with pytest.raises(WikiAccessError):
            await service.upsert_entry(
                session_id, other_project, section="s", key="k2", content="x"
            )
        # 跨 session 读取另一个 session 的 wiki 条目（该 session 无 wiki）
        with pytest.raises(Exception) as exc_info:
            await service.get_entry(
                "00000000-0000-0000-0000-000000000000",
                session_id=other_session,
                project_id=project_id,
            )
        assert getattr(exc_info.value, "code", "") == "WIKI_NOT_FOUND"

        # 用 A session 的 entry id 在 B session 下读取拒绝
        wiki = await service.get_wiki(session_id, project_id=project_id)
        entry_id = wiki["entries"][0]["id"]
        await service.ensure_wiki(other_session, project_id)
        with pytest.raises(Exception) as exc_info:
            await service.get_entry(entry_id, session_id=other_session, project_id=project_id)
        assert getattr(exc_info.value, "code", "") == "WIKI_NOT_FOUND"

    def test_promotion_completes_missing_required_properties(self):
        entry = {
            "id": "entry-1",
            "content": "接口失败后需要指数退避重试",
            "tags": ["constraint"],
            "source_refs": [],
        }
        _, constraint_items = build_wiki_promotion_item(
            entry=entry,
            session_id="s-1",
            wiki_revision=1,
            entity_type="Constraint",
            title="重试约束",
            properties={},
        )
        props = constraint_items[0]["payload"]["properties"]
        assert props["constraint_type"] == "business_rule"
        assert props["description"] == "接口失败后需要指数退避重试"

        _, risk_items = build_wiki_promotion_item(
            entry=entry,
            session_id="s-1",
            wiki_revision=1,
            entity_type="Risk",
            title="重试风险",
            properties={},
        )
        risk_props = risk_items[0]["payload"]["properties"]
        assert risk_props["severity"] == "medium"
        assert risk_props["risk_description"] == "接口失败后需要指数退避重试"

    async def test_promotion_item_operation_id_and_source(self, wiki_env):
        service = wiki_env["service"]
        session_id = wiki_env["session_id"]
        project_id = wiki_env["project_id"]
        wiki = await service.upsert_entry(
            session_id,
            project_id,
            section="findings",
            key="term:token",
            content="Token 令牌用于接口鉴权",
            tags=["glossary"],
            source_refs=[{"evidence_id": "ev-9", "source_ref": "evidence:ev-9"}],
        )
        entry = wiki["entries"][0]
        entry["project_id"] = project_id
        op_id, items = build_wiki_promotion_item(
            entry=entry,
            session_id=session_id,
            wiki_revision=wiki["revision"],
            entity_type="Glossary",
            title="Token",
            properties={"term": "Token", "definition": "接口鉴权令牌"},
            requested_by="user-1",
        )
        assert op_id == f"{session_id}:wiki:{entry['id']}:{wiki['revision']}"
        payload = items[0]["payload"]
        assert items[0]["entity_type"] == "Glossary"
        assert payload["source"]["wiki_revision"] == wiki["revision"]
        assert payload["source"]["wiki_entry_id"] == entry["id"]
        assert payload["source"]["session_id"] == session_id
        assert payload["source"]["evidence_id"] == "ev-9"
        assert payload["source"]["origin"] == "analysis"
        assert payload["source"]["requested_by"] == "user-1"
        # 重复构造同一 entry/revision -> 同一幂等键
        op_id2, _ = build_wiki_promotion_item(
            entry=entry,
            session_id=session_id,
            wiki_revision=wiki["revision"],
            entity_type="Glossary",
            title="Token",
        )
        assert op_id2 == op_id

    async def test_cleanup_retention_with_reference_protection(self, wiki_env):
        service = wiki_env["service"]
        factory = wiki_env["factory"]
        session_id = wiki_env["session_id"]
        project_id = wiki_env["project_id"]
        await service.upsert_entry(session_id, project_id, section="s", key="k", content="v")
        await service.freeze_wiki(session_id)
        old_time = datetime.now(UTC) - timedelta(days=60)
        # 直接改 frozen_at 模拟过期
        from sqlalchemy import select

        from reqradar.kernel.models import RuntimeWiki

        async with factory() as session:
            wiki = (
                await session.execute(
                    select(RuntimeWiki).where(RuntimeWiki.session_id == UUID(session_id))
                )
            ).scalar_one()
            wiki.frozen_at = old_time
            await session.commit()

        # 被引用时受保护
        protected = await service.cleanup_expired(
            retention_days=30,
            reference_checker=lambda sid, rev: sid == session_id and rev == 1,
        )
        assert protected == {"checked": 1, "deleted": 0, "protected": 1}
        still_there = await service.get_wiki(session_id, project_id=project_id)
        assert still_there["revision"] == 1

        # 未被引用则删除
        deleted = await service.cleanup_expired(
            retention_days=30,
            reference_checker=lambda sid, rev: False,
        )
        assert deleted == {"checked": 1, "deleted": 1, "protected": 0}
        with pytest.raises(Exception) as exc_info:
            await service.get_wiki(session_id, project_id=project_id)
        assert getattr(exc_info.value, "code", "") == "WIKI_NOT_FOUND"


class TestRuntimeWikiSessionIntegration:
    async def _make_service(self, runtime_pg, monkeypatch):
        from reqradar.cognitive_rt.runtime.checkpoint import CheckpointManager
        from reqradar.cognitive_rt.runtime.checkpoint_storage import CheckpointStorage
        from reqradar.cognitive_rt.runtime.events import EventPublisher
        from reqradar.cognitive_rt.runtime.session_api import SessionService

        factory = runtime_pg["async_factory"]
        storage = CheckpointStorage(db_session_factory=factory)
        publisher = EventPublisher(db_session_factory=factory)
        service = SessionService(
            event_publisher=publisher,
            checkpoint_manager=CheckpointManager(storage=storage),
            checkpoint_storage=storage,
            db_session_factory=factory,
            sync_db_session_factory=runtime_pg["sync_factory"],
        )
        # 允许离线 EventPublisher 不依赖 Redis
        monkeypatch.setattr(publisher, "drain", _noop_async)
        return service, factory, storage

    async def test_checkpoint_records_wiki_revision_and_restore_aligns(
        self, runtime_pg, seed_project, monkeypatch
    ):
        service, factory, storage = await self._make_service(runtime_pg, monkeypatch)
        project_id = await seed_project(factory)
        info = await service.create(
            project_id=project_id, user_id="user-1", requirement_text="需求"
        )
        wiki_service = service.get_wiki_service()
        wiki = await wiki_service.get_wiki(info.session_id, project_id=project_id)
        assert wiki["revision"] == 0

        # 写入条目并创建检查点：checkpoint.wiki_revision = 1
        await wiki_service.upsert_entry(
            info.session_id, project_id, section="findings", key="a", content="v1"
        )
        cp_id = await service.checkpoint(info.session_id)
        assert cp_id
        await storage.drain(info.session_id)
        cp = await service.get_checkpoint(info.session_id, 1)
        assert cp["wiki_revision"] == 1

        # 检查点之后继续写入两个 revision
        await wiki_service.upsert_entry(
            info.session_id, project_id, section="findings", key="b", content="v2"
        )
        await wiki_service.upsert_entry(
            info.session_id, project_id, section="findings", key="c", content="v3"
        )
        current = await wiki_service.get_wiki(info.session_id, project_id=project_id)
        assert current["revision"] == 3

        # 恢复检查点 v1 → Wiki 回滚到 revision 1，仅保留条目 a
        restored = await service.restore_checkpoint(info.session_id, 1)
        assert restored["checkpoint"]["wiki_revision"] == 1
        assert restored["wiki"]["revision"] == 1
        assert [e["key"] for e in restored["wiki"]["entries"]] == ["a"]

        # 恢复后继续写入 revision 2
        continued = await wiki_service.upsert_entry(
            info.session_id, project_id, section="findings", key="d", content="v4"
        )
        assert continued["revision"] == 2

    async def test_restore_fails_fast_when_wiki_revision_behind_checkpoint(
        self, runtime_pg, seed_project, monkeypatch
    ):
        from sqlalchemy import update

        from reqradar.cognitive_rt.runtime.wiki import WikiRevisionMismatchError
        from reqradar.kernel.models import Checkpoint as CheckpointModel

        service, factory, storage = await self._make_service(runtime_pg, monkeypatch)
        project_id = await seed_project(factory)
        info = await service.create(
            project_id=project_id, user_id="user-1", requirement_text="需求"
        )
        await service.checkpoint(info.session_id)
        await storage.drain(info.session_id)

        # 人为制造检查点 wiki_revision=5，但当前 Wiki 只有 0
        async with factory() as session:
            await session.execute(
                update(CheckpointModel).where(CheckpointModel.version == 1).values(wiki_revision=5)
            )
            await session.commit()

        with pytest.raises(WikiRevisionMismatchError):
            await service.restore_checkpoint(info.session_id, 1)

    async def test_session_completion_freezes_wiki(
        self, runtime_pg, seed_project, completed_runtime_agent, monkeypatch
    ):
        service, factory, _ = await self._make_service(runtime_pg, monkeypatch)
        project_id = await seed_project(factory)
        info = await service.create(
            project_id=project_id, user_id="user-1", requirement_text="需求"
        )
        wiki_service = service.get_wiki_service()
        await wiki_service.upsert_entry(
            info.session_id, project_id, section="findings", key="a", content="v1"
        )

        from reqradar.kernel.enums import SessionStatus

        sm = await service._get(info.session_id)
        sm.transition(SessionStatus.RUNNING)
        ok = await service._finalize_completed_session(
            info.session_id, completed_runtime_agent, {"summary": "done"}
        )
        assert ok is True
        frozen = await wiki_service.get_wiki(info.session_id, project_id=project_id)
        assert frozen["frozen"] is True
        with pytest.raises(WikiFrozenError):
            await wiki_service.upsert_entry(
                info.session_id, project_id, section="findings", key="b", content="v2"
            )


async def _noop_async(*args, **kwargs):
    return None
