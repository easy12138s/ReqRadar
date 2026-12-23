from __future__ import annotations

import re
from pathlib import Path

from reqradar.cognitive_rt.cognition.tools.base import BaseTool, ToolResult
from reqradar.cognitive_rt.cognition.tools.security import PathSandbox, SensitiveFileFilter

_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    "dist",
    "build",
    "coverage",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".next",
    ".idea",
    ".vscode",
}
_MAX_FILE_SIZE = 1024 * 1024
_MAX_FILES_SCANNED = 2000


class SearchCodeTool(BaseTool):
    name = "search_code"
    description = "在项目代码中搜索包含指定关键词的类、函数或变量"
    required_permissions = ["read:code"]
    parameters_schema = {
        "name": "search_code",
        "description": "在项目代码中搜索包含指定关键词的类、函数或变量",
        "parameters": {
            "type": "object",
            "properties": {
                "keyword": {
                    "type": "string",
                    "description": "搜索关键词（英文，如 auth、scheduler、memory）",
                },
                "symbol_type": {
                    "type": "string",
                    "enum": ["class", "function", "all"],
                    "description": "要搜索的符号类型，默认 all",
                },
            },
            "required": ["keyword"],
        },
    }

    def __init__(self, code_graph=None, repo_path: str = ""):
        self.code_graph = code_graph
        self.repo_path = repo_path
        self._sandbox = PathSandbox(repo_path) if repo_path else None
        self._sensitive_filter = SensitiveFileFilter()

    async def execute(self, **kwargs) -> ToolResult:
        keyword = str(kwargs.get("keyword", "") or "").strip()
        symbol_type = str(kwargs.get("symbol_type", "all") or "all")
        if not keyword:
            return ToolResult(success=False, data="", error="No keyword provided")

        if self.code_graph:
            matches = self.code_graph.find_symbols([keyword])
            lines: list[str] = []
            for f in matches[:10]:
                symbols = [s for s in f.symbols if symbol_type == "all" or s.type == symbol_type]
                if symbols:
                    sym_str = ", ".join(f"{s.name}({s.type})" for s in symbols[:5])
                    lines.append(f"- {f.path}: {sym_str}")
            if lines:
                return ToolResult(success=True, data="\n".join(lines))

        if not self.repo_path or self._sandbox is None:
            return ToolResult(
                success=False, data="", error="No code graph or repository path available"
            )

        root = Path(self.repo_path)
        if not root.is_dir():
            return ToolResult(success=False, data="", error=f"Repository path not found: {root}")

        needle = keyword.lower()
        symbol_re = re.compile(
            r"\b(class|def|function|interface|struct|enum|type)\b", re.IGNORECASE
        )
        matches: list[str] = []
        scanned = 0
        for path in sorted(root.rglob("*")):
            if len(matches) >= 20 or scanned >= _MAX_FILES_SCANNED:
                break
            if not path.is_file():
                continue
            rel = path.relative_to(root)
            if any(part in _SKIP_DIRS for part in rel.parts):
                continue
            if self._sandbox and not self._sandbox.is_allowed(str(path)):
                continue
            if self._sensitive_filter.is_sensitive(str(rel)):
                continue
            try:
                if path.stat().st_size > _MAX_FILE_SIZE:
                    continue
                raw = path.read_bytes()
                if b"\x00" in raw[:2048]:
                    continue
                text = raw.decode("utf-8", errors="ignore")
            except OSError:
                continue
            scanned += 1
            if needle not in text.lower():
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                if needle not in line.lower():
                    continue
                if symbol_type in ("class", "function") and not symbol_re.search(line):
                    continue
                matches.append(f"- {rel.as_posix()}:{lineno}: {line.strip()[:200]}")
                if len(matches) >= 20:
                    break

        if not matches:
            return ToolResult(success=True, data=f"未找到包含 '{keyword}' 的代码")
        suffix = "\n... (结果已截断，仅展示前 20 条)" if len(matches) >= 20 else ""
        return ToolResult(success=True, data="\n".join(matches) + suffix)
