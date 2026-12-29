"""由已审批知识关系重算项目需求—代码模块派生关联。"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from reqradar.infrastructure.knowledge import build_service_principal
from reqradar.ingestion.code_asset_binding import compute_asset_binding_states
from reqradar.ingestion.linking import derive_requirement_code_links
from reqradar.kernel.models import GitCommit, RequirementCodeLink


def _safe_uuid(value: Any) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def relations_from_graph(project_id: uuid.UUID, explorer: dict[str, Any]) -> list[dict[str, Any]]:
    """从图快照提取已审批 Requirement ↔ CodeSnippet 关系及其 code_ref。"""
    nodes_by_id: dict[str, dict[str, Any]] = {}
    for node in explorer.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("node_id") or node.get("id") or "")
        if node_id:
            nodes_by_id[node_id] = node
    relations: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for edge in explorer.get("edges") or []:
        if not isinstance(edge, dict):
            continue
        source = str(edge.get("source") or "")
        target = str(edge.get("target") or "")
        left = nodes_by_id.get(source)
        right = nodes_by_id.get(target)
        if left is None or right is None:
            continue
        left_type = str(left.get("node_type") or left.get("type") or "")
        right_type = str(right.get("node_type") or right.get("type") or "")
        if left_type == "Requirement" and right_type == "CodeSnippet":
            requirement, asset = left, right
        elif right_type == "Requirement" and left_type == "CodeSnippet":
            requirement, asset = right, left
        else:
            continue
        req_id = str(requirement.get("node_id") or requirement.get("id") or "")
        asset_id = str(asset.get("node_id") or asset.get("id") or "")
        source_map = asset.get("source") if isinstance(asset.get("source"), dict) else {}
        code_ref = source_map.get("code_ref")
        if not req_id or not asset_id or not isinstance(code_ref, dict):
            continue
        dedupe = (req_id, asset_id)
        if dedupe in seen:
            continue
        seen.add(dedupe)
        relations.append(
            {
                "requirement_node_id": req_id,
                "requirement_key": requirement.get("requirement_key"),
                "asset_node_id": asset_id,
                "code_ref": code_ref,
                "edge_type": edge.get("edge_type"),
            }
        )
    return relations


async def recompute_requirement_code_links(
    session: AsyncSession,
    project_id: str,
    knowledge_client: Any,
    *,
    limit: int = 5000,
) -> dict[str, Any]:
    pid = _safe_uuid(project_id)
    if pid is None:
        raise ValueError("无效的项目 ID")
    principal = build_service_principal(
        actor_id="system:requirement-code-links",
        project_id=pid,
        role="service",
        caller_service=getattr(knowledge_client, "service_id", "api-service"),
    )
    explorer = await knowledge_client.graph_explorer(
        principal,
        project_id=str(pid),
        status="approved",
        limit=limit,
    )
    relations = relations_from_graph(pid, explorer if isinstance(explorer, dict) else {})
    stats = await derive_requirement_code_links(session, pid, relations=relations)
    return {"project_id": str(pid), "relations": len(relations), **stats}


def _commit_path_matches(commit_path: str, module_path: str) -> bool:
    left = str(commit_path or "").replace("\\", "/").lstrip("./")
    right = str(module_path or "").replace("\\", "/").lstrip("./")
    if not left or not right:
        return False
    return left == right or left.endswith("/" + right) or right.endswith("/" + left)


async def build_asset_code_summary(
    session: AsyncSession,
    project_id: str,
    node_ids: list[str],
    knowledge_client: Any,
    *,
    principal: Any = None,
    commit_limit: int = 3,
) -> dict[str, Any]:
    """资产页汇总：代码位置、待复核状态、关联需求与近期提交。"""
    pid = _safe_uuid(project_id)
    clean_ids: list[str] = []
    for raw in node_ids or []:
        value = str(raw or "").strip()
        if value and value not in clean_ids:
            clean_ids.append(value)
    clean_ids = clean_ids[:50]
    if pid is None or not clean_ids:
        return {"project_id": str(project_id), "items": {}}
    if principal is None:
        principal = build_service_principal(
            actor_id="system:asset-code-summary",
            project_id=pid,
            role="service",
            caller_service=getattr(knowledge_client, "service_id", "api-service"),
        )

    async def _fetch_node(node_id: str) -> dict[str, Any] | None:
        try:
            node = await knowledge_client.get_node(principal, node_id)
            if not isinstance(node, dict):
                return None
            if str(node.get("project_id") or "") != str(pid):
                return None
            return node
        except Exception:  # noqa: BLE001
            return None

    nodes = await asyncio.gather(*(_fetch_node(node_id) for node_id in clean_ids))
    snippet_nodes = [
        node
        for node in nodes
        if isinstance(node, dict)
        and str(node.get("node_type") or node.get("type") or "") == "CodeSnippet"
    ]
    if not snippet_nodes:
        return {"project_id": str(pid), "items": {}}
    refs = []
    for node in snippet_nodes:
        source = node.get("source") if isinstance(node.get("source"), dict) else {}
        refs.append(source.get("code_ref"))
    states = await session.run_sync(
        lambda sync_session: compute_asset_binding_states(sync_session, pid, refs)
    )
    git_rows = list(
        (
            await session.execute(
                select(GitCommit)
                .where(GitCommit.project_id == pid, GitCommit.is_stale.is_(False))
                .order_by(GitCommit.committed_at.desc(), GitCommit.id.asc())
                .limit(300)
            )
        )
        .scalars()
        .all()
    )
    link_rows = list(
        (
            await session.execute(
                select(RequirementCodeLink).where(
                    RequirementCodeLink.project_id == pid,
                    RequirementCodeLink.is_stale.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    items: dict[str, Any] = {}
    for node, state in zip(snippet_nodes, states):
        node_id = str(node.get("node_id") or node.get("id") or "")
        if not node_id:
            continue
        module = state.get("code_module") if isinstance(state.get("code_module"), dict) else {}
        file_path = str(module.get("file_path") or "")
        requirements: list[dict[str, Any]] = []
        if principal is not None:
            try:
                neighbors = await knowledge_client.graph_neighbors(
                    principal,
                    project_id=str(pid),
                    node_id=node_id,
                    depth=1,
                    limit=10,
                )
                for neighbor in neighbors.get("items") or []:
                    if not isinstance(neighbor, dict):
                        continue
                    if str(neighbor.get("node_type") or neighbor.get("type") or "") != "Requirement":
                        continue
                    requirements.append(
                        {
                            "node_id": neighbor.get("node_id") or neighbor.get("id"),
                            "requirement_key": neighbor.get("requirement_key"),
                            "title": neighbor.get("title"),
                            "status": "confirmed",
                            "source_kind": "confirmed_requirement_asset",
                        }
                    )
            except Exception:  # noqa: BLE001
                pass
        module_id = module.get("code_module_id")
        asset_evidence_ids = {node_id}
        for link in link_rows:
            evidence = link.evidence_json if isinstance(link.evidence_json, dict) else {}
            if module_id and str(link.code_module_id) != str(module_id):
                continue
            if str(evidence.get("asset_node_id") or "") not in asset_evidence_ids:
                continue
            req_id = str(link.requirement_node_id) if link.requirement_node_id else None
            if any(item.get("node_id") == req_id and item["status"] == "confirmed" for item in requirements):
                continue
            signal = str(evidence.get("signal") or "")
            is_rule = str(link.rule_version or "") == "links-v1" or signal in {
                "module_profile_related_requirements",
                "identifier_match",
            }
            requirements.append(
                {
                    "node_id": req_id,
                    "requirement_key": link.requirement_key,
                    "title": link.requirement_key or req_id,
                    "status": "candidate" if is_rule else "confirmed",
                    "source_kind": str(evidence.get("source_kind") or ("rule_candidate_legacy" if is_rule else "derived")),
                    "link_type": link.link_type,
                }
            )
        commits: list[dict[str, Any]] = []
        if file_path:
            for commit in git_rows:
                changed = commit.changed_files if isinstance(commit.changed_files, list) else []
                if not any(
                    isinstance(c, dict) and _commit_path_matches(str(c.get("path") or ""), file_path)
                    for c in changed
                ):
                    continue
                message = str(commit.message or "")
                commits.append(
                    {
                        "commit_hash": commit.commit_hash,
                        "committed_at": (
                            commit.committed_at.isoformat() if commit.committed_at else None
                        ),
                        "author": str(commit.author or "").split("@", 1)[0],
                        "summary": message.strip().splitlines()[0][:200] if message.strip() else "",
                    }
                )
                if len(commits) >= commit_limit:
                    break
        items[node_id] = {
            "node_id": node_id,
            "title": node.get("title"),
            "code_ref": state.get("code_ref") or None,
            "code_binding": state,
            "stale": bool(state.get("stale")),
            "code_module": module or None,
            "requirements": requirements[:10],
            "recent_commits": commits,
        }
    return {"project_id": str(pid), "items": items}
