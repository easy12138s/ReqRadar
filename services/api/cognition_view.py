"""Project Cognition V2 T2.1：项目认知读模型与 Portfolio 组合视图（只读、不落库）。"""

from __future__ import annotations

import re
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
    if status == "stale" or meta_status in {"stale", "partial"}:
        return "stale"
    scan_meta = scan.get("scan_meta") if isinstance(scan, dict) else None
    has_source_revisions = isinstance(metadata.get("source_revisions"), dict) and bool(
        metadata.get("source_revisions")
    )
    if (
        not has_source_revisions
        and isinstance(scan_meta, dict)
        and scan_meta.get("source_revision")
        and project.indexed_revision
        and str(scan_meta.get("source_revision")) != str(project.indexed_revision)
    ):
        # 扫描 revision 落后于已索引 revision 属于可提示的轻微陈旧（仅单源旧口径）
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
    stale_by_type: dict[str, int] | None,
    conflicted_by_type: dict[str, int] | None,
    module_stats: dict[str, Any] | None,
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
    stale_breakdown_available = isinstance(stale_by_type, dict)
    conflicted_breakdown_available = isinstance(conflicted_by_type, dict)
    stale_map = stale_by_type if isinstance(stale_by_type, dict) else {}
    conflicted_map = conflicted_by_type if isinstance(conflicted_by_type, dict) else {}

    def _type_stale(types: tuple[str, ...]) -> int:
        if not stale_breakdown_available or not types:
            return 0
        return sum(int(stale_map.get(t, 0) or 0) for t in types)

    def _type_conflicted(types: tuple[str, ...]) -> int:
        if not conflicted_breakdown_available or not types:
            return 0
        return sum(int(conflicted_map.get(t, 0) or 0) for t in types)

    def _module_breakdown(field: str, breakdown: dict[str, int], available: bool) -> int:
        if isinstance(module_stats, dict) and field in module_stats:
            return int(module_stats.get(field, 0) or 0)
        if not available:
            return 0
        return min(business_module_count, int(breakdown.get("ModuleProfile", 0) or 0))

    module_business_stale = _module_breakdown(
        "business_stale_count", stale_map, stale_breakdown_available
    )
    module_business_conflicted = _module_breakdown(
        "business_conflicted_count", conflicted_map, conflicted_breakdown_available
    )

    def _dim_status(
        item_count: int,
        stale: int,
        conflicted: int,
        *,
        has_scan_flag: bool = False,
        types: tuple[str, ...] = (),
    ) -> str:
        """维度状态；缺少分类型明细时只给出 stale/conflict 状态，不编造计数。"""
        if conflicted > 0:
            return "conflict"
        if stale > 0:
            return "stale"
        if (
            item_count > 0
            and types
            and not conflicted_breakdown_available
            and conflicted_total > 0
        ):
            return "conflict"
        if item_count > 0 and types and not stale_breakdown_available and stale_total > 0:
            return "stale"
        return compute_dimension_status(item_count, 0, 0, 0, has_scan_flag)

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
            status = _dim_status(
                item_count,
                stale,
                conflicted,
                has_scan_flag=has_scan,
                types=types,
            )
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
            stale = _type_stale(("Glossary", "Constraint", "Requirement")) + module_business_stale
            conflicted = (
                _type_conflicted(("Glossary", "Constraint", "Requirement"))
                + module_business_conflicted
            )
            status = _dim_status(
                item_count,
                stale,
                conflicted,
                types=("Glossary", "ModuleProfile", "Constraint", "Requirement"),
            )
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
            item_count = (
                business_module_count
                + int(type_counts.get("Decision", 0) or 0)
                + code_dependency_count
            )
            stale = _type_stale(("Decision",)) + module_business_stale
            conflicted = _type_conflicted(("Decision",)) + module_business_conflicted
            status = _dim_status(
                item_count,
                stale,
                conflicted,
                types=("ModuleProfile", "Decision"),
            )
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
            status = _dim_status(item_count, stale, conflicted, types=types)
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


MIN_READY_DIMENSIONS = 3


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
    dimensions: list[dict[str, Any]] | None = None,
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
            "尚未生成项目整体画像",
            f"/projects/{project_id}/cognition",
            "查看画像",
        )
    elif dimensions:
        ready_count = sum(1 for dim in dimensions if dim.get("status") == "ready")
        if ready_count < MIN_READY_DIMENSIONS:
            _add(
                "dimensions_incomplete",
                max(1, len(dimensions) - ready_count),
                f"认知维度覆盖不足（{ready_count}/{len(dimensions)} 就绪）",
                f"/projects/{project_id}/cognition",
                "完善画像",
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
            f"/projects/{project_id}/cognition/knowledge?section=pending",
            "去待审",
        )
    if stale_total > 0:
        _add(
            "stale_knowledge",
            stale_total,
            f"{stale_total} 条知识引用的数据源版本已变化",
            f"/projects/{project_id}/cognition/knowledge?freshness=stale",
            "查看",
        )
    if conflicted_total > 0:
        _add(
            "conflicts",
            conflicted_total,
            f"{conflicted_total} 条知识处于冲突状态",
            f"/projects/{project_id}/cognition/knowledge?section=pending",
            "去处理",
        )
    if module_without_code_ref > 0:
        _add(
            "module_without_code_ref",
            module_without_code_ref,
            f"{module_without_code_ref} 个业务模块尚未关联代码引用",
            f"/projects/{project_id}/cognition/structure",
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


_ACTIVITY_ACTION_LABELS = {
    "approve": "通过候选",
    "approved": "通过候选",
    "batch_approve": "批量通过候选",
    "reject": "拒绝候选",
    "rejected": "拒绝候选",
    "batch_reject": "批量拒绝候选",
    "submit": "提交候选",
    "submitted": "提交候选",
    "create": "新增知识",
    "created": "新增知识",
    "update": "更新知识",
    "updated": "更新知识",
    "delete": "删除知识",
    "deleted": "删除知识",
}


def _activity_from_entry(item: dict[str, Any]) -> dict[str, Any]:
    action = str(item.get("action") or item.get("change_type") or "update")
    kind = "knowledge_update"
    if "profile" in action or "watermark" in action:
        kind = "watermark" if "watermark" in action else "profile_rebuild"
    elif "index" in action:
        kind = "index"
    detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
    node_type = detail.get("node_type") or item.get("node_type") or item.get("target_type") or ""
    node_type_label = {
        "batch": "知识批次",
        "submission": "知识提交",
    }.get(str(node_type).strip().lower(), str(node_type))
    raw_title = str(
        item.get("title")
        or detail.get("title")
        or (f"{node_type} {action}".strip() if node_type else action)
    )
    action_label = _ACTIVITY_ACTION_LABELS.get(action.strip().lower())
    uuid_pattern = re.compile(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    )
    if action_label and (
        not raw_title
        or raw_title == action
        or action.lower() in raw_title.lower()
        or uuid_pattern.search(raw_title)
        or raw_title.startswith(("batch", "item-"))
    ):
        title = f"{node_type_label} · {action_label}" if node_type_label else action_label
    else:
        title = raw_title
    title = uuid_pattern.sub("", title).replace("batch reject", "批量拒绝候选").strip(" ·-")
    return {
        "kind": kind,
        "title": title or action,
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

    key_items: list[dict[str, Any]] = []
    try:
        payload = await knowledge_proxy.list_project_knowledge(user, project_id, limit=12)
        if isinstance(payload, dict) and isinstance(payload.get("items"), list):
            for item in payload["items"]:
                if not isinstance(item, dict):
                    continue
                key_items.append(
                    {
                        "node_id": str(item.get("node_id") or item.get("knowledge_id") or ""),
                        "node_type": str(item.get("node_type") or item.get("knowledge_type") or ""),
                        "title": str(item.get("title") or item.get("topic") or ""),
                        "freshness": item.get("freshness") or "active",
                    }
                )
            key_items = key_items[:12]
    except Exception:  # noqa: BLE001
        warnings.append("knowledge_items unavailable")

    if "pending_reviews" in stats:
        pending_total = int(stats.get("pending_reviews", 0) or 0)
    else:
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
            activities = [
                _activity_from_entry(it) for it in raw_items if isinstance(it, dict)
            ]
            deduped: list[dict[str, Any]] = []
            seen_activity: set[tuple[str, str, str]] = set()
            for act in activities:
                key = (
                    str(act.get("title") or ""),
                    str(act.get("at") or ""),
                    str(act.get("actor") or ""),
                )
                if key in seen_activity:
                    continue
                seen_activity.add(key)
                deduped.append(act)
            recent_activity = deduped[:5]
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

    stale_by_type = (
        stats.get("stale_by_type") if isinstance(stats.get("stale_by_type"), dict) else None
    )
    conflicted_by_type = (
        stats.get("conflicted_by_type")
        if isinstance(stats.get("conflicted_by_type"), dict)
        else None
    )
    module_stats = stats.get("module_stats") if isinstance(stats.get("module_stats"), dict) else None
    if module_stats is not None:
        business_module_count = int(module_stats.get("business_count", 0) or 0)
        business_modules_without_code_ref = int(
            module_stats.get("business_without_code_ref", 0) or 0
        )
    else:
        # 兼容旧知识服务：不把 code_directory 混入业务模块数量。
        business_module_count = int(type_counts.get("ModuleProfile", 0) or 0)
        business_modules_without_code_ref = 0
    data_integration_count = int(stats.get("data_integration_count", 0) or 0)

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
        conflicted_by_type=conflicted_by_type,
        module_stats=module_stats,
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
        dimensions=dimensions,
    )
    scan_meta = scan.get("scan_meta") if isinstance(scan, dict) else None
    revision = None
    if isinstance(scan_meta, dict) and scan_meta.get("source_revision"):
        revision = scan_meta.get("source_revision")
    if not revision:
        revision = project.indexed_revision
    from reqradar.kernel.models import ProjectSource
    from reqradar.kernel.redaction import redact_location

    source_rows = list(
        (
            await session.execute(
                select(ProjectSource)
                .where(ProjectSource.project_id == pid, ProjectSource.is_active.is_(True))
                .order_by(ProjectSource.source_key.asc())
            )
        )
        .scalars()
        .all()
    )
    sources: list[dict[str, Any]] = []
    source_revisions: dict[str, str] = {}
    if source_rows:
        for src in source_rows:
            sid = f"repo:{project_id}:{src.source_key}"
            src_revision = src.last_indexed_commit or src.pinned_commit
            sources.append(
                {
                    "source_id": sid,
                    "id": str(src.id),
                    "source_key": src.source_key,
                    "kind": src.source_type,
                    "source_type": src.source_type,
                    "location": redact_location(src.location),
                    "branch": src.branch,
                    "pinned_commit": src.pinned_commit,
                    "revision": src_revision,
                    "index_status": index_status,
                    "indexed_at": _iso(src.last_indexed_at) or _iso(project.indexed_at),
                    "last_sync_at": _iso(project.last_sync_at),
                }
            )
            if src_revision:
                source_revisions[sid] = str(src_revision)
    else:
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
        if revision:
            source_revisions[f"repo:{project_id}"] = str(revision)
    dimensions_ready = sum(1 for dim in dimensions if dim.get("status") == "ready")
    result: dict[str, Any] = {
        "project_id": project_id,
        "project": {
            "id": str(project.id),
            "name": project.name,
            "description": project.description,
            "status": project.status,
            "source_type": project.source_type,
        },
        "scan": scan,
        "profile": profile,
        "profile_status": "present" if profile else "missing",
        "index_status": index_status,
        "source_revisions": source_revisions,
        "knowledge_total": int(stats.get("approved", stats.get("total", 0)) or 0),
        "pending_reviews": pending_total,
        "by_type": type_counts,
        "by_freshness": by_freshness,
        "sources": sources,
        "dimensions": dimensions,
        "dimensions_ready": dimensions_ready,
        "attention": attention,
        "attention_count": len(attention),
        "key_items": key_items,
        "recent_activity": recent_activity,
        "generated_at": datetime.now(UTC).isoformat(),
    }
    if warnings:
        result["warnings"] = warnings
    return result


def _empty_portfolio_summary() -> dict[str, int]:
    return {
        "total": 0,
        "ready": 0,
        "attention_required": 0,
        "indexing": 0,
        "no_cognition": 0,
    }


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
            return {"items": [], "total": 0, "summary": _empty_portfolio_summary()}
        allowed_uuids: list[uuid.UUID] = []
        for raw_id in allowed:
            try:
                allowed_uuids.append(uuid.UUID(str(raw_id)))
            except (ValueError, TypeError):
                continue
        if not allowed_uuids:
            return {"items": [], "total": 0, "summary": _empty_portfolio_summary()}
        stmt = stmt.where(Project.id.in_(allowed_uuids))

    # 全量项目用于计算全局 summary；items 仅返回当前分页，避免 summary 与 total 口径不一致。
    projects = list(
        (await session.execute(stmt.order_by(Project.created_at.desc()))).scalars().all()
    )
    total = len(projects)
    project_ids = [str(p.id) for p in projects]
    stats_map = await knowledge_proxy.projects_knowledge_stats(user, project_ids)
    profiles_map = await knowledge_proxy.get_profiles_batch(user, project_ids)

    items: list[dict[str, Any]] = []
    summary_counts = _empty_portfolio_summary()
    summary_counts["total"] = total
    page_end = effective_offset + effective_limit
    for index, project in enumerate(projects):
        pid = str(project.id)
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
        stale_by_type = (
            stats.get("stale_by_type") if isinstance(stats.get("stale_by_type"), dict) else None
        )
        conflicted_by_type = (
            stats.get("conflicted_by_type")
            if isinstance(stats.get("conflicted_by_type"), dict)
            else None
        )
        module_stats = (
            stats.get("module_stats") if isinstance(stats.get("module_stats"), dict) else None
        )
        profile_present = isinstance(profiles_map.get(pid), dict)
        index_status = _index_status(project, scan)
        pending_reviews = int(stats.get("pending_reviews", 0) or 0)
        business_module_count = (
            int(module_stats.get("business_count", 0) or 0)
            if module_stats is not None
            else int(type_counts.get("ModuleProfile", 0) or 0)
        )
        module_without_code_ref = (
            int(module_stats.get("business_without_code_ref", 0) or 0)
            if module_stats is not None
            else 0
        )
        data_integration_count = int(stats.get("data_integration_count", 0) or 0)
        dimensions = _build_dimensions(
            type_counts=type_counts,
            by_freshness=by_freshness,
            stale_by_type=stale_by_type,
            conflicted_by_type=conflicted_by_type,
            module_stats=module_stats,
            scan=scan,
            business_module_count=business_module_count,
            data_integration_count=data_integration_count,
            code_module_count=0,
            code_dependency_count=0,
            git_commit_count=0,
            has_index_metadata=bool(project.index_metadata),
            module_without_code_ref=module_without_code_ref,
        )
        attention = _build_attention(
            project_id=pid,
            profile={"node_id": "present"} if profile_present else None,
            index_status=index_status,
            pending_total=pending_reviews,
            stale_total=stale_total,
            conflicted_total=conflicted_total,
            module_without_code_ref=module_without_code_ref,
            scan=scan,
            project=project,
            dimensions=dimensions,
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
        # 汇总口径与 cognition_status 一一互斥，保证四项之和恒等于 total
        if cognition_status == "indexing":
            summary_counts["indexing"] += 1
        elif cognition_status == "no_cognition":
            summary_counts["no_cognition"] += 1
        elif cognition_status == "attention":
            summary_counts["attention_required"] += 1
        else:
            summary_counts["ready"] += 1
        if not (effective_offset <= index < page_end):
            continue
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
                    scan.get("tech_stack")
                    if isinstance(scan, dict) and scan.get("tech_stack")
                    else {}
                ),
                "index_status": index_status,
                "indexed_at": _iso(project.indexed_at),
                "last_sync_at": _iso(project.last_sync_at),
                "updated_at": _iso(project.updated_at),
                "profile_present": profile_present,
                "profile_status": "present" if profile_present else "missing",
                "knowledge_total": knowledge_total,
                "module_count": business_module_count,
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
