"""Markdown 切分器单元测试。"""

from __future__ import annotations

from reqradar.ingestion.chunking.chunker import MarkdownChunker


class TestMarkdownChunker:
    """Markdown 切分器测试。"""

    def test_chunk_simple(self) -> None:
        text = "# Heading 1\n\nParagraph text here.\n\n## Heading 2\n\nMore text with enough length to be useful."
        chunker = MarkdownChunker()
        chunks = chunker.chunk(text)

        assert len(chunks) >= 2
        assert not [c for c in chunks if c.chunk_type == "heading"]
        paths = [c.section_path for c in chunks]
        assert "Heading 1" in paths
        assert "Heading 1 / Heading 2" in paths

    def test_chunk_empty(self) -> None:
        chunker = MarkdownChunker()
        chunks = chunker.chunk("")
        assert chunks == []

    def test_chunk_table(self) -> None:
        text = "| A | B |\n|---|---|\n| 1 | 2 |"
        chunker = MarkdownChunker()
        chunks = chunker.chunk(text)
        assert len(chunks) >= 1
        table_chunks = [c for c in chunks if c.chunk_type == "table"]
        assert len(table_chunks) >= 1

    def test_hierarchical_section_path_and_offsets(self) -> None:
        text = "# 收费\n\n## 医保结算\n\n结算规则正文足够长以形成一个有效片段。"
        chunks = MarkdownChunker().chunk(text)
        assert len(chunks) == 1
        chunk = chunks[0]
        assert chunk.section_path == "收费 / 医保结算"
        assert "## 医保结算" in chunk.content
        assert chunk.offset_start <= chunk.offset_end <= len(text)

    def test_long_paragraph_split_with_limit(self) -> None:
        text = "# 需求\n\n" + ("这是很长的需求描述段落，需要按长度切分。" * 40)
        chunks = MarkdownChunker(max_chunk_length=150, overlap=20).chunk(text)
        assert len(chunks) > 1
        assert all(c.section_path == "需求" for c in chunks)
        assert all(c.chunk_type == "paragraph" for c in chunks)

    def test_large_table_splits_but_keeps_header(self) -> None:
        rows = "\n".join(f"| {i} | 值{i} |" for i in range(1, 60))
        text = f"# 表格\n\n| 列A | 列B |\n|---|---|\n{rows}"
        chunks = MarkdownChunker(max_chunk_length=200).chunk(text)
        tables = [c for c in chunks if c.chunk_type == "table"]
        assert len(tables) > 1
        assert all("| 列A | 列B |" in c.content for c in tables)

    def test_code_fence_not_split(self) -> None:
        code = "```python\n" + "\n".join(f"print('line {i}')" for i in range(10)) + "\n```"
        text = f"# 示例\n\n{code}"
        chunks = MarkdownChunker(max_chunk_length=1000).chunk(text)
        code_chunks = [c for c in chunks if "```python" in c.content]
        assert len(code_chunks) == 1
        assert code_chunks[0].chunk_type == "section"

    def test_image_reference_preserved(self) -> None:
        text = "# 页面\n\n![图 1：原型](asset://abcdef1234567890abcdef12)\n\n页面字段说明正文。"
        chunks = MarkdownChunker().chunk(text)
        assert len(chunks) == 1
        assert "asset://abcdef1234567890abcdef12" in chunks[0].content
