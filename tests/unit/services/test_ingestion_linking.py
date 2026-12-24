"""Ingestion requirement-code 关联生成测试。"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from reqradar.kernel.models import Chunk, CodeModule, RawContext, RequirementCodeLink
from services.ingestion.app import _link_requirement_code, build_document_identity


def test_build_document_identity_is_stable_by_project_and_filename():
    first = build_document_identity("p-1", "req.md")
    second = build_document_identity("p-1", "req.md")
    other_project = build_document_identity("p-2", "req.md")
    other_file = build_document_identity("p-1", "spec.md")
    assert first == second == ("p-1:req.md", "doc:p-1:req.md")
    assert first != other_project
    assert first != other_file


async def test_link_requirement_code_creates_traceable_links(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    project_id = await seed_project(factory, name="link-test")
    pid = uuid.UUID(project_id)
    chunk_id = uuid.uuid4()
    module_id = uuid.uuid4()
    async with factory() as session:
        raw = RawContext(
            id=uuid.uuid4(),
            project_id=pid,
            type="document",
            uri="mem://req",
            original_filename="req.md",
            size_bytes=10,
            content_hash="h",
            source="upload",
        )
        session.add(raw)
        session.add(
            Chunk(
                id=chunk_id,
                project_id=pid,
                raw_context_id=raw.id,
                chunk_type="paragraph",
                content="登录功能需要调用 AuthService.verify_token 并读取 auth.py 实现",
                position=0,
            )
        )
        session.add(
            CodeModule(
                id=module_id,
                project_id=pid,
                module_type="module",
                qualified_name="AuthService",
                short_name="AuthService",
                file_path="auth.py",
                line_start=1,
            )
        )
        await session.commit()

    async with factory() as session:
        created = await _link_requirement_code(
            session, pid, chunk_ids={chunk_id}, module_ids={module_id}
        )
        await session.commit()
        assert created == 1
        links = (
            (
                await session.execute(
                    select(RequirementCodeLink).where(RequirementCodeLink.project_id == pid)
                )
            )
            .scalars()
            .all()
        )
        assert len(links) == 1
        link = links[0]
        assert link.chunk_id == chunk_id
        assert link.code_module_id == module_id
        assert link.link_type == "annotation"
        assert link.confidence >= 0.8
        assert "AuthService" in (link.evidence or "")

    # 重复执行幂等，不产生重复关联
    async with factory() as session:
        again = await _link_requirement_code(
            session, pid, chunk_ids={chunk_id}, module_ids={module_id}
        )
        await session.commit()
        assert again == 0
