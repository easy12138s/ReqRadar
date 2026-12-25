"""Ingestion requirement-code 关联生成测试。"""

from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace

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


class _FakeVectorizer:
    model = "fake-embedding"
    signature = "fake-signature"

    def vectorize(self, inputs):
        from reqradar.ingestion.vectorizer import VectorizeResult

        return [VectorizeResult(id=item.id, vector=[0.1, 0.2, 0.3]) for item in inputs]


class _FakeIngestRequest:
    app = SimpleNamespace(
        state=SimpleNamespace(vectorizer=_FakeVectorizer(), is_postgres=False)
    )


async def test_ingest_code_migrates_legacy_paths_and_is_idempotent(
    runtime_pg, seed_project, tmp_path
):
    from reqradar.ingestion.parsers.code_parser import CodeParser
    from services.ingestion.app import IngestCodeRequest, ingest_code

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="code-index-idempotent")
    repo = tmp_path / "repo"
    source_file = repo / "services" / "order" / "order_service.py"
    source_file.parent.mkdir(parents=True)
    source_file.write_text(
        "class OrderService:\n"
        "    def cancel_order(self):\n"
        "        return True\n",
        encoding="utf-8",
    )
    parsed = CodeParser().parse_directory(repo)
    assert parsed
    first = parsed[0]
    rel_path = source_file.relative_to(repo).as_posix()
    relative_id = uuid.uuid4()
    legacy_id = uuid.uuid4()

    async with factory() as session:
        for row_id, file_path in (
            (legacy_id, str(source_file)),
            (relative_id, rel_path),
        ):
            session.add(
                CodeModule(
                    id=row_id,
                    project_id=uuid.UUID(pid),
                    module_type=first.module_type,
                    qualified_name=first.qualified_name,
                    short_name=first.short_name,
                    file_path=file_path,
                    line_start=first.line_start,
                    line_end=first.line_end,
                )
            )
        await session.commit()

    request = IngestCodeRequest(project_id=pid, repo_path=str(repo))
    async with factory() as session:
        response = await ingest_code(request, session, _FakeIngestRequest())
    assert response.items_count == len(parsed)

    async with factory() as session:
        rows = (
            (
                await session.execute(
                    select(CodeModule).where(CodeModule.project_id == uuid.UUID(pid))
                )
            )
            .scalars()
            .all()
        )
    assert len(rows) == len(parsed)
    assert all(not Path(row.file_path).is_absolute() for row in rows)
    assert all(row.file_path == rel_path for row in rows)
    ids_after_first = {row.id for row in rows}
    assert relative_id in ids_after_first
    assert legacy_id not in ids_after_first

    async with factory() as session:
        await ingest_code(request, session, _FakeIngestRequest())
    async with factory() as session:
        rows_again = (
            (
                await session.execute(
                    select(CodeModule).where(CodeModule.project_id == uuid.UUID(pid))
                )
            )
            .scalars()
            .all()
        )
    assert len(rows_again) == len(parsed)
    assert {row.id for row in rows_again} == ids_after_first


async def test_ingest_code_deferred_embedding_invalidates_changed_vectors(
    runtime_pg, seed_project, tmp_path
):
    from services.ingestion.app import IngestCodeRequest, ingest_code

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="code-defer-embed")
    repo = tmp_path / "repo"
    source_file = repo / "services" / "billing.py"
    source_file.parent.mkdir(parents=True)
    source_file.write_text("def calc():\n    return 1\n", encoding="utf-8")

    async def _ingest(embed: bool):
        request = IngestCodeRequest(project_id=pid, repo_path=str(repo), embed=embed)
        async with factory() as session:
            await ingest_code(request, session, _FakeIngestRequest())

    async def _calc_row():
        async with factory() as session:
            rows = (
                (
                    await session.execute(
                        select(CodeModule).where(
                            CodeModule.project_id == uuid.UUID(pid),
                            CodeModule.short_name == "calc",
                        )
                    )
                )
                .scalars()
                .all()
            )
        assert len(rows) == 1
        return rows[0]

    await _ingest(True)
    first = await _calc_row()
    first_hash = first.content_hash
    assert first.embedding is not None

    # 内容未变化时 embed=False 保留已有向量
    await _ingest(False)
    unchanged = await _calc_row()
    assert unchanged.id == first.id
    assert unchanged.embedding is not None

    # 内容变化且 embed=False：旧向量失效，等待后续 embed=True 重算
    source_file.write_text("def calc():\n    return 2\n", encoding="utf-8")
    await _ingest(False)
    changed = await _calc_row()
    assert changed.id == first.id
    assert changed.content_hash != first_hash
    assert changed.embedding is None
    assert changed.embedding_model is None
    assert changed.embedding_signature is None

    # 再以 embed=True 运行会重新向量化
    await _ingest(True)
    recomputed = await _calc_row()
    assert recomputed.embedding is not None
    assert recomputed.embedding_signature == "fake-signature"


async def test_ingest_cleanup_removes_l0_rows_links_and_file(runtime_pg, seed_project, tmp_path):
    from services.ingestion.app import IngestCleanupRequest, ingest_cleanup

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="l0-cleanup")
    project_uuid = uuid.UUID(pid)
    raw_id = uuid.uuid4()
    chunk_id = uuid.uuid4()
    module_id = uuid.uuid4()
    l0_root = tmp_path / "l0"
    raw_dir = l0_root / pid / "20260101_000000"
    raw_dir.mkdir(parents=True)
    raw_file = raw_dir / "doc.md"
    raw_file.write_text("# 测试\n", encoding="utf-8")
    child_id = uuid.uuid4()
    git_raw_id = uuid.uuid4()
    other_project_id = await seed_project(factory, name="l0-cleanup-other")
    other_raw_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            RawContext(
                id=raw_id,
                project_id=project_uuid,
                type="document",
                uri=str(raw_file),
                original_filename="doc.md",
                size_bytes=8,
                content_hash="hash",
                source="upload",
            )
        )
        await session.flush()
        session.add(
            RawContext(
                id=child_id,
                project_id=project_uuid,
                type="document",
                uri=str(l0_root / pid / "child.md"),
                original_filename="child.md",
                size_bytes=4,
                content_hash="hash-child",
                source="upload",
                superseded_by=raw_id,
            )
        )
        session.add(
            RawContext(
                id=git_raw_id,
                project_id=project_uuid,
                type="git_history",
                uri="git://repo",
                original_filename="repo",
                size_bytes=0,
                content_hash="",
                source="cli",
            )
        )
        session.add(
            RawContext(
                id=other_raw_id,
                project_id=uuid.UUID(other_project_id),
                type="document",
                uri=str(raw_file),
                original_filename="other.md",
                size_bytes=8,
                content_hash="hash-other",
                source="upload",
            )
        )
        await session.flush()
        session.add(
            Chunk(
                id=chunk_id,
                project_id=project_uuid,
                raw_context_id=raw_id,
                chunk_type="paragraph",
                content="正文",
                position=0,
            )
        )
        session.add(
            CodeModule(
                id=module_id,
                project_id=project_uuid,
                module_type="module",
                qualified_name="demo",
                short_name="demo",
                file_path="demo.py",
                line_start=1,
            )
        )
        await session.flush()
        session.add(
            RequirementCodeLink(
                project_id=project_uuid,
                chunk_id=chunk_id,
                code_module_id=module_id,
                link_type="annotation",
                confidence=0.8,
            )
        )
        await session.commit()
    fake_request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(l0_storage_path=l0_root))
    )
    async with factory() as session:
        result = await ingest_cleanup(
            IngestCleanupRequest(
                project_id=pid,
                raw_context_ids=[str(raw_id), str(git_raw_id), str(other_raw_id)],
            ),
            session,
            fake_request,
        )
    assert result["deleted_raw_contexts"] == 1
    assert result["deleted_chunks"] == 1
    assert result["deleted_links"] == 1
    assert result["deleted_files"] == 1
    assert result["failed_files"] == []
    assert not raw_file.exists()
    async with factory() as session:
        assert await session.get(RawContext, raw_id) is None
        assert await session.get(Chunk, chunk_id) is None
        child = await session.get(RawContext, child_id)
        assert child is not None and child.superseded_by is None
        assert await session.get(RawContext, git_raw_id) is not None
        assert await session.get(RawContext, other_raw_id) is not None
        links = list((await session.execute(select(RequirementCodeLink))).scalars().all())
        assert links == []


async def test_ingest_cleanup_retains_rows_when_file_unlink_fails(
    runtime_pg, seed_project, tmp_path, monkeypatch
):
    from services.ingestion.app import IngestCleanupRequest, ingest_cleanup

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="l0-cleanup-retry")
    project_uuid = uuid.UUID(pid)
    raw_id = uuid.uuid4()
    l0_root = tmp_path / "l0"
    raw_dir = l0_root / pid
    raw_dir.mkdir(parents=True)
    raw_file = raw_dir / "retry.md"
    raw_file.write_text("# retry\n", encoding="utf-8")
    async with factory() as session:
        session.add(
            RawContext(
                id=raw_id,
                project_id=project_uuid,
                type="document",
                uri=str(raw_file),
                original_filename="retry.md",
                size_bytes=8,
                content_hash="hash-retry",
                source="upload",
            )
        )
        await session.commit()
    fake_request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(l0_storage_path=l0_root))
    )
    original_unlink = Path.unlink

    def fail_unlink(self, *args, **kwargs):
        raise PermissionError("locked file")

    monkeypatch.setattr(Path, "unlink", fail_unlink)
    async with factory() as session:
        first = await ingest_cleanup(
            IngestCleanupRequest(project_id=pid, raw_context_ids=[str(raw_id)]),
            session,
            fake_request,
        )
    assert first["deleted_raw_contexts"] == 0
    assert first["failed_files"][0]["raw_context_id"] == str(raw_id)
    async with factory() as session:
        assert await session.get(RawContext, raw_id) is not None

    monkeypatch.setattr(Path, "unlink", original_unlink)
    async with factory() as session:
        second = await ingest_cleanup(
            IngestCleanupRequest(project_id=pid, raw_context_ids=[str(raw_id)]),
            session,
            fake_request,
        )
    assert second["deleted_raw_contexts"] == 1
    assert second["deleted_files"] == 1
    assert second["failed_files"] == []
    assert not raw_file.exists()
