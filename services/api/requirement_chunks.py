"""需求发布版本 RAG chunk 读取：基于版本正文即时生成，不持久化 chunk 表。"""

from __future__ import annotations

import hashlib
from typing import Any

from reqradar.ingestion.chunking.chunker import MARKDOWN_CHUNKER_VERSION, MarkdownChunker


def chunk_release_content(content: str) -> list[dict[str, Any]]:
    """按当前 RAG chunk 策略切分需求正文，返回可追溯 chunk 快照。"""
    text = str(content or "")
    chunks = MarkdownChunker().chunk(text)
    return [
        {
            "position": int(chunk.position),
            "chunk_type": chunk.chunk_type,
            "section_path": chunk.section_path,
            "content": chunk.content,
            "content_hash": hashlib.sha256(chunk.content.encode("utf-8")).hexdigest(),
            "offset_start": int(chunk.offset_start),
            "offset_end": int(chunk.offset_end),
            "chunker_version": MARKDOWN_CHUNKER_VERSION,
        }
        for chunk in chunks
    ]
