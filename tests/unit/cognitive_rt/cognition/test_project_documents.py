"""非代码项目文档读取 / 上下文注入测试。"""

from __future__ import annotations

import uuid

import pytest

from reqradar.cognitive_rt.cognition.project_documents import (
    format_documents_for_prompt,
    match_document,
)
from reqradar.cognitive_rt.cognition.prompts.analysis_phase import build_dynamic_system_prompt
from reqradar.cognitive_rt.cognition.tools.read_file import ReadFileTool


def _docs():
    return [
        {
            "raw_context_id": "rc-1",
            "filename": "[E2E-TEST-20261224-02]-客服FAQ.md",
            "content_hash": "hash-1",
            "chunks": [
                {
                    "section_path": "退换货政策",
                    "content": "签收后 7 天内支持无理由退货。\n生鲜类商品不支持无理由退货。",
                },
                {
                    "section_path": "发票",
                    "content": "电子发票在订单完成后 24 小时内开具。",
                },
            ],
        }
    ]


def test_match_document_accepts_filename_or_guessed_path():
    docs = _docs()
    assert match_document(docs, "客服FAQ.md")["raw_context_id"] == "rc-1"
    assert match_document(docs, "knowledge/客服FAQ.md")["raw_context_id"] == "rc-1"
    assert match_document(docs, "docs/客服FAQ.md")["raw_context_id"] == "rc-1"
    assert match_document(docs, "不存在.md") is None


@pytest.mark.asyncio
async def test_read_file_reads_ingested_project_document_without_repo_path():
    tool = ReadFileTool(repo_path="", documents=_docs())
    result = await tool.execute(path="knowledge/客服FAQ.md")
    assert result.success is True
    assert "7 天内支持无理由退货" in result.data
    assert "电子发票" in result.data

    missing = await tool.execute(path="missing.md")
    assert missing.success is False
    assert "客服FAQ.md" in missing.error


def test_documents_injected_into_system_prompt():
    prompt_text = format_documents_for_prompt(_docs())
    assert "客服FAQ.md" in prompt_text
    assert "7 天内支持无理由退货" in prompt_text
    prompt = build_dynamic_system_prompt(project_documents=prompt_text)
    assert "项目文档资料" in prompt
    assert "客服FAQ.md" in prompt


@pytest.mark.asyncio
async def test_session_service_loads_project_documents(runtime_pg, seed_project):
    from reqradar.cognitive_rt.runtime.session_api import SessionService
    from reqradar.kernel.models import Chunk, RawContext

    factory = runtime_pg["async_factory"]
    pid = await seed_project(factory)
    raw_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            RawContext(
                id=raw_id,
                project_id=uuid.UUID(pid),
                type="document",
                uri="mem://faq",
                original_filename="客服FAQ.md",
                size_bytes=10,
                content_hash="hash-1",
                source="upload",
            )
        )
        session.add(
            Chunk(
                id=uuid.uuid4(),
                project_id=uuid.UUID(pid),
                raw_context_id=raw_id,
                chunk_type="paragraph",
                content="签收后 7 天内支持无理由退货。",
                position=0,
            )
        )
        await session.commit()

    service = SessionService(sync_db_session_factory=runtime_pg["sync_factory"])
    docs = await service.get_project_documents(pid)
    assert len(docs) == 1
    assert docs[0]["filename"] == "客服FAQ.md"
    assert "7 天内支持无理由退货" in docs[0]["chunks"][0]["content"]
