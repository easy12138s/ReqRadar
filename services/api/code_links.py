"""Project Cognition V2 T1.3：代码结构与业务模块聚合查询（只读）。"""

from __future__ import annotations

import posixpath
import uuid
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.kernel.models import CodeDependency, CodeModule


def _safe_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def normalize_path_prefix(path_prefix: str | None) -> str | None:
    """规范化仓库相对路径前缀（posix、去前导 ./ 与首尾 /）。"""
    if path_prefix is None:
        return None
    value = str(path_prefix).strip().replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    value = value.strip("/")
    if not value:
        return None
    normalized = posixpath.normpath(value)
    if normalized in {".", ""} or normalized.startswith("../"):
        return None
    return normalized


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _path_clause(prefix: str):
    """路径前缀匹配：兼容相对路径与历史绝对路径（不匹配 src/ab 于 src/a）。"""
    escaped = _escape_like(prefix)
    return or_(
        CodeModule.file_path == prefix,
        CodeModule.file_path.startswith(f"{prefix}/", autoescape=True),
        CodeModule.file_path.contains(f"/{prefix}/", autoescape=True),
        CodeModule.file_path.like(f"%/{escaped}", escape="\\"),
    )


def _module_item(module: CodeModule) -> dict[str, Any]:
    return {
        "id": str(module.id),
        "module_type": module.module_type,
        "qualified_name": module.qualified_name,
        "short_name": module.short_name,
        "file_path": module.file_path,
        "line_start": module.line_start,
        "line_end": module.line_end,
        "signature": module.signature,
    }


async def list_code_modules(
    session: AsyncSession,
    project_id: uuid.UUID | str,
    *,
    path_prefix: str | None = None,
    q: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    pid = _safe_uuid(project_id)
    if pid is None:
        return {"items": [], "total": 0}
    effective_limit = max(1, min(int(limit), 500))
    effective_offset = max(0, int(offset))
    clauses = [CodeModule.project_id == pid, CodeModule.is_stale.is_(False)]
    prefix = normalize_path_prefix(path_prefix)
    if prefix:
        clauses.append(_path_clause(prefix))
    keyword = str(q or "").strip()
    if keyword:
        pattern = f"%{_escape_like(keyword)}%"
        clauses.append(
            or_(
                CodeModule.qualified_name.ilike(pattern, escape="\\"),
                CodeModule.short_name.ilike(pattern, escape="\\"),
                CodeModule.file_path.ilike(pattern, escape="\\"),
                CodeModule.module_type.ilike(pattern, escape="\\"),
            )
        )
    total = int(
        (
            await session.execute(
                select(func.count()).select_from(CodeModule).where(*clauses)
            )
        ).scalar_one()
    )
    rows = list(
        (
            await session.execute(
                select(CodeModule)
                .where(*clauses)
                .order_by(
                    CodeModule.file_path.asc(),
                    CodeModule.line_start.asc(),
                    CodeModule.id.asc(),
                )
                .limit(effective_limit)
                .offset(effective_offset)
            )
        )
        .scalars()
        .all()
    )
    return {"items": [_module_item(m) for m in rows], "total": total}


def _extract_prefixes(module_node: dict[str, Any]) -> list[str]:
    source = module_node.get("source") if isinstance(module_node.get("source"), dict) else {}
    properties = (
        module_node.get("properties") if isinstance(module_node.get("properties"), dict) else {}
    )
    prefixes: list[str] = []

    def _add(raw: Any) -> None:
        normalized = normalize_path_prefix(raw if isinstance(raw, str) else None)
        if normalized and normalized not in prefixes:
            prefixes.append(normalized)

    refs = source.get("code_refs")
    if not isinstance(refs, list):
        refs = []
    code_ref = source.get("code_ref")
    if isinstance(code_ref, dict):
        refs = [code_ref, *refs]
    for ref in refs:
        if isinstance(ref, dict):
            _add(ref.get("file_path"))
    if not prefixes:
        paths = properties.get("paths")
        if isinstance(paths, list):
            for path in paths:
                if isinstance(path, str):
                    _add(path)
    return prefixes


async def module_code_view(
    session: AsyncSession,
    project_id: uuid.UUID | str,
    module_node: dict[str, Any],
    *,
    limit: int = 200,
) -> dict[str, Any]:
    """聚合 ModuleProfile 关联路径下的 CodeModule 与依赖边摘要。"""
    pid = _safe_uuid(project_id)
    if pid is None:
        return {"items": [], "code_modules": [], "total": 0, "edges": [], "prefixes": []}
    prefixes = _extract_prefixes(module_node or {})
    if not prefixes:
        return {"items": [], "code_modules": [], "total": 0, "edges": [], "prefixes": []}
    effective_limit = max(1, min(int(limit), 1000))
    clauses = [
        CodeModule.project_id == pid,
        CodeModule.is_stale.is_(False),
        or_(*[_path_clause(prefix) for prefix in prefixes]),
    ]
    total = int(
        (
            await session.execute(
                select(func.count()).select_from(CodeModule).where(*clauses)
            )
        ).scalar_one()
    )
    modules = list(
        (
            await session.execute(
                select(CodeModule)
                .where(*clauses)
                .order_by(
                    CodeModule.file_path.asc(),
                    CodeModule.line_start.asc(),
                    CodeModule.id.asc(),
                )
                .limit(effective_limit)
            )
        )
        .scalars()
        .all()
    )
    items = [_module_item(m) for m in modules]
    module_ids = [m.id for m in modules]
    edges: list[dict[str, Any]] = []
    if module_ids:
        dep_rows = list(
            (
                await session.execute(
                    select(CodeDependency)
                    .where(
                        CodeDependency.project_id == pid,
                        CodeDependency.is_stale.is_(False),
                        or_(
                            CodeDependency.source_module_id.in_(module_ids),
                            CodeDependency.target_module_id.in_(module_ids),
                        ),
                    )
                    .order_by(CodeDependency.created_at.asc(), CodeDependency.id.asc())
                    .limit(500)
                )
            )
            .scalars()
            .all()
        )
        neighbor_ids = {dep.source_module_id for dep in dep_rows} | {
            dep.target_module_id for dep in dep_rows
        }
        neighbor_rows = list(
            (
                await session.execute(
                    select(CodeModule).where(
                        CodeModule.project_id == pid,
                        CodeModule.id.in_(neighbor_ids),
                    )
                )
            )
            .scalars()
            .all()
        )
        names = {
            m.id: {
                "name": m.short_name or m.qualified_name or m.file_path,
                "qualified_name": m.qualified_name,
                "file_path": m.file_path,
            }
            for m in neighbor_rows
        }
        edges = [
            {
                "from_id": str(dep.source_module_id),
                "to_id": str(dep.target_module_id),
                "dep_type": dep.dep_type,
                "from_name": (names.get(dep.source_module_id) or {}).get("name"),
                "to_name": (names.get(dep.target_module_id) or {}).get("name"),
                "from_path": (names.get(dep.source_module_id) or {}).get("file_path"),
                "to_path": (names.get(dep.target_module_id) or {}).get("file_path"),
            }
            for dep in dep_rows
        ]
    return {
        "items": items,
        "code_modules": items,
        "total": total,
        "edges": edges,
        "prefixes": prefixes,
    }
