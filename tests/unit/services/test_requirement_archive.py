"""需求归档（Markdown zip）导入产品功能测试。"""

from __future__ import annotations

import hashlib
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


def _zip_bytes(files: dict[str, str | bytes]) -> bytes:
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


def test_parse_requirement_archive_supports_multiformat_documents():
    data = _zip_bytes(
        {
            "v2.20/README.md": "# index\n",
            "v2.20/01-收费.md": "# 收费\n\n正文内容\n",
            "v2.20/02-流程.pdf": b"%PDF-1.4 fake",
            "v2.20/03-接口.docx": b"PK\x03\x04fake-docx",
            "v2.20/04-页面.html": "<html><body><h1>页面需求</h1></body></html>",
        }
    )
    docs = archive.parse_requirement_archive(data)
    by_code = {doc["release_code"]: doc for doc in docs}
    assert set(by_code) == {
        "v2.20/01-收费",
        "v2.20/02-流程",
        "v2.20/03-接口",
        "v2.20/04-页面",
    }
    assert by_code["v2.20/01-收费"]["source_format"] == "md"
    assert by_code["v2.20/01-收费"]["content"].startswith("# 收费")
    assert by_code["v2.20/02-流程"]["source_format"] == "pdf"
    assert by_code["v2.20/02-流程"]["raw_bytes"] == b"%PDF-1.4 fake"
    assert by_code["v2.20/02-流程"]["content"] == ""
    assert by_code["v2.20/04-页面"]["source_format"] == "html"
    assert by_code["v2.20/04-页面"]["title"] == "页面需求"
    assert by_code["v2.20/02-流程"]["title"] == "02-流程"
    assert archive.archive_document_filename("v2.20/01-收费", ".pdf").endswith(".pdf")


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


async def test_import_archive_converts_multiformat_documents(
    runtime_pg, seed_project, monkeypatch
):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="archive-multi")
    md_calls: list[tuple[str, str]] = []
    binary_calls: list[tuple[str, bytes, str]] = []

    async def fake_ingest_markdown(project_id: str, *, release_code: str, content: str):
        md_calls.append((release_code, content))
        return {
            "raw_context_id": str(uuid.uuid4()),
            "content_hash": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            "document_id": f"{project_id}:md:{release_code}",
            "source_id": f"doc:{project_id}:md:{release_code}",
            "items_count": 1,
        }

    async def fake_ingest_document(
        project_id: str, *, filename: str, content: bytes, mime: str
    ):
        binary_calls.append((filename, content, mime))
        suffix = filename.rsplit(".", 1)[-1]
        if suffix == "pdf":
            title = "流程需求标题"
            markdown = "# 流程需求标题\n\n转换后的流程需求正文"
        else:
            title = "接口需求"
            markdown = "# 接口需求\n\n转换后的接口说明正文"
        return {
            "raw_context_id": str(uuid.uuid4()),
            "content_hash": hashlib.sha256(content).hexdigest(),
            "document_id": f"{project_id}:{filename}",
            "source_id": f"doc:{project_id}:{filename}",
            "title": title,
            "markdown_text": markdown,
            "items_count": 2,
            "converted_uri": f"{project_id}/converted-{suffix}.md",
            "converter": "markitdown",
            "converter_version": "1.0",
            "assets": [{"asset_id": "a" * 24, "filename": "image1.png"}],
            "warnings": ["image_ocr_not_configured"],
        }

    monkeypatch.setattr(archive, "_ingest_markdown_document", fake_ingest_markdown)
    monkeypatch.setattr(archive, "_ingest_archive_document", fake_ingest_document)
    data = _zip_bytes(
        {
            "v2.20/README.md": "# index\n",
            "v2.20/01-收费.md": "# 收费\n\n收费正文\n",
            "v2.20/02-流程.pdf": b"%PDF-1.4 flow",
            "v2.20/03-接口.docx": b"PK\x03\x04docx",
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
        preview = await archive.preview_archive(session, uuid.UUID(pid), data)
    assert preview["summary"] == {"total": 3, "new": 3, "updated": 0, "unchanged": 0}
    pdf_preview = next(d for d in preview["documents"] if d["release_code"] == "v2.20/02-流程")
    assert pdf_preview["source_format"] == "pdf"
    assert pdf_preview["requires_conversion"] is True

    async with factory() as session:
        result = await archive.import_archive(
            session, project_id=uuid.UUID(pid), user=user, data=data, publish=True
        )
    assert result["summary"] == {"total": 3, "created": 3, "unchanged": 0, "published": 3}
    assert len(md_calls) == 1
    assert len(binary_calls) == 2
    assert {call[1] for call in binary_calls} == {b"%PDF-1.4 flow", b"PK\x03\x04docx"}
    assert all(call[0].endswith((".pdf", ".docx")) for call in binary_calls)

    async with factory() as session:
        releases = list((await session.execute(select(RequirementRelease))).scalars().all())
        by_code = {release.release_code: release for release in releases}
        pdf_release = by_code["v2.20/02-流程"]
        assert pdf_release.title == "流程需求标题"
        assert "转换后的流程需求正文" in pdf_release.content
        assert pdf_release.context_json["source_format"] == "pdf"
        assert pdf_release.context_json["archive_content_hash"] == hashlib.sha256(
            b"%PDF-1.4 flow"
        ).hexdigest()
        assert pdf_release.context_json["assets"][0]["asset_id"] == "a" * 24
        assert pdf_release.context_json["converter"] == "markitdown"
        docs = list((await session.execute(select(RequirementDocument))).scalars().all())
        pdf_doc = next(doc for doc in docs if doc.release_code == "v2.20/02-流程")
        assert pdf_doc.consolidated_text == pdf_release.content
        assert pdf_doc.source_files[0]["source_format"] == "pdf"
        assert pdf_doc.source_files[0]["archive_filename"].endswith(".pdf")
        assert pdf_doc.source_files[0]["role"] == "requirement"

    # 再次导入相同内容：二进制按归档哈希判定未变化，不再调用转换/摄取
    md_calls.clear()
    binary_calls.clear()
    async with factory() as session:
        again = await archive.import_archive(
            session, project_id=uuid.UUID(pid), user=user, data=data, publish=True
        )
    assert again["summary"] == {"total": 3, "created": 0, "unchanged": 3, "published": 0}
    assert md_calls == []
    assert binary_calls == []


async def test_import_archive_rejects_empty_converted_markdown(
    runtime_pg, seed_project, monkeypatch
):
    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="archive-empty-convert")

    async def fake_ingest_document(project_id: str, *, filename: str, content: bytes, mime: str):
        return {
            "raw_context_id": str(uuid.uuid4()),
            "content_hash": hashlib.sha256(content).hexdigest(),
            "markdown_text": "",
        }

    monkeypatch.setattr(archive, "_ingest_archive_document", fake_ingest_document)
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
    data = _zip_bytes({"v2.20/扫描件.pdf": b"%PDF-empty"})
    async with factory() as session:
        with pytest.raises(HTTPException) as exc:
            await archive.import_archive(
                session, project_id=uuid.UUID(pid), user=user, data=data, publish=True
            )
    assert exc.value.status_code == 502
    assert "未返回 Markdown 正文" in str(exc.value.detail)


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
