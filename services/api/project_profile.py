"""项目画像扫描产物契约与读取组合（Project Cognition V2 T0.1/T0.2）。

- ``projects.profile_data`` 的唯一写入方是 :func:`scan_repository`；
- 读取时通过 :func:`normalize_scan_artifact` 剥离历史派生键；
- :func:`compose_project_profile` 组合扫描产物、知识画像与派生统计。
"""

from __future__ import annotations

import ast
import contextlib
import copy
import json
import logging
import re
import subprocess
import tomllib
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from services.api import knowledge_proxy

logger = logging.getLogger(__name__)

SCAN_SCHEMA_VERSION = 2
SCANNER_VERSION = "repo_scan@2"

_LEGACY_PROFILE_KEYS = ("health", "llm_analysis", "llm_status")
_LEGACY_MODULE_KEYS = ("knowledge_count",)


def _git_head_revision(repo_path: Path) -> str | None:
    """读取仓库 HEAD commit；不可用/非 Git 仓库返回 None。"""
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo_path), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception:  # noqa: BLE001 - 仓库探测失败不应阻断画像扫描
        return None
    if completed.returncode != 0:
        return None
    revision = (completed.stdout or "").strip()
    return revision or None


_PROFILE_SKIP_DIRS = frozenset(
    {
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
)


def repo_content_revision(repo_path: Path | str | None) -> str | None:
    """为无 Git 的上传/本地项目生成内容指纹 revision（文件路径 + 内容哈希）。"""
    if not repo_path:
        return None
    root = Path(str(repo_path))
    if not root.is_dir():
        return None
    import hashlib

    digest = hashlib.sha256()
    file_count = 0
    for path in sorted(root.rglob("*")):
        if len(list(Path(path).relative_to(root).parts)) and any(
            part in _PROFILE_SKIP_DIRS for part in Path(path).relative_to(root).parts
        ):
            continue
        if not path.is_file() or path.is_symlink():
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        rel = path.relative_to(root).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(data).digest())
        digest.update(b"\n")
        file_count += 1
    if file_count == 0:
        return None
    return f"tree:{digest.hexdigest()[:32]}"


def _profile_dep_name(spec: str) -> str:
    """从依赖声明中提取包名（去掉版本约束、extras）。"""
    token = re.split(r"[<>=!~;\[\s@]", spec.strip(), maxsplit=1)[0].strip()
    return token


def _profile_classify_dep(name: str) -> str:
    """按依赖名称粗略归类到前端技术栈分组。"""
    n = name.lower()
    if any(
        k in n
        for k in (
            "sql",
            "psycopg",
            "asyncpg",
            "pgvector",
            "alembic",
            "redis",
            "mongo",
            "mysql",
            "sqlite",
        )
    ):
        return "database"
    if any(
        k in n
        for k in (
            "react",
            "vue",
            "antd",
            "vite",
            "next",
            "tailwind",
            "axios",
            "redux",
            "svelte",
            "angular",
        )
    ):
        return "frontend"
    if any(
        k in n
        for k in (
            "uvicorn",
            "gunicorn",
            "docker",
            "celery",
            "nginx",
            "fastmcp",
            "mcp",
            "prometheus",
            "structlog",
            "markitdown",
        )
    ):
        return "infra"
    return "backend"


def _profile_read_module_description(
    module_dir: Path, file_count: int, lang_counts: dict[str, int]
) -> str:
    """优先读取模块 docstring / README 第一行，否则给出真实文件统计描述。"""
    for init_name in ("__init__.py", "index.ts", "index.tsx"):
        init_file = module_dir / init_name
        if init_file.is_file():
            try:
                text = init_file.read_text(encoding="utf-8")[:4000]
                if init_name.endswith(".py"):
                    doc = ast.get_docstring(ast.parse(text))
                    if doc:
                        return doc.strip().splitlines()[0][:120]
                else:
                    for line in text.splitlines():
                        line = line.strip().strip("/*").strip()
                        if line and not line.startswith("//"):
                            return line[:120]
            except Exception:
                pass
    readme = module_dir / "README.md"
    if readme.is_file():
        try:
            for line in readme.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    return line[:120]
        except Exception:
            pass
    top_langs = ", ".join(
        f"{k} {v}" for k, v in sorted(lang_counts.items(), key=lambda kv: -kv[1])[:3]
    )
    return f"{file_count} 个文件（{top_langs}）" if top_langs else f"{file_count} 个文件"


def _profile_lang_of(suffix: str) -> str:
    mapping = {
        ".py": "Python",
        ".ts": "TypeScript",
        ".tsx": "TypeScript",
        ".js": "JavaScript",
        ".jsx": "JavaScript",
        ".go": "Go",
        ".rs": "Rust",
        ".java": "Java",
        ".vue": "Vue",
        ".sh": "Shell",
        ".sql": "SQL",
        ".md": "Markdown",
        ".yml": "YAML",
        ".yaml": "YAML",
    }
    return mapping.get(suffix.lower(), "")


def _scan_repository_files(path: Path, project_name: str) -> dict:
    """基于真实仓库文件扫描生成画像基础数据（schema v2 契约）。"""
    profile: dict = {}
    source_files = [f for f in path.rglob("*") if f.is_file()]
    profile["file_count"] = len(source_files)
    profile["python_file_count"] = sum(1 for f in source_files if f.suffix == ".py")
    profile["directory_count"] = sum(1 for p in path.rglob("*") if p.is_dir())

    ext_counts = Counter(f.suffix.lower() for f in source_files if f.suffix)
    languages = []
    for ext, count in ext_counts.most_common(8):
        lang = _profile_lang_of(ext)
        if lang and lang != "Markdown":
            languages.append(f"{lang} ({count} files)")
    if not languages:
        languages = ["Unknown"]

    deps: set[str] = set()
    py_requires = ""
    license_text = ""
    description = ""
    pyproject_path = path / "pyproject.toml"
    if pyproject_path.is_file():
        try:
            data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
            proj = data.get("project", {}) or {}
            py_requires = str(proj.get("requires-python") or "")
            lic = proj.get("license")
            if isinstance(lic, dict):
                license_text = str(lic.get("text") or lic.get("file") or "")
            elif isinstance(lic, str):
                license_text = lic
            description = str(proj.get("description") or "")
            for spec in proj.get("dependencies") or []:
                name = _profile_dep_name(str(spec))
                if name:
                    deps.add(name)
        except Exception:
            pass
    req_path = path / "requirements.txt"
    if req_path.is_file():
        try:
            for raw in req_path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith(("#", "-", "--")):
                    continue
                name = _profile_dep_name(line)
                if name:
                    deps.add(name)
        except Exception:
            pass
    pkg_path = path / "package.json"
    if pkg_path.is_file():
        try:
            pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
            for section in ("dependencies", "devDependencies"):
                for name in (pkg.get(section) or {}).keys():
                    deps.add(str(name))
        except Exception:
            pass

    profile["dependencies"] = sorted(deps)
    profile["dependency_files"] = [
        name
        for name in ("pyproject.toml", "requirements.txt", "package.json")
        if (path / name).is_file()
    ]

    # tech_stack：对象形式 {languages/backend/frontend/database/infra: string[]}
    groups: dict[str, list[str]] = {
        "languages": languages,
        "backend": [],
        "frontend": [],
        "database": [],
        "infra": [],
    }
    for dep in sorted(deps):
        groups[_profile_classify_dep(dep)].append(dep)
    profile["tech_stack"] = {k: v for k, v in groups.items() if v}

    # modules：真实目录扫描（优先 src/<package> 下的子模块目录）
    excluded = {
        "tests",
        "test",
        "docs",
        "doc",
        "deploy",
        "scripts",
        "alembic",
        "assets",
        "static",
        "public",
        "dist",
        "build",
        "node_modules",
        "venv",
        ".venv",
        "migrations",
        "__pycache__",
    }
    module_dirs: list[Path] = []
    src_dir = path / "src"
    if src_dir.is_dir():
        src_children = [
            p
            for p in sorted(src_dir.iterdir())
            if p.is_dir()
            and not p.name.startswith(".")
            and p.name not in {"node_modules", "__pycache__"}
        ]
        if len(src_children) == 1:
            pkg_root = src_children[0]
            sub_dirs = [
                p
                for p in sorted(pkg_root.iterdir())
                if p.is_dir()
                and not p.name.startswith(".")
                and p.name not in excluded
                and p.name != "__pycache__"
            ]
            module_dirs = sub_dirs if sub_dirs else [pkg_root]
        else:
            module_dirs = src_children
    if not module_dirs:
        module_dirs = [
            p
            for p in sorted(path.iterdir())
            if p.is_dir()
            and not p.name.startswith(".")
            and p.name not in excluded
            and p.name != "__pycache__"
        ]

    profile_modules: list[dict] = []
    for mod_dir in module_dirs[:15]:
        mod_files = [f for f in mod_dir.rglob("*") if f.is_file()]
        if not mod_files:
            continue
        mod_langs: Counter = Counter()
        for f in mod_files:
            lang = _profile_lang_of(f.suffix)
            if lang:
                mod_langs[lang] += 1
        rel = mod_dir.relative_to(path).as_posix()
        profile_modules.append(
            {
                "name": mod_dir.name,
                "status": "active",
                "code_path": rel,
                "description": _profile_read_module_description(
                    mod_dir, len(mod_files), dict(mod_langs)
                ),
            }
        )
    profile["modules"] = profile_modules

    # constraints：来自真实配置/目录特征
    constraints: list[dict] = []
    if py_requires:
        constraints.append(
            {"text": f"Python 运行时版本要求：{py_requires}", "source": "pyproject.toml"}
        )
    if license_text:
        constraints.append({"text": f"许可证：{license_text}", "source": "pyproject.toml"})
    if (path / "alembic").is_dir() or (path / "alembic.ini").is_file():
        constraints.append(
            {"text": "数据库结构使用 Alembic 迁移管理", "source": "alembic/ · alembic.ini"}
        )
    docker_files = sorted(
        p.relative_to(path).as_posix()
        for p in path.rglob("*")
        if p.is_file() and (p.name.startswith("Dockerfile") or p.name.startswith("docker-compose"))
    )
    if docker_files:
        constraints.append({"text": "使用 Docker 容器化构建与部署", "source": docker_files[0]})
    if (path / "tests").is_dir():
        constraints.append({"text": "包含自动化测试目录", "source": "tests/"})
    if (path / ".github" / "workflows").is_dir():
        constraints.append({"text": "配置 GitHub Actions 持续集成", "source": ".github/workflows"})
    profile["constraints"] = constraints

    # 项目描述与架构风格（规则兜底）
    if not description:
        readme = path / "README.md"
        if readme.is_file():
            with contextlib.suppress(Exception):
                for line in readme.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line and not line.startswith(("#", "!", "[", ">", "```")):
                        description = line[:200]
                        break
    profile["name"] = project_name
    profile["description"] = description
    profile["architecture_style"] = (
        f"模块化分层架构（{len(profile_modules)} 个代码模块）"
        if len(profile_modules) > 1
        else ("单体项目结构" if profile_modules else "未识别到代码模块")
    )
    return profile


def scan_repository(project: Any) -> dict:
    """扫描项目仓库并返回 schema_version=2 的画像产物。

    仓库路径不可用时返回带 warning 的空产物，不抛异常。
    """
    repo_path_raw = getattr(project, "repo_path", None)
    repo_path = Path(str(repo_path_raw)) if repo_path_raw else None
    warnings: list[str] = []
    scanned_at = datetime.now(UTC).isoformat()
    source_revision: str | None = None

    if repo_path is None or not repo_path.is_dir():
        warnings.append("未配置代码仓库，已跳过仓库扫描")
        scan: dict = {
            "schema_version": SCAN_SCHEMA_VERSION,
            "scan_meta": {
                "scanner": "repo_scan",
                "scanner_version": SCANNER_VERSION,
                "scanned_at": scanned_at,
                "source_id": f"repo:{project.id}",
                "source_revision": None,
                "repo_path": str(repo_path_raw) if repo_path_raw else None,
                "warnings": warnings,
            },
        }
        project.profile_data = scan
        return scan

    source_revision = _git_head_revision(repo_path) or repo_content_revision(repo_path)
    scan = _scan_repository_files(repo_path, str(getattr(project, "name", "") or ""))
    scan["schema_version"] = SCAN_SCHEMA_VERSION
    scan["scan_meta"] = {
        "scanner": "repo_scan",
        "scanner_version": SCANNER_VERSION,
        "scanned_at": scanned_at,
        "source_id": f"repo:{project.id}",
        "source_revision": source_revision,
        "repo_path": str(repo_path),
        "warnings": warnings,
    }
    project.profile_data = scan
    return scan


def has_legacy_scan_keys(raw: dict | None) -> bool:
    """判断原始 profile_data 是否包含已废弃的派生/LLM 键。"""
    if not isinstance(raw, dict):
        return False
    if any(key in raw for key in _LEGACY_PROFILE_KEYS):
        return True
    modules = raw.get("modules")
    if isinstance(modules, list):
        for mod in modules:
            if isinstance(mod, dict) and any(key in mod for key in _LEGACY_MODULE_KEYS):
                return True
    return False


def normalize_scan_artifact(raw: dict | None) -> dict | None:
    """读取归一化：剥离 legacy 派生键并补齐 schema_version（不修改入参）。"""
    if not isinstance(raw, dict):
        return None
    normalized = copy.deepcopy(raw)
    for key in _LEGACY_PROFILE_KEYS:
        normalized.pop(key, None)
    modules = normalized.get("modules")
    if isinstance(modules, list):
        cleaned_modules: list[Any] = []
        for mod in modules:
            if isinstance(mod, dict):
                item = dict(mod)
                for key in _LEGACY_MODULE_KEYS:
                    item.pop(key, None)
                cleaned_modules.append(item)
            else:
                cleaned_modules.append(mod)
        normalized["modules"] = cleaned_modules
    if "schema_version" not in normalized or normalized.get("schema_version") is None:
        normalized["schema_version"] = 1
    return normalized


def _health_from_stats(stats: dict[str, Any]) -> dict[str, Any]:
    total_knowledge = int(stats.get("approved", stats.get("total", 0)) or 0)
    by_freshness = stats.get("by_freshness") or {}
    active = int(by_freshness.get("active", total_knowledge) or 0)
    historical = int(by_freshness.get("superseded", 0) or 0) + int(
        by_freshness.get("deprecated", 0) or 0
    )
    stale = int(by_freshness.get("stale", 0) or 0)
    conflicted = int(by_freshness.get("conflicted", 0) or 0)
    score = round(active * 100 / total_knowledge) if total_knowledge else 0
    return {
        "total": total_knowledge,
        "active": active,
        "historical": historical,
        "stale": stale,
        "conflicted": conflicted,
        "score": score,
    }


async def compose_project_profile(session: Any, user: dict[str, Any], project: Any) -> dict[str, Any]:
    """组合扫描产物、知识画像与派生统计（只读，不落库）。"""
    project_id = str(project.id)
    scan = normalize_scan_artifact(getattr(project, "profile_data", None))
    warnings: list[str] = []

    knowledge_profile: dict[str, Any] | None = None
    try:
        knowledge_profile = await knowledge_proxy.get_knowledge_profile(user, project_id)
    except Exception as exc:  # noqa: BLE001 - 画像读取必须降级不阻断 200
        logger.warning("compose profile: knowledge profile unavailable: %s", exc)
        warnings.append("knowledge_profile unavailable")

    health: dict[str, Any] | None = None
    try:
        stats = await knowledge_proxy.project_knowledge_stats(user, project_id)
        if isinstance(stats, dict):
            health = _health_from_stats(stats)
    except Exception as exc:  # noqa: BLE001 - 统计失败降级为 null
        logger.warning("compose profile: knowledge stats unavailable: %s", exc)
        warnings.append("knowledge_stats unavailable")

    module_counts: dict[str, int] = {}
    try:
        module_counts = await knowledge_proxy.module_knowledge_counts(user, project_id)
    except Exception as exc:  # noqa: BLE001 - 模块计数失败降级为 {}
        logger.warning("compose profile: module knowledge counts unavailable: %s", exc)
        warnings.append("module_knowledge_counts unavailable")

    scan_meta = scan.get("scan_meta") if isinstance(scan, dict) else None
    return {
        "project_id": project_id,
        "scan": scan,
        "profile_data": scan,
        "knowledge_profile": knowledge_profile,
        "derived": {
            "health": health,
            "module_knowledge_counts": module_counts,
        },
        "scan_meta": scan_meta,
        "warnings": warnings,
    }
