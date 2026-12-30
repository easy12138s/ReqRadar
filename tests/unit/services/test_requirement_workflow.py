"""需求草稿、再次分析与发布工作流测试。"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from reqradar.kernel.models import (
    CodeModule,
    KnowledgeOutbox,
    RequirementCodeLink,
    RequirementRelease,
    User,
)
from services.api import requirement_workflow as wf
from services.api.knowledge_proxy import build_release_sync_payload


async def _seed_user(factory) -> dict:
    user_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            User(
                id=user_id,
                username=f"tester-{user_id.hex[:8]}",
                email=f"{user_id.hex[:8]}@example.com",
                hashed_password="x",
            )
        )
        await session.commit()
    return {"user_id": str(user_id), "username": "tester"}


def _source_file(project_id: str, raw_id: str, name: str = "req.docx") -> dict:
    return {
        "role": "requirement",
        "raw_context_id": raw_id,
        "content_hash": "hash-1",
        "document_id": f"{project_id}:{name}",
        "source_id": f"doc:{project_id}:{name}",
        "filename": name,
        "relative_path": name,
    }


def test_build_release_sync_payload_keeps_original_content_and_relations():
    release = SimpleNamespace(
        id=12,
        release_code="REQ-ABC",
        version=2,
        title="原始需求标题",
        content="# 原始需求\n\n正文内容",
        context_json={
            "priority": "P1",
            "module": "医保",
            "acceptance_criteria": "满足规则",
            "requirement_document_id": 7,
            "analysis_session_id": "sess-1",
            "doc_refs": [
                {
                    "raw_context_id": "raw-1",
                    "content_hash": "hash-1",
                    "document_id": "REQ-ABC",
                    "source_id": "doc:REQ-ABC",
                }
            ],
            "evidence": [{"evidence_id": "e-1", "kind": "document", "excerpt": "证据"}],
            "related_relations": [
                {"target_node_id": "node-1", "edge_type": "relates_to", "relation_basis": "analysis_confirmed"}
            ],
        },
    )
    payload = build_release_sync_payload(release, {"user_id": "u-1"})
    sync = payload["requirement_sync"]
    assert sync["title"] == "原始需求标题"
    assert sync["content"] == "# 原始需求\n\n正文内容"
    assert sync["requirement_key"] == "REQ-ABC:v2"
    assert sync["acceptance_criteria"] == "满足规则"
    assert sync["doc_ref"]["raw_context_id"] == "raw-1"
    assert sync["doc_refs"]
    assert sync["evidence"][0]["evidence_id"] == "e-1"
    assert sync["related_relations"][0]["target_node_id"] == "node-1"
    source = payload["items"][0]["payload"]["source"]
    assert source["analysis_session_id"] == "sess-1"


def test_requirement_sync_request_accepts_confirmed_relations_and_session():
    from services.knowledge.schemas import RequirementSyncRequest

    req = RequirementSyncRequest(
        project_id=uuid.uuid4(),
        operation_id="op-1",
        external_id="rel-1",
        title="原始需求",
        content="原始需求正文",
        acceptance_criteria="满足验收",
        analysis_session_id="sess-1",
        related_relations=[
            {"target_node_id": "node-1", "edge_type": "relates_to", "relation_basis": "analysis_confirmed"}
        ],
    )
    assert req.related_relations[0]["target_node_id"] == "node-1"
    assert req.analysis_session_id == "sess-1"
    assert req.acceptance_criteria == "满足验收"


async def test_publish_requirement_v1_v2_and_conflicts(runtime_pg, seed_project, monkeypatch):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="req-flow")
    project_uuid = uuid.UUID(pid)
    user = await _seed_user(factory)

    async with factory() as session:
        doc = await wf.create_parsed_requirement_draft(
            session,
            project_id=project_uuid,
            user=user,
            title="原始需求",
            content="# 原始需求\n\n第一版原始正文，不是分析报告",
            source_file=_source_file(pid, "raw-1"),
            release_code="REQ-001",
        )
        await session.commit()
        doc_id = doc.id

    monkeypatch.setattr(
        "services.api.knowledge_proxy.create_watermark", AsyncMock(return_value={"id": "wm"})
    )

    result_v1 = await _publish(factory, project_uuid, user, doc_id)
    assert result_v1["version"] == 1
    assert result_v1["release_code"] == "REQ-001"
    assert result_v1["requirement_key"] == "REQ-001:v1"
    assert result_v1["base_release_id"] is None
    assert result_v1["content"].startswith("# 原始需求")

    async with factory() as session:
        releases = list(
            (
                await session.execute(
                    select(RequirementRelease).where(RequirementRelease.project_id == project_uuid)
                )
            )
            .scalars()
            .all()
        )
        assert len(releases) == 1
        assert releases[0].status == "published"
        assert releases[0].content == "# 原始需求\n\n第一版原始正文，不是分析报告"
        assert releases[0].context_json["doc_refs"][0]["raw_context_id"] == "raw-1"
        outbox = list(
            (
                await session.execute(
                    select(KnowledgeOutbox).where(KnowledgeOutbox.project_id == project_uuid)
                )
            )
            .scalars()
            .all()
        )
        assert len(outbox) == 1
        assert outbox[0].payload["requirement_sync"]["content"].startswith("# 原始需求")
        assert outbox[0].payload["requirement_sync"]["priority"] == "P1"
        # 发布不自动创建资产/代码关联
        assert list((await session.execute(select(CodeModule))).scalars().all()) == []
        assert list((await session.execute(select(RequirementCodeLink))).scalars().all()) == []

    # 更新草稿不改变已发布版本
    async with factory() as session:
        await wf.create_parsed_requirement_draft(
            session,
            project_id=project_uuid,
            user=user,
            title="原始需求",
            content="# 原始需求\n\n第二版原始正文",
            source_file=_source_file(pid, "raw-2"),
            requirement_document_id=doc_id,
        )
        await session.commit()
        old = (
            await session.execute(select(RequirementRelease).where(RequirementRelease.id == result_v1["id"]))
        ).scalar_one()
        assert old.content == "# 原始需求\n\n第一版原始正文，不是分析报告"

    # 过期基线冲突
    with pytest.raises(HTTPException) as conflict:
        await _publish(factory, project_uuid, user, doc_id, base_release_id=None)
    assert conflict.value.status_code == 409

    result_v2 = await _publish(
        factory,
        project_uuid,
        user,
        doc_id,
        base_release_id=result_v1["id"],
        priority="P2",
        module="医保",
    )
    assert result_v2["version"] == 2
    assert result_v2["content"] == "# 原始需求\n\n第二版原始正文"
    assert result_v2["base_release_id"] == result_v1["id"]
    async with factory() as session:
        outbox_rows = list(
            (
                await session.execute(
                    select(KnowledgeOutbox).where(KnowledgeOutbox.project_id == project_uuid)
                )
            )
            .scalars()
            .all()
        )
        v2_payloads = [
            row.payload["requirement_sync"]
            for row in outbox_rows
            if row.payload.get("requirement_sync", {}).get("requirement_key") == "REQ-001:v2"
        ]
        assert len(v2_payloads) == 1
        sync = v2_payloads[0]
        assert sync["content"] == "# 原始需求\n\n第二版原始正文"
        assert sync["supersedes_external_id"] == str(result_v1["id"])
        assert "evidence" not in sync
        assert "analysis_session_id" not in sync


async def test_publish_uses_draft_content_without_analysis_session(
    runtime_pg, seed_project, monkeypatch
):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="req-flow-standalone")
    project_uuid = uuid.UUID(pid)
    user = await _seed_user(factory)
    async with factory() as session:
        doc = await wf.create_text_requirement_draft(
            session,
            project_id=project_uuid,
            user=user,
            title="文档草稿标题",
            content="文档草稿中的原始需求正文",
        )
        await session.commit()
        doc_id = doc.id

    monkeypatch.setattr(
        "services.api.knowledge_proxy.create_watermark", AsyncMock(return_value={"id": "wm"})
    )
    result = await _publish(
        factory, project_uuid, user, doc_id, priority="P0", module="医保"
    )
    assert result["title"] == "文档草稿标题"
    assert result["content"] == "文档草稿中的原始需求正文"
    assert result["context_json"]["priority"] == "P0"
    assert result["context_json"]["module"] == "医保"
    assert "analysis_session_id" not in result["context_json"]
    assert "analysis_summary" not in result["context_json"]
    assert "evidence" not in result["context_json"]
    assert "related_relations" not in result["context_json"]


async def _publish(
    factory,
    project_uuid,
    user,
    doc_id,
    *,
    base_release_id=None,
    priority="P1",
    module="医保",
):
    async with factory() as session:
        return await wf.publish_requirement_for_project(
            session,
            project_id=project_uuid,
            user=user,
            body={
                "requirement_document_id": doc_id,
                "base_release_id": base_release_id,
                "priority": priority,
                "module": module,
            },
        )


async def test_publish_enriches_confirmed_doc_ref_and_requires_project_scope(
    runtime_pg, seed_project, monkeypatch
):
    from reqradar.kernel.models import RawContext

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="req-flow-doc-ref")
    project_uuid = uuid.UUID(pid)
    user = await _seed_user(factory)
    raw_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            RawContext(
                id=raw_id,
                project_id=project_uuid,
                type="document",
                uri="/tmp/attach.html",
                original_filename="attach.html",
                size_bytes=1,
                content_hash="hash-attach",
                metadata_={
                    "role": "requirement",
                    "document_id": "doc-attach",
                    "source_id": "doc:doc-attach",
                },
            )
        )
        doc = await wf.create_parsed_requirement_draft(
            session,
            project_id=project_uuid,
            user=user,
            title="需求",
            content="足够长的原始需求正文内容",
            source_file={
                "role": "requirement",
                "raw_context_id": str(raw_id),
                "filename": "attach.html",
            },
        )
        await session.commit()
        doc_id = doc.id

    monkeypatch.setattr(
        "services.api.knowledge_proxy.create_watermark", AsyncMock(return_value={"id": "wm"})
    )
    result = await _publish(factory, project_uuid, user, doc_id)
    doc_refs = result["context_json"]["doc_refs"]
    assert len(doc_refs) == 1
    assert doc_refs[0]["raw_context_id"] == str(raw_id)
    assert doc_refs[0]["content_hash"] == "hash-attach"
    assert doc_refs[0]["document_id"] == "doc-attach"
    assert doc_refs[0]["source_id"] == "doc:doc-attach"
    async with factory() as session:
        outbox = (
            await session.execute(
                select(KnowledgeOutbox).where(KnowledgeOutbox.project_id == project_uuid)
            )
        ).scalars().first()
        assert outbox is not None
        sync_refs = outbox.payload["requirement_sync"]["doc_refs"]
        assert sync_refs == doc_refs
        with pytest.raises(HTTPException) as exc:
            await wf._resolve_doc_refs(
                session,
                project_uuid,
                [{"raw_context_id": str(uuid.uuid4()), "content_hash": "h"}],
                strict=True,
            )
    assert exc.value.status_code == 400


async def test_requirement_detail_and_list_track_outbox_sync_status(
    runtime_pg, seed_project, monkeypatch
):
    from reqradar.kernel.models import KnowledgeOutbox

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="req-sync-status")
    project_uuid = uuid.UUID(pid)
    user = await _seed_user(factory)
    async with factory() as session:
        doc = await wf.create_text_requirement_draft(
            session,
            project_id=project_uuid,
            user=user,
            title="同步状态需求",
            content="足够长的同步状态需求正文",
        )
        await session.commit()
        doc_id = doc.id

    monkeypatch.setattr(
        "services.api.knowledge_proxy.create_watermark", AsyncMock(return_value={"id": "wm"})
    )
    published = await _publish(factory, project_uuid, user, doc_id)
    op_id = published["knowledge_sync_operation_id"]

    async with factory() as session:
        detail = await wf.get_requirement_detail(session, project_uuid, doc_id)
        assert detail["releases"][0]["sync_status"] == "syncing"
        assert detail["latest_sync_status"] == "syncing"
        listed = await wf.list_requirements(session, project_uuid)
        assert listed["items"][0]["latest_sync_status"] == "syncing"

        outbox = (
            await session.execute(
                select(KnowledgeOutbox).where(KnowledgeOutbox.operation_id == op_id)
            )
        ).scalar_one()
        outbox.status = "delivered"
        await session.commit()

    async with factory() as session:
        detail = await wf.get_requirement_detail(session, project_uuid, doc_id)
        assert detail["releases"][0]["sync_status"] == "synced"
        assert detail["latest_sync_status"] == "synced"
        outbox = (
            await session.execute(
                select(KnowledgeOutbox).where(KnowledgeOutbox.operation_id == op_id)
            )
        ).scalar_one()
        outbox.status = "dead_letter"
        await session.commit()

    async with factory() as session:
        detail = await wf.get_requirement_detail(session, project_uuid, doc_id)
        assert detail["releases"][0]["sync_status"] == "failed"
        assert detail["latest_sync_status"] == "failed"
