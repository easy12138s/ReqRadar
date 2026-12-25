"""MCP 项目认知与影响面分析所需公共库只读数据访问。

这些查询只读 public schema 中的项目、需求、代码索引与需求-代码关联数据，
不修改主数据；由 integration-service MCP 工具在 to_thread 中调用。
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select

from reqradar.kernel.models import (
    Chunk,
    CodeDependency,
    CodeModule,
    GitCommit,
    Project,
    RequirementCodeLink,
    RequirementRelease,
)


def _safe_uuid(value: object) -> UUID | None:
    if isinstance(value, UUID):
        return value
    if not value:
        return None
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def read_project_snapshot(sync_factory: Any, project_id: str) -> dict[str, Any] | None:
    """读取项目基础信息、仓库/索引状态、代码/文档资产与需求发布统计。"""
    pid = _safe_uuid(project_id)
    if pid is None or sync_factory is None:
        return None
    with sync_factory() as session:
        project = session.get(Project, pid)
        if project is None:
            return None

        latest_commit = (
            session.execute(
                select(GitCommit)
                .where(GitCommit.project_id == pid, GitCommit.is_stale.is_(False))
                .order_by(GitCommit.committed_at.desc())
                .limit(1)
            )
            .scalars()
            .first()
        )

        def _counts(model: Any, stale_col: Any) -> tuple[int, int]:
            total = int(
                session.execute(
                    select(func.count()).select_from(model).where(model.project_id == pid)
                ).scalar_one()
                or 0
            )
            stale = int(
                session.execute(
                    select(func.count())
                    .select_from(model)
                    .where(model.project_id == pid, stale_col.is_(True))
                ).scalar_one()
                or 0
            )
            return total, stale

        chunk_total, chunk_stale = _counts(Chunk, Chunk.is_stale)
        code_total, code_stale = _counts(CodeModule, CodeModule.is_stale)
        link_total = int(
            session.execute(
                select(func.count())
                .select_from(RequirementCodeLink)
                .where(
                    RequirementCodeLink.project_id == pid,
                    RequirementCodeLink.is_stale.is_(False),
                )
            ).scalar_one()
            or 0
        )
        release_total = int(
            session.execute(
                select(func.count())
                .select_from(RequirementRelease)
                .where(RequirementRelease.project_id == pid)
            ).scalar_one()
            or 0
        )
        release_published = int(
            session.execute(
                select(func.count())
                .select_from(RequirementRelease)
                .where(
                    RequirementRelease.project_id == pid,
                    RequirementRelease.status == "published",
                )
            ).scalar_one()
            or 0
        )

        metadata = project.index_metadata if isinstance(project.index_metadata, dict) else {}
        latest_commit_hash = latest_commit.commit_hash if latest_commit else None
        indexed_revision = getattr(project, "indexed_revision", None) or None
        status = str(project.status or "unknown").lower()

        if status in {"indexing", "creating"}:
            index_status = "indexing"
        elif status in {"failed", "index_failed"} or metadata.get("status") == "failed":
            index_status = "failed"
        elif project.indexed_at is None:
            index_status = "unknown"
        elif (
            (latest_commit_hash and indexed_revision and latest_commit_hash != indexed_revision)
            or chunk_stale > 0
            or code_stale > 0
        ):
            index_status = "stale"
        else:
            index_status = "ready"

        raw_profile = project.profile_data if isinstance(project.profile_data, dict) else {}
        profile_data = dict(raw_profile)
        for legacy_key in ("health", "llm_analysis", "llm_status"):
            profile_data.pop(legacy_key, None)
        if isinstance(profile_data.get("modules"), list):
            cleaned_modules = []
            for mod in profile_data["modules"]:
                if isinstance(mod, dict):
                    item = dict(mod)
                    item.pop("knowledge_count", None)
                    cleaned_modules.append(item)
                else:
                    cleaned_modules.append(mod)
            profile_data["modules"] = cleaned_modules
        profile_data.setdefault("schema_version", 1)

        return {
            "project_id": str(project.id),
            "name": project.name,
            "description": project.description or "",
            "source_type": project.source_type,
            "status": status,
            "profile_data": profile_data,
            "index_status": index_status,
            "indexed_at": project.indexed_at.isoformat() if project.indexed_at else None,
            "last_sync_at": project.last_sync_at.isoformat() if project.last_sync_at else None,
            "updated_at": project.updated_at.isoformat() if project.updated_at else None,
            "indexed_revision": indexed_revision,
            "repository_revision": latest_commit_hash,
            "repository_revision_at": (
                latest_commit.committed_at.isoformat()
                if latest_commit and latest_commit.committed_at
                else None
            ),
            "index_errors": list(metadata.get("errors") or []),
            "stale_asset_count": chunk_stale + code_stale,
            "asset_counts": {
                "chunks": chunk_total,
                "code_modules": code_total,
                "requirement_code_links": link_total,
                "requirement_releases": release_total,
                "published_releases": release_published,
            },
        }


def read_code_modules_by_prefixes(
    sync_factory: Any,
    project_id: str,
    prefixes: list[str],
    *,
    limit: int = 50,
) -> dict[str, Any]:
    """按仓库相对路径前缀查询非 stale CodeModule 摘要（MCP 模块认知用）。"""
    pid = _safe_uuid(project_id)
    if pid is None or sync_factory is None or not prefixes:
        return {"items": [], "total": 0, "truncated": False}
    normalized: list[str] = []
    for raw in prefixes:
        value = str(raw or "").strip().replace("\\", "/")
        while value.startswith("./"):
            value = value[2:]
        value = value.strip("/")
        if value and value not in normalized:
            normalized.append(value)
    if not normalized:
        return {"items": [], "total": 0, "truncated": False}
    clauses = [CodeModule.project_id == pid, CodeModule.is_stale.is_(False)]
    path_clauses = []
    for prefix in normalized:
        path_clauses.append(CodeModule.file_path == prefix)
        path_clauses.append(CodeModule.file_path.startswith(f"{prefix}/", autoescape=True))
    effective_limit = max(1, min(int(limit), 200))
    with sync_factory() as session:
        total = int(
            session.execute(
                select(func.count())
                .select_from(CodeModule)
                .where(*clauses, or_(*path_clauses))
            ).scalar_one()
            or 0
        )
        rows = (
            session.execute(
                select(CodeModule)
                .where(*clauses, or_(*path_clauses))
                .order_by(CodeModule.file_path.asc(), CodeModule.line_start.asc())
                .limit(effective_limit)
            )
            .scalars()
            .all()
        )
        items = [
            {
                "id": str(m.id),
                "module_type": m.module_type,
                "qualified_name": m.qualified_name,
                "short_name": m.short_name,
                "file_path": m.file_path,
                "line_start": m.line_start,
                "line_end": m.line_end,
                "signature": m.signature,
            }
            for m in rows
        ]
    return {"items": items, "total": total, "truncated": total > len(items)}


def read_code_impact(
    sync_factory: Any,
    project_id: str,
    *,
    file_paths: list[str],
    requirement_identifiers: list[str],
    depth: int = 1,
    limit: int = 50,
) -> dict[str, Any]:
    """基于 RequirementCodeLink 与 CodeDependency 计算直接/间接代码影响。

    - 直接代码：知识图谱 CodeSnippet.file_path 精确映射的 CodeModule，
      以及 RequirementCodeLink 中 chunk 内容命中需求标识的关联模块。
    - 间接代码：沿 CodeDependency 双向扩展（dependents / dependencies），
      每项带来源路径与方向。
    """
    pid = _safe_uuid(project_id)
    if pid is None or sync_factory is None:
        return {"direct": [], "indirect": [], "warnings": []}
    warnings: list[str] = []
    normalized_paths = sorted({str(p).strip() for p in file_paths if str(p).strip()})
    identifiers = [str(v).strip() for v in requirement_identifiers if str(v).strip()]

    with sync_factory() as session:
        modules = {
            m.id: m
            for m in session.execute(
                select(CodeModule).where(
                    CodeModule.project_id == pid, CodeModule.is_stale.is_(False)
                )
            )
            .scalars()
            .all()
        }
        direct_map: dict[UUID, dict[str, Any]] = {}

        if normalized_paths and modules:
            path_matches = []
            for module in modules.values():
                for path in normalized_paths:
                    if module.file_path == path or module.file_path.endswith(
                        "/" + path.lstrip("./")
                    ):
                        path_matches.append(module)
                        break
            for module in path_matches:
                direct_map[module.id] = {
                    "code_module_id": str(module.id),
                    "module_type": module.module_type,
                    "qualified_name": module.qualified_name,
                    "short_name": module.short_name,
                    "file_path": module.file_path,
                    "line_start": module.line_start,
                    "line_end": module.line_end,
                    "relation": "knowledge_file_path_match",
                    "source": "knowledge_graph+code_modules",
                    "classification": "confirmed",
                    "confidence": 0.9,
                    "evidence": "CodeSnippet.file_path 与 CodeModule.file_path 精确匹配",
                }

        if identifiers:
            identifier_set = {str(ident) for ident in identifiers}
            links = session.execute(
                select(RequirementCodeLink, Chunk)
                .outerjoin(Chunk, RequirementCodeLink.chunk_id == Chunk.id)
                .where(
                    RequirementCodeLink.project_id == pid,
                    RequirementCodeLink.is_stale.is_(False),
                )
                .limit(2000)
            ).all()
            for link, chunk in links:
                if link.code_module_id is None or link.code_module_id not in modules:
                    continue
                matched: str | None = None
                evidence_text = link.evidence or ""
                # 新模型：Requirement 知识节点直接关联，不再依赖 chunk
                if link.requirement_node_id is not None and str(link.requirement_node_id) in identifier_set:
                    matched = str(link.requirement_node_id)
                elif link.requirement_key and str(link.requirement_key) in identifier_set:
                    matched = str(link.requirement_key)
                elif chunk is not None:
                    content = chunk.content or ""
                    matched = next((ident for ident in identifiers if ident in content), None)
                    if matched is not None and not evidence_text:
                        evidence_text = f"chunk 命中需求标识: {matched}"
                if matched is None:
                    continue
                module = modules[link.code_module_id]
                existing = direct_map.get(module.id)
                confidence = float(link.confidence or 0.5)
                classification = (
                    "confirmed" if confidence >= 0.85 else "derived" if confidence >= 0.65 else "candidate"
                )
                item = {
                    "code_module_id": str(module.id),
                    "module_type": module.module_type,
                    "qualified_name": module.qualified_name,
                    "short_name": module.short_name,
                    "file_path": module.file_path,
                    "line_start": module.line_start,
                    "line_end": module.line_end,
                    "relation": f"requirement_code_link:{link.link_type}",
                    "source": "requirement_code_links",
                    "classification": classification,
                    "confidence": confidence,
                    "evidence": evidence_text or f"需求关联命中: {matched}",
                    "evidence_detail": dict(link.evidence_json or {}),
                    "requirement_node_id": (
                        str(link.requirement_node_id) if link.requirement_node_id else None
                    ),
                    "requirement_key": link.requirement_key,
                }
                if existing is None or item["confidence"] > existing["confidence"]:
                    direct_map[module.id] = item
            if not direct_map and links:
                warnings.append("存在 requirement_code_links，但未匹配到当前需求标识或代码模块")

        indirect_map: dict[UUID, dict[str, Any]] = {}
        if direct_map and depth > 0:
            deps = (
                session.execute(
                    select(CodeDependency).where(
                        CodeDependency.project_id == pid,
                        CodeDependency.is_stale.is_(False),
                    )
                )
                .scalars()
                .all()
            )
            outgoing: dict[UUID, list[CodeDependency]] = {}
            incoming: dict[UUID, list[CodeDependency]] = {}
            for dep in deps:
                outgoing.setdefault(dep.source_module_id, []).append(dep)
                incoming.setdefault(dep.target_module_id, []).append(dep)

            frontier: list[tuple[UUID, int, list[str]]] = [(mid, 0, []) for mid in direct_map]
            visited = set(direct_map)
            while frontier and len(indirect_map) < limit:
                current, cur_depth, path_edges = frontier.pop(0)
                if cur_depth >= depth:
                    continue
                for dep in outgoing.get(current, []):
                    target = dep.target_module_id
                    if target in visited or target not in modules:
                        continue
                    visited.add(target)
                    module = modules[target]
                    new_path = [
                        *path_edges,
                        f"{modules[current].short_name} -[{dep.dep_type}]-> {module.short_name}",
                    ]
                    indirect_map[target] = {
                        "code_module_id": str(module.id),
                        "module_type": module.module_type,
                        "qualified_name": module.qualified_name,
                        "short_name": module.short_name,
                        "file_path": module.file_path,
                        "relation": f"depends_on:{dep.dep_type}",
                        "direction": "dependency",
                        "depth": cur_depth + 1,
                        "path": new_path,
                        "source": "code_dependencies",
                        "classification": "derived",
                        "confidence": 0.7,
                        "evidence": f"CodeModule 依赖关系: {dep.dep_type}",
                    }
                    frontier.append((target, cur_depth + 1, new_path))
                for dep in incoming.get(current, []):
                    source_id = dep.source_module_id
                    if source_id in visited or source_id not in modules:
                        continue
                    visited.add(source_id)
                    module = modules[source_id]
                    new_path = [
                        *path_edges,
                        f"{module.short_name} -[{dep.dep_type}]-> {modules[current].short_name}",
                    ]
                    indirect_map[source_id] = {
                        "code_module_id": str(module.id),
                        "module_type": module.module_type,
                        "qualified_name": module.qualified_name,
                        "short_name": module.short_name,
                        "file_path": module.file_path,
                        "relation": f"depended_by:{dep.dep_type}",
                        "direction": "dependent",
                        "depth": cur_depth + 1,
                        "path": new_path,
                        "source": "code_dependencies",
                        "classification": "derived",
                        "confidence": 0.65,
                        "evidence": f"CodeModule 被依赖关系: {dep.dep_type}",
                    }
                    frontier.append((source_id, cur_depth + 1, new_path))
                if len(indirect_map) >= limit:
                    break

        return {
            "direct": list(direct_map.values())[:limit],
            "indirect": list(indirect_map.values())[:limit],
            "warnings": warnings,
            "truncated": len(indirect_map) >= limit,
        }
