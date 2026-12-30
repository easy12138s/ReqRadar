"""需求文档 API、资产访问与 chunk 检索测试。"""

from __future__ import annotations

import uuid
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

from reqradar.kernel.models import Chunk, RawContext, RequirementDocument, User


async def _user(factory) -> dict:
    uid = uuid.uuid4()
    async with factory() as session:
        session.add(
            User(
                id=uid,
                username=f"api-{uid.hex[:8]}",
                email=f"{uid.hex[:8]}@example.com",
                hashed_password="x",
            )
        )
        await session.commit()
    return {
        "user_id": str(uid),
        "username": "admin",
        "role": "admin",
        "is_superuser": True,
        "project_scope": None,
        "project_roles": None,
    }


async def test_direct_requirement_draft_endpoint(runtime_pg, seed_project):
    from services.api.app import RequirementDocumentDraftRequest, create_requirement_document_draft

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="draft-api")
    user = await _user(factory)
    async with factory() as session:
        out = await create_requirement_document_draft(
            pid,
            RequirementDocumentDraftRequest(title="新需求", content="原始需求正文内容足够长"),
            session,
            user,
        )
        assert out["requirement_document_id"]
        assert out["title"] == "新需求"
        assert out["markdown_text"] == "原始需求正文内容足够长"
        doc = await session.get(RequirementDocument, out["requirement_document_id"])
        assert doc is not None and doc.status == "draft" and doc.release_code


async def test_parse_requirement_document_endpoint_creates_draft_and_attachment_not_doc(
    runtime_pg, seed_project, monkeypatch
):
    from services.api import app as api_app

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="parse-api")
    user = await _user(factory)

    class FakeResponse:
        status_code = 200

        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, data=None, files=None, headers=None):
            assert data["return_markdown"] == "true"
            raw_id = str(uuid.uuid4())
            return FakeResponse(
                {
                    "raw_context_id": raw_id,
                    "content_hash": "hash-parse",
                    "document_id": f"{pid}:req.docx",
                    "source_id": f"doc:{pid}:req.docx",
                    "role": data.get("role"),
                    "title": "解析标题",
                    "markdown_preview": "# 解析标题\n\n正文",
                    "markdown_text": "# 解析标题\n\n正文内容",
                    "chunk_count": 1,
                    "section_count": 1,
                    "embedding_ids": [str(uuid.uuid4())],
                    "assets": [
                        {
                            "asset_id": "a" * 24,
                            "filename": "image1.png",
                            "mime": "image/png",
                            "size_bytes": 10,
                            "sha256": "hash",
                            "extraction_status": "skipped",
                            "storage_path": "should-not-leak",
                        }
                    ],
                    "warnings": [],
                    "converted_uri": "x/converted.md",
                    "converter": "markitdown",
                    "converter_version": "1.0",
                }
            )

    monkeypatch.setattr(api_app.httpx, "AsyncClient", FakeClient)
    upload = UploadFile(BytesIO(b"fake doc bytes"), filename="req.docx")
    async with factory() as session:
        out = await api_app.parse_requirement_document(
            pid,
            session,
            user,
            file=upload,
            role="requirement",
            requirement_document_id=None,
            title=None,
            release_code="REQ-PARSE",
        )
    assert out["requirement_document_id"]
    assert out["role"] == "requirement"
    assert out["document"]["release_code"] == "REQ-PARSE"
    assert out["assets"][0]["asset_id"] == "a" * 24
    assert "storage_path" not in out["assets"][0]

    async with factory() as session:
        doc = await session.get(RequirementDocument, out["requirement_document_id"])
        assert doc is not None
        assert doc.consolidated_text == "# 解析标题\n\n正文内容"
        assert doc.source_files[0]["raw_context_id"]

    # attachment role does not create RequirementDocument
    upload2 = UploadFile(BytesIO(b"attachment"), filename="note.md")
    async with factory() as session:
        out2 = await api_app.parse_requirement_document(
            pid,
            session,
            user,
            file=upload2,
            role="attachment",
            requirement_document_id=None,
            title=None,
            release_code=None,
        )
    assert out2["role"] == "attachment"
    assert "requirement_document_id" not in out2


async def test_requirement_asset_endpoint_enforces_project_scope(
    runtime_pg, seed_project, tmp_path, monkeypatch
):
    from services.api import app as api_app

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="asset-project")
    other_pid = await seed_project(factory, name="asset-other")
    user = await _user(factory)
    l0_root = tmp_path / "l0"
    asset_id = "b" * 24
    asset_file = l0_root / pid / "raw" / "assets" / f"{asset_id}.png"
    asset_file.parent.mkdir(parents=True)
    asset_file.write_bytes(b"\x89PNG\r\n\x1a\nasset")
    monkeypatch.setenv("L0_STORAGE_PATH", str(l0_root))
    async with factory() as session:
        session.add(
            RawContext(
                id=uuid.uuid4(),
                project_id=uuid.UUID(pid),
                type="document",
                uri=str(l0_root / pid / "raw" / "req.docx"),
                original_filename="req.docx",
                size_bytes=10,
                content_hash="h",
                metadata_={
                    "assets": [
                        {
                            "asset_id": asset_id,
                            "storage_path": f"{pid}/raw/assets/{asset_id}.png",
                            "mime": "image/png",
                            "filename": "img.png",
                        }
                    ]
                },
            )
        )
        await session.commit()
    async with factory() as session:
        response = await api_app.get_requirement_document_asset(pid, asset_id, session, user)
        assert Path(response.path) == asset_file.resolve()
        assert response.media_type == "image/png"
    async with factory() as session:
        with pytest.raises(HTTPException) as exc:
            await api_app.get_requirement_document_asset(other_pid, asset_id, session, user)
        assert exc.value.status_code == 404


async def test_ingestion_document_saves_converted_markdown_metadata_and_chunks(
    runtime_pg, seed_project, tmp_path
):
    from services.ingestion.app import ingest_document

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="ingest-doc")
    l0_root = tmp_path / "l0"
    l0_root.mkdir()
    upload = UploadFile(BytesIO("# 费用\n\n## 退费\n\n退费需要校验票据".encode()), filename="req.md")
    fake_request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                vectorizer=SimpleNamespace(model="m", signature="sig", vectorize=lambda inputs: []),
                l0_storage_path=l0_root,
                image_interpreter=None,
                is_postgres=False,
            )
        )
    )
    async with factory() as session:
        response = await ingest_document(
            session,
            fake_request,
            project_id=pid,
            file=upload,
            embed=False,
            role="requirement",
            return_markdown=True,
        )
    assert response.role == "requirement"
    assert response.title == "费用"
    assert response.markdown_text and "退费需要校验票据" in response.markdown_text
    assert response.chunk_count and response.chunk_count >= 1
    async with factory() as session:
        raw = await session.get(RawContext, uuid.UUID(response.raw_context_id))
        assert raw is not None
        assert raw.metadata_["role"] == "requirement"
        assert raw.metadata_["converter"] == "plain-text"
        assert raw.metadata_["converted_storage_path"]
        converted = l0_root / raw.metadata_["converted_storage_path"]
        assert converted.is_file() and "退费" in converted.read_text(encoding="utf-8")
        chunks = list(
            (
                await session.execute(
                    Chunk.__table__.select().where(Chunk.raw_context_id == raw.id)
                )
            ).all()
        )
        assert chunks
        assert any("费用 / 退费" in str(row.section_path or "") for row in chunks)


async def test_session_document_context_only_loads_bound_raw_contexts(runtime_pg, seed_project):
    from reqradar.cognitive_rt.runtime.session_api import SessionService

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="bound-docs")
    other_pid = await seed_project(factory, name="other-docs")
    project_uuid = uuid.UUID(pid)
    other_uuid = uuid.UUID(other_pid)
    raw_main = uuid.uuid4()
    raw_attach = uuid.uuid4()
    raw_other = uuid.uuid4()
    async with factory() as session:
        session.add_all(
            [
                RawContext(
                    id=raw_main,
                    project_id=project_uuid,
                    type="document",
                    uri="/tmp/main.md",
                    original_filename="main.md",
                    size_bytes=1,
                    content_hash="h-main",
                    metadata_={"role": "requirement"},
                ),
                RawContext(
                    id=raw_attach,
                    project_id=project_uuid,
                    type="document",
                    uri="/tmp/attach.md",
                    original_filename="attach.md",
                    size_bytes=1,
                    content_hash="h-attach",
                    metadata_={"role": "attachment"},
                ),
                RawContext(
                    id=raw_other,
                    project_id=other_uuid,
                    type="document",
                    uri="/tmp/other.md",
                    original_filename="other.md",
                    size_bytes=1,
                    content_hash="h-other",
                    metadata_={"role": "requirement"},
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                Chunk(
                    project_id=project_uuid,
                    raw_context_id=raw_main,
                    chunk_type="paragraph",
                    content="主需求内容",
                    position=0,
                ),
                Chunk(
                    project_id=project_uuid,
                    raw_context_id=raw_attach,
                    chunk_type="paragraph",
                    content="附件内容",
                    position=0,
                ),
                Chunk(
                    project_id=other_uuid,
                    raw_context_id=raw_other,
                    chunk_type="paragraph",
                    content="其他项目内容",
                    position=0,
                ),
            ]
        )
        await session.commit()
    service = SessionService(sync_db_session_factory=runtime_pg["sync_factory"])
    bound = await service.get_project_documents(pid, raw_context_ids=[str(raw_main)])
    assert len(bound) == 1
    assert bound[0]["raw_context_id"] == str(raw_main)
    assert bound[0]["role"] == "requirement"
    assert bound[0]["chunks"][0]["content"] == "主需求内容"
    assert await service.get_project_documents(pid, raw_context_ids=[]) == []
    all_docs = await service.get_project_documents(pid)
    assert {item["raw_context_id"] for item in all_docs} == {str(raw_main), str(raw_attach)}


async def test_chunk_reindex_fills_missing_vectors(runtime_pg, seed_project):
    from reqradar.ingestion.vectorizer import VectorizeResult
    from services.ingestion.app import ChunkReindexRequest, reindex_chunks

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="chunk-reindex")
    project_uuid = uuid.UUID(pid)
    chunk_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            Chunk(
                id=chunk_id,
                project_id=project_uuid,
                chunk_type="paragraph",
                content="需要补建向量的内容",
                position=0,
            )
        )
        await session.commit()

    class FakeVectorizer:
        model = "fake-model"
        signature = "fake-sig"

        def vectorize(self, inputs):
            return [VectorizeResult(id=item.id, vector=[0.5, 0.5]) for item in inputs]

    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(vectorizer=FakeVectorizer(), is_postgres=False)
        )
    )
    async with factory() as session:
        result = await reindex_chunks(
            ChunkReindexRequest(project_id=pid, limit=10), session, request
        )
    assert result["checked"] == 1
    assert result["updated"] == 1
    assert result["failed"] == 0
    async with factory() as session:
        chunk = await session.get(Chunk, chunk_id)
        assert chunk is not None
        assert chunk.embedding and chunk.embedding_signature == "fake-sig"
        assert chunk.embedding["v"] == [0.5, 0.5]


async def test_analysis_documents_retrieves_attachments_on_demand(runtime_pg, seed_project):
    from reqradar.cognitive_rt.runtime.session_api import SessionService

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="analysis-docs")
    project_uuid = uuid.UUID(pid)
    raw_main = uuid.uuid4()
    raw_attach = uuid.uuid4()
    async with factory() as session:
        session.add_all(
            [
                RawContext(
                    id=raw_main,
                    project_id=project_uuid,
                    type="document",
                    uri="/tmp/main.md",
                    original_filename="主需求.md",
                    size_bytes=1,
                    content_hash="hash-main",
                    metadata_={"role": "requirement"},
                ),
                RawContext(
                    id=raw_attach,
                    project_id=project_uuid,
                    type="document",
                    uri="/tmp/attach.md",
                    original_filename="接口说明.md",
                    size_bytes=1,
                    content_hash="hash-attach",
                    metadata_={"role": "attachment"},
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                Chunk(
                    id=uuid.uuid4(),
                    project_id=project_uuid,
                    raw_context_id=raw_main,
                    chunk_type="paragraph",
                    content="主需求：退费时需要冲正",
                    position=0,
                    section_path="收费 / 退费",
                ),
                Chunk(
                    id=uuid.uuid4(),
                    project_id=project_uuid,
                    raw_context_id=raw_main,
                    chunk_type="paragraph",
                    content="主需求：医保限价规则",
                    position=1,
                    section_path="收费 / 医保",
                ),
                Chunk(
                    id=uuid.uuid4(),
                    project_id=project_uuid,
                    raw_context_id=raw_attach,
                    chunk_type="paragraph",
                    content="接口文档：医保结算返回字段",
                    position=0,
                    section_path="接口 / 医保",
                    embedding={"v": [1.0, 0.0]},
                ),
                Chunk(
                    id=uuid.uuid4(),
                    project_id=project_uuid,
                    raw_context_id=raw_attach,
                    chunk_type="paragraph",
                    content="接口文档：日志格式说明",
                    position=1,
                    section_path="接口 / 日志",
                    embedding={"v": [0.0, 1.0]},
                ),
            ]
        )
        await session.commit()

    service = SessionService(sync_db_session_factory=runtime_pg["sync_factory"])
    docs = await service.get_analysis_documents(
        pid,
        raw_context_ids=[str(raw_main), str(raw_attach)],
        query="医保结算",
        attachment_limit=4,
    )
    assert len(docs) == 1
    attach_doc = docs[0]
    assert attach_doc["role"] == "attachment"
    assert attach_doc["raw_context_id"] == str(raw_attach)
    assert [chunk["content"] for chunk in attach_doc["chunks"]] == ["接口文档：医保结算返回字段"]
    assert attach_doc["chunks"][0]["section_path"] == "接口 / 医保"
    assert attach_doc["chunks"][0]["content_hash"] == "hash-attach"

    # 查询未命中附件内容时不注入附件
    no_hit = await service.get_analysis_documents(
        pid,
        raw_context_ids=[str(raw_main), str(raw_attach)],
        query="毫不相关的关键词 xyz",
    )
    assert no_hit == []

    # 查询向量与关键词混合：空关键词时按向量命中附件
    vector_docs = await service.get_analysis_documents(
        pid,
        raw_context_ids=[str(raw_main), str(raw_attach)],
        query="",
        query_vector=[1.0, 0.0],
        attachment_limit=2,
    )
    assert [doc["raw_context_id"] for doc in vector_docs] == [str(raw_attach)]
    assert vector_docs[0]["chunks"][0]["content"] == "接口文档：医保结算返回字段"

    # 只传主需求 raw_context_id 时不再作为主需求加载
    main_only = await service.get_analysis_documents(
        pid,
        raw_context_ids=[str(raw_main)],
        query="退费",
    )
    assert main_only == []
    assert await service.get_analysis_documents(pid) == []


async def test_chunk_reindex_loop_schedules_missing_vectors(runtime_pg, seed_project):
    import asyncio

    from reqradar.ingestion.vectorizer import VectorizeResult
    from services.ingestion.app import chunk_reindex_loop

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="chunk-reindex-loop")
    chunk_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            Chunk(
                id=chunk_id,
                project_id=uuid.UUID(pid),
                chunk_type="paragraph",
                content="后台补建向量内容",
                position=0,
            )
        )
        await session.commit()

    stop_event = asyncio.Event()
    running_loop = asyncio.get_running_loop()
    calls: list[list[str]] = []

    class FakeVectorizer:
        model = "fake-model"
        signature = "fake-sig-loop"

        def vectorize(self, inputs):
            calls.append([item.id for item in inputs])
            running_loop.call_soon_threadsafe(stop_event.set)
            return [VectorizeResult(id=item.id, vector=[0.25, 0.75]) for item in inputs]

    await asyncio.wait_for(
        chunk_reindex_loop(
            session_factory=factory,
            vectorizer=FakeVectorizer(),
            is_postgres=False,
            stop_event=stop_event,
            interval_seconds=0.01,
            limit=10,
        ),
        timeout=2,
    )
    assert calls and str(chunk_id) in calls[0]
    async with factory() as session:
        chunk = await session.get(Chunk, chunk_id)
        assert chunk is not None
        assert chunk.embedding_signature == "fake-sig-loop"
        assert chunk.embedding and chunk.embedding["v"] == [0.25, 0.75]


async def test_retrieve_requirement_chunks_hybrid_and_project_isolation(runtime_pg, seed_project):
    from reqradar.ingestion.requirement_retrieval import retrieve_requirement_chunks

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="retrieval-project")
    other_pid = await seed_project(factory, name="retrieval-other")
    project_uuid = uuid.UUID(pid)
    other_uuid = uuid.UUID(other_pid)
    raw_id = uuid.uuid4()
    other_raw_id = uuid.uuid4()
    async with factory() as session:
        session.add_all(
            [
                RawContext(
                    id=raw_id,
                    project_id=project_uuid,
                    type="document",
                    uri="/tmp/a",
                    original_filename="req.md",
                    size_bytes=1,
                    content_hash="hash-a",
                    metadata_={"role": "requirement"},
                ),
                RawContext(
                    id=other_raw_id,
                    project_id=other_uuid,
                    type="document",
                    uri="/tmp/b",
                    original_filename="other.md",
                    size_bytes=1,
                    content_hash="hash-b",
                    metadata_={"role": "requirement"},
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                Chunk(
                    id=uuid.uuid4(),
                    project_id=project_uuid,
                    raw_context_id=raw_id,
                    chunk_type="paragraph",
                    content="医保限价规则优先使用医保目录限价",
                    position=0,
                    section_path="收费 / 医保结算",
                    embedding={"v": [1.0, 0.0]},
                ),
                Chunk(
                    id=uuid.uuid4(),
                    project_id=project_uuid,
                    raw_context_id=raw_id,
                    chunk_type="paragraph",
                    content="退费时需要冲正",
                    position=1,
                    section_path="收费 / 退费",
                ),
                Chunk(
                    id=uuid.uuid4(),
                    project_id=other_uuid,
                    raw_context_id=other_raw_id,
                    chunk_type="paragraph",
                    content="医保限价规则其他项目",
                    position=0,
                ),
            ]
        )
        await session.commit()
    async with factory() as session:
        keyword = await retrieve_requirement_chunks(
            session,
            project_id=pid,
            raw_context_ids=[str(raw_id)],
            query="医保限价",
            limit=5,
        )
        assert len(keyword) == 1
        item = keyword[0]
        assert item["raw_context_id"] == str(raw_id)
        assert item["section_path"] == "收费 / 医保结算"
        assert item["content_hash"] == "hash-a"
        vector = await retrieve_requirement_chunks(
            session,
            project_id=pid,
            raw_context_ids=[str(raw_id)],
            query="",
            query_vector=[1.0, 0.0],
            limit=5,
        )
        assert vector and vector[0]["section_path"] == "收费 / 医保结算"
        all_docs = await retrieve_requirement_chunks(
            session,
            project_id=pid,
            raw_context_ids=None,
            query="其他项目",
            limit=5,
        )
        assert all_docs == []


async def test_requirement_release_chunks_endpoint_and_consistency(runtime_pg, seed_project):
    from reqradar.ingestion.chunking.chunker import MARKDOWN_CHUNKER_VERSION
    from reqradar.kernel.models import RequirementRelease
    from services.api import app as api_app

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory, name="release-chunks")
    project_uuid = uuid.UUID(pid)
    user = await _user(factory)
    async with factory() as session:
        doc = RequirementDocument(
            project_id=project_uuid,
            user_id=uuid.UUID(user["user_id"]),
            title="chunk 需求",
            consolidated_text="# 需求\n\n第一段内容\n\n第二段内容",
            status="ready",
            release_code="REQ-CHUNK",
            version=1,
        )
        session.add(doc)
        await session.flush()
        release = RequirementRelease(
            project_id=project_uuid,
            user_id=uuid.UUID(user["user_id"]),
            release_code="REQ-CHUNK",
            version=1,
            title="chunk 需求",
            content="# 需求\n\n第一段内容\n\n第二段内容",
            context_json={"requirement_document_id": doc.id},
            status="published",
        )
        session.add(release)
        await session.flush()
        doc_id, release_id = doc.id, release.id
        await session.commit()

    async with factory() as session:
        out = await api_app.get_requirement_release_chunks(
            pid, doc_id, release_id, session, user
        )
    assert out["release_code"] == "REQ-CHUNK"
    assert out["version"] == 1
    assert out["chunker_version"] == MARKDOWN_CHUNKER_VERSION
    assert out["chunk_count"] == len(out["chunks"]) > 0
    first = out["chunks"][0]
    assert first["position"] == 0
    assert first["content"]
    assert first["content_hash"]
    assert first["chunker_version"] == MARKDOWN_CHUNKER_VERSION
    assert "offset_start" in first and "offset_end" in first

    async with factory() as session:
        again = await api_app.get_requirement_release_chunks(
            pid, doc_id, release_id, session, user
        )
    assert [c["content"] for c in again["chunks"]] == [c["content"] for c in out["chunks"]]

    async with factory() as session:
        draft = RequirementRelease(
            project_id=project_uuid,
            user_id=uuid.UUID(user["user_id"]),
            release_code="REQ-CHUNK",
            version=2,
            title="chunk 需求",
            content="# 需求\n\n未发布内容",
            context_json={"requirement_document_id": doc_id},
            status="draft",
        )
        session.add(draft)
        await session.flush()
        draft_id = draft.id
        await session.commit()
    async with factory() as session:
        with pytest.raises(HTTPException) as exc:
            await api_app.get_requirement_release_chunks(
                pid, doc_id, draft_id, session, user
            )
    assert exc.value.status_code == 409
