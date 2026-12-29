"""Markdown 切分器 — 按标题层级/结构块切分为可追溯 Chunk。"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

MARKDOWN_CHUNKER_VERSION = "v2"
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_TABLE_LINE_RE = re.compile(r"^\s*\|.*\|\s*$")
_FENCE_RE = re.compile(r"^\s*```")


@dataclass
class ChunkData:
    chunk_type: str  # paragraph / section / heading / table / list
    content: str
    position: int
    offset_start: int
    offset_end: int
    section_path: str | None = None


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return max(1, int(raw)) if raw else default
    except ValueError:
        return default


class MarkdownChunker:
    """Markdown 分层切分器。"""

    MIN_CHUNK_LENGTH: int = 50
    MAX_CHUNK_LENGTH: int = 800
    OVERLAP: int = 60

    def __init__(
        self,
        *,
        max_chunk_length: int | None = None,
        overlap: int | None = None,
        min_chunk_length: int | None = None,
    ) -> None:
        self.max_chunk_length = max(
            100, int(max_chunk_length if max_chunk_length is not None else _env_int("MARKDOWN_CHUNK_MAX_CHARS", self.MAX_CHUNK_LENGTH))
        )
        self.overlap = max(
            0,
            min(
                self.max_chunk_length // 2,
                int(overlap if overlap is not None else _env_int("MARKDOWN_CHUNK_OVERLAP", self.OVERLAP)),
            ),
        )
        self.min_chunk_length = max(
            0,
            int(min_chunk_length if min_chunk_length is not None else self.MIN_CHUNK_LENGTH),
        )

    def chunk(self, markdown_text: str) -> list[ChunkData]:
        """将 Markdown 文本切分为带完整 section 路径的 Chunk 列表。"""
        if not markdown_text or not markdown_text.strip():
            return []
        sections = self._split_sections(markdown_text)
        chunks: list[ChunkData] = []
        for section in sections:
            chunks.extend(self._chunk_section(section))
        if not chunks:
            # 只有标题/极短文本的文档：保留一个 section 供预览/检索，避免完全为空。
            stripped = markdown_text.strip()
            if stripped:
                chunks.append(
                    ChunkData(
                        chunk_type="section",
                        content=stripped[: self.max_chunk_length],
                        position=0,
                        offset_start=0,
                        offset_end=len(stripped),
                        section_path=self._last_heading(stripped),
                    )
                )
        for idx, piece in enumerate(chunks):
            piece.position = idx
        return self._merge_short_chunks(chunks)

    def _last_heading(self, text: str) -> str | None:
        stack: list[tuple[int, str]] = []
        for line in text.splitlines():
            m = _HEADING_RE.match(line.strip())
            if m:
                stack = self._update_stack(stack, int(len(m.group(1))), m.group(2).strip())
        return " / ".join(title for _, title in stack) or None

    @staticmethod
    def _update_stack(
        stack: list[tuple[int, str]], level: int, title: str
    ) -> list[tuple[int, str]]:
        kept = [(lvl, text) for lvl, text in stack if lvl < level]
        kept.append((level, title))
        return kept

    def _split_sections(self, text: str) -> list[dict[str, object]]:
        lines = text.splitlines(keepends=True)
        sections: list[dict[str, object]] = []
        stack: list[tuple[int, str]] = []
        current_heading_line = ""
        current_heading_start = 0
        current_body_start = 0
        current_body_lines: list[str] = []

        def flush() -> None:
            nonlocal current_heading_line, current_heading_start, current_body_start, current_body_lines
            if (
                not current_heading_line
                and not "".join(current_body_lines).strip()
            ):
                return
            sections.append(
                {
                    "heading_line": current_heading_line,
                    "heading_start": current_heading_start,
                    "body_start": current_body_start,
                    "body": "".join(current_body_lines),
                }
            )
            current_heading_line = ""
            current_body_lines = []

        offset = 0
        for line in lines:
            stripped = line.strip()
            m = _HEADING_RE.match(stripped)
            if m:
                # 标题前的正文归入当前 section
                if current_heading_line or "".join(current_body_lines).strip():
                    flush()
                level = len(m.group(1))
                title = m.group(2).strip()
                stack = self._update_stack(stack, level, title)
                current_heading_line = line.rstrip("\r\n")
                current_heading_start = offset
                current_body_start = offset + len(line)
                current_body_lines = []
                # section_path 在 flush 时通过 stack 快照记录
                sections.append(
                    {
                        "heading_line": current_heading_line,
                        "heading_start": current_heading_start,
                        "body_start": current_body_start,
                        "body": "",
                        "pending": True,
                        "section_path": " / ".join(t for _, t in stack),
                    }
                )
                # 用最后一个 pending section 累积正文
                offset += len(line)
                continue
            if sections and sections[-1].get("pending"):
                sections[-1]["body"] = str(sections[-1].get("body") or "") + line  # type: ignore[assignment]
            else:
                if not current_body_lines and not current_heading_line:
                    current_heading_start = offset
                    current_body_start = offset
                current_body_lines.append(line)
            offset += len(line)

        if current_body_lines or current_heading_line:
            if sections and sections[-1].get("pending") and not current_heading_line:
                # 残余正文应归入已有 pending section（已在循环处理），此处不会进入
                pass
            else:
                flush()

        # 清理 pending 标记；无标题的首段 section 补 section_path=""
        for section in sections:
            section.pop("pending", None)
            if "section_path" not in section:
                section["section_path"] = ""
            if not section.get("section_path") and section.get("body"):
                # 首段无标题正文，section_path 为空
                section["section_path"] = ""
        # 合并同 path 连续片段（标题后的正文已在 pending section 内）
        merged: list[dict[str, object]] = []
        for section in sections:
            body = str(section.get("body") or "").strip()
            heading_line = str(section.get("heading_line") or "")
            if not body and not heading_line:
                continue
            if not body:
                # 纯标题且后面紧跟子标题，丢弃避免碎片；若文档只有标题由 chunk 兜底
                continue
            if merged and str(merged[-1].get("section_path") or "") == str(section.get("section_path") or ""):
                prev = merged[-1]
                prev["body"] = str(prev.get("body") or "") + "\n" + str(section.get("body") or "")
            else:
                merged.append(section)
        return merged

    def _chunk_section(self, section: dict[str, object]) -> list[ChunkData]:
        heading_line = str(section.get("heading_line") or "").strip()
        section_path = str(section.get("section_path") or "") or None
        body = str(section.get("body") or "")
        body_offset = int(section.get("body_start") or 0)
        blocks = self._split_blocks(body, body_offset)
        chunks: list[ChunkData] = []
        prefix = f"{heading_line}\n" if heading_line else ""
        for chunk_type, block_text, start, end in blocks:
            effective_max = max(100, self.max_chunk_length - len(prefix))
            pieces = self._split_block(chunk_type, block_text, start, end, effective_max)
            for piece_content, piece_start, piece_end in pieces:
                chunks.append(
                    ChunkData(
                        chunk_type=chunk_type,
                        content=(prefix + piece_content).strip(),
                        position=0,
                        offset_start=piece_start,
                        offset_end=piece_end,
                        section_path=section_path,
                    )
                )
        return chunks

    def _split_blocks(self, body: str, base_offset: int) -> list[tuple[str, str, int, int]]:
        lines = body.splitlines(keepends=True)
        blocks: list[tuple[str, str, int, int]] = []
        offset = base_offset
        i = 0
        n = len(lines)
        while i < n:
            line = lines[i]
            stripped = line.strip()
            if not stripped:
                offset += len(line)
                i += 1
                continue
            start = offset
            if _FENCE_RE.match(line):
                buf = [line]
                offset += len(line)
                i += 1
                while i < n:
                    buf.append(lines[i])
                    offset += len(lines[i])
                    if _FENCE_RE.match(lines[i]):
                        i += 1
                        break
                    i += 1
                blocks.append(("section", "".join(buf).rstrip("\r\n"), start, offset))
                continue
            if _TABLE_LINE_RE.match(line):
                buf = []
                while i < n and _TABLE_LINE_RE.match(lines[i]):
                    buf.append(lines[i])
                    offset += len(lines[i])
                    i += 1
                blocks.append(("table", "".join(buf).rstrip("\r\n"), start, offset))
                continue
            if _LIST_RE.match(line):
                buf = []
                while i < n:
                    cur = lines[i]
                    cur_strip = cur.strip()
                    if not cur_strip:
                        break
                    if (
                        _LIST_RE.match(cur)
                        or cur.startswith((" ", "\t"))
                        or not _HEADING_RE.match(cur_strip)
                    ):
                        buf.append(cur)
                        offset += len(cur)
                        i += 1
                        if i < n and not lines[i].strip():
                            break
                    else:
                        break
                blocks.append(("list", "".join(buf).rstrip("\r\n"), start, offset))
                continue
            buf = []
            while i < n:
                cur = lines[i]
                cur_strip = cur.strip()
                if not cur_strip:
                    break
                if buf and (
                    _FENCE_RE.match(cur)
                    or _TABLE_LINE_RE.match(cur)
                    or _LIST_RE.match(cur)
                ):
                    break
                buf.append(cur)
                offset += len(cur)
                i += 1
            block_text = "".join(buf).rstrip("\r\n")
            if block_text.strip():
                blocks.append(("paragraph", block_text, start, offset))
        return blocks

    def _split_block(
        self, chunk_type: str, content: str, start: int, end: int, max_chars: int
    ) -> list[tuple[str, int, int]]:
        if len(content) <= max_chars:
            return [(content, start, end)]
        if chunk_type == "table":
            return self._split_table(content, start, end, max_chars)
        pieces = self._split_text(content, max_chars, self.overlap)
        result: list[tuple[str, int, int]] = []
        cursor = start
        for piece in pieces:
            piece_end = min(end, cursor + len(piece)) if end > start else end
            result.append((piece, cursor, piece_end))
            cursor = max(cursor + 1, piece_end - self.overlap)
        return result

    @staticmethod
    def _split_table(
        content: str, start: int, end: int, max_chars: int
    ) -> list[tuple[str, int, int]]:
        lines = content.splitlines()
        if len(lines) <= 3:
            return [(content, start, end)]
        header_lines = lines[:2]
        data_lines = lines[2:]
        pieces: list[str] = []
        current: list[str] = []
        current_len = sum(len(x) + 1 for x in header_lines)
        max_total = max(120, int(max_chars))
        for row in data_lines:
            if current and current_len + len(row) + 1 > max_total:
                pieces.append("\n".join([*header_lines, *current]))
                current = []
                current_len = sum(len(x) + 1 for x in header_lines)
            current.append(row)
            current_len += len(row) + 1
        if current:
            pieces.append("\n".join([*header_lines, *current]))
        if not pieces:
            return [(content, start, end)]
        return [(piece, start, end) for piece in pieces]

    def _split_text(self, text: str, max_chars: int, overlap: int) -> list[str]:
        normalized = text.strip()
        if len(normalized) <= max_chars:
            return [normalized]
        pieces: list[str] = []
        start = 0
        length = len(normalized)
        while start < length:
            hard_end = min(length, start + max_chars)
            end = hard_end
            if hard_end < length:
                # 优先按换行/句号边界切分
                window = normalized[start:hard_end]
                candidates = [
                    window.rfind("\n"),
                    window.rfind("。"),
                    window.rfind("；"),
                    window.rfind(";"),
                    window.rfind(" "),
                ]
                best = max(candidates)
                if best >= max_chars // 2:
                    end = start + best + 1
            piece = normalized[start:end].strip()
            if piece:
                pieces.append(piece)
            if end >= length:
                break
            next_start = max(start + 1, end - overlap)
            # 避免 overlap 导致反复卡在同一空白位置
            while next_start < length and normalized[next_start].isspace():
                next_start += 1
            start = next_start
        return pieces or [normalized]

    def _merge_short_chunks(self, chunks: list[ChunkData]) -> list[ChunkData]:
        """合并同 section 且仍在上限内的短 chunk，合并标题碎片。"""
        if not chunks:
            return chunks
        merged: list[ChunkData] = []
        for chunk in chunks:
            if (
                merged
                and len(chunk.content) < self.min_chunk_length
                and chunk.chunk_type in {"paragraph", "list"}
                and merged[-1].chunk_type in {"paragraph", "list"}
                and merged[-1].section_path == chunk.section_path
                and len(merged[-1].content) + 1 + len(chunk.content) <= self.max_chunk_length
            ):
                prev = merged[-1]
                prev.content = f"{prev.content}\n{chunk.content}"
                prev.offset_end = chunk.offset_end
            else:
                merged.append(chunk)
        for idx, piece in enumerate(merged):
            piece.position = idx
        return merged
