from __future__ import annotations

from pathlib import Path
from typing import Any

from reqradar.cognitive_rt.cognition.project_documents import (
    document_filenames,
    document_text,
    match_document,
)
from reqradar.cognitive_rt.cognition.tools.base import BaseTool, ToolResult
from reqradar.cognitive_rt.cognition.tools.security import PathSandbox, SensitiveFileFilter


class ReadFileTool(BaseTool):
    name = "read_file"
    description = "读取项目中指定文件的源代码内容或已上传的项目文档内容"
    required_permissions = ["read:code"]
    parameters_schema = {
        "name": "read_file",
        "description": "读取项目中指定文件的源代码内容",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "文件路径（相对于项目根目录）",
                },
                "start_line": {
                    "type": "integer",
                    "description": "起始行号（从1开始），不指定则从文件开头",
                },
                "end_line": {
                    "type": "integer",
                    "description": "结束行号，不指定则到文件末尾（最多2000行）",
                },
            },
            "required": ["path"],
        },
    }

    MAX_LINES = 2000
    MAX_FILE_SIZE = 2 * 1024 * 1024  # 2MB

    def __init__(self, repo_path: str = "", documents: list[dict[str, Any]] | None = None):
        self.repo_path = repo_path
        self.documents = list(documents or [])
        self._sandbox = PathSandbox(repo_path) if repo_path else None
        self._sensitive_filter = SensitiveFileFilter()

    def _format_lines(self, content: str, start_line: int, end_line: int) -> tuple[str, bool]:
        lines = content.split("\n")
        total_lines = len(lines)
        start_idx = max(0, start_line - 1)
        end_idx = min(total_lines, end_line)
        selected = lines[start_idx:end_idx]
        truncated = end_idx < total_lines
        result_text = "\n".join(
            f"{start_idx + i + 1}: {line}" for i, line in enumerate(selected)
        )
        if truncated:
            result_text += (
                f"\n... (truncated, showing lines {start_line}-{end_idx} of {total_lines})"
            )
        return result_text, truncated

    async def execute(self, **kwargs) -> ToolResult:
        file_path = kwargs.get("path", "")
        start_line = kwargs.get("start_line", 1)
        end_line = kwargs.get("end_line")

        try:
            start_line = int(start_line)
        except (TypeError, ValueError):
            start_line = 1

        if end_line is not None:
            try:
                end_line = int(end_line)
            except (TypeError, ValueError):
                end_line = None

        if end_line is None:
            end_line = start_line + self.MAX_LINES - 1

        if not file_path:
            return ToolResult(success=False, data="", error="No file path provided")

        if self._sensitive_filter.is_sensitive(file_path):
            return ToolResult(
                success=False, data="", error=f"Access denied: sensitive file: {file_path}"
            )

        full_path = Path(self.repo_path) / file_path if self.repo_path else None
        resolved = str(full_path.resolve()) if full_path is not None else ""

        if self._sandbox and not self._sandbox.is_allowed(resolved):
            return ToolResult(
                success=False,
                data="",
                error=f"Access denied: path escapes project root: {file_path}",
            )

        if full_path is None or not full_path.exists():
            matched = match_document(self.documents, file_path)
            if matched is not None:
                result_text, truncated = self._format_lines(
                    document_text(matched), start_line, end_line
                )
                return ToolResult(success=True, data=result_text, truncated=truncated)
            available = document_filenames(self.documents)
            suffix = f"（可用项目文档：{', '.join(available)}）" if available else ""
            return ToolResult(
                success=False, data="", error=f"File not found: {file_path}{suffix}"
            )

        try:
            file_size = full_path.stat().st_size
            if file_size > self.MAX_FILE_SIZE:
                return ToolResult(
                    success=False,
                    data="",
                    error=f"File too large ({file_size / 1024 / 1024:.1f}MB), limit is {self.MAX_FILE_SIZE / 1024 / 1024:.0f}MB: {file_path}",
                )

            content = full_path.read_text(encoding="utf-8")
            result_text, truncated = self._format_lines(content, start_line, end_line)
            return ToolResult(success=True, data=result_text, truncated=truncated)
        except (OSError, UnicodeDecodeError) as e:
            return ToolResult(success=False, data="", error=str(e))
