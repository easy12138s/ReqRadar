"""T0.1 扫描产物 v2 契约与归一化测试。"""

from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace

from services.api import project_profile


def _make_project(tmp_path: Path, repo_path: Path | None) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        name="样例项目",
        description="描述",
        repo_path=str(repo_path) if repo_path is not None else None,
    )


def _write_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "demo"\nrequires-python = ">=3.12"\n'
        'description = "演示项目"\ndependencies = ["fastapi", "sqlalchemy"]\n',
        encoding="utf-8",
    )
    (repo / "README.md").write_text("这是一个演示项目。\n", encoding="utf-8")
    pkg = repo / "src" / "api"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text('"""接口服务模块。"""\n', encoding="utf-8")
    (pkg / "main.py").write_text("print('ok')\n", encoding="utf-8")


def test_scan_repository_returns_v2_contract(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    _write_repo(repo)
    project = _make_project(tmp_path, repo)
    monkeypatch.setattr(project_profile, "_git_head_revision", lambda _path: "abc123def")

    scan = project_profile.scan_repository(project)

    assert scan["schema_version"] == 2
    meta = scan["scan_meta"]
    assert meta["scanner"] == "repo_scan"
    assert meta["scanner_version"] == "repo_scan@2"
    assert meta["source_revision"] == "abc123def"
    assert meta["source_id"] == f"repo:{project.id}"
    assert meta["warnings"] == []
    assert "health" not in scan
    assert "llm_analysis" not in scan
    assert "llm_status" not in scan
    for module in scan["modules"]:
        assert "knowledge_count" not in module
    assert scan["name"] == "样例项目"
    assert "fastapi" in scan["dependencies"]


def test_scan_repository_unavailable_path_returns_warning_scan(tmp_path: Path):
    project = _make_project(tmp_path, None)

    scan = project_profile.scan_repository(project)

    assert scan["schema_version"] == 2
    assert scan["scan_meta"]["source_revision"] is None
    assert scan["scan_meta"]["warnings"] == ["未配置代码仓库，已跳过仓库扫描"]


def test_scan_repository_readme_only_does_not_report_unknown_tech_stack(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "README.md").write_text("# Hello\n", encoding="utf-8")
    project = _make_project(tmp_path, repo)

    scan = project_profile.scan_repository(project)

    assert scan["tech_stack"].get("languages", []) == []
    assert "Unknown" not in str(scan["tech_stack"])


def test_scan_repository_falls_back_to_content_revision_without_git(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    _write_repo(repo)
    project = _make_project(tmp_path, repo)
    monkeypatch.setattr(project_profile, "_git_head_revision", lambda _path: None)

    first = project_profile.scan_repository(project)
    rev1 = first["scan_meta"]["source_revision"]
    assert rev1 and rev1.startswith("tree:")

    (repo / "src" / "api" / "extra.py").write_text("print('new')\n", encoding="utf-8")
    second = project_profile.scan_repository(project)
    rev2 = second["scan_meta"]["source_revision"]
    assert rev2 and rev2.startswith("tree:")
    assert rev2 != rev1


def test_normalize_scan_artifact_strips_legacy_keys_and_keeps_input():
    raw = {
        "schema_version": 2,
        "health": {"score": 100},
        "llm_analysis": "old",
        "llm_status": "ok",
        "modules": [{"name": "api", "knowledge_count": 3, "code_path": "src/api"}],
        "scan_meta": {"scanner": "repo_scan"},
    }

    normalized = project_profile.normalize_scan_artifact(raw)

    assert normalized is not raw
    assert "health" not in normalized
    assert "llm_analysis" not in normalized
    assert "llm_status" not in normalized
    assert normalized["modules"] == [{"name": "api", "code_path": "src/api"}]
    assert normalized["schema_version"] == 2
    assert normalized["scan_meta"] == {"scanner": "repo_scan"}
    # 入参不被修改
    assert raw["health"] == {"score": 100}
    assert raw["modules"][0]["knowledge_count"] == 3


def test_normalize_scan_artifact_missing_schema_version_is_legacy_v1():
    normalized = project_profile.normalize_scan_artifact({"name": "legacy"})

    assert normalized is not None
    assert normalized["schema_version"] == 1
    assert "scan_meta" not in normalized
    assert project_profile.normalize_scan_artifact(None) is None
