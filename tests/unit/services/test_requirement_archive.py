"""需求归档（Markdown zip）导入产品功能测试。"""

from __future__ import annotations

import io
import json
import uuid
import zipfile

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from reqradar.kernel.enums import ReleaseStatus
from reqradar.kernel.models import (
    KnowledgeOutbox,
    OperationAuditLog,
    RequirementDocument,
    RequirementRelease,
)
from services.api import requirement_archive as archive


def _zip_bytes(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_parse_requirement_archive_skips_readme_and_non_markdown():
    data = _zip_bytes(
        {
            "v2.20/README.md": "# index\n",
            "v2.20/01-收费.md": "# 收费医保优化\n\n正文内容\n",
            "v2.20/manifest.json": json.dumps({"x": 1}),
            "v2.20/raw/pages.json": "{}",
        }
    )
    docs = archive.parse_requirement_archive(data)
    assert len(docs) == 1
    doc = docs[0]
    assert doc["release_code"] == "v2.20/01-收费"
    assert doc["collection"] == "v2.20"
    assert doc["title"] == "收费医保优化"
    assert doc["content_hash"]


def test_parse_requirement_archive_rejects_path_traversal():
    data = _zip_bytes({"../evil.md": "# x"})
    try:
        archive.parse_requirement_archive(data)
    except ValueError as exc:
        assert "非法路径" in str(exc)
    else:
        raise AssertionError("expected ValueError")


async def test_preview_archive_reports_version_plan(runtime_pg, seed_project):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="archive-preview")
    data = _zip_bytes({"v2.20/01-收费.md": "# 收费\n\n第一版\n"})
    async with factory() as session:
        preview = await archive.preview_archive(session, uuid.UUID(pid), data)
    assert preview["summary"] == {"total": 1, "new": 1, "updated": 0, "unchanged": 0}
    assert preview["documents"][0]["next_version"] == 1


async def test_import_archive_creates_documents_releases_and_publishes(
    runtime_pg, seed_project, monkeypatch
):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="archive-import")

    async def fake_ingest(project_id: str, *, release_code: str, content: str):
        return {
            "raw_context_id": str(uuid.uuid4()),
            "content_hash": "hash-" + release_code,
            "document_id": f"{project_id}:{release_code}",
            "source_id": f"doc:{project_id}:{release_code}",
            "items_count": 2,
        }

    monkeypatch.setattr(archive, "_ingest_markdown_document", fake_ingest)
    data = _zip_bytes(
        {
            "v2.20/README.md": "# index\n",
            "v2.20/01-收费.md": "# 收费医保优化\n\n需求正文\n",
            "v2.22/07-收费.md": "# 收费优化\n\n另一份需求\n",
        }
    )
    from reqradar.kernel.models import User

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
    user = {"user_id": str(user_id), "username": "tester"}
    async with factory() as session:
        result = await archive.import_archive(
            session, project_id=uuid.UUID(pid), user=user, data=data, publish=True
        )
    assert result["summary"] == {"total": 2, "created": 2, "unchanged": 0, "published": 2}
    assert all(item["status"] == "published" for item in result["items"])

    async with factory() as session:
        docs = list((await session.execute(select(RequirementDocument))).scalars().all())
        assert len(docs) == 2
        releases = list((await session.execute(select(RequirementRelease))).scalars().all())
        assert len(releases) == 2
        assert all(r.status == ReleaseStatus.PUBLISHED for r in releases)
        assert all(r.context_json.get("content_hash") for r in releases)
        outbox = list((await session.execute(select(KnowledgeOutbox))).scalars().all())
        assert len(outbox) == 2
        payload = outbox[0].payload
        assert payload["batch_type"] == "sync_requirement"
        sync = payload["requirement_sync"]
        assert sync["doc_ref"]["raw_context_id"]
        assert sync["requirement_key"].endswith(":v1")
        audits = list((await session.execute(select(OperationAuditLog))).scalars().all())
        assert any(a.action == "import_requirement_archive" for a in audits)

    # 再次导入相同内容：版本计划 unchanged，不新增版本
    async with factory() as session:
        again = await archive.import_archive(
            session, project_id=uuid.UUID(pid), user=user, data=data, publish=True
        )
    assert again["summary"] == {"total": 2, "created": 0, "unchanged": 2, "published": 0}


async def test_import_archive_compensates_l0_on_midway_failure(
    runtime_pg, seed_project, monkeypatch
):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="archive-compensate")
    calls: list[tuple[str, list[str]]] = []
    ingest_calls = 0

    async def fake_ingest(project_id: str, *, release_code: str, content: str):
        nonlocal ingest_calls
        ingest_calls += 1
        if ingest_calls == 2:
            raise RuntimeError("ingestion unavailable")
        raw_id = str(uuid.uuid4())
        return {
            "raw_context_id": raw_id,
            "content_hash": "hash-" + release_code,
            "document_id": f"{project_id}:{release_code}",
            "source_id": f"doc:{project_id}:{release_code}",
            "items_count": 1,
        }

    async def fake_cleanup(project_id: str, raw_context_ids: list[str]):
        calls.append((project_id, list(raw_context_ids)))

    monkeypatch.setattr(archive, "_ingest_markdown_document", fake_ingest)
    monkeypatch.setattr(archive, "_cleanup_l0_documents", fake_cleanup)
    data = _zip_bytes(
        {
            "v2.20/01-收费.md": "# 收费\n\n正文一\n",
            "v2.20/02-药房.md": "# 药房\n\n正文二\n",
        }
    )
    from reqradar.kernel.models import User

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
    user = {"user_id": str(user_id), "username": "tester"}
    async with factory() as session:
        with pytest.raises(HTTPException) as exc:
            await archive.import_archive(
                session, project_id=uuid.UUID(pid), user=user, data=data, publish=True
            )
    assert exc.value.status_code == 502
    assert len(calls) == 1
    assert calls[0][0] == pid
    assert len(calls[0][1]) == 1
    async with factory() as session:
        docs = list(
            (
                await session.execute(
                    select(RequirementDocument).where(
                        RequirementDocument.project_id == uuid.UUID(pid)
                    )
                )
            )
            .scalars()
            .all()
        )
        releases = list(
            (
                await session.execute(
                    select(RequirementRelease).where(
                        RequirementRelease.project_id == uuid.UUID(pid)
                    )
                )
            )
            .scalars()
            .all()
        )
        outbox = list(
            (
                await session.execute(
                    select(KnowledgeOutbox).where(KnowledgeOutbox.project_id == uuid.UUID(pid))
                )
            )
            .scalars()
            .all()
        )
    assert docs == []
    assert releases == []
    assert outbox == []


async def test_cleanup_l0_documents_swallows_unexpected_client_errors(monkeypatch):
    class _BoomClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            raise ValueError("invalid ingestion url")

    monkeypatch.setattr(archive.httpx, "AsyncClient", _BoomClient)
    await archive._cleanup_l0_documents("project-1", ["raw-1"], attempts=1)


async def test_import_archive_preserves_original_error_when_cleanup_fails(
    runtime_pg, seed_project, monkeypatch
):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="archive-preserve-error")
    from reqradar.kernel.models import User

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

    async def fake_ingest(project_id: str, *, release_code: str, content: str):
        raise RuntimeError("ingestion unavailable")

    async def boom_cleanup(*args, **kwargs):
        raise RuntimeError("cleanup failed")

    monkeypatch.setattr(archive, "_ingest_markdown_document", fake_ingest)
    monkeypatch.setattr(archive, "_cleanup_l0_documents", boom_cleanup)
    data = _zip_bytes({"v2.20/01-收费.md": "# 收费\n\n正文\n"})
    user = {"user_id": str(user_id), "username": "tester"}
    async with factory() as session:
        with pytest.raises(HTTPException) as exc:
            await archive.import_archive(
                session, project_id=uuid.UUID(pid), user=user, data=data, publish=False
            )
    assert exc.value.status_code == 502
    assert "ingestion unavailable" in str(exc.value.detail)


async def test_cleanup_l0_documents_logs_partial_failed_files(monkeypatch, caplog):
    class _PartialClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            return type(
                "Resp",
                (),
                {
                    "status_code": 200,
                    "text": "",
                    "json": lambda self: {
                        "failed_files": [{"raw_context_id": "raw-1", "reason": "locked"}]
                    },
                },
            )()

    monkeypatch.setattr(archive.httpx, "AsyncClient", _PartialClient)
    with caplog.at_level("WARNING"):
        await archive._cleanup_l0_documents("project-1", ["raw-1"], attempts=1)
    assert any("raw-1" in rec.message for rec in caplog.records)


async def test_import_archive_preserves_original_error_when_cleanup_cancelled(
    runtime_pg, seed_project, monkeypatch
):
    import asyncio

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="archive-cleanup-cancel")
    from reqradar.kernel.models import User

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

    async def fake_ingest(project_id: str, *, release_code: str, content: str):
        raise RuntimeError("ingestion unavailable")

    async def cancelled_cleanup(*args, **kwargs):
        raise asyncio.CancelledError()

    monkeypatch.setattr(archive, "_ingest_markdown_document", fake_ingest)
    monkeypatch.setattr(archive, "_cleanup_l0_documents", cancelled_cleanup)
    data = _zip_bytes({"v2.20/01-收费.md": "# 收费\n\n正文\n"})
    user = {"user_id": str(user_id), "username": "tester"}
    async with factory() as session:
        with pytest.raises(HTTPException) as exc:
            await archive.import_archive(
                session, project_id=uuid.UUID(pid), user=user, data=data, publish=False
            )
    assert exc.value.status_code == 502
