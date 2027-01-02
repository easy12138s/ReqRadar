"""MCP 项目认知与影响面分析所需公共库只读数据访问。

这些查询只读 public schema 中的项目、需求、代码索引与需求-代码关联数据，
不修改主数据；由 integration-service MCP 工具在 to_thread 中调用。
"""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy import case, func, literal, or_, select

from reqradar.kernel.generic_tokens import GENERIC_LINK_TOKENS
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


def read_source_revisions(sync_factory: Any, project_id: str) -> dict[str, str]:
    """轻量读取项目 source revisions（index_metadata + 活跃 ProjectSource）。"""
    pid = _safe_uuid(project_id)
    if pid is None or sync_factory is None:
        return {}
    with sync_factory() as session:
        project = session.get(Project, pid)
        if project is None:
            return {}
        revisions: dict[str, str] = {}
        metadata = project.index_metadata if isinstance(project.index_metadata, dict) else {}
        raw_recorded = metadata.get("source_revisions")
        if isinstance(raw_recorded, dict):
            for key, value in raw_recorded.items():
                if str(key).strip() and value not in (None, ""):
                    revisions[str(key)] = str(value)
        source_rows = (
            session.execute(
                select(ProjectSource).where(
                    ProjectSource.project_id == pid,
                    ProjectSource.is_active.is_(True),
                )
            )
            .scalars()
            .all()
        )
        for src in source_rows:
            revision = src.last_indexed_commit or src.pinned_commit
            if revision:
                revisions.setdefault(f"repo:{pid}:{src.source_key}", str(revision))
        if not source_rows and project.indexed_revision:
            revisions.setdefault(f"repo:{pid}", str(project.indexed_revision))
        return revisions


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


_LEGACY_LINK_GENERIC_TOKENS = GENERIC_LINK_TOKENS
_LEGACY_EVIDENCE_TOKEN_RE = re.compile(
    r"标识符(?:[:：]\s*|\s+)([A-Za-z_][A-Za-z0-9_]*)"
)
_LEGACY_IDENTIFIER_MIN_LEN = 6


def _normalize_changed_paths(file_paths: list[str]) -> list[str]:
    normalized: list[str] = []
    for raw in file_paths:
        value = str(raw or "").strip().replace("\\", "/")
        while value.startswith("./"):
            value = value[2:]
        value = value.strip("/")
        if value and value not in normalized:
            normalized.append(value)
    return normalized


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _module_impact_item(
    module: CodeModule,
    *,
    relation: str,
    source: str,
    classification: str,
    confidence: float,
    evidence: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code_module_id": str(module.id),
        "module_type": module.module_type,
        "qualified_name": module.qualified_name,
        "short_name": module.short_name,
        "file_path": module.file_path,
        "line_start": module.line_start,
        "line_end": module.line_end,
        "relation": relation,
        "source": source,
        "classification": classification,
        "confidence": confidence,
        "evidence": evidence,
    }
    if extra:
        item.update(extra)
    return item


def _is_legacy_link(link: RequirementCodeLink) -> bool:
    return link.requirement_node_id is None and not link.requirement_key


def _is_rule_candidate_link(link: RequirementCodeLink) -> bool:
    evidence_json = link.evidence_json if isinstance(link.evidence_json, dict) else {}
    signal = str(evidence_json.get("signal") or "")
    if signal in {"module_profile_related_requirements", "identifier_match"}:
        return True
    return str(link.rule_version or "") == "links-v1"


def _link_source_kind(link: RequirementCodeLink) -> str:
    evidence_json = link.evidence_json if isinstance(link.evidence_json, dict) else {}
    explicit = str(evidence_json.get("source_kind") or "")
    if explicit:
        return explicit
    if _is_rule_candidate_link(link):
        return "rule_candidate_legacy"
    return "unknown"


def _link_classification(link: RequirementCodeLink) -> str:
    if _is_legacy_link(link):
        return "candidate"
    if _is_rule_candidate_link(link):
        return "candidate"
    confidence = float(link.confidence or 0.5)
    if confidence >= 0.85:
        return "confirmed"
    if confidence >= 0.65:
        return "derived"
    return "candidate"


def _link_evidence_token(link: RequirementCodeLink) -> str:
    evidence_json = link.evidence_json if isinstance(link.evidence_json, dict) else {}
    token = str(evidence_json.get("token") or "").strip().lower()
    if not token and link.evidence:
        match = _LEGACY_EVIDENCE_TOKEN_RE.search(link.evidence)
        if match:
            token = match.group(1).strip().lower()
    return token


def _legacy_evidence_generic(link: RequirementCodeLink) -> bool:
    token = _link_evidence_token(link)
    return bool(token and token in _LEGACY_LINK_GENERIC_TOKENS)


def _is_generic_annotation_link(link: RequirementCodeLink) -> bool:
    if link.link_type != "annotation":
        return False
    token = _link_evidence_token(link)
    return bool(token and token in _LEGACY_LINK_GENERIC_TOKENS)


def _split_requirement_identifiers(
    identifiers: list[str],
) -> tuple[list[UUID], list[str]]:
    uuid_ids: list[UUID] = []
    text_ids: list[str] = []
    for raw in identifiers:
        value = str(raw or "").strip()
        if not value:
            continue
        parsed = _safe_uuid(value)
        if parsed is not None:
            if parsed not in uuid_ids:
                uuid_ids.append(parsed)
        elif value not in text_ids:
            text_ids.append(value)
    return uuid_ids, text_ids


def _load_modules_by_ids(
    session: Any, project_id: UUID, module_ids: set[UUID], cache: dict[UUID, CodeModule]
) -> None:
    missing = [mid for mid in module_ids if mid not in cache]
    if not missing:
        return
    for module in (
        session.execute(
            select(CodeModule).where(
                CodeModule.project_id == project_id,
                CodeModule.is_stale.is_(False),
                CodeModule.id.in_(missing),
            )
        )
        .scalars()
        .all()
    ):
        cache[module.id] = module


def _new_requirement_link_generic_clause() -> Any:
    """SQL 侧先排除 evidence_json.token 已明确的通用 annotation，减少分页扫描噪声。"""
    generic_tokens = sorted(_LEGACY_LINK_GENERIC_TOKENS)
    token_expr = func.lower(
        func.coalesce(RequirementCodeLink.evidence_json.op("->>")("token"), "")
    )
    return or_(
        RequirementCodeLink.link_type != "annotation",
        token_expr.notin_(generic_tokens),
    )


def _query_new_requirement_links(
    session: Any,
    project_id: UUID,
    identifiers: list[str],
    *,
    limit: int = 1000,
) -> list[RequirementCodeLink]:
    uuid_ids, text_ids = _split_requirement_identifiers(identifiers)
    conditions = []
    if uuid_ids:
        conditions.append(RequirementCodeLink.requirement_node_id.in_(uuid_ids))
    if text_ids:
        conditions.append(RequirementCodeLink.requirement_key.in_(text_ids))
        for value in text_ids:
            # 兼容 ModuleProfile.related_requirements 使用稳定 release_code 的约定。
            escaped = _escape_like(value)
            conditions.append(
                RequirementCodeLink.requirement_key.like(f"{escaped}:%", escape="\\")
            )
    if not conditions:
        return []
    base_filters = (
        RequirementCodeLink.project_id == project_id,
        RequirementCodeLink.is_stale.is_(False),
        RequirementCodeLink.code_module_id.is_not(None),
        or_(
            RequirementCodeLink.requirement_node_id.is_not(None),
            RequirementCodeLink.requirement_key.is_not(None),
        ),
        or_(*conditions),
        _new_requirement_link_generic_clause(),
    )
    page_size = max(200, min(int(limit), 500))
    valid: list[RequirementCodeLink] = []
    offset = 0
    while len(valid) < limit:
        rows = list(
            session.execute(
                select(RequirementCodeLink)
                .where(*base_filters)
                .order_by(RequirementCodeLink.confidence.desc(), RequirementCodeLink.id.asc())
                .offset(offset)
                .limit(page_size)
            )
            .scalars()
            .all()
        )
        if not rows:
            break
        offset += len(rows)
        for link in rows:
            if _is_generic_annotation_link(link):
                continue
            valid.append(link)
            if len(valid) >= limit:
                break
        if len(rows) < page_size:
            break
    return valid[:limit]


def _legacy_match_identifiers(identifiers: list[str]) -> list[str]:
    values: list[str] = []
    for raw in identifiers:
        value = str(raw or "").strip()
        if len(value) < _LEGACY_IDENTIFIER_MIN_LEN:
            continue
        if value.isdigit():
            # 纯数字 release/external id（如 "16"）极易命中任意文本，不作为旧链路匹配依据。
            continue
        if value.lower() in _LEGACY_LINK_GENERIC_TOKENS:
            continue
        if value not in values:
            values.append(value)
    return values


def _query_legacy_requirement_links(
    session: Any,
    project_id: UUID,
    identifiers: list[str],
    *,
    limit: int = 50,
) -> tuple[list[tuple[RequirementCodeLink, Chunk]], int]:
    """返回 (截断后的 legacy 行, 过滤后命中总数估计)。"""
    match_ids = _legacy_match_identifiers(identifiers)
    if not match_ids:
        return [], 0
    content_clauses = [
        Chunk.content.ilike(f"%{_escape_like(ident)}%", escape="\\")
        for ident in match_ids[:8]
    ]
    fetch_limit = max(limit * 4, 100)
    rows = list(
        session.execute(
            select(RequirementCodeLink, Chunk)
            .join(Chunk, RequirementCodeLink.chunk_id == Chunk.id)
            .where(
                RequirementCodeLink.project_id == project_id,
                RequirementCodeLink.is_stale.is_(False),
                RequirementCodeLink.code_module_id.is_not(None),
                RequirementCodeLink.requirement_node_id.is_(None),
                RequirementCodeLink.requirement_key.is_(None),
                Chunk.project_id == project_id,
                Chunk.is_stale.is_(False),
                or_(*content_clauses),
            )
            .order_by(RequirementCodeLink.confidence.desc(), RequirementCodeLink.id.asc())
            .limit(fetch_limit + 1)
        ).all()
    )
    sql_truncated = len(rows) > fetch_limit
    filtered: list[tuple[RequirementCodeLink, Chunk]] = []
    for link, chunk in rows[:fetch_limit]:
        if _legacy_evidence_generic(link):
            continue
        filtered.append((link, chunk))
    total = len(filtered) + (1 if sql_truncated else 0)
    return filtered[:limit], total


def _legacy_link_item(
    link: RequirementCodeLink,
    module: CodeModule,
    matched: str,
) -> dict[str, Any]:
    evidence_text = link.evidence or f"chunk 命中需求标识: {matched}"
    return _module_impact_item(
        module,
        relation=f"requirement_code_link:{link.link_type}",
        source="requirement_code_links_legacy",
        classification="candidate",
        confidence=float(link.confidence or 0.5),
        evidence=evidence_text,
        extra={
            "legacy": True,
            "link_type": link.link_type,
            "evidence_detail": dict(link.evidence_json or {}),
            "requirement_node_id": None,
            "requirement_key": None,
        },
    )


def _module_language(file_path: str) -> str:
    """按扩展名归一化语言，避免把前端 TSX 文件当成 Python 模块的依赖方。"""
    suffix = "." + str(file_path or "").rsplit(".", 1)[-1].lower() if "." in str(file_path or "") else ""
    return {
        ".py": "python",
        ".pyi": "python",
        ".ts": "javascript",
        ".tsx": "javascript",
        ".js": "javascript",
        ".jsx": "javascript",
        ".mjs": "javascript",
        ".cjs": "javascript",
        ".vue": "vue",
        ".go": "go",
        ".java": "java",
        ".kt": "kotlin",
        ".rs": "rust",
        ".rb": "ruby",
        ".php": "php",
        ".cs": "csharp",
        ".c": "c",
        ".h": "c",
        ".cpp": "cpp",
        ".cc": "cpp",
        ".hpp": "cpp",
        ".md": "markdown",
        ".json": "json",
        ".yaml": "yaml",
        ".yml": "yaml",
        ".sql": "sql",
    }.get(suffix, suffix)


def _query_modules_by_paths(
    session: Any,
    pid: UUID,
    paths: list[str],
    *,
    limit: int = 1000,
) -> tuple[list[Any], bool]:
    clauses = []
    for path in paths:
        escaped = _escape_like(path)
        clauses.append(CodeModule.file_path == path)
        clauses.append(CodeModule.file_path.startswith(f"{path}/", autoescape=True))
        clauses.append(CodeModule.file_path.like(f"%/{escaped}", escape="\\"))
        clauses.append(CodeModule.file_path.like(f"%/{escaped}/%", escape="\\"))
    rows = (
        session.execute(
            select(CodeModule)
            .where(
                CodeModule.project_id == pid,
                CodeModule.is_stale.is_(False),
                or_(*clauses),
            )
            .order_by(CodeModule.file_path.asc(), CodeModule.line_start.asc())
            .limit(limit + 1)
        )
        .scalars()
        .all()
    )
    return rows[:limit], len(rows) > limit


def read_code_impact(
    sync_factory: Any,
    project_id: str,
    *,
    file_paths: list[str],
    reference_paths: list[str] | None = None,
    requirement_identifiers: list[str],
    depth: int = 1,
    limit: int = 50,
    legacy_limit: int = 30,
) -> dict[str, Any]:
    """基于 RequirementCodeLink 与 CodeDependency 计算直接/间接代码影响。

    - 直接代码：变更/引用文件精确匹配的 CodeModule，以及新模型
      RequirementCodeLink（requirement_node_id/requirement_key 非空）匹配的模块；
      置信度分级由链路置信度决定（>=0.85 confirmed，>=0.65 derived，其余 candidate）。
    - 引用路径（种子模块/知识片段声明的路径）单独以 derived 归类，不冒充变更文件匹配。
    - 旧链路兼容：仅 chunk 词面匹配的 legacy 链不放 direct，单独进入 legacy，
      固定为 candidate，并过滤通用标识符/短数字命中，避免噪声污染影响面。
    - 间接代码：沿 CodeDependency 双向 BFS 扩展，逐层按 frontier 查询。
    """
    pid = _safe_uuid(project_id)
    if pid is None or sync_factory is None:
        return {
            "direct": [],
            "indirect": [],
            "legacy": [],
            "warnings": [],
            "truncated": False,
        }
    warnings: list[str] = []
    normalized_paths = _normalize_changed_paths(file_paths)
    normalized_reference_paths = _normalize_changed_paths(reference_paths or [])
    identifiers = [str(v).strip() for v in requirement_identifiers if str(v).strip()]
    module_cache: dict[UUID, CodeModule] = {}
    direct_map: dict[UUID, dict[str, Any]] = {}
    legacy_items: list[dict[str, Any]] = []
    truncated = False

    with sync_factory() as session:
        if normalized_paths:
            path_rows, path_truncated = _query_modules_by_paths(session, pid, normalized_paths)
            truncated = truncated or path_truncated
            for module in path_rows:
                module_cache[module.id] = module
                direct_map[module.id] = _module_impact_item(
                    module,
                    relation="changed_file_path_match",
                    source="code_modules",
                    classification="confirmed",
                    confidence=0.95,
                    evidence=f"CodeModule.file_path 与变更文件匹配: {module.file_path}",
                    extra={"changed_file_match": True, "legacy": False},
                )

        if normalized_reference_paths:
            reference_rows, ref_truncated = _query_modules_by_paths(
                session, pid, normalized_reference_paths
            )
            truncated = truncated or ref_truncated
            for module in reference_rows:
                module_cache.setdefault(module.id, module)
                item = _module_impact_item(
                    module,
                    relation="related_file_path_match",
                    source="code_modules_reference",
                    classification="derived",
                    confidence=0.7,
                    evidence=f"知识节点/种子模块引用的代码路径: {module.file_path}",
                    extra={"changed_file_match": False, "legacy": False},
                )
                existing = direct_map.get(module.id)
                rank = {"confirmed": 2, "derived": 1, "candidate": 0}
                new_rank = rank.get(str(item.get("classification") or "candidate"), 0)
                old_rank = (
                    rank.get(str(existing.get("classification") or "candidate"), 0)
                    if existing is not None
                    else -1
                )
                if (
                    existing is None
                    or new_rank > old_rank
                    or (new_rank == old_rank and item["confidence"] > existing["confidence"])
                ):
                    direct_map[module.id] = item

        new_links: list[RequirementCodeLink] = []
        if identifiers:
            new_links = _query_new_requirement_links(session, pid, identifiers)
            if len(new_links) >= 1000:
                truncated = True
            _load_modules_by_ids(
                session, pid, {link.code_module_id for link in new_links if link.code_module_id}, module_cache
            )
            for link in new_links:
                module = module_cache.get(link.code_module_id) if link.code_module_id else None
                if module is None:
                    continue
                matched = (
                    str(link.requirement_node_id)
                    if link.requirement_node_id and str(link.requirement_node_id) in identifiers
                    else link.requirement_key
                )
                item = _module_impact_item(
                    module,
                    relation=f"requirement_code_link:{link.link_type}",
                    source="requirement_code_links",
                    classification=_link_classification(link),
                    confidence=float(link.confidence or 0.5),
                    evidence=link.evidence or f"需求关联命中: {matched or link.link_type}",
                    extra={
                        "legacy": False,
                        "link_type": link.link_type,
                        "evidence_detail": dict(link.evidence_json or {}),
                        "requirement_node_id": (
                            str(link.requirement_node_id) if link.requirement_node_id else None
                        ),
                        "requirement_key": link.requirement_key,
                    },
                )
                existing = direct_map.get(module.id)
                rank = {"confirmed": 2, "derived": 1, "candidate": 0}
                new_rank = rank.get(str(item.get("classification") or "candidate"), 0)
                old_rank = (
                    rank.get(str(existing.get("classification") or "candidate"), 0)
                    if existing is not None
                    else -1
                )
                if (
                    existing is None
                    or new_rank > old_rank
                    or (new_rank == old_rank and item["confidence"] > existing["confidence"])
                ):
                    direct_map[module.id] = item

            legacy_rows, legacy_total_count = _query_legacy_requirement_links(
                session, pid, identifiers, limit=legacy_limit
            )
            _load_modules_by_ids(
                session,
                pid,
                {link.code_module_id for link, _chunk in legacy_rows if link.code_module_id},
                module_cache,
            )
            seen_legacy: set[tuple[UUID, str]] = set()
            for link, chunk in legacy_rows:
                module = module_cache.get(link.code_module_id) if link.code_module_id else None
                if module is None:
                    continue
                key = (module.id, link.link_type)
                if key in seen_legacy:
                    continue
                seen_legacy.add(key)
                content = chunk.content or ""
                matched = next((ident for ident in identifiers if ident in content), "") or "chunk"
                legacy_items.append(_legacy_link_item(link, module, matched))
            if legacy_total_count > len(legacy_items):
                truncated = True
            if not direct_map and not legacy_items:
                warnings.append("未匹配到当前需求标识或代码模块的 requirement_code_links")

        legacy_total = 0
        if identifiers:
            legacy_total = legacy_total_count
        indirect_map: dict[UUID, dict[str, Any]] = {}
        if direct_map and depth > 0:
            visited = set(direct_map)
            current_paths: dict[UUID, list[str]] = {mid: [] for mid in direct_map}
            current_level = set(direct_map)
            overflow = False
            for cur_depth in range(1, max(0, depth) + 1):
                if not current_level or overflow:
                    break
                deps = (
                    session.execute(
                        select(CodeDependency)
                        .where(
                            CodeDependency.project_id == pid,
                            CodeDependency.is_stale.is_(False),
                            or_(
                                CodeDependency.source_module_id.in_(current_level),
                                CodeDependency.target_module_id.in_(current_level),
                            ),
                        )
                        .limit(2000)
                    )
                    .scalars()
                    .all()
                )
                next_level: set[UUID] = set()
                # 预取依赖关系另一端模块，避免全量加载项目 CodeModule。
                neighbor_ids = {
                    dep.target_module_id
                    for dep in deps
                    if dep.source_module_id in current_level
                } | {
                    dep.source_module_id
                    for dep in deps
                    if dep.target_module_id in current_level
                }
                _load_modules_by_ids(session, pid, neighbor_ids, module_cache)
                for dep in deps:
                    source_id = dep.source_module_id
                    target_id = dep.target_module_id
                    if source_id in current_level and target_id not in visited:
                        if len(indirect_map) >= limit:
                            overflow = True
                            break
                        module = module_cache.get(target_id)
                        current_module = module_cache.get(source_id)
                        if module is None or current_module is None:
                            continue
                        if _module_language(module.file_path) != _module_language(current_module.file_path):
                            continue
                        visited.add(target_id)
                        next_level.add(target_id)
                        path_edges = current_paths.get(source_id, [])
                        new_path = [
                            *path_edges,
                            f"{current_module.short_name} -[{dep.dep_type}]-> {module.short_name}",
                        ]
                        current_paths[target_id] = new_path
                        indirect_map[target_id] = _module_impact_item(
                            module,
                            relation=f"depends_on:{dep.dep_type}",
                            source="code_dependencies",
                            classification="derived",
                            confidence=0.7,
                            evidence=f"CodeModule 依赖关系: {dep.dep_type}",
                            extra={
                                "direction": "dependency",
                                "depth": cur_depth,
                                "path": new_path,
                                "legacy": False,
                            },
                        )
                    if target_id in current_level and source_id not in visited:
                        if len(indirect_map) >= limit:
                            overflow = True
                            break
                        module = module_cache.get(source_id)
                        current_module = module_cache.get(target_id)
                        if module is None or current_module is None:
                            continue
                        if _module_language(module.file_path) != _module_language(current_module.file_path):
                            continue
                        visited.add(source_id)
                        next_level.add(source_id)
                        path_edges = current_paths.get(target_id, [])
                        new_path = [
                            *path_edges,
                            f"{module.short_name} -[{dep.dep_type}]-> {current_module.short_name}",
                        ]
                        current_paths[source_id] = new_path
                        indirect_map[source_id] = _module_impact_item(
                            module,
                            relation=f"depended_by:{dep.dep_type}",
                            source="code_dependencies",
                            classification="derived",
                            confidence=0.65,
                            evidence=f"CodeModule 被依赖关系: {dep.dep_type}",
                            extra={
                                "direction": "dependent",
                                "depth": cur_depth,
                                "path": new_path,
                                "legacy": False,
                            },
                        )
                current_level = next_level
            if overflow:
                truncated = True

        direct_items = sorted(
            direct_map.values(),
            key=lambda item: (
                -float(item.get("confidence") or 0.0),
                str(item.get("file_path") or ""),
                str(item.get("code_module_id") or ""),
            ),
        )
        indirect_items = list(indirect_map.values())
        if len(direct_items) > limit:
            direct_items = direct_items[:limit]
            truncated = True
        return {
            "direct": direct_items,
            "indirect": indirect_items[:limit],
            "legacy": legacy_items[:legacy_limit],
            "legacy_total": legacy_total,
            "warnings": warnings,
            "truncated": truncated,
        }


def read_requirement_code_context(
    sync_factory: Any,
    project_id: str,
    identifiers: list[str],
    *,
    limit: int = 20,
    include_legacy: bool = False,
) -> dict[str, Any]:
    """读取需求节点关联的 CodeModule 上下文（新模型优先，legacy 可选兜底）。"""
    pid = _safe_uuid(project_id)
    if pid is None or sync_factory is None:
        return {"items": [], "total": 0, "truncated": False, "legacy_total": 0}
    clean_ids = [str(v).strip() for v in identifiers if str(v).strip()]
    if not clean_ids:
        return {"items": [], "total": 0, "truncated": False, "legacy_total": 0}
    with sync_factory() as session:
        module_cache: dict[UUID, CodeModule] = {}
        links = _query_new_requirement_links(session, pid, clean_ids, limit=200)
        _load_modules_by_ids(
            session,
            pid,
            {link.code_module_id for link in links if link.code_module_id},
            module_cache,
        )
        items: list[dict[str, Any]] = []
        seen: set[tuple[UUID, str]] = set()
        for link in links:
            module = module_cache.get(link.code_module_id) if link.code_module_id else None
            if module is None:
                continue
            key = (module.id, link.link_type)
            if key in seen:
                continue
            seen.add(key)
            items.append(
                {
                    "id": str(module.id),
                    "node_type": "CodeModule",
                    "title": module.qualified_name or module.short_name or module.file_path,
                    "summary": (
                        f"{module.module_type} {module.qualified_name or module.short_name or ''}"
                        f" @ {module.file_path}"
                        f":{module.line_start or ''}-{module.line_end or ''}"
                    ).strip(),
                    "code_module_id": str(module.id),
                    "module_type": module.module_type,
                    "qualified_name": module.qualified_name,
                    "short_name": module.short_name,
                    "file_path": module.file_path,
                    "line_start": module.line_start,
                    "line_end": module.line_end,
                    "relation": f"requirement_code_link:{link.link_type}",
                    "link_type": link.link_type,
                    "confidence": float(link.confidence or 0.5),
                    "classification": _link_classification(link),
                    "source_kind": _link_source_kind(link),
                    "legacy": False,
                    "source": "requirement_code_links",
                    "evidence": link.evidence or "",
                    "evidence_detail": dict(link.evidence_json or {}),
                    "requirement_node_id": (
                        str(link.requirement_node_id) if link.requirement_node_id else None
                    ),
                    "requirement_key": link.requirement_key,
                }
            )
        items.sort(
            key=lambda item: (
                -float(item.get("confidence") or 0.0),
                str(item.get("file_path") or ""),
                str(item.get("code_module_id") or ""),
                str(item.get("link_type") or ""),
            )
        )
        legacy_rows: list[tuple[RequirementCodeLink, Chunk]] = []
        legacy_total = 0
        if include_legacy and not items:
            legacy_rows, legacy_total = _query_legacy_requirement_links(
                session, pid, clean_ids, limit=5
            )
        if legacy_rows:
            _load_modules_by_ids(
                session,
                pid,
                {link.code_module_id for link, _chunk in legacy_rows if link.code_module_id},
                module_cache,
            )
            for link, chunk in legacy_rows:
                module = module_cache.get(link.code_module_id) if link.code_module_id else None
                if module is None:
                    continue
                content = chunk.content or ""
                matched = next((ident for ident in clean_ids if ident in content), "") or "chunk"
                items.append(
                    _legacy_link_item(link, module, matched)
                    | {
                        "id": str(module.id),
                        "node_type": "CodeModule",
                        "title": module.qualified_name or module.short_name or module.file_path,
                        "summary": (
                            f"{module.module_type} {module.qualified_name or module.short_name or ''}"
                            f" @ {module.file_path}"
                        ).strip(),
                        "code_module_id": str(module.id),
                        "module_type": module.module_type,
                        "qualified_name": module.qualified_name,
                        "short_name": module.short_name,
                        "file_path": module.file_path,
                        "line_start": module.line_start,
                        "line_end": module.line_end,
                        "link_type": link.link_type,
                    }
                )
        total = len(items)
        return {
            "items": items[:limit],
            "total": total,
            "truncated": total > limit,
            "legacy_total": legacy_total,
        }


def read_requirement_links_for_modules(
    sync_factory: Any,
    project_id: str,
    module_ids: list[str],
    *,
    limit: int = 50,
) -> dict[str, Any]:
    """按受影响 CodeModule 反查需求标识（变更文件模式下的需求影响）。"""
    pid = _safe_uuid(project_id)
    if pid is None or sync_factory is None or not module_ids:
        return {"items": [], "total": 0, "truncated": False, "fetched_links": 0}
    uuids = [mid for mid in (_safe_uuid(value) for value in module_ids) if mid is not None]
    if not uuids:
        return {"items": [], "total": 0, "truncated": False, "fetched_links": 0}
    page_size = max(limit * 4, 200)
    base_filters = (
        RequirementCodeLink.project_id == pid,
        RequirementCodeLink.is_stale.is_(False),
        RequirementCodeLink.code_module_id.in_(uuids),
        or_(
            RequirementCodeLink.requirement_node_id.is_not(None),
            RequirementCodeLink.requirement_key.is_not(None),
        ),
        _new_requirement_link_generic_clause(),
    )
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    truncated = False
    fetched_links = 0
    offset = 0
    with sync_factory() as session:
        while len(items) < limit:
            rows = list(
                session.execute(
                    select(RequirementCodeLink)
                    .where(*base_filters)
                    .order_by(
                        RequirementCodeLink.confidence.desc(), RequirementCodeLink.id.asc()
                    )
                    .offset(offset)
                    .limit(page_size)
                )
                .scalars()
                .all()
            )
            if not rows:
                break
            offset += len(rows)
            fetched_links += len(rows)
            hit_limit = False
            for link in rows:
                if _is_generic_annotation_link(link):
                    continue
                req_id = (
                    str(link.requirement_node_id)
                    if link.requirement_node_id is not None
                    else str(link.requirement_key or "")
                )
                if not req_id or req_id in seen:
                    continue
                if len(items) >= limit:
                    truncated = True
                    hit_limit = True
                    break
                seen.add(req_id)
                items.append(
                    {
                        "id": req_id,
                        "node_id": (
                            str(link.requirement_node_id) if link.requirement_node_id else None
                        ),
                        "node_type": "Requirement",
                        "title": link.requirement_key or str(link.requirement_node_id or ""),
                        "requirement_key": link.requirement_key,
                        "code_module_id": (
                            str(link.code_module_id) if link.code_module_id else None
                        ),
                        "link_type": link.link_type,
                        "confidence": float(link.confidence or 0.5),
                        "classification": _link_classification(link),
                        "source_kind": _link_source_kind(link),
                        "legacy": False,
                        "source": "requirement_code_links",
                        "evidence": link.evidence or "",
                        "evidence_detail": dict(link.evidence_json or {}),
                    }
                )
            if hit_limit:
                break
            if len(items) >= limit:
                if len(rows) >= page_size:
                    truncated = True
                break
            if len(rows) < page_size:
                break
        return {
            "items": items,
            "total": len(items),
            "fetched_links": fetched_links,
            "truncated": truncated,
        }


def validate_code_ref(sync_factory: Any, project_id: str, raw: Any) -> dict[str, Any]:
    """校验并规范化资产 code_ref（同项目 code_module_id）。"""
    from reqradar.ingestion.code_asset_binding import enrich_code_ref

    pid = _safe_uuid(project_id)
    if pid is None:
        raise ValueError("无效的项目 ID")
    if sync_factory is None:
        from reqradar.ingestion.code_asset_binding import normalize_code_ref

        return normalize_code_ref(raw)
    with sync_factory() as session:
        return enrich_code_ref(session, pid, raw)


def read_code_binding_states(
    sync_factory: Any, project_id: str, refs: list[Any]
) -> list[dict[str, Any]]:
    """批量计算资产代码绑定状态（读时计算，不写库）。"""
    from reqradar.ingestion.code_asset_binding import compute_asset_binding_states

    pid = _safe_uuid(project_id)
    if pid is None or sync_factory is None:
        return [
            {"status": "unverified", "stale": False, "reason": "db_unavailable", "code_ref": {}}
            for _ in refs
        ]
    with sync_factory() as session:
        return compute_asset_binding_states(session, pid, refs)


_COMMIT_REQUIREMENT_KEY_RE = re.compile(
    r"^\s*Requirement-Key\s*:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE
)


def parse_requirement_keys(message: str | None) -> list[str]:
    """解析提交信息中的显式需求键 trailer（Requirement-Key: KEY）。"""
    keys: list[str] = []
    for match in _COMMIT_REQUIREMENT_KEY_RE.finditer(str(message or "")):
        for part in re.split(r"[,;\s]+", match.group(1)):
            value = part.strip()
            if value and value not in keys:
                keys.append(value)
    return keys


def _commit_author_display(author: str | None) -> str:
    text = str(author or "").strip()
    if "@" in text:
        text = text.split("@", 1)[0]
    return text[:80]


def _commit_path_matches(commit_path: str, module_path: str) -> bool:
    left = str(commit_path or "").strip().replace("\\", "/").lstrip("./")
    right = str(module_path or "").strip().replace("\\", "/").lstrip("./")
    if not left or not right:
        return False
    return left == right or left.endswith("/" + right) or right.endswith("/" + left)


def read_module_recent_commits(
    sync_factory: Any,
    project_id: str,
    *,
    module_ids: list[str] | None = None,
    file_paths: list[str] | None = None,
    limit: int = 5,
    max_scan: int = 500,
) -> dict[str, Any]:
    """按代码模块文件路径读取近期提交；仅使用已存 git_commits，不访问仓库。"""
    pid = _safe_uuid(project_id)
    empty = {"items": [], "total": 0, "truncated": False}
    if pid is None or sync_factory is None:
        return empty
    effective_limit = max(1, min(int(limit), 20))
    module_uuids = [
        parsed for parsed in (_safe_uuid(value) for value in (module_ids or [])) if parsed is not None
    ]
    clean_paths = _normalize_changed_paths(list(file_paths or []))
    with sync_factory() as session:
        paths: list[str] = []
        if module_uuids:
            for row in (
                session.execute(
                    select(CodeModule.file_path).where(
                        CodeModule.project_id == pid,
                        CodeModule.is_stale.is_(False),
                        CodeModule.id.in_(module_uuids),
                    )
                )
                .scalars()
                .all()
            ):
                if row and row not in paths:
                    paths.append(row)
        for path in clean_paths:
            if path and path not in paths:
                paths.append(path)
        if not paths:
            return empty
        rows = (
            session.execute(
                select(GitCommit)
                .where(GitCommit.project_id == pid, GitCommit.is_stale.is_(False))
                .order_by(GitCommit.committed_at.desc(), GitCommit.id.asc())
                .limit(max(1, int(max_scan)))
            )
            .scalars()
            .all()
        )
        items: list[dict[str, Any]] = []
        for commit in rows:
            changed = commit.changed_files if isinstance(commit.changed_files, list) else []
            matched: list[dict[str, Any]] = []
            matched_paths: list[str] = []
            for change in changed:
                if not isinstance(change, dict):
                    continue
                path = str(change.get("path") or "")
                if any(_commit_path_matches(path, module_path) for module_path in paths):
                    matched_paths.append(path)
                    matched.append(
                        {
                            "path": path,
                            "additions": int(change.get("additions") or 0),
                            "deletions": int(change.get("deletions") or 0),
                        }
                    )
            if not matched:
                continue
            message = str(commit.message or "")
            items.append(
                {
                    "commit_hash": commit.commit_hash,
                    "committed_at": (
                        commit.committed_at.isoformat() if commit.committed_at else None
                    ),
                    "author": _commit_author_display(commit.author),
                    "summary": message.strip().splitlines()[0][:200] if message.strip() else "",
                    "changed_files": matched[:5],
                    "additions": sum(item["additions"] for item in matched),
                    "deletions": sum(item["deletions"] for item in matched),
                    "requirement_keys": parse_requirement_keys(message),
                }
            )
            if len(items) >= effective_limit:
                break
        total = len(items)
        return {"items": items[:effective_limit], "total": total, "truncated": total > effective_limit}


def match_commit_requirement_signals(
    commits: list[dict[str, Any]], requirement_nodes: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """将提交中的需求键匹配到当前项目有效需求；仅显式键可匹配。"""
    by_key: dict[str, dict[str, Any]] = {}
    for node in requirement_nodes:
        node_id = str(node.get("node_id") or node.get("id") or "")
        if not node_id:
            continue
        props = node.get("properties") if isinstance(node.get("properties"), dict) else {}
        for value in (node.get("requirement_key"), props.get("external_id")):
            if value not in (None, ""):
                by_key.setdefault(str(value), node)
    matched: list[dict[str, Any]] = []
    for commit in commits:
        if not isinstance(commit, dict):
            continue
        signals: list[dict[str, Any]] = []
        seen: set[str] = set()
        for key in commit.get("requirement_keys") or []:
            node = by_key.get(str(key))
            if node is None:
                continue
            node_id = str(node.get("node_id") or node.get("id") or "")
            if node_id in seen:
                continue
            seen.add(node_id)
            signals.append(
                {
                    "requirement_node_id": node_id,
                    "requirement_key": node.get("requirement_key") or key,
                    "status": "confirmed",
                    "evidence": f"commit:{commit.get('commit_hash')} Requirement-Key:{key}",
                }
            )
        item = dict(commit)
        item["requirement_signals"] = signals
        matched.append(item)
    return matched
