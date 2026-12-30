"""分析上下文中的需求关联研发资产与代码证据（仅已确认关系 + 状态标注）。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from sqlalchemy import select

from reqradar.infrastructure.knowledge import build_service_principal
from reqradar.ingestion.code_asset_binding import compute_asset_binding_state, normalize_code_ref
from reqradar.kernel.models import GitCommit, RequirementRelease

logger = logging.getLogger("reqradar.cognitive_rt.cognition.requirement_code_evidence")


def _release_key_by_id_sync(
    sync_db_session_factory: Any, project_id: Any, release_id: Any
) -> tuple[str | None, str | None]:
    from uuid import UUID

    try:
        pid = UUID(str(project_id))
        rid = int(release_id)
    except (ValueError, TypeError):
        return None, None
    with sync_db_session_factory() as session:
        release = (
            session.execute(
                select(RequirementRelease).where(
                    RequirementRelease.project_id == pid,
                    RequirementRelease.id == rid,
                )
            )
            .scalars()
            .first()
        )
        if release is None or not release.release_code:
            return None, None
        return str(release.release_code), f"{release.release_code}:v{int(release.version)}"


def _asset_states_and_commits_sync(
    sync_db_session_factory: Any,
    project_id: Any,
    assets: list[dict[str, Any]],
    *,
    commit_limit: int = 3,
) -> dict[str, dict[str, Any]]:
    from uuid import UUID

    try:
        pid = UUID(str(project_id))
    except (ValueError, TypeError):
        return {}
    out: dict[str, dict[str, Any]] = {}
    with sync_db_session_factory() as session:
        for asset in assets:
            node_id = str(asset.get("node_id") or "")
            if not node_id:
                continue
            source_ref = asset.get("code_ref")
            ref = source_ref if isinstance(source_ref, dict) else None
            state = compute_asset_binding_state(session, pid, ref)
            commits: list[dict[str, Any]] = []
            module_summary = state.get("code_module") if isinstance(state.get("code_module"), dict) else None
            file_path = ""
            module_id = None
            if module_summary:
                file_path = str(module_summary.get("file_path") or "")
                raw_id = module_summary.get("code_module_id")
                try:
                    module_id = UUID(str(raw_id)) if raw_id else None
                except (ValueError, TypeError):
                    module_id = None
            if file_path:
                rows = (
                    session.execute(
                        select(GitCommit)
                        .where(GitCommit.project_id == pid, GitCommit.is_stale.is_(False))
                        .order_by(GitCommit.committed_at.desc(), GitCommit.id.asc())
                        .limit(300)
                    )
                    .scalars()
                    .all()
                )
                for commit in rows:
                    changed = commit.changed_files if isinstance(commit.changed_files, list) else []
                    matched = [
                        c
                        for c in changed
                        if isinstance(c, dict)
                        and str(c.get("path") or "").replace("\\", "/").endswith(file_path.lstrip("./"))
                    ]
                    if not matched:
                        continue
                    commits.append(
                        {
                            "commit_hash": commit.commit_hash,
                            "committed_at": (
                                commit.committed_at.isoformat() if commit.committed_at else None
                            ),
                            "author": str(commit.author or "").split("@", 1)[0],
                            "summary": (str(commit.message or "").strip().splitlines() or [""])[0][:160],
                        }
                    )
                    if len(commits) >= commit_limit:
                        break
            out[node_id] = {
                "code_binding": state,
                "code_module": module_summary,
                "commits": commits,
            }
            _ = module_id
    return out


async def collect_requirement_code_evidence(
    *,
    sync_db_session_factory: Any,
    knowledge_client: Any,
    project_id: str,
    release_ids: list[int] | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """按选中的需求发布版本读取已确认关联资产与代码证据，多版本合并去重。"""
    if sync_db_session_factory is None or knowledge_client is None or not release_ids:
        return []
    effective_limit = max(1, min(int(limit), 20))
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    try:
        principal = build_service_principal(
            actor_id="system:context:requirement-code-evidence",
            project_id=project_id,
            role="service",
            caller_service=getattr(knowledge_client, "service_id", "cognitive-rt"),
        )
        for raw_release_id in release_ids:
            release_code, requirement_key = await asyncio.to_thread(
                _release_key_by_id_sync, sync_db_session_factory, project_id, raw_release_id
            )
            if not release_code or not requirement_key:
                continue
            listed = await knowledge_client.list_nodes(
                principal,
                params={
                    "project_id": str(project_id),
                    "node_type": "Requirement",
                    "requirement_key": requirement_key,
                    "status": "approved",
                    "limit": 1,
                },
            )
            requirements = [n for n in (listed.get("items") or []) if isinstance(n, dict)]
            if not requirements:
                continue
            requirement = requirements[0]
            requirement_node_id = str(requirement.get("node_id") or requirement.get("id") or "")
            if not requirement_node_id:
                continue
            neighbors = await knowledge_client.graph_neighbors(
                principal,
                project_id=str(project_id),
                node_id=requirement_node_id,
                depth=1,
                limit=effective_limit,
            )
            assets: list[dict[str, Any]] = []
            for neighbor in neighbors.get("items") or []:
                if not isinstance(neighbor, dict):
                    continue
                node_type = str(neighbor.get("node_type") or neighbor.get("type") or "")
                if node_type != "CodeSnippet":
                    continue
                source = neighbor.get("source") if isinstance(neighbor.get("source"), dict) else {}
                raw_ref = source.get("code_ref")
                try:
                    ref = normalize_code_ref(raw_ref) if isinstance(raw_ref, dict) else {}
                except ValueError:
                    ref = {}
                assets.append(
                    {
                        "node_id": str(neighbor.get("node_id") or neighbor.get("id") or ""),
                        "title": neighbor.get("title"),
                        "code_ref": ref or None,
                        "relation_types": neighbor.get("edge_types") or [],
                    }
                )
                if len(assets) >= effective_limit:
                    break
            if not assets:
                continue
            details = await asyncio.to_thread(
                _asset_states_and_commits_sync, sync_db_session_factory, project_id, assets
            )
            for asset in assets:
                dedupe_key = (requirement_key, asset["node_id"])
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                extra = details.get(asset["node_id"]) or {}
                state = extra.get("code_binding") or {}
                result.append(
                    {
                        "requirement_node_id": requirement_node_id,
                        "requirement_key": requirement_key,
                        "asset": asset,
                        "code_binding": state,
                        "code_module": extra.get("code_module"),
                        "commits": extra.get("commits") or [],
                        "provenance": "confirmed_requirement_asset",
                        "stale": bool(state.get("stale")),
                    }
                )
        return result
    except Exception as exc:  # noqa: BLE001 - 代码证据失败降级不影响分析
        logger.warning("收集需求代码证据失败，降级为空: %s", exc)
        return []


def format_requirement_code_evidence(evidence: list[dict[str, Any]] | None) -> str:
    """格式化为分析上下文的独立代码证据段（不覆盖需求正文）。"""
    if not evidence:
        return ""
    lines = ["# 已确认关联研发资产与代码证据"]
    for entry in evidence:
        if not isinstance(entry, dict):
            continue
        asset = entry.get("asset") if isinstance(entry.get("asset"), dict) else {}
        state = entry.get("code_binding") if isinstance(entry.get("code_binding"), dict) else {}
        module = entry.get("code_module") if isinstance(entry.get("code_module"), dict) else {}
        path = module.get("file_path") or (asset.get("code_ref") or {}).get("file_path") or "未知位置"
        line_start = module.get("line_start") or (asset.get("code_ref") or {}).get("line_start")
        line_end = module.get("line_end") or (asset.get("code_ref") or {}).get("line_end")
        location = f"{path}:{line_start or ''}-{line_end or ''}".rstrip(":-")
        status = "待复核(代码已变化或不可解析)" if entry.get("stale") else "有效"
        provenance = entry.get("provenance") or "confirmed_requirement_asset"
        title = asset.get("title") or asset.get("node_id") or "未命名资产"
        lines.append(f"- [{status}] {title} @ {location} (来源: {provenance})")
        if entry.get("code_binding") and state.get("reason"):
            lines.append(f"  待复核原因: {state.get('reason')}")
        commits = entry.get("commits") if isinstance(entry.get("commits"), list) else []
        for commit in commits[:3]:
            if not isinstance(commit, dict):
                continue
            lines.append(
                f"  最近提交: {str(commit.get('commit_hash') or '')[:12]} "
                f"{commit.get('summary') or ''} ({commit.get('author') or 'unknown'})"
            )
    return "\n".join(lines)
