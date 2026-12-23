from __future__ import annotations

import asyncio
import subprocess
from collections import Counter
from pathlib import Path

from reqradar.cognitive_rt.cognition.tools.base import BaseTool, ToolResult
from reqradar.cognitive_rt.cognition.tools.security import PathSandbox, SensitiveFileFilter


class GetContributorsTool(BaseTool):
    name = "get_contributors"
    description = "查询指定文件的主要贡献者（代码作者和维护者）"
    required_permissions = ["read:git"]
    parameters_schema = {
        "name": "get_contributors",
        "description": "查询指定文件的主要贡献者（代码作者和维护者）",
        "parameters": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "文件路径（相对于项目根目录）",
                },
            },
            "required": ["file_path"],
        },
    }

    def __init__(self, git_analyzer=None, repo_path: str = ""):
        self.git_analyzer = git_analyzer
        self.repo_path = repo_path
        self._sandbox = PathSandbox(repo_path) if repo_path else None
        self._sensitive_filter = SensitiveFileFilter()

    async def execute(self, **kwargs) -> ToolResult:
        file_path = str(kwargs.get("file_path", "") or "").strip()

        if not file_path:
            return ToolResult(success=False, data="", error="No file path provided")

        if self.git_analyzer:
            try:
                results = self.git_analyzer.get_file_contributors([file_path])
                if not results or not results[0].primary_contributor:
                    return ToolResult(success=True, data=f"未找到 {file_path} 的贡献者信息")

                lines = []
                fc = results[0]
                pc = fc.primary_contributor
                lines.append(f"文件: {file_path}")
                lines.append(f"主要贡献者: {pc.name} ({pc.email})")
                lines.append(
                    f"  提交数: {pc.commit_count}, 行变更: +{pc.lines_added}/-{pc.lines_deleted}"
                )
                for rc in fc.recent_contributors[:3]:
                    if rc.email != pc.email:
                        lines.append(
                            f"近期贡献者: {rc.name} ({rc.email}), 提交数: {rc.commit_count}"
                        )
                return ToolResult(success=True, data="\n".join(lines))
            except Exception as e:
                return ToolResult(success=False, data="", error=str(e))

        if not self.repo_path or self._sandbox is None:
            return ToolResult(
                success=True, data=f"未找到 {file_path} 的贡献者信息（未配置代码仓库）"
            )

        root = Path(self.repo_path).resolve()
        target = (root / file_path).resolve()
        if not self._sandbox.is_allowed(str(target)):
            return ToolResult(
                success=False,
                data="",
                error=f"Access denied: path escapes project root: {file_path}",
            )
        if self._sensitive_filter.is_sensitive(file_path):
            return ToolResult(
                success=True, data=f"未找到 {file_path} 的贡献者信息（敏感文件不查询）"
            )

        def _git_log() -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "log",
                    "--follow",
                    "--format=%an <%ae>",
                    "--",
                    file_path,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )

        try:
            proc = await asyncio.to_thread(_git_log)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(
                success=True, data=f"未找到 {file_path} 的贡献者信息（{type(exc).__name__}）"
            )

        if proc.returncode != 0:
            return ToolResult(
                success=True,
                data=f"未找到 {file_path} 的贡献者信息（项目未初始化 Git 仓库或文件无提交历史）",
            )
        authors = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        if not authors:
            return ToolResult(success=True, data=f"未找到 {file_path} 的贡献者信息")
        counts = Counter(authors)
        lines = [f"文件: {file_path}"]
        for author, count in counts.most_common(5):
            lines.append(f"- {author}: {count} 次提交")
        return ToolResult(success=True, data="\n".join(lines))
