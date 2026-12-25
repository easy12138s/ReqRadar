"""Git 解析器 — git log 命令封装，提取提交历史结构化数据。"""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from reqradar.kernel.exceptions import IngestionException

logger = logging.getLogger(__name__)

_SHA_RE = re.compile(r"^[0-9a-fA-F]{1,64}$")
_HEADER = "__REQRADAR_COMMIT__"


@dataclass
class GitCommitData:
    """Git 提交的结构化数据。"""

    commit_hash: str
    author: str
    author_email: str | None
    committed_at: datetime
    message: str
    changed_files: list[dict] = field(default_factory=list)  # [{path, additions, deletions}]


class GitParser:
    """git log 解析 — 仓库路径 → 提交历史列表。"""

    MAX_COMMITS: int = 1000

    def parse_repo(
        self,
        repo_path: Path,
        max_commits: int | None = None,
        *,
        rev: str | None = None,
        since: str | None = None,
        until: str | None = None,
        first_parent: bool = False,
    ) -> list[GitCommitData]:
        """解析 Git 仓库的提交历史。

        Args:
            repo_path: 仓库根目录路径（需包含 .git 文件或目录）
            max_commits: 最大提交数限制（None 使用默认上限）
            rev: 固定 commit SHA / 版本（需为合法 SHA 或 None 表示 HEAD）
            since/until: git 时间窗表达式
            first_parent: 是否只沿第一父提交遍历

        Returns:
            GitCommitData 列表
        """
        if not (repo_path / ".git").exists():
            raise IngestionException(
                f"目录不是 Git 仓库（无 .git）: {repo_path}",
                detail={"repo_path": str(repo_path)},
            )
        if rev is not None and not _SHA_RE.match(rev):
            raise IngestionException(
                "非法 Git revision（仅接受 commit SHA）",
                detail={"rev": str(rev)},
            )

        limit = max_commits if max_commits is not None else self.MAX_COMMITS
        try:
            commits = self._get_commits(
                repo_path,
                limit,
                rev=rev,
                since=since,
                until=until,
                first_parent=first_parent,
            )
        except subprocess.SubprocessError as e:
            raise IngestionException(
                f"git log 执行失败: {repo_path}",
                detail={"repo_path": str(repo_path), "error": str(e)},
            ) from e

        return commits

    def _get_commits(
        self,
        repo_path: Path,
        limit: int,
        *,
        rev: str | None = None,
        since: str | None = None,
        until: str | None = None,
        first_parent: bool = False,
    ) -> list[GitCommitData]:
        """一次 git log 进程拿齐 commit 元数据与 numstat 文件变更。"""
        cmd = [
            "git",
            "-C",
            str(repo_path),
            "log",
            f"--pretty=format:{_HEADER}%H|%an|%ae|%at|%s",
            "--numstat",
            "--no-renames",
            "-n",
            str(max(1, int(limit))),
        ]
        if since:
            cmd.extend(["--since", str(since)])
        if until:
            cmd.extend(["--until", str(until)])
        if first_parent:
            cmd.append("--first-parent")
        if rev:
            cmd.append(rev)
        cmd.append("--")
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )

        commits: list[GitCommitData] = []
        current: GitCommitData | None = None
        for raw_line in result.stdout.splitlines():
            line = raw_line.strip("\r")
            if line.startswith(_HEADER):
                if current is not None:
                    commits.append(current)
                parts = line[len(_HEADER) :].split("|", 4)
                if len(parts) < 5:
                    current = None
                    continue
                commit_hash, author, email, ts, message = parts
                try:
                    committed_at = datetime.fromtimestamp(int(ts), tz=UTC)
                except (ValueError, OSError):
                    committed_at = datetime.now(UTC)
                current = GitCommitData(
                    commit_hash=commit_hash,
                    author=author,
                    author_email=email or None,
                    committed_at=committed_at,
                    message=message,
                    changed_files=[],
                )
                continue
            if current is None or not line:
                continue
            parts = line.split("\t")
            if len(parts) >= 3:
                additions = int(parts[0]) if parts[0].isdigit() else 0
                deletions = int(parts[1]) if parts[1].isdigit() else 0
                current.changed_files.append(
                    {
                        "path": parts[2],
                        "additions": additions,
                        "deletions": deletions,
                    }
                )
        if current is not None:
            commits.append(current)
        return commits
