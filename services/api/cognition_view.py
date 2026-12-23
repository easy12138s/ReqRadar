"""Project Cognition V2 T2.1：项目认知读模型与 Portfolio 组合视图（只读、不落库）。"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.kernel.models import CodeDependency, CodeModule, GitCommit, Project
from services.api import authz, knowledge_proxy, project_profile

DIMENSIONS: list[dict[str, Any]] = [
    {
        "key": "identity",
        "label": "Identity & Business Context",
        "node_types": ("ProjectProfile", "Glossary", "Requirement"),
    },
    {
        "key": "domain",
        "label": "Business Domain",
        "node_types": ("Glossary", "ModuleProfile", "Constraint", "Requirement"),
    },
    {
        "key": "architecture",
        "label": "Architecture",
        "node_types": ("ModuleProfile", "Decision"),
    },
    {
        "key": "technology",
        "label": "Technology & Code",
        "node_types": (),
    },
    {
        "key": "data_integration",
        "label": "Data & Integration",
        "node_types": ("Glossary", "Decision"),
    },
    {
        "key": "governance",
        "label": "Engineering Governance",
        "node_types": ("Constraint", "Decision", "Risk"),
    },
    {
        "key": "runtime_evolution",
        "label": "Runtime & Evolution",
        "node_types": (),
    },
]

_SIGNAL_BY_TYPE = {
    "ProjectProfile": "profile",
    "Glossary": "glossary",
    "Requirement": "requirement",
    "ModuleProfile": "module",
    "Constraint": "constraint",
    "Decision": "decision",
    "Risk": "risk",
}


def compute_dimension_status(
    items: int,
    stale: int,
    conflicted: int,
    pending: int,
    has_scan: bool,
) -> str:
    """维度状态规则：conflict > stale > empty/partial/ready。"""
    _ = pending
    if conflicted > 0:
        return "conflict"
    if stale > 0:
        return "stale"
    if items <= 0 and not has_scan:
        return "empty"
    if items <= 0 and has_scan:
        return "partial"
    return "ready"


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat()
    return str(value)


def _parse_iso(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError:
        return None


def _scan_has_content(scan: dict[str, Any] | None) -> bool:
    if not isinstance(scan, dict):
        return False
    return any(
        key in scan
        for key in (
            "file_count",
            "python_file_count",
            "directory_count",
            "dependencies",
            "modules",
            "constraints",
            "tech_stack",
            "architecture_style",
            "name",
        )
    )


def _index_status(project: Project, scan: dict[str, Any] | None) -> str:
    metadata = project.index_metadata if isinstance(project.index_metadata, dict) else {}
    status = str(project.status or "").lower()
    meta_status = str(metadata.get("status") or "").lower()
    if status in {"indexing", "creating"}:
        return "indexing"
    if status in {"failed", "index_failed"} or meta_status == "failed":
        return "failed"
    if project.indexed_at is None:
        return "unknown"
    if status == "stale" or meta_status == "stale":
        return "stale"
    scan_meta = scan.get("scan_meta") if isinstance(scan, dict) else None
    if (
        isinstance(scan_meta, dict)
        and scan_meta.get("source_revision")
        and project.indexed_revision
        and str(scan_meta.get("source_revision")) != str(project.indexed_revision)
    ):
        # 扫描 revision 落后于已索引 revision 属于可提示的轻微陈旧
        return "stale"
    return "ready"


async def _safe_count(session: AsyncSession, model: Any, *clauses: Any) -> int:
    try:
        return int(
            (
                await session.execute(select(func.count()).select_from(model).where(*clauses))
            ).scalar_one()
        )
    except Exception:  # noqa: BLE001 - 读模型计数失败降级为 0
        return 0


def _dimension_signals(
    dim_key: str,
    type_counts: dict[str, int],
    *,
    scan_present: bool,
    code_module_count: int,
    code_dependency_count: int,
    git_commit_count: int,
    has_index_metadata: bool,
    by_freshness: dict[str, Any],
    extra_signals: list[str] | None = None,
) -> list[str]:
    signals: list[str] = []
    dim = next((d for d in DIMENSIONS if d["key"] == dim_key), None)
    if dim:
        for node_type in dim["node_types"]:
            if int(type_counts.get(node_type, 0) or 0) > 0:
                signals.append(_SIGNAL_BY_TYPE.get(node_type, node_type.lower()))
    if dim_key == "technology":
        if scan_present:
            signals.append("scan")
        if code_module_count:
            signals.append("code_modules")
    if dim_key == "architecture" and code_dependency_count:
        signals.append("code_dependencies")
    if dim_key == "runtime_evolution":
        if git_commit_count:
            signals.append("git_commits")
        if has_index_metadata:
            signals.append("index_metadata")
        if by_freshness:
            signals.append("freshness")
    if extra_signals:
        signals.extend(s for s in extra_signals if s not in signals)
    return list(dict.fromkeys(signals))


def _build_dimensions(
    *,
    type_counts: dict[str, int],
    by_freshness: dict[str, Any],
    stale_by_type: dict[str, int],
    scan: dict[str, Any] | None,
    business_module_count: int,
    data_integration_count: int,
    code_module_count: int,
    code_dependency_count: int,
    git_commit_count: int,
    has_index_metadata: bool,
    module_without_code_ref: int,
) -> list[dict[str, Any]]:
    has_scan = _scan_has_content(scan)
    scan_modules = scan.get("modules") if isinstance(scan, dict) else None
    scan_deps = scan.get("dependencies") if isinstance(scan, dict) else None
    scan_stack = scan.get("tech_stack") if isinstance(scan, dict) else None
    scan_module_count = len(scan_modules) if isinstance(scan_modules, list) else 0
    scan_dep_count = len(scan_deps) if isinstance(scan_deps, list) else 0
    scan_stack_count = len(scan_stack) if isinstance(scan_stack, dict) else 0
    scan_fact_count = scan_module_count + scan_dep_count + scan_stack_count
    if has_scan and scan_fact_count == 0:
        scan_fact_count = 1

    stale_total = int(by_freshness.get("stale", 0) or 0)
    conflicted_total = int(by_freshness.get("conflicted", 0) or 0)

    def _type_stale(types: tuple[str, ...]) -> int:
        if stale_by_type:
            return sum(int(stale_by_type.get(t, 0) or 0) for t in types)
        if not types:
            return 0
        count = sum(int(type_counts.get(t, 0) or 0) for t in types)
        return min(count, stale_total) if count > 0 else 0

    def _type_conflicted(types: tuple[str, ...]) -> int:
        if conflicted_total <= 0 or not types:
            return 0
        count = sum(int(type_counts.get(t, 0) or 0) for t in types)
        return min(count, conflicted_total) if count > 0 else 0

    def _dim_status(
        item_count: int, stale: int, conflicted: int, has_scan_flag: bool = False
    ) -> str:
        return compute_dimension_status(item_count, stale, conflicted, 0, has_scan_flag)

    dimensions: list[dict[str, Any]] = []
    for dim in DIMENSIONS:
        key = dim["key"]
        types = tuple(dim["node_types"])
        if key == "identity":
            item_count = (
                int(type_counts.get("ProjectProfile", 0) or 0)
                + int(type_counts.get("Glossary", 0) or 0)
                + int(type_counts.get("Requirement", 0) or 0)
                + (1 if has_scan and scan and scan.get("name") else 0)
            )
            stale = _type_stale(types)
            conflicted = _type_conflicted(types)
            status = _dim_status(item_count, stale, conflicted, has_scan_flag=has_scan)
            signals = _dimension_signals(
                key,
                type_counts,
                scan_present=has_scan,
                code_module_count=code_module_count,
                code_dependency_count=code_dependency_count,
                git_commit_count=git_commit_count,
                has_index_metadata=has_index_metadata,
                by_freshness=by_freshness,
            )
        elif key == "domain":
            item_count = (
                int(type_counts.get("Glossary", 0) or 0)
                + business_module_count
                + int(type_counts.get("Constraint", 0) or 0)
                + int(type_counts.get("Requirement", 0) or 0)
            )
            stale = _type_stale(("Glossary", "Constraint", "Requirement")) + (
                min(business_module_count, int(stale_by_type.get("ModuleProfile", 0) or 0))
                if stale_by_type
                else min(business_module_count, stale_total)
            )
            conflicted = _type_conflicted(types)
            status = _dim_status(item_count, stale, conflicted)
            signals = _dimension_signals(
                key,
                type_counts,
                scan_present=has_scan,
                code_module_count=code_module_count,
                code_dependency_count=code_dependency_count,
                git_commit_count=git_commit_count,
                has_index_metadata=has_index_metadata,
                by_freshness=by_freshness,
            )
        elif key == "architecture":
            item_count = business_module_count + int(type_counts.get("Decision", 0) or 0) + code_dependency_count
            stale = _type_stale(("Decision",)) + (
                min(business_module_count, int(stale_by_type.get("ModuleProfile", 0) or 0))
                if stale_by_type
                else 0
            )
            conflicted = _type_conflicted(("Decision",))
            status = _dim_status(item_count, stale, conflicted)
            signals = _dimension_signals(
                key,
                type_counts,
                scan_present=has_scan,
                code_module_count=code_module_count,
                code_dependency_count=code_dependency_count,
                git_commit_count=git_commit_count,
                has_index_metadata=has_index_metadata,
                by_freshness=by_freshness,
            )
            if business_module_count:
                signals = list(dict.fromkeys([*signals, "module"]))
        elif key == "technology":
            item_count = scan_fact_count + code_module_count
            status = _dim_status(item_count, 0, 0, has_scan_flag=has_scan)
            signals = _dimension_signals(
                key,
                type_counts,
                scan_present=has_scan,
                code_module_count=code_module_count,
                code_dependency_count=code_dependency_count,
                git_commit_count=git_commit_count,
                has_index_metadata=has_index_metadata,
                by_freshness=by_freshness,
            )
            stale = 0
            conflicted = 0
        elif key == "data_integration":
            item_count = data_integration_count
            status = _dim_status(item_count, 0, 0)
            extra = ["unknown"] if item_count <= 0 else []
            signals = _dimension_signals(
                key,
                type_counts,
                scan_present=has_scan,
                code_module_count=code_module_count,
                code_dependency_count=code_dependency_count,
                git_commit_count=git_commit_count,
                has_index_metadata=has_index_metadata,
                by_freshness=by_freshness,
                extra_signals=extra,
            )
            stale = 0
            conflicted = 0
        elif key == "governance":
            item_count = (
                int(type_counts.get("Constraint", 0) or 0)
                + int(type_counts.get("Decision", 0) or 0)
                + int(type_counts.get("Risk", 0) or 0)
            )
            stale = _type_stale(types)
            conflicted = _type_conflicted(types)
            status = _dim_status(item_count, stale, conflicted)
            signals = _dimension_signals(
                key,
                type_counts,
                scan_present=has_scan,
                code_module_count=code_module_count,
                code_dependency_count=code_dependency_count,
                git_commit_count=git_commit_count,
                has_index_metadata=has_index_metadata,
                by_freshness=by_freshness,
            )
        else:  # runtime_evolution
            item_count = (
                git_commit_count
                + (1 if has_index_metadata else 0)
                + (1 if by_freshness else 0)
            )
            status = _dim_status(item_count, stale_total if not types else 0, 0)
            signals = _dimension_signals(
                key,
                type_counts,
                scan_present=has_scan,
                code_module_count=code_module_count,
                code_dependency_count=code_dependency_count,
                git_commit_count=git_commit_count,
                has_index_metadata=has_index_metadata,
                by_freshness=by_freshness,
            )
            stale = stale_total if not types else 0
            conflicted = 0
        entry: dict[str, Any] = {
            "key": key,
            "label": dim["label"],
            "status": status,
            "item_count": int(item_count),
            "stale_count": int(stale),
            "pending_count": 0,
            "signals": signals,
        }
        if key == "architecture" and module_without_code_ref > 0:
            entry["module_without_code_ref"] = module_without_code_ref
        dimensions.append(entry)
    return dimensions


def _build_attention(
    *,
    project_id: str,
    profile: dict[str, Any] | None,
    index_status: str,
    pending_total: int,
    stale_total: int,
    conflicted_total: int,
    module_without_code_ref: int,
    scan: dict[str, Any] | None,
    project: Project,
) -> list[dict[str, Any]]:
    attention: list[dict[str, Any]] = []

    def _add(kind: str, count: int, message: str, route: str, label: str) -> None:
        attention.append(
            {
                "kind": kind,
                "count": int(count),
                "message": message,
                "action": {"route": route, "label": label},
            }
        )

    if profile is None:
        _add(
            "profile_missing",
            1,
            "尚未建立项目知识画像",
            f"/projects/{project_id}/cognition/profile",
            "查看画像",
        )
    if index_status in {"stale", "failed"}:
        _add(
            f"index_{index_status}",
            1,
            "项目索引已过期" if index_status == "stale" else "项目索引失败",
            f"/projects/{project_id}/sources",
            "查看数据源",
        )
    if pending_total > 0:
        _add(
            "pending_reviews",
            pending_total,
            f"{pending_total} 个知识候选等待审批",
            f"/projects/{project_id}/knowledge/pending",
            "去待审",
        )
    if stale_total > 0:
        _add(
            "stale_knowledge",
            stale_total,
            f"{stale_total} 条知识引用的数据源版本已变化",
            f"/projects/{project_id}/cognition/profile",
            "查看",
        )
    if conflicted_total > 0:
        _add(
            "conflicts",
            conflicted_total,
            f"{conflicted_total} 条知识处于冲突状态",
            f"/projects/{project_id}/knowledge/pending",
            "去处理",
        )
    if module_without_code_ref > 0:
        _add(
            "module_without_code_ref",
            module_without_code_ref,
            f"{module_without_code_ref} 个业务模块尚未关联代码引用",
            f"/projects/{project_id}/cognition/modules",
            "查看模块",
        )
    scan_meta = scan.get("scan_meta") if isinstance(scan, dict) else None
    scanned_at = _parse_iso(scan_meta.get("scanned_at") if isinstance(scan_meta, dict) else None)
    indexed_at = project.indexed_at
    if indexed_at is not None and indexed_at.tzinfo is None:
        indexed_at = indexed_at.replace(tzinfo=UTC)
    if scanned_at and indexed_at and scanned_at < indexed_at:
        _add(
            "scan_older_than_index",
            1,
            "项目画像扫描时间早于最近一次索引",
            f"/projects/{project_id}/sources",
            "重新扫描",
        )
    return attention


def _activity_from_entry(item: dict[str, Any]) -> dict[str, Any]:
    action = str(item.get("action") or item.get("change_type") or "update")
    kind = "knowledge_update"
    if "profile" in action or "watermark" in action:
        kind = "watermark" if "watermark" in action else "profile_rebuild"
    elif "index" in action:
        kind = "index"
    detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
    node_type = detail.get("node_type") or item.get("node_type") or item.get("target_type") or ""
    title = (
        item.get("title")
        or detail.get("title")
        or (f"{node_type} {action}".strip() if node_type else action)
    )
    return {
        "kind": kind,
        "title": str(title),
        "at": item.get("created_at") or item.get("updated_at") or item.get("timestamp"),
        "actor": item.get("actor"),
    }


async def build_cognition_view(
    session: AsyncSession, user: dict[str, Any], project_id: str
) -> dict[str, Any]:
    try:
        pid = uuid.UUID(str(project_id))
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail="无效的项目 ID") from exc
    project = (
        await session.execute(select(Project).where(Project.id == pid))
    ).scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail=f"项目不存在: {project_id}")

    scan = project_profile.normalize_scan_artifact(project.profile_data)
    if scan is not None and scan.get("schema_version") == 1 and not _scan_has_content(scan):
        scan = None
    warnings: list[str] = []

    profile: dict[str, Any] | None = None
    try:
        profile = await knowledge_proxy.get_knowledge_profile(user, project_id)
    except Exception:  # noqa: BLE001 - 读模型降级
        warnings.append("knowledge_profile unavailable")

    stats: dict[str, Any] = {}
    try:
        raw_stats = await knowledge_proxy.project_knowledge_stats(user, project_id)
        stats = raw_stats if isinstance(raw_stats, dict) else {}
    except Exception:  # noqa: BLE001
        warnings.append("knowledge_stats unavailable")

    items: list[dict[str, Any]] = []
    try:
        payload = await knowledge_proxy.list_project_knowledge(user, project_id, limit=200)
        if isinstance(payload, dict) and isinstance(payload.get("items"), list):
            items = [it for it in payload["items"] if isinstance(it, dict)]
    except Exception:  # noqa: BLE001
        warnings.append("knowledge_items unavailable")

    pending_total = 0
    try:
        pending_payload = await knowledge_proxy.list_pending_batches(user, project_id, limit=1)
        if isinstance(pending_payload, dict):
            summary = pending_payload.get("summary")
            if isinstance(summary, dict):
                pending_total = int(summary.get("pending_total", 0) or 0)
            if pending_total == 0:
                pending_total = int(pending_payload.get("total", 0) or 0)
    except Exception:  # noqa: BLE001
        pass

    recent_activity: list[dict[str, Any]] = []
    try:
        changelog = await knowledge_proxy.get_knowledge_changelog(
            user, project_id, {"scope": "all", "limit": 5}
        )
        raw_items = changelog.get("items") if isinstance(changelog, dict) else []
        if isinstance(raw_items, list):
            recent_activity = [
                _activity_from_entry(it) for it in raw_items if isinstance(it, dict)
            ][:5]
    except Exception:  # noqa: BLE001
        pass

    type_counts = {
        str(k): int(v or 0)
        for k, v in (
            stats.get("by_type").items()
            if isinstance(stats.get("by_type"), dict)
            else []
        )
    }
    by_freshness = {
        str(k): int(v or 0)
        for k, v in (
            stats.get("by_freshness").items()
            if isinstance(stats.get("by_freshness"), dict)
            else []
        )
    }
    stale_total = int(by_freshness.get("stale", 0) or 0)
    conflicted_total = int(by_freshness.get("conflicted", 0) or 0)

    stale_by_type: dict[str, int] = {}
    business_module_count = 0
    business_modules_without_code_ref = 0
    data_integration_count = 0
    for item in items:
        node_type = str(item.get("node_type") or item.get("knowledge_type") or "")
        if item.get("freshness") == "stale" and node_type:
            stale_by_type[node_type] = stale_by_type.get(node_type, 0) + 1
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        if node_type == "ModuleProfile":
            if props.get("module_kind") != "code_directory":
                business_module_count += 1
                source = item.get("source") if isinstance(item.get("source"), dict) else {}
                has_refs = bool(source.get("code_ref")) or bool(source.get("code_refs"))
                if not has_refs:
                    business_modules_without_code_ref += 1
        if node_type in {"Glossary", "Decision"}:
            tags = item.get("tags") if isinstance(item.get("tags"), list) else []
            if any(
                any(token in str(tag).lower() for token in ("data", "api", "integration"))
                for tag in tags
            ):
                data_integration_count += 1
    if not items:
        business_module_count = int(type_counts.get("ModuleProfile", 0) or 0)

    code_module_count = await _safe_count(
        session, CodeModule, CodeModule.project_id == pid, CodeModule.is_stale.is_(False)
    )
    code_dependency_count = await _safe_count(
        session,
        CodeDependency,
        CodeDependency.project_id == pid,
        CodeDependency.is_stale.is_(False),
    )
    git_commit_count = await _safe_count(session, GitCommit, GitCommit.project_id == pid)
    index_status = _index_status(project, scan)

    dimensions = _build_dimensions(
        type_counts=type_counts,
        by_freshness=by_freshness,
        stale_by_type=stale_by_type,
        scan=scan,
        business_module_count=business_module_count,
        data_integration_count=data_integration_count,
        code_module_count=code_module_count,
        code_dependency_count=code_dependency_count,
        git_commit_count=git_commit_count,
        has_index_metadata=bool(project.index_metadata),
        module_without_code_ref=business_modules_without_code_ref,
    )
    attention = _build_attention(
        project_id=project_id,
        profile=profile,
        index_status=index_status,
        pending_total=pending_total,
        stale_total=stale_total,
        conflicted_total=conflicted_total,
        module_without_code_ref=business_modules_without_code_ref,
        scan=scan,
        project=project,
    )
    scan_meta = scan.get("scan_meta") if isinstance(scan, dict) else None
    revision = None
    if isinstance(scan_meta, dict) and scan_meta.get("source_revision"):
        revision = scan_meta.get("source_revision")
    if not revision:
        revision = project.indexed_revision
    sources = [
        {
            "source_id": f"repo:{project_id}",
            "kind": "repo",
            "revision": revision,
            "index_status": index_status,
            "indexed_at": _iso(project.indexed_at),
            "last_sync_at": _iso(project.last_sync_at),
        }
    ]
    result: dict[str, Any] = {
        "project": {
            "id": str(project.id),
            "name": project.name,
            "description": project.description,
            "status": project.status,
            "source_type": project.source_type,
        },
        "scan": scan,
        "profile": profile,
        "sources": sources,
        "dimensions": dimensions,
        "attention": attention,
        "recent_activity": recent_activity,
        "generated_at": datetime.now(UTC).isoformat(),
    }
    if warnings:
        result["warnings"] = warnings
    return result


async def _pending_for_project(user: dict[str, Any], project_id: str) -> int:
    try:
        payload = await knowledge_proxy.list_pending_batches(user, project_id, limit=1)
        if isinstance(payload, dict):
            summary = payload.get("summary")
            if isinstance(summary, dict):
                return int(summary.get("pending_total", 0) or 0)
            return int(payload.get("total", 0) or 0)
    except Exception:  # noqa: BLE001
        pass
    return 0


async def build_portfolio(
    session: AsyncSession,
    user: dict[str, Any],
    *,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    effective_limit = max(1, min(int(limit), 200))
    effective_offset = max(0, int(offset))
    stmt = select(Project).where(Project.is_active == True)  # noqa: E712
    allowed = authz.allowed_project_ids(user)
    if allowed is not None:
        if not allowed:
            return {
                "items": [],
                "total": 0,
                "summary": {
                    "total": 0,
                    "ready": 0,
                    "attention_required": 0,
                    "indexing": 0,
                    "no_cognition": 0,
                },
            }
        allowed_uuids: list[uuid.UUID] = []
        for raw_id in allowed:
            try:
                allowed_uuids.append(uuid.UUID(str(raw_id)))
            except (ValueError, TypeError):
                continue
        if not allowed_uuids:
            return {
                "items": [],
                "total": 0,
                "summary": {
                    "total": 0,
                    "ready": 0,
                    "attention_required": 0,
                    "indexing": 0,
                    "no_cognition": 0,
                },
            }
        stmt = stmt.where(Project.id.in_(allowed_uuids))
    total = int(
        (
            await session.execute(select(func.count()).select_from(stmt.subquery()))
        ).scalar()
        or 0
    )
    projects = list(
        (
            await session.execute(
                stmt.order_by(Project.created_at.desc()).limit(effective_limit).offset(effective_offset)
            )
        )
        .scalars()
        .all()
    )
    project_ids = [str(p.id) for p in projects]
    stats_map = await knowledge_proxy.projects_knowledge_stats(user, project_ids)
    profiles_map = await knowledge_proxy.get_profiles_batch(user, project_ids)
    pending_values = await asyncio.gather(
        *[_pending_for_project(user, pid) for pid in project_ids]
    )
    pending_map = dict(zip(project_ids, pending_values, strict=False))

    items: list[dict[str, Any]] = []
    summary_counts = {
        "total": total,
        "ready": 0,
        "attention_required": 0,
        "indexing": 0,
        "no_cognition": 0,
    }
    for project, pid in zip(projects, project_ids, strict=False):
        scan = project_profile.normalize_scan_artifact(project.profile_data)
        stats = stats_map.get(pid) if isinstance(stats_map.get(pid), dict) else {}
        type_counts = {
            str(k): int(v or 0)
            for k, v in (
                stats.get("by_type").items() if isinstance(stats.get("by_type"), dict) else []
            )
        }
        by_freshness = {
            str(k): int(v or 0)
            for k, v in (
                stats.get("by_freshness").items()
                if isinstance(stats.get("by_freshness"), dict)
                else []
            )
        }
        knowledge_total = int(stats.get("approved", stats.get("total", 0)) or 0)
        stale_total = int(by_freshness.get("stale", 0) or 0)
        conflicted_total = int(by_freshness.get("conflicted", 0) or 0)
        profile_present = isinstance(profiles_map.get(pid), dict)
        index_status = _index_status(project, scan)
        pending_reviews = int(pending_map.get(pid, 0) or 0)
        dimensions = _build_dimensions(
            type_counts=type_counts,
            by_freshness=by_freshness,
            stale_by_type={},
            scan=scan,
            business_module_count=int(type_counts.get("ModuleProfile", 0) or 0),
            data_integration_count=0,
            code_module_count=0,
            code_dependency_count=0,
            git_commit_count=0,
            has_index_metadata=bool(project.index_metadata),
            module_without_code_ref=0,
        )
        attention = _build_attention(
            project_id=pid,
            profile={"node_id": "present"} if profile_present else None,
            index_status=index_status,
            pending_total=pending_reviews,
            stale_total=stale_total,
            conflicted_total=conflicted_total,
            module_without_code_ref=0,
            scan=scan,
            project=project,
        )
        attention_count = len(attention)
        if index_status == "indexing":
            cognition_status = "indexing"
        elif not profile_present and knowledge_total == 0 and not _scan_has_content(scan):
            cognition_status = "no_cognition"
        elif attention_count > 0:
            cognition_status = "attention"
        else:
            cognition_status = "ready"
        if attention_count > 0:
            summary_counts["attention_required"] += 1
        if index_status == "indexing":
            summary_counts["indexing"] += 1
        if cognition_status == "no_cognition":
            summary_counts["no_cognition"] += 1
        if cognition_status == "ready":
            summary_counts["ready"] += 1
        dimensions_ready = sum(1 for d in dimensions if d["status"] == "ready")
        latest_change_at = max(
            [
                value
                for value in (
                    _iso(project.updated_at),
                    _iso(project.indexed_at),
                    _iso(project.last_sync_at),
                )
                if value
            ],
            default=None,
        )
        cognition = {
            "status": cognition_status,
            "attention_count": attention_count,
            "knowledge_total": knowledge_total,
            "pending_reviews": pending_reviews,
            "index_status": index_status,
            "profile_present": profile_present,
            "dimensions_ready": dimensions_ready,
            "dimensions": dimensions,
        }
        items.append(
            {
                "id": pid,
                "name": project.name,
                "description": project.description,
                "status": project.status,
                "source_type": project.source_type,
                "repo_path": project.repo_path,
                "tech_stack": (
                    scan.get("tech_stack") if isinstance(scan, dict) and scan.get("tech_stack") else {}
                ),
                "index_status": index_status,
                "indexed_at": _iso(project.indexed_at),
                "last_sync_at": _iso(project.last_sync_at),
                "updated_at": _iso(project.updated_at),
                "profile_present": profile_present,
                "profile_status": "present" if profile_present else "missing",
                "knowledge_total": knowledge_total,
                "module_count": int(type_counts.get("ModuleProfile", 0) or 0),
                "requirement_count": int(type_counts.get("Requirement", 0) or 0),
                "pending_reviews": pending_reviews,
                "dimensions": dimensions,
                "dimensions_ready": dimensions_ready,
                "attention_count": attention_count,
                "attention": attention[:5],
                "latest_change_at": latest_change_at,
                "cognition": cognition,
            }
        )
    return {"items": items, "total": total, "summary": summary_counts}
