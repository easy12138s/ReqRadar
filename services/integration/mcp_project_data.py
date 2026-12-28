"""MCP 项目认知与影响面分析所需公共库只读数据访问。

这些查询只读 public schema 中的项目、需求、代码索引与需求-代码关联数据，
不修改主数据；由 integration-service MCP 工具在 to_thread 中调用。
"""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy import case, func, literal, or_, select

from reqradar.kernel.models import (
    Chunk,
    CodeDependency,
    CodeModule,
    GitCommit,
    Project,
    ProjectSource,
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
        source_rows = list(
            session.execute(
                select(ProjectSource).where(
                    ProjectSource.project_id == pid,
                    ProjectSource.is_active.is_(True),
                )
            )
            .scalars()
            .all()
        )
        source_drift = status == "stale" or metadata.get("status") == "partial"
        recorded_revisions = metadata.get("source_revisions")
        if not isinstance(recorded_revisions, dict):
            recorded_revisions = {}
        for src in source_rows:
            current = str(
                getattr(src, "last_indexed_commit", None)
                or getattr(src, "pinned_commit", None)
                or ""
            )
            recorded = str(
                recorded_revisions.get(f"repo:{pid}:{src.source_key}")
                or recorded_revisions.get(src.source_key)
                or ""
            )
            if (
                not recorded
                or not current
                or getattr(src, "last_indexed_at", None) is None
                or (recorded and current and recorded != current)
            ):
                source_drift = True
                break

        if status in {"indexing", "creating"}:
            index_status = "indexing"
        elif status in {"failed", "index_failed"} or metadata.get("status") == "failed":
            index_status = "failed"
        elif project.indexed_at is None:
            index_status = "unknown"
        elif (
            source_drift
            or (
                not source_rows
                and latest_commit_hash
                and indexed_revision
                and latest_commit_hash != indexed_revision
            )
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
        # 兼容多仓库 file_path 带 <source_key>/ 前缀与未带前缀的 code_refs 路径。
        escaped_prefix = (
            prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        path_clauses.append(CodeModule.file_path == prefix)
        path_clauses.append(CodeModule.file_path.startswith(f"{prefix}/", autoescape=True))
        path_clauses.append(CodeModule.file_path.like(f"%/{escaped_prefix}", escape="\\"))
        path_clauses.append(CodeModule.file_path.like(f"%/{escaped_prefix}/%", escape="\\"))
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


_CODE_ASCII_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}|[0-9]{2,8}")
_CODE_CJK_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_CODE_SEARCH_STOP = frozenset(
    {
        "需要", "实现", "新增", "修改", "支持", "处理", "相关", "功能", "问题", "系统",
        "业务", "数据", "模块", "接口", "文档", "规则", "校验", "范围", "影响", "分析",
        "优化", "修复", "统一", "兼容", "默认", "当前", "以及", "或者", "其中", "进行",
        "提供", "使用", "要求", "测试", "代码", "逻辑", "场景", "文件", "路径", "项目",
        "服务", "字段", "方法", "配置", "记录", "状态", "流程", "操作", "查询", "返回",
        "内容", "类型", "列表", "信息", "详情", "页面", "用户",
        "the", "and", "for", "with", "from", "this", "that", "into", "when", "then",
        "should", "would", "could", "have", "has", "not", "are", "was", "were", "will",
        "can", "use", "used", "using", "new", "old", "api", "code", "file", "line",
        "function", "class", "def", "return", "import", "todo", "fix", "bug", "test",
        "add", "update", "delete", "create", "get", "set", "all", "any",
    }
)


def extract_code_search_terms(query: str, *, max_terms: int = 22) -> list[str]:
    """从自然语言任务中提取代码检索词（ASCII 标识符/编号 + 中文 n-gram）。"""
    text = str(query or "")
    terms: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        value = term.strip()
        if len(value) < 2:
            return
        lower = value.lower()
        if lower in _CODE_SEARCH_STOP or lower in seen or len(terms) >= max_terms:
            return
        seen.add(lower)
        terms.append(value)

    for token in _CODE_ASCII_RE.findall(text):
        add(token)
    for run in _CODE_CJK_RE.findall(text):
        if len(run) <= 6:
            add(run)
        for n in (4, 3, 2):
            if len(terms) >= max_terms:
                break
            for idx in range(max(0, len(run) - n + 1)):
                add(run[idx : idx + n])
                if len(terms) >= max_terms:
                    break
    return terms


def _score_code_module(module: CodeModule, terms: list[str]) -> float:
    fields = (
        (module.short_name or "", 4.0),
        (module.qualified_name or "", 3.5),
        (module.file_path or "", 2.0),
        (module.signature or "", 1.5),
        (module.docstring or "", 1.0),
    )
    lowered = [(value.lower(), weight) for value, weight in fields if value]
    score = 0.0
    for term in terms:
        token = term.lower()
        specificity = len(token) * (1.2 if token.isascii() else 1.0)
        for value, weight in lowered:
            count = value.count(token)
            if count:
                score += weight * min(count, 4) * specificity
    return score


def search_code_modules(
    sync_factory: Any,
    project_id: str,
    query: str,
    *,
    limit: int = 12,
    include_dependencies: bool = True,
    max_candidates: int = 1200,
) -> dict[str, Any]:
    """按任务文本词法检索非 stale CodeModule，并附带一跳代码依赖摘要。

    用于 MCP get_task_context 补齐 L1 代码模块上下文（文件路径/symbol/签名/
    docstring 与依赖），不依赖 CodeSnippet 知识节点或向量可用性。
    """
    pid = _safe_uuid(project_id)
    if pid is None or sync_factory is None:
        return {
            "items": [],
            "query_terms": [],
            "candidate_count": 0,
            "truncated": False,
            "dependencies_truncated": False,
        }
    terms = extract_code_search_terms(query)
    if not terms:
        return {
            "items": [],
            "query_terms": [],
            "candidate_count": 0,
            "truncated": False,
            "dependencies_truncated": False,
        }
    clauses = []
    db_score = literal(0)
    ranked_terms = terms[:12]
    for term in terms:
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        clauses.extend(
            [
                CodeModule.short_name.ilike(pattern, escape="\\"),
                CodeModule.qualified_name.ilike(pattern, escape="\\"),
                CodeModule.file_path.ilike(pattern, escape="\\"),
                CodeModule.signature.ilike(pattern, escape="\\"),
                CodeModule.docstring.ilike(pattern, escape="\\"),
            ]
        )
    # 数据库侧仅对前 12 个高价值词做字段加权粗排，降低大仓库下的表达式成本。
    for term in ranked_terms:
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        db_score = (
            db_score
            + case((CodeModule.short_name.ilike(pattern, escape="\\"), 40), else_=0)
            + case((CodeModule.qualified_name.ilike(pattern, escape="\\"), 35), else_=0)
            + case((CodeModule.file_path.ilike(pattern, escape="\\"), 20), else_=0)
            + case((CodeModule.signature.ilike(pattern, escape="\\"), 15), else_=0)
            + case((CodeModule.docstring.ilike(pattern, escape="\\"), 10), else_=0)
        )
    effective_limit = max(1, min(int(limit), 50))
    candidate_limit = max(1, int(max_candidates))
    max_dependencies = 2000
    with sync_factory() as session:
        rows_all = (
            session.execute(
                select(CodeModule)
                .where(
                    CodeModule.project_id == pid,
                    CodeModule.is_stale.is_(False),
                    or_(*clauses),
                )
                .order_by(
                    db_score.desc(),
                    CodeModule.file_path.asc(),
                    CodeModule.line_start.asc(),
                    CodeModule.id.asc(),
                )
                .limit(candidate_limit + 1)
            )
            .scalars()
            .all()
        )
        candidates_truncated = len(rows_all) > candidate_limit
        rows = list(rows_all[:candidate_limit])
        scored: list[tuple[float, CodeModule]] = []
        for module in rows:
            score = _score_code_module(module, terms)
            if score > 0:
                scored.append((score, module))
        scored.sort(
            key=lambda pair: (
                -pair[0],
                pair[1].file_path or "",
                pair[1].line_start or 0,
                str(pair[1].id),
            )
        )
        top = [module for _score, module in scored[:effective_limit]]
        mod_by_id = {module.id: module for module in rows}
        dep_summary: dict[UUID, list[dict[str, Any]]] = {}
        dependencies_truncated = False
        if include_dependencies and top:
            top_ids = {module.id for module in top}
            deps = (
                session.execute(
                    select(CodeDependency)
                    .where(
                        CodeDependency.project_id == pid,
                        CodeDependency.is_stale.is_(False),
                        or_(
                            CodeDependency.source_module_id.in_(top_ids),
                            CodeDependency.target_module_id.in_(top_ids),
                        ),
                    )
                    .order_by(
                        CodeDependency.source_module_id.asc(),
                        CodeDependency.target_module_id.asc(),
                        CodeDependency.dep_type.asc(),
                        CodeDependency.id.asc(),
                    )
                    .limit(max_dependencies + 1)
                )
                .scalars()
                .all()
            )
            dependencies_truncated = len(deps) > max_dependencies
            deps = list(deps[:max_dependencies])
            missing_ids = {
                mid
                for dep in deps
                for mid in (dep.source_module_id, dep.target_module_id)
                if mid not in mod_by_id
            }
            if missing_ids:
                for extra in (
                    session.execute(
                        select(CodeModule).where(
                            CodeModule.project_id == pid,
                            CodeModule.is_stale.is_(False),
                            CodeModule.id.in_(missing_ids),
                        )
                    )
                    .scalars()
                    .all()
                ):
                    mod_by_id[extra.id] = extra
            for dep in deps:
                source = mod_by_id.get(dep.source_module_id)
                target = mod_by_id.get(dep.target_module_id)
                if dep.source_module_id in top_ids and target is not None:
                    dep_summary.setdefault(dep.source_module_id, []).append(
                        {
                            "direction": "outgoing",
                            "dep_type": dep.dep_type,
                            "qualified_name": target.qualified_name,
                            "file_path": target.file_path,
                        }
                    )
                if dep.target_module_id in top_ids and source is not None:
                    dep_summary.setdefault(dep.target_module_id, []).append(
                        {
                            "direction": "incoming",
                            "dep_type": dep.dep_type,
                            "qualified_name": source.qualified_name,
                            "file_path": source.file_path,
                        }
                    )
        items: list[dict[str, Any]] = []
        for score, module in ((s, m) for s, m in scored[:effective_limit]):
            item: dict[str, Any] = {
                "code_module_id": str(module.id),
                "module_type": module.module_type,
                "qualified_name": module.qualified_name,
                "short_name": module.short_name,
                "file_path": module.file_path,
                "line_start": module.line_start,
                "line_end": module.line_end,
                "signature": (module.signature or "")[:1200] or None,
                "docstring": (module.docstring or "")[:1200] or None,
                "score": round(score, 4),
            }
            deps_for_module = dep_summary.get(module.id, [])
            if deps_for_module:
                item["dependencies"] = deps_for_module[:8]
            items.append(item)
        return {
            "items": items,
            "query_terms": terms,
            "candidate_count": len(rows),
            "truncated": candidates_truncated,
            "dependencies_truncated": dependencies_truncated,
        }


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
