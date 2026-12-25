"""代码依赖提取与固定 commit 源码物化测试。"""

from __future__ import annotations

import subprocess
import uuid
from pathlib import Path

from reqradar.ingestion.dependencies import extract_dependencies
from reqradar.ingestion.parsers.code_parser import CodeParser
from reqradar.ingestion.sources import materialized_source


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_extract_dependencies_resolves_import_inherit_and_call(tmp_path: Path):
    repo = tmp_path / "repo"
    pkg = repo / "app"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "base.py").write_text("class BaseService:\n    pass\n", encoding="utf-8")
    (pkg / "auth.py").write_text(
        "def verify_token(token):\n    return bool(token)\n",
        encoding="utf-8",
    )
    (pkg / "service.py").write_text(
        "from .base import BaseService\n"
        "from .auth import verify_token\n\n"
        "class LoginService(BaseService):\n"
        "    def login(self, token):\n"
        "        return verify_token(token)\n",
        encoding="utf-8",
    )
    modules = CodeParser().parse_directory(repo)
    items = [
        {
            "id": str(uuid.uuid4()),
            "module": mod,
            "rel_path": Path(mod.file_path).relative_to(repo).as_posix(),
        }
        for mod in modules
    ]
    resolution = extract_dependencies(items)
    by_file = {
        item["rel_path"]: item["id"]
        for item in items
        if item["module"].module_type == "module"
    }
    edges = {
        (row["source_module_id"], row["target_module_id"], row["dep_type"])
        for row in resolution.rows
    }
    assert (by_file["app/service.py"], by_file["app/base.py"], "import") in edges
    assert (by_file["app/service.py"], by_file["app/auth.py"], "import") in edges
    assert any(dep_type == "inherit" for _, _, dep_type in edges)
    assert any(dep_type == "call" for _, _, dep_type in edges)
    assert resolution.stats["edges"] == len(resolution.rows)
    assert resolution.stats["rule_version"] == "deps-v1"


def test_materialized_source_uses_fixed_commit_and_ignores_dirty_tree(
    tmp_path: Path, monkeypatch
):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Tester")
    (repo / "a.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-m", "first")
    first = _git(repo, "rev-parse", "HEAD")
    (repo / "a.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-m", "second")
    # dirty working tree change must not leak into archived commit
    (repo / "a.py").write_text("VALUE = 999\n", encoding="utf-8")

    monkeypatch.setenv("PROJECT_SOURCE_ROOTS", str(tmp_path))
    with materialized_source(
        source_key="demo",
        source_type="git",
        location=str(repo),
        pinned_commit=first,
        cache_root=tmp_path / "cache",
    ) as materialized:
        assert materialized["commit"] == first
        assert (materialized["work_dir"] / "a.py").read_text(encoding="utf-8") == "VALUE = 1\n"
        assert materialized["git_repo_path"] == str(repo.resolve())
